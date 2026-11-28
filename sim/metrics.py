"""成績指標の計算。"""
from __future__ import annotations

import math

import pandas as pd

from . import config


def account_metrics(equity: pd.Series, trades: pd.DataFrame, benchmark: pd.Series | None) -> dict:
    """equity: 日付→総資産、trades: その口座の取引記録、benchmark: TOPIX口座の総資産。"""
    m = {"total": None, "return_pct": None, "excess_pct": None, "max_dd_pct": None, "sharpe": None,
         "win_rate_pct": None, "n_trades": 0, "days": int(len(equity))}
    if equity.empty:
        return m
    last = float(equity.iloc[-1])
    m["total"] = round(last)
    m["return_pct"] = round((last / config.INITIAL_CASH - 1) * 100, 2)
    if benchmark is not None and not benchmark.empty:
        b = benchmark.reindex(equity.index).ffill()
        if not math.isnan(b.iloc[-1]):
            m["excess_pct"] = round(m["return_pct"] - (b.iloc[-1] / config.INITIAL_CASH - 1) * 100, 2)
    curve = pd.concat([pd.Series([config.INITIAL_CASH]), equity.reset_index(drop=True)])
    m["max_dd_pct"] = round(float((curve / curve.cummax() - 1).min() * 100), 2)
    daily = curve.pct_change().dropna()
    if len(daily) >= 5 and daily.std() > 0:
        m["sharpe"] = round(float(daily.mean() / daily.std() * math.sqrt(245)), 2)
    if not trades.empty:
        sells = trades[(trades["side"] == "sell") & trades["realized_pnl"].notna()]
        done = trades["side"].isin(["buy", "sell"]) & ~trades["trigger"].isin(["rejected", "expired"])
        m["n_trades"] = int(done.sum())
        if len(sells):
            m["win_rate_pct"] = round(float((sells["realized_pnl"] > 0).mean() * 100), 1)
    return m
