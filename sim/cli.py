"""週次の判断をするエージェント（Claude Codeのセッション）が使うコマンド。

    python -m sim.cli brief <エージェントID>          今週の資料（口座・市場概況・投資日誌）を表示
    python -m sim.cli screen "per<15, pbr<1" [--sort 項目] [--asc] [--limit 20] [--sector 業種]
    python -m sim.cli detail <銘柄コード>             個別銘柄の詳細
    python -m sim.cli check <エージェントID> <注文ファイル>   提出前の検証（口座は変更しない）
"""
from __future__ import annotations

import argparse
import json
import pickle
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from . import config, market, orders
from .ledger import Account, load_account

JST = ZoneInfo("Asia/Tokyo")

FIELDS = {
    "price": "株価（円）", "return_1w": "1週間騰落率(%)", "return_1m": "1か月騰落率(%)", "return_3m": "3か月騰落率(%)",
    "return_6m": "6か月騰落率(%)", "return_1y": "1年騰落率(%)", "rsi14": "RSI(14日)", "ma25_gap": "25日移動平均からの乖離(%)",
    "ma75_gap": "75日移動平均からの乖離(%)", "from_52w_high": "52週高値からの下落率(%)", "volume_ratio": "出来高の増加度（5日平均/60日平均）",
    "volatility": "年率ボラティリティ(%)", "trading_value_oku": "売買代金（20日平均・億円）", "per": "PER（実績）", "forward_per": "PER（予想）",
    "pbr": "PBR", "dividend_yield": "配当利回り(%)", "roe": "ROE(%)", "revenue_growth": "売上成長率(%)", "earnings_growth": "利益成長率(%)",
    "debt_to_equity": "D/Eレシオ(%)", "payout_ratio": "配当性向(%)", "market_cap_oku": "時価総額（億円）",
}
OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
       ">=": lambda a, b: a >= b, "=": lambda a, b: a == b}


# --- 市場データ（同じ日の2回目以降は work/ のキャッシュを使う） ---
def load_market() -> tuple[dict, dict, dict[str, pd.DataFrame]]:
    """(universe, snapshot, hist) を返す。"""
    cache = config.WORK_DIR / "market.pkl"
    stamp = datetime.now(JST).strftime("%Y-%m-%d %H")
    if cache.exists():
        data = pickle.loads(cache.read_bytes())
        if data.get("stamp") == stamp:
            return data["universe"], data["snapshot"], data["hist"]
    universe = market.load_universe()
    hist = market.download_history(list(universe) + list(config.ETF_NAMES), period="2y")
    market.drop_unfinished_today(hist, datetime.now(JST))
    snapshot = market.build_snapshot(universe, hist)
    config.WORK_DIR.mkdir(exist_ok=True)
    cache.write_bytes(pickle.dumps({"stamp": stamp, "universe": universe, "snapshot": snapshot, "hist": hist}))
    pd.DataFrame(snapshot.values()).drop(columns=["business"]).to_csv(config.WORK_DIR / "universe.csv", index=False)
    return universe, snapshot, hist


def data_date(hist) -> str:
    return str(hist[config.CALENDAR_CODE].index[-1])


def _account(agent_id: str) -> Account:
    path = config.STATE_DIR / "accounts" / f"{agent_id}.json"
    if not path.exists():
        sys.exit(f"口座 {agent_id} がまだありません（毎日の処理を一度実行すると作られます）")
    return load_account(path)


def _table(rows: list[dict], cols: list[str]) -> str:
    if not rows:
        return "（なし）\n"
    out = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    for r in rows:
        out += "| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |\n"
    return out


# --- コマンド ---
def cmd_brief(agent_id: str) -> None:
    if agent_id not in config.AGENTS:
        sys.exit(f"エージェントIDは {list(config.AGENTS)} のどれかです")
    universe, snap, hist = load_market()
    acct = _account(agent_id)
    dd = data_date(hist)
    names = {c: m["name"] for c, m in universe.items()}

    holdings, value = [], 0.0
    for code, p in acct.positions.items():
        px = snap.get(code, {}).get("price") or acct.last_prices.get(code, p.avg_cost)
        value += px * p.shares
        holdings.append({"code": code, "name": names.get(code, code), "shares": p.shares, "avg_cost": round(p.avg_cost, 1),
                         "price": px, "pnl_pct": round((px / p.avg_cost - 1) * 100, 2),
                         "stop_loss": p.stop_loss, "take_profit": p.take_profit, "since": p.opened})
    total = acct.cash + value

    trades = []
    tpath = config.STATE_DIR / "trades.csv"
    if tpath.exists():
        t = pd.read_csv(tpath, dtype={"code": str})
        trades = t[t["account"] == agent_id].tail(20).to_dict("records")

    journals = []
    for path in orders.order_files(agent_id)[-2:]:
        journals.append(f"### {path.stem}\n{orders.load(path)['journal'].strip()}")

    df = pd.DataFrame(snap.values())
    sectors = (df.groupby("sector")[["return_1w", "return_1m", "return_3m"]].mean().round(2)
               .sort_values("return_1m", ascending=False).reset_index().to_dict("records"))
    cols = ["code", "name", "sector", "price", "return_1w", "return_1m"]
    idx = [{"index": n, **{k: market.technicals(hist[c]).get(k) for k in ("price", "return_1w", "return_1m", "return_3m", "return_6m")}}
           for c, n in (("1306", "TOPIX（1306）"), ("1321", "日経225（1321）"))]

    print(f"""# {config.AGENTS[agent_id]['name']}（{agent_id}）の週次資料

- データの日付: **{dd}**（この日の終値まで）
- 注文ファイル: `orders/{agent_id}/{dd}.json`（翌営業日の始値で約定）

## 投資スタイル
{config.AGENTS[agent_id]['style']}

## 口座
- 現金: {acct.cash:,.0f} 円
- 総資産: {total:,.0f} 円（運用開始 {acct.started} から {(total / config.INITIAL_CASH - 1) * 100:+.2f}%）

{_table(holdings, ["code", "name", "shares", "avg_cost", "price", "pnl_pct", "stop_loss", "take_profit", "since"])}
## 直近の取引・却下（最大20件）
{_table(trades, ["date", "code", "side", "shares", "price", "realized_pnl", "trigger", "reason"])}
## これまでの投資日誌（直近2回）
{chr(10).join(journals) if journals else "（まだありません。今回が最初の判断です）"}

## 市場概況
{_table(idx, ["index", "price", "return_1w", "return_1m", "return_3m", "return_6m"])}
- 25日移動平均を上回る銘柄の割合（日経225）: {(df["ma25_gap"] > 0).mean() * 100:.1f}%

### 業種別の平均騰落率(%)
{_table(sectors, ["sector", "return_1w", "return_1m", "return_3m"])}
### 1週間の値上がり上位
{_table(df.nlargest(8, "return_1w")[cols].to_dict("records"), cols)}
### 1週間の値下がり上位
{_table(df.nsmallest(8, "return_1w")[cols].to_dict("records"), cols)}
## 使える道具
- `python -m sim.cli screen "per<15, dividend_yield>=3" --sort dividend_yield` … 条件で絞り込み
- `python -m sim.cli detail 7203` … 個別銘柄の詳細
- `work/universe.csv` … 日経225全銘柄の指標一覧（pandasで自由に分析してよい）
- 項目: {", ".join(f"{k}={v}" for k, v in FIELDS.items())}
""")


def cmd_screen(filters: str, sort: str, asc: bool, limit: int, sector: str) -> None:
    _, snap, _ = load_market()
    conds = []
    for part in re.split(r"[,、\n]+", filters or ""):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\w+)\s*(<=|>=|<|>|=)\s*(-?\d+(?:\.\d+)?)", part)
        if not m or m.group(1) not in FIELDS:
            sys.exit(f"条件を解釈できません: {part!r}（例: per<15, dividend_yield>=3）")
        conds.append((m.group(1), m.group(2), float(m.group(3))))
    if sort not in FIELDS:
        sys.exit(f"--sort に使えない項目です: {sort}")
    rows = [r for r in snap.values()
            if (not sector or sector in r["sector"])
            and all(r.get(f) is not None and OPS[op](r[f], v) for f, op, v in conds)]
    rows.sort(key=lambda r: (r.get(sort) is None, (r.get(sort) or 0) if asc else -(r.get(sort) or 0)))
    cols = list(dict.fromkeys(["code", "name", "sector", "price", "return_1m", "return_3m", "rsi14", "per", "pbr",
                               "dividend_yield", sort, *[f for f, _, _ in conds]]))
    print(f"{len(rows)} 銘柄が該当（上位 {min(limit, len(rows))} 件）\n")
    print(_table(rows[:limit], cols))


def cmd_detail(code: str) -> None:
    universe, snap, hist = load_market()
    code = code.strip().removesuffix(".T")
    row = snap.get(code)
    if row is None:
        sys.exit(f"{code} は対象銘柄（日経225）にありません")
    close = hist[code]["Close"].dropna()
    weekly = close.groupby(pd.to_datetime(close.index).to_period("W")).last().iloc[-26:]
    d = hist[code]
    divs = d["Dividends"][d["Dividends"] > 0]
    print(json.dumps({
        **row,
        "daily_close_20d": {str(k): round(float(v), 1) for k, v in close.iloc[-20:].items()},
        "weekly_close_26w": {str(k.end_time.date()): round(float(v), 1) for k, v in weekly.items()},
        "dividends_2y": {str(k): float(v) for k, v in divs.items()},
    }, ensure_ascii=False, indent=1))


def cmd_check(agent_id: str, path: str) -> None:
    from pathlib import Path
    p = Path(path)
    universe, snap, hist = load_market()
    dd = data_date(hist)
    problems = []
    if p.parent.name != agent_id:
        problems.append(f"ファイルは orders/{agent_id}/ に置いてください")
    if p.stem != dd:
        problems.append(f"ファイル名はデータの日付にしてください: {dd}.json")
    try:
        data = orders.load(p)
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"注文ファイルを読み込めません: {e}")
    if not data["journal"].strip():
        problems.append("journal（投資日誌）が空です")
    acct = Account.from_dict(_account(agent_id).to_dict())  # 複製して検証（保存しない）
    acct.pending = []
    prices = {c: r["price"] for c, r in snap.items()}
    results = orders.apply_file(acct, data, dd, set(universe), prices)
    print(_table(results, ["code", "side", "shares", "status", "message"]))
    for msg in problems:
        print("NG:", msg)
    ok = not problems and all(r["status"] == "accepted" for r in results)
    print("OK: 提出できます" if ok else "修正してから提出してください")
    sys.exit(0 if ok else 1)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m sim.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief"); b.add_argument("agent")
    s = sub.add_parser("screen"); s.add_argument("filters", nargs="?", default="")
    s.add_argument("--sort", default="return_1m"); s.add_argument("--asc", action="store_true")
    s.add_argument("--limit", type=int, default=20); s.add_argument("--sector", default="")
    d = sub.add_parser("detail"); d.add_argument("code")
    c = sub.add_parser("check"); c.add_argument("agent"); c.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "brief":
        cmd_brief(a.agent)
    elif a.cmd == "screen":
        cmd_screen(a.filters, a.sort, a.asc, min(a.limit, 60), a.sector)
    elif a.cmd == "detail":
        cmd_detail(a.code)
    else:
        cmd_check(a.agent, a.path)


if __name__ == "__main__":
    main()
