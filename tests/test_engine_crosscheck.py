import pytest

from lab.data import get_prices
from lab.engine import run_backtest
from lab.strategy import load_strategy
from reference_engine import simulate

CASES = [("ema_cross", "SPY", "1d"), ("ema_cross", "TSLA", "60m"), ("rsi_reversal", "GLD", "1d"),
         ("rsi_reversal", "NVDA", "60m"), ("opening_range_breakout", "QQQ", "5m"), ("opening_range_breakout", "TSLA", "15m")]


@pytest.mark.parametrize("id,sym,interval", CASES)
def test_two_separate_engines_agree(id, sym, interval):
    s = load_strategy(id)
    prices = get_prices([sym], interval)
    signals = s.signals(prices)
    want, trades = simulate(prices[sym], signals[sym], flat_at_close=s.flat_at_close)
    got = run_backtest(prices, signals, interval=interval, flat_at_close=s.flat_at_close)
    closed = [t for t in got["trades"] if t["reason"] != "open"]
    assert len(trades) > 5
    assert [(t["side"], t["reason"]) for t in closed] == [("long" if t[2] > 0 else "short", t[7]) for t in trades]
    for a, b in zip(closed, trades):
        assert a["pnl"] == pytest.approx(b[6], abs=0.02), (a, b)
    assert got["metrics"]["final_equity"] == pytest.approx(want, abs=0.05)
