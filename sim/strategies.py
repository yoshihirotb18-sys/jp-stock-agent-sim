"""AIを使わない比較対象の売買ルール。"""
from __future__ import annotations

import random
from datetime import date

from . import config
from .ledger import Account, Order


def _buy_budget_shares(budget: float, price: float) -> int:
    return int(budget // (price * (1 + config.SLIPPAGE + config.ORDER_BUFFER) * (1 + config.FEE_RATE)))


def decide_benchmark(acct: Account, code: str, price: float, today: date) -> None:
    """最初の1回だけ、資金のほぼ全額でETFを買い、以後は持ち続ける。"""
    if acct.positions or acct.pending:
        return
    acct.last_prices[code] = price
    shares = _buy_budget_shares(acct.cash, price)
    if shares > 0:
        acct.pending.append(Order(code=code, side="buy", shares=shares, reason="ベンチマーク：買って持ち続ける",
                                  placed=today.isoformat()))


def decide_random(acct: Account, snapshot: dict[str, dict], today: date, n_stocks: int) -> None:
    """毎週、保有株をすべて売り、日経225からランダムに選んだ銘柄を等金額で買う（AIの成績が運でないかを確かめる対照群）。"""
    rng = random.Random(today.isoformat())
    acct.pending = []
    budget = acct.cash
    for code, pos in acct.positions.items():
        acct.pending.append(Order(code=code, side="sell", shares=pos.shares, reason="ランダム：毎週入れ替え",
                                  placed=today.isoformat()))
        budget += pos.shares * acct.last_prices.get(code, pos.avg_cost) * (1 - config.SLIPPAGE)
    picks = rng.sample(sorted(snapshot), n_stocks)
    for code in picks:
        price = snapshot[code]["price"]
        acct.last_prices[code] = price
        shares = _buy_budget_shares(budget / n_stocks, price)
        if shares > 0:
            acct.pending.append(Order(code=code, side="buy", shares=shares, reason="ランダムに選択",
                                      placed=today.isoformat()))
