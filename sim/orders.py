"""エージェントが提出する注文ファイル（orders/<エージェントID>/<日付>.json）の読み込みと取り込み。

注文ファイルの日付は、エージェントが判断に使ったデータの日付（直近の営業日）。
ファイルは「その日付より後の営業日」を処理する直前に取り込まれ、その日の始値で約定する。
判断に使えなかった価格で約定することはない。
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import config
from .ledger import Account, Order, validate_order


def order_files(agent_id: str) -> list[Path]:
    d = config.ORDERS_DIR / agent_id
    return sorted(d.glob("*.json")) if d.exists() else []


def file_date(path: Path) -> date:
    return date.fromisoformat(path.stem)


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("orders", [])
    data.setdefault("exit_rules", [])
    data.setdefault("journal", "")
    return data


def apply_file(acct: Account, data: dict, placed: str, universe: set[str], prices: dict[str, float]) -> list[dict]:
    """注文ファイルの内容を口座に反映する。受け付けた注文は acct.pending に入る。結果のリストを返す。

    prices は判断に使った日（ファイルの日付）の終値。資金チェックや損切り価格のチェックに使う。
    """
    for code, px in prices.items():
        if code in acct.positions:
            acct.last_prices[code] = px
    results = []

    def result(code, side, shares, status, message, reason=""):
        results.append({"code": code, "side": side, "shares": shares, "status": status,
                        "message": message, "reason": reason})

    # 損切り・利確ラインの変更（保有中の銘柄）
    for r in data["exit_rules"]:
        code = str(r.get("code", "")).removesuffix(".T")
        pos = acct.positions.get(code)
        if pos is None:
            result(code, "exit_rule", 0, "rejected", "保有していない銘柄です")
            continue
        px = acct.last_prices.get(code, pos.avg_cost)
        sl, tp = r.get("stop_loss"), r.get("take_profit")
        if sl and sl >= px:
            result(code, "exit_rule", 0, "rejected", f"損切り価格は現在値（{px:,.1f}円）より低くしてください")
            continue
        if tp and tp <= px:
            result(code, "exit_rule", 0, "rejected", f"利確価格は現在値（{px:,.1f}円）より高くしてください")
            continue
        if sl is not None:
            pos.stop_loss = sl or None
        if tp is not None:
            pos.take_profit = tp or None
        result(code, "exit_rule", 0, "accepted", f"損切り {pos.stop_loss} / 利確 {pos.take_profit}")

    # 売買注文（売りを先に受け付けて、買いの資金に回せるようにする）
    raw = sorted(data["orders"], key=lambda o: 0 if o.get("side") == "sell" else 1)
    for o in raw:
        code = str(o.get("code", "")).removesuffix(".T")
        side = o.get("side", "")
        try:
            shares = int(o.get("shares", 0))
        except (TypeError, ValueError):
            shares = 0
        reason = str(o.get("reason", "")).strip()
        if code not in universe and code not in acct.positions:
            result(code, side, shares, "rejected", "対象銘柄（日経225）ではありません", reason)
            continue
        if not reason:
            result(code, side, shares, "rejected", "reason（注文の根拠）が空です", reason)
            continue
        order = Order(code=code, side=side, shares=shares, reason=reason, placed=placed,
                      stop_loss=o.get("stop_loss"), take_profit=o.get("take_profit"))
        if code in prices:
            acct.last_prices[code] = prices[code]
        err = validate_order(acct, order, acct.last_prices.get(code, 0.0))
        if err:
            result(code, side, shares, "rejected", err, reason)
            continue
        acct.pending.append(order)
        result(code, side, shares, "accepted", "翌営業日の始値で約定予定", reason)
    return results


def ingest_before(acct: Account, day: date, universe: set[str], prices: dict[str, float]) -> list[dict]:
    """day より前の日付の、未取り込みの注文ファイルを取り込む。取引記録用のイベントを返す。

    prices は直前に処理した営業日の終値。
    """
    events = []
    for path in order_files(acct.id):
        if path.name in acct.ingested or file_date(path) >= day:
            continue
        data = load(path)
        acct.pending = []  # 前回の未約定注文は新しい判断で置き換える
        for r in apply_file(acct, data, file_date(path).isoformat(), universe, prices):
            if r["status"] == "rejected":
                events.append({
                    "date": day.isoformat(), "account": acct.id, "code": r["code"], "side": r["side"],
                    "shares": r["shares"], "price": 0, "amount": 0, "fee": 0, "tax": 0, "realized_pnl": None,
                    "trigger": "rejected", "reason": f"注文却下: {r['message']}（{r['reason']}）",
                })
        acct.ingested.append(path.name)
    return events
