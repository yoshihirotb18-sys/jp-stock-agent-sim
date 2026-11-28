"""口座・注文・約定の処理。ネットワークやAIに依存しない純粋なロジック。"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from . import config


@dataclass
class Bar:
    """1銘柄・1日分の四本値と権利落ち情報。"""
    open: float
    high: float
    low: float
    close: float
    dividend: float = 0.0   # 1株あたり配当（権利落ち日に記録される）
    split: float = 0.0      # 分割比率（2.0 = 1株→2株）。0は分割なし


@dataclass
class Position:
    shares: int
    avg_cost: float                 # 1株あたり取得単価（手数料込み）
    opened: str                     # 最初に買った日
    stop_loss: float | None = None  # この価格以下で全株売却
    take_profit: float | None = None  # この価格以上で全株売却


@dataclass
class Order:
    code: str
    side: str          # "buy" / "sell"
    shares: int
    reason: str
    placed: str        # 注文を出した日
    stop_loss: float | None = None
    take_profit: float | None = None


@dataclass
class Account:
    id: str
    name: str
    kind: str                      # "agent" / "benchmark" / "random"
    cash: float = config.INITIAL_CASH
    positions: dict[str, Position] = field(default_factory=dict)
    pending: list[Order] = field(default_factory=list)
    tax: dict[str, dict] = field(default_factory=dict)       # 年 -> {"taxable": 課税対象の損益累計, "withheld": 源泉徴収済み税額}
    last_prices: dict[str, float] = field(default_factory=dict)
    started: str | None = None
    last_date: str | None = None   # 最後に処理した営業日
    last_decision_week: str | None = None
    ingested: list[str] = field(default_factory=list)  # 取り込み済みの注文ファイル

    def market_value(self) -> float:
        return sum(p.shares * self.last_prices.get(c, p.avg_cost) for c, p in self.positions.items())

    def total_value(self) -> float:
        return self.cash + self.market_value()

    # --- 保存・読み込み ---
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Account":
        d = dict(d)
        d["positions"] = {c: Position(**p) for c, p in d.get("positions", {}).items()}
        d["pending"] = [Order(**o) for o in d.get("pending", [])]
        return cls(**d)


def load_account(path: Path) -> Account:
    return Account.from_dict(json.loads(path.read_text(encoding="utf-8")))


def save_account(acct: Account, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(acct.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


# --- 税金 ---
def _settle_tax(acct: Account, year: int, taxable_delta: float) -> int:
    """特定口座（源泉徴収あり）の年間通算。損益を加算し、追加の源泉徴収額（負なら還付）を返す。"""
    t = acct.tax.setdefault(str(year), {"taxable": 0.0, "withheld": 0})
    t["taxable"] += taxable_delta
    due = math.floor(max(0.0, t["taxable"]) * config.TAX_RATE)
    delta = due - t["withheld"]
    t["withheld"] = due
    return delta


# --- 注文の受付チェック ---
def committed_cash(acct: Account) -> float:
    """未約定の買い注文で使う見込みの金額から、未約定の売り注文で入る見込みの金額を引いたもの。"""
    total = 0.0
    for o in acct.pending:
        px = acct.last_prices.get(o.code, 0.0)
        if o.side == "buy":
            total += px * o.shares * (1 + config.SLIPPAGE + config.ORDER_BUFFER) * (1 + config.FEE_RATE)
        else:
            total -= px * o.shares * (1 - config.SLIPPAGE) * (1 - config.FEE_RATE)
    return total


def validate_order(acct: Account, order: Order, last_price: float) -> str | None:
    """注文を受け付けられない理由を返す。受け付けられるならNone。"""
    if order.side not in ("buy", "sell"):
        return "side は buy か sell を指定してください"
    if order.shares < 1:
        return "株数は1株以上の整数で指定してください"
    if not last_price or last_price <= 0 or math.isnan(last_price):
        return "直近の株価が取得できない銘柄です"
    if order.side == "sell":
        held = acct.positions.get(order.code).shares if order.code in acct.positions else 0
        pending_sell = sum(o.shares for o in acct.pending if o.code == order.code and o.side == "sell")
        if order.shares > held - pending_sell:
            return f"売却可能な株数を超えています（保有 {held} 株、売り注文済み {pending_sell} 株）"
        if any(o.code == order.code and o.side == "buy" for o in acct.pending):
            return "同じ銘柄の買い注文が未約定です。先に取り消してください"
    else:
        if any(o.code == order.code and o.side == "sell" for o in acct.pending):
            return "同じ銘柄の売り注文が未約定です。先に取り消してください"
        need = last_price * order.shares * (1 + config.SLIPPAGE + config.ORDER_BUFFER) * (1 + config.FEE_RATE)
        available = acct.cash - committed_cash(acct)
        if need > available:
            max_shares = int(max(0.0, available) // (last_price * (1 + config.SLIPPAGE + config.ORDER_BUFFER) * (1 + config.FEE_RATE)))
            return f"資金不足です（必要見込み {need:,.0f} 円、使える資金 {available:,.0f} 円、買えるのは最大 {max_shares} 株）"
    if order.stop_loss is not None and order.stop_loss >= last_price:
        return f"損切り価格は現在値（{last_price:,.1f} 円）より低くしてください"
    if order.take_profit is not None and order.take_profit <= last_price:
        return f"利確価格は現在値（{last_price:,.1f} 円）より高くしてください"
    return None


# --- 1日分の処理 ---
def process_day(acct: Account, day: date, bars: dict[str, Bar]) -> tuple[list[dict], dict]:
    """営業日1日分を処理する。

    順序: 権利落ち（分割・配当）→ 未約定注文を始値で約定 → 損切り・利確 → 終値で時価評価。
    戻り値は (取引記録のリスト, 資産記録)。
    """
    ds = day.isoformat()
    events: list[dict] = []

    def record(code, side, shares, price, amount, fee=0, tax=0, pnl=None, reason="", trigger=""):
        events.append({
            "date": ds, "account": acct.id, "code": code, "side": side, "shares": shares,
            "price": round(price, 2), "amount": round(amount), "fee": round(fee), "tax": tax,
            "realized_pnl": None if pnl is None else round(pnl), "trigger": trigger, "reason": reason,
        })

    # 1. 株式分割・配当
    for code, pos in list(acct.positions.items()):
        bar = bars.get(code)
        if bar is None:
            continue
        if bar.split and bar.split > 0 and bar.split != 1:
            r = bar.split
            new_shares = math.floor(pos.shares * r)
            fraction = pos.shares * r - new_shares
            pos.avg_cost /= r
            pos.stop_loss = pos.stop_loss / r if pos.stop_loss else None
            pos.take_profit = pos.take_profit / r if pos.take_profit else None
            pos.shares = new_shares
            for o in acct.pending:
                if o.code == code:
                    o.shares = max(1, math.floor(o.shares * r))
            if fraction > 0:  # 端数は終値で現金化（簡略化）
                acct.cash += fraction * bar.close
            record(code, "split", new_shares, 0, 0, reason=f"株式分割 1:{r:g}", trigger="corporate_action")
            if pos.shares == 0:
                del acct.positions[code]
        if bar.dividend and bar.dividend > 0 and code in acct.positions:
            gross = bar.dividend * acct.positions[code].shares
            tax = _settle_tax(acct, day.year, gross)
            acct.cash += gross - tax
            record(code, "dividend", acct.positions[code].shares, bar.dividend, gross, tax=tax,
                   pnl=gross, reason=f"配当 1株 {bar.dividend:g} 円", trigger="corporate_action")

    # 2. 未約定注文を始値で約定（売りを先に処理して資金を確保）
    orders = sorted(acct.pending, key=lambda o: 0 if o.side == "sell" else 1)
    acct.pending = []
    for o in orders:
        bar = bars.get(o.code)
        if bar is None or not bar.open or math.isnan(bar.open):
            record(o.code, o.side, 0, 0, 0, reason=f"取引がなかったため失効: {o.reason}", trigger="expired")
            continue
        if o.side == "sell":
            pos = acct.positions.get(o.code)
            if pos is None:
                continue
            _sell(acct, day, o.code, min(o.shares, pos.shares), bar.open * (1 - config.SLIPPAGE), o.reason, "order", record)
        else:
            price = bar.open * (1 + config.SLIPPAGE)
            affordable = int(acct.cash // (price * (1 + config.FEE_RATE)))
            shares = min(o.shares, affordable)
            if shares < 1:
                record(o.code, "buy", 0, price, 0, reason=f"資金不足のため不成立: {o.reason}", trigger="rejected")
                continue
            amount = price * shares
            fee = amount * config.FEE_RATE
            acct.cash -= amount + fee
            pos = acct.positions.get(o.code)
            if pos:
                pos.avg_cost = (pos.avg_cost * pos.shares + amount + fee) / (pos.shares + shares)
                pos.shares += shares
            else:
                pos = acct.positions[o.code] = Position(shares=shares, avg_cost=(amount + fee) / shares, opened=ds)
            if o.stop_loss is not None:
                pos.stop_loss = o.stop_loss
            if o.take_profit is not None:
                pos.take_profit = o.take_profit
            note = "" if shares == o.shares else f"（資金不足のため {o.shares} 株→{shares} 株に減らして約定）"
            record(o.code, "buy", shares, price, amount, fee=fee, reason=o.reason + note, trigger="order")

    # 3. 損切り・利確（同じ日に両方の条件を満たした場合は損切りを優先＝保守的に評価）
    for code, pos in list(acct.positions.items()):
        bar = bars.get(code)
        if bar is None:
            continue
        if pos.stop_loss and bar.low <= pos.stop_loss:
            px = min(bar.open, pos.stop_loss) * (1 - config.SLIPPAGE)
            _sell(acct, day, code, pos.shares, px, f"損切りライン {pos.stop_loss:,.1f} 円に到達", "stop_loss", record)
        elif pos.take_profit and bar.high >= pos.take_profit:
            px = max(bar.open, pos.take_profit) * (1 - config.SLIPPAGE)
            _sell(acct, day, code, pos.shares, px, f"利確ライン {pos.take_profit:,.1f} 円に到達", "take_profit", record)

    # 4. 終値で時価評価
    for code, bar in bars.items():
        if bar.close and not math.isnan(bar.close):
            acct.last_prices[code] = bar.close
    acct.last_date = ds
    acct.cash = round(acct.cash, 2)
    snapshot = {
        "date": ds, "account": acct.id, "cash": round(acct.cash),
        "market_value": round(acct.market_value()), "total": round(acct.total_value()),
    }
    return events, snapshot


def _sell(acct: Account, day: date, code: str, shares: int, price: float, reason: str, trigger: str, record) -> None:
    pos = acct.positions[code]
    amount = price * shares
    fee = amount * config.FEE_RATE
    pnl = amount - fee - pos.avg_cost * shares
    tax = _settle_tax(acct, day.year, pnl)
    acct.cash += amount - fee - tax
    pos.shares -= shares
    if pos.shares <= 0:
        del acct.positions[code]
    record(code, "sell", shares, price, amount, fee=fee, tax=tax, pnl=pnl, reason=reason, trigger=trigger)
