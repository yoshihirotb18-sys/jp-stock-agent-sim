"""株価・指標の取得（yfinance）と、エージェントに渡す銘柄データの作成。"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import numpy as np
import pandas as pd
import yfinance as yf

from . import config
from .ledger import Bar

log = logging.getLogger(__name__)


def ticker(code: str) -> str:
    return f"{code}.T"


# --- 対象銘柄（日経225） ---
def load_universe() -> dict[str, dict]:
    """日経225の構成銘柄を {コード: {"name", "sector"}} で返す。

    日経の配布CSVは転載不可のため、リポジトリには含めず実行時に取得する（取得失敗時はキャッシュを使う）。
    """
    cache = config.CACHE_DIR / "nikkei225.json"
    try:
        req = urllib.request.Request(config.NIKKEI225_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("cp932")
        universe = {}
        for row in csv.DictReader(io.StringIO(text)):
            code = (row.get("コード") or "").strip()
            if code and code[0].isdigit():
                universe[code] = {"name": row["社名"].strip(), "sector": row["業種"].strip()}
        if len(universe) < 200:
            raise ValueError(f"銘柄数が少なすぎます: {len(universe)}")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(universe, ensure_ascii=False), encoding="utf-8")
        return universe
    except Exception as e:  # noqa: BLE001
        if cache.exists():
            log.warning("日経225の銘柄一覧を取得できなかったためキャッシュを使います: %s", e)
            return json.loads(cache.read_text(encoding="utf-8"))
        raise


# --- 株価 ---
def download_history(codes: list[str], period: str = "1mo") -> dict[str, pd.DataFrame]:
    """日足（調整なしの四本値・配当・分割）を {コード: DataFrame} で返す。インデックスは日付。"""
    codes = sorted(set(codes))
    if not codes:
        return {}
    df = yf.download([ticker(c) for c in codes], period=period, interval="1d", auto_adjust=False,
                     actions=True, progress=False, group_by="ticker", threads=True)
    out = {}
    for c in codes:
        t = ticker(c)
        if t not in df.columns.get_level_values(0):
            log.warning("株価を取得できませんでした: %s", c)
            continue
        d = df[t].dropna(subset=["Open", "Close"], how="all").copy()
        if d.empty:
            continue
        d.index = [i.date() if hasattr(i, "date") else i for i in d.index]
        out[c] = d
    return out


def drop_unfinished_today(hist: dict[str, pd.DataFrame], now: datetime) -> None:
    """取引時間中に実行した場合、当日の未確定の足を除く（大引け15:30＋余裕）。"""
    if now.hour * 60 + now.minute >= 15 * 60 + 45:
        return
    today = now.date()
    for c, d in hist.items():
        if len(d) and d.index[-1] == today:
            hist[c] = d.iloc[:-1]


def bars_on(hist: dict[str, pd.DataFrame], day: date) -> dict[str, Bar]:
    bars = {}
    for c, d in hist.items():
        if day not in d.index:
            continue
        r = d.loc[day]
        o, h, l, cl = (float(r.get(k, np.nan)) for k in ("Open", "High", "Low", "Close"))
        if math.isnan(cl):
            continue
        bars[c] = Bar(open=o, high=h, low=l, close=cl,
                      dividend=float(r.get("Dividends", 0) or 0), split=float(r.get("Stock Splits", 0) or 0))
    return bars


# --- エージェント用の銘柄データ ---
def _rsi(close: pd.Series, n: int = 14) -> float | None:
    diff = close.diff().dropna()
    if len(diff) < n:
        return None
    up = diff.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    down = (-diff.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    if down == 0:
        return 100.0
    return float(100 - 100 / (1 + up / down))


def _ret(close: pd.Series, n: int) -> float | None:
    if len(close) <= n:
        return None
    return float(close.iloc[-1] / close.iloc[-1 - n] - 1) * 100


def technicals(d: pd.DataFrame) -> dict:
    close = d["Close"].dropna()
    vol = d["Volume"].fillna(0)
    last = float(close.iloc[-1])
    ma25 = close.rolling(25).mean().iloc[-1] if len(close) >= 25 else np.nan
    ma75 = close.rolling(75).mean().iloc[-1] if len(close) >= 75 else np.nan
    high52 = close.iloc[-245:].max()
    daily = close.pct_change().dropna().iloc[-60:]
    v5, v60 = vol.iloc[-5:].mean(), vol.iloc[-60:].mean()
    return {
        "price": round(last, 1),
        "return_1w": _r(_ret(close, 5)), "return_1m": _r(_ret(close, 21)), "return_3m": _r(_ret(close, 63)),
        "return_6m": _r(_ret(close, 126)), "return_1y": _r(_ret(close, 245)),
        "rsi14": _r(_rsi(close)),
        "ma25_gap": _r((last / ma25 - 1) * 100 if not math.isnan(ma25) else None),
        "ma75_gap": _r((last / ma75 - 1) * 100 if not math.isnan(ma75) else None),
        "from_52w_high": _r((last / high52 - 1) * 100),
        "volume_ratio": _r(v5 / v60 if v60 else None),
        "volatility": _r(float(daily.std() * math.sqrt(245) * 100) if len(daily) > 10 else None),
        "trading_value_oku": _r(float((d["Close"] * vol).iloc[-20:].mean() / 1e8)),
    }


def _r(x, nd: int = 2):
    if x is None:
        return None
    try:
        if math.isnan(x):
            return None
    except TypeError:
        return None
    return round(float(x), nd)


FUNDAMENTAL_KEYS = {
    "trailingPE": "per", "forwardPE": "forward_per", "priceToBook": "pbr", "dividendYield": "dividend_yield",
    "returnOnEquity": "roe", "revenueGrowth": "revenue_growth", "earningsGrowth": "earnings_growth",
    "debtToEquity": "debt_to_equity", "payoutRatio": "payout_ratio",
}


def fundamentals(codes: list[str]) -> dict[str, dict]:
    """PER・PBR・配当利回りなどを取得する。同じ日の2回目以降はキャッシュを使う。"""
    cache = config.CACHE_DIR / "fundamentals.json"
    today = date.today().isoformat()
    cached = {}
    if cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data.get("date") == today:
            cached = data["items"]

    def fetch(code: str) -> tuple[str, dict]:
        try:
            info = yf.Ticker(ticker(code)).info
        except Exception as e:  # noqa: BLE001
            log.warning("指標を取得できませんでした %s: %s", code, e)
            return code, {}
        item = {v: _r(info.get(k), 3) for k, v in FUNDAMENTAL_KEYS.items()}
        for k in ("roe", "revenue_growth", "earnings_growth", "payout_ratio"):  # 比率→%
            if item.get(k) is not None:
                item[k] = round(item[k] * 100, 1)
        mc = info.get("marketCap")
        item["market_cap_oku"] = round(mc / 1e8) if mc else None
        item["business"] = (info.get("longBusinessSummary") or "")[:300]
        return code, item

    todo = [c for c in codes if c not in cached]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for code, item in ex.map(fetch, todo):
            if item:
                cached[code] = item
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"date": today, "items": cached}, ensure_ascii=False), encoding="utf-8")
    return cached


def build_snapshot(universe: dict[str, dict], hist: dict[str, pd.DataFrame]) -> dict[str, dict]:
    """エージェントがスクリーニングに使う、全銘柄の指標一覧を作る。"""
    funds = fundamentals(list(universe))
    snap = {}
    for code, meta in universe.items():
        d = hist.get(code)
        if d is None or len(d) < 30:
            continue
        row = {"code": code, "name": meta["name"], "sector": meta["sector"], **technicals(d)}
        f = funds.get(code, {})
        row.update({k: f.get(k) for k in [*FUNDAMENTAL_KEYS.values(), "market_cap_oku", "business"]})
        snap[code] = row
    return snap
