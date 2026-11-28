"""約定・税金・損切り・注文取り込みのテスト（ネットワーク不要）。"""
import json
from datetime import date

import pytest

from sim import config, orders
from sim.ledger import Account, Bar, Order, Position, process_day, validate_order

D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)


def bar(o, h=None, l=None, c=None, **kw):
    return Bar(open=o, high=h or o, low=l or o, close=c or o, **kw)


def acct(**kw):
    return Account(id="momentum", name="t", kind="agent", **kw)


def test_buy_executes_at_open_plus_slippage():
    a = acct()
    a.pending = [Order("7203", "buy", 100, "test", "2026-11-27")]
    events, snap = process_day(a, D1, {"7203": bar(3000, c=3100)})
    px = 3000 * (1 + config.SLIPPAGE)
    assert a.positions["7203"].shares == 100
    assert a.cash == pytest.approx(config.INITIAL_CASH - px * 100, abs=0.01)
    assert snap["total"] == round(a.cash + 3100 * 100)
    assert events[0]["trigger"] == "order"


def test_buy_is_reduced_when_cash_is_short():
    a = acct(cash=100_000)
    a.pending = [Order("7203", "buy", 100, "test", "2026-11-27")]
    events, _ = process_day(a, D1, {"7203": bar(3000)})
    assert a.positions["7203"].shares == 33
    assert "減らして約定" in events[0]["reason"]


def test_profit_is_taxed_and_later_loss_refunds_tax():
    a = acct(cash=0)
    a.positions = {"A": Position(100, 1000.0, "2026-11-01"), "B": Position(100, 1000.0, "2026-11-01")}
    a.pending = [Order("A", "sell", 100, "利確", "2026-11-27")]
    process_day(a, D1, {"A": bar(1200 / (1 - config.SLIPPAGE))})  # 2万円の利益
    assert a.tax["2026"]["withheld"] == int(20_000 * config.TAX_RATE)
    a.pending = [Order("B", "sell", 100, "損切り", "2026-11-27")]
    process_day(a, D2, {"B": bar(900 / (1 - config.SLIPPAGE))})  # 1万円の損失 → 通算1万円の利益
    assert a.tax["2026"]["withheld"] == int(10_000 * config.TAX_RATE)
    assert a.cash == pytest.approx(120_000 + 90_000 - int(10_000 * config.TAX_RATE), abs=1)


def test_stop_loss_fills_at_open_on_gap_down():
    a = acct(cash=0)
    a.positions = {"A": Position(10, 1000.0, "2026-11-01", stop_loss=950)}
    events, _ = process_day(a, D1, {"A": bar(900, h=920, l=880)})
    assert "A" not in a.positions
    assert events[0]["trigger"] == "stop_loss"
    assert events[0]["price"] == pytest.approx(900 * (1 - config.SLIPPAGE), abs=0.01)


def test_stop_loss_wins_when_both_lines_hit():
    a = acct(cash=0)
    a.positions = {"A": Position(10, 1000.0, "2026-11-01", stop_loss=950, take_profit=1100)}
    events, _ = process_day(a, D1, {"A": bar(1000, h=1150, l=940)})
    assert events[0]["trigger"] == "stop_loss"


def test_take_profit():
    a = acct(cash=0)
    a.positions = {"A": Position(10, 1000.0, "2026-11-01", take_profit=1100)}
    events, _ = process_day(a, D1, {"A": bar(1050, h=1120, l=1040)})
    assert events[0]["trigger"] == "take_profit"
    assert events[0]["price"] == pytest.approx(1100 * (1 - config.SLIPPAGE), abs=0.01)


def test_split_and_dividend():
    a = acct(cash=0)
    a.positions = {"A": Position(10, 1000.0, "2026-11-01", stop_loss=900)}
    process_day(a, D1, {"A": bar(500, split=2.0)})
    p = a.positions["A"]
    assert (p.shares, p.avg_cost, p.stop_loss) == (20, 500.0, 450.0)
    process_day(a, D2, {"A": bar(500, dividend=10.0)})
    assert a.cash == pytest.approx(200 - int(200 * config.TAX_RATE), abs=1)


def test_validate_order_rules():
    a = acct(cash=100_000)
    assert validate_order(a, Order("A", "buy", 0, "r", "d"), 1000)
    assert validate_order(a, Order("A", "buy", 100, "r", "d"), 1000)  # 資金不足
    assert validate_order(a, Order("A", "buy", 50, "r", "d"), 1000) is None
    assert validate_order(a, Order("A", "sell", 1, "r", "d"), 1000)  # 未保有
    assert validate_order(a, Order("A", "buy", 10, "r", "d", stop_loss=1200), 1000)  # 損切りが現在値以上


def test_order_file_is_ingested_only_after_its_date(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ORDERS_DIR", tmp_path)
    (tmp_path / "momentum").mkdir()
    (tmp_path / "momentum" / f"{D1}.json").write_text(json.dumps({
        "orders": [{"code": "7203", "side": "buy", "shares": 10, "reason": "テスト", "stop_loss": 2800},
                   {"code": "9999", "side": "buy", "shares": 10, "reason": "対象外"}],
        "journal": "メモ",
    }), encoding="utf-8")
    a = acct()
    universe = {"7203"}
    assert orders.ingest_before(a, D1, universe, {"7203": 3000}) == []  # 同じ日の始値では約定させない
    assert a.pending == []
    events = orders.ingest_before(a, D2, universe, {"7203": 3000})
    assert [o.code for o in a.pending] == ["7203"]
    assert events[0]["trigger"] == "rejected" and events[0]["code"] == "9999"
    assert orders.ingest_before(a, D3, universe, {"7203": 3000}) == []  # 二重に取り込まない
    process_day(a, D2, {"7203": bar(3000)})
    assert a.positions["7203"].stop_loss == 2800
