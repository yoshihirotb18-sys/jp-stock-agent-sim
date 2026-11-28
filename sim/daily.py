"""毎営業日の処理（GitHub Actionsで実行）。

    python -m sim.daily

1. 口座がなければ作る（初期資金で開始）
2. 未処理の営業日ごとに: 注文ファイルの取り込み → 権利落ち → 始値で約定 → 損切り・利確 → 終値で時価評価
3. 金曜（またはその週の初回実行が金曜以降）なら、比較対象（ETF保有・ランダム）の週次売買
4. ダッシュボードを更新
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd

from . import config, dashboard, market, orders, strategies
from .ledger import Account, load_account, process_day, save_account

JST = ZoneInfo("Asia/Tokyo")
log = logging.getLogger(__name__)

TRADE_COLS = ["date", "account", "code", "side", "shares", "price", "amount", "fee", "tax",
              "realized_pnl", "trigger", "reason"]
EQUITY_COLS = ["date", "account", "cash", "market_value", "total"]


def account_specs() -> list[tuple[str, str, str]]:
    specs = [(aid, a["name"], "agent") for aid, a in config.AGENTS.items()]
    specs += [(bid, b["name"], "benchmark") for bid, b in config.BENCHMARKS.items()]
    specs.append((config.RANDOM_ACCOUNT["id"], config.RANDOM_ACCOUNT["name"], "random"))
    return specs


def load_accounts() -> dict[str, Account]:
    accts = {}
    for aid, name, kind in account_specs():
        path = config.STATE_DIR / "accounts" / f"{aid}.json"
        accts[aid] = load_account(path) if path.exists() else Account(id=aid, name=name, kind=kind)
    return accts


def append_csv(path, rows: list[dict], cols: list[str], key: list[str] | None = None) -> None:
    if not rows:
        return
    new = pd.DataFrame(rows, columns=cols)
    if path.exists():
        old = pd.read_csv(path, dtype={"code": str})
        new = pd.concat([old, new], ignore_index=True)
        if key:
            new = new.drop_duplicates(subset=key, keep="last")
    path.parent.mkdir(parents=True, exist_ok=True)
    new.to_csv(path, index=False)


def closes_on(hist: dict[str, pd.DataFrame], day: date) -> dict[str, float]:
    return {c: float(d.loc[day, "Close"]) for c, d in hist.items() if day in d.index and pd.notna(d.loc[day, "Close"])}


def run(now: datetime | None = None) -> None:
    now = now or datetime.now(JST)
    universe = market.load_universe()
    accts = load_accounts()

    hist = market.download_history(list(universe) + list(config.ETF_NAMES), period="3mo")
    market.drop_unfinished_today(hist, now)
    days = list(hist[config.CALENDAR_CODE].index)
    latest = days[-1]
    trades, equity = [], []

    for acct in accts.values():
        if acct.last_date is None:  # 新規口座はデータのある最新の営業日から開始
            acct.started = acct.last_date = latest.isoformat()
            equity.append({"date": acct.started, "account": acct.id, "cash": acct.cash, "market_value": 0, "total": acct.cash})
            continue
        prev = date.fromisoformat(acct.last_date)
        for d in [d for d in days if d > prev]:
            trades += orders.ingest_before(acct, d, set(universe), closes_on(hist, prev))
            events, snap = process_day(acct, d, market.bars_on(hist, d))
            trades += events
            equity.append(snap)
            prev = d
        keep = set(acct.positions) | {o.code for o in acct.pending}
        acct.last_prices = {c: p for c, p in acct.last_prices.items() if c in keep}

    # 比較対象の週次売買（金曜の大引け後。祝日で金曜に取引がない週は、その週の最終営業日のデータを使う）
    week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    if now.weekday() >= 4 or any(a.last_decision_week is None for a in accts.values() if a.kind != "agent"):
        prices = closes_on(hist, latest)
        for acct in accts.values():
            if acct.kind == "agent" or acct.last_decision_week == week:
                continue
            if acct.kind == "benchmark":
                code = config.BENCHMARKS[acct.id]["code"]
                strategies.decide_benchmark(acct, code, prices[code], latest)
            else:
                snap = {c: {"price": p} for c, p in prices.items() if c in universe}
                strategies.decide_random(acct, snap, latest, config.RANDOM_ACCOUNT["n_stocks"])
            acct.last_decision_week = week

    for acct in accts.values():
        save_account(acct, config.STATE_DIR / "accounts" / f"{acct.id}.json")
    append_csv(config.STATE_DIR / "trades.csv", trades, TRADE_COLS)
    append_csv(config.STATE_DIR / "equity.csv", equity, EQUITY_COLS, key=["date", "account"])
    dashboard.build({c: m["name"] for c, m in universe.items()} | config.ETF_NAMES, now)
    log.info("処理済みの営業日: %s / 取引記録 %d 件", latest, len(trades))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run()
