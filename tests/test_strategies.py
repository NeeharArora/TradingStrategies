"""Indicators against hand-worked numbers, and the starter strategies on real saved prices."""
import math
import re

import numpy as np
import pandas as pd
import pytest

from lab import config
from lab import indicators as ind
from lab.strategy import list_strategies, load_strategy

PRESETS = ["ema_cross", "rsi_reversal", "opening_range_breakout"]
PRICES = config.ROOT / "data" / "prices"       # the real files, even when LAB_DATA_DIR points elsewhere
CASES = [(id, iv) for id in PRESETS for iv in load_strategy(id).meta["intervals"]]


def series(*values):
    return pd.Series(values, index=pd.date_range("2024-01-01", periods=len(values)), dtype=float)


def bars(rows, index=None):
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], dtype=float)
    df.index = index if index is not None else pd.date_range("2024-01-01", periods=len(df))
    return df


def same(got, want):
    np.testing.assert_allclose(np.asarray(got, dtype=float), np.array(want, dtype=float), atol=1e-9)


nan = math.nan


# ---------- indicators ----------

def test_averages():
    s = series(1, 2, 3, 4, 8)
    same(ind.sma(s, 3), [nan, nan, 2, 3, 5])
    same(ind.ema(s, 3), [nan, nan, 2, 3, 5.5])          # seed 2, then half old and half new


def test_rsi_uses_wilder_smoothing():
    # changes +1 +1 -1 +2. Seed: up 1, down 0. Then up .5 down .5. Then up 1.25 down .25.
    same(ind.rsi(series(10, 11, 12, 11, 13), 2), [nan, nan, 100, 50, 100 - 100 / 6])
    assert ind.rsi(series(5, 4, 3, 2), 2).iloc[-1] == 0


def test_atr():
    df = bars([(9, 10, 8, 9, 1), (9, 12, 9, 11, 1), (11, 11, 10, 10, 1), (15, 16, 14, 15, 1)])
    same(ind.atr(df, 2), [nan, 2.5, 1.75, 3.875])       # true ranges 2, 3, 1 and 6 (a gap up from 10)


def test_adx():
    up = bars([(i, i + 1, i - 1, i, 1) for i in range(10, 30)])
    adx = ind.adx(up, 5)
    assert adx.iloc[:9].isna().all()
    same(adx.iloc[9:], [100] * 11)                      # it only ever went up: the strongest trend there is
    # +DM 0 2 0 and -DM 0 0 1, so DX is 100 on bar 2 and 0 on bar 3: the average is 50
    df = bars([(10, 11, 9, 10, 1), (10, 11, 9, 10, 1), (11, 13, 10, 12, 1), (11, 12, 9, 10, 1)])
    same(ind.adx(df, 2), [nan, nan, nan, 50])


def test_momentum_and_bands():
    s = series(1, 2, 3, 4, 8)
    same(ind.roc(s, 2), [nan, nan, 200, 100, 500 / 3])
    same(ind.highest(s, 2), [nan, 2, 3, 4, 8])
    same(ind.lowest(s, 2), [nan, 1, 2, 3, 4])
    mid, upper, lower = ind.bollinger(series(2, 4, 6), 2, 2)
    same(mid, [nan, 3, 5]), same(upper, [nan, 5, 7]), same(lower, [nan, 1, 3])
    same(ind.zscore(series(2, 4, 6), 2), [nan, 1, 1])
    same(ind.volatility(series(100, 110, 99), 2), [nan, nan, 0.1])
    line, sig, hist = ind.macd(series(*range(1, 60)))
    same(line.iloc[-1:], [7]), same(hist.iloc[-1:], [0])   # on a straight line the averages lag 5.5 and 12.5 bars
    df = bars([(5, 10, 0, 5, 1), (5, 8, 2, 8, 1)])
    same(ind.stochastic(df, 2), [nan, 80])


def test_day_indicators_restart_each_day():
    idx = pd.DatetimeIndex(["2024-01-02 09:30", "2024-01-02 09:45", "2024-01-02 10:00", "2024-01-02 10:15",
                            "2024-01-03 09:30", "2024-01-03 09:45", "2024-01-03 10:00"])
    df = bars([(5, 6, 4, 5, 100), (5, 9, 3, 6, 300), (6, 20, 1, 15, 100), (15, 30, 5, 25, 100),
               (8, 9, 7, 8, 100), (8, 10, 6, 8, 100), (8, 11, 5, 8, 100)], idx)
    high, low = ind.opening_range(df, 30)
    same(high, [nan, nan, 9, 9, nan, nan, 10])
    same(low, [nan, nan, 3, 3, nan, nan, 6])
    same(ind.bar_of_day(df), [0, 1, 2, 3, 0, 1, 2])
    # average prices 5 6 12 20 with volumes 100 300 100 100, then 8 all day
    same(ind.vwap(df), [5, 2300 / 400, 3500 / 500, 5500 / 600, 8, 8, 8])


def test_crosses():
    a, b = series(1, 2, 3, 2, 1), series(2, 2, 2, 2, 2)
    assert ind.crosses_above(a, b).tolist() == [False, False, True, False, False]
    assert ind.crosses_below(a, 2).tolist() == [False, False, False, False, True]


def test_hold_between():
    def f(*on):
        return pd.Series([i in on for i in range(8)], index=pd.date_range("2024-01-01", periods=8))
    assert ind.hold_between(f(1), f(3)).tolist() == [0, 1, 1, 0, 0, 0, 0, 0]
    assert ind.hold_between(f(1), f(3), f(3), f(5)).tolist() == [0, 1, 1, -1, -1, 0, 0, 0]      # exit and reverse together
    assert ind.hold_between(f(1), None, f(4)).tolist() == [0, 1, 1, 1, -1, -1, -1, -1]
    assert ind.hold_between(f(1, 3), f(1)).tolist() == [0, 0, 0, 1, 1, 1, 1, 1]                 # exit wins on bar 1
    assert ind.hold_between(f(2), max_bars=3).tolist() == [0, 0, 1, 1, 1, 0, 0, 0]


def test_signal_frame():
    s = series(1, 1, -1, 0)
    out = ind.signal_frame(s, stop_pct=series(nan, 0.02, 0.03, 0.01))
    assert out.signal.tolist() == [0, 1, -1, 0]
    assert out.target_pct.isna().all()
    assert (ind.signal_frame(s).stop_pct == config.DEFAULT_STOP_PCT).all()


def test_catalog_lists_real_functions():
    for key, info in ind.INDICATORS.items():
        assert callable(getattr(ind, key)) and {"name", "description", "params"} <= set(info)


# ---------- starter strategies ----------

def saved_prices(id, interval):
    out = {}
    for sym in load_strategy(id).symbols:
        path = PRICES / f"{sym}_{interval}.csv"
        if not path.exists():
            pytest.skip(f"{path.name} has not been downloaded")
        out[sym] = pd.read_csv(path, index_col=0, parse_dates=True)
    return out


def test_exactly_three_presets():
    assert sorted(s.id for s in list_strategies() if s.kind == "preset") == sorted(PRESETS)


@pytest.mark.parametrize("id,interval", CASES)
def test_both_directions_and_stops(id, interval):
    prices = saved_prices(id, interval)
    for sym, f in load_strategy(id).signals(prices).items():
        assert f.index.equals(prices[sym].index)
        assert set(f.signal.unique()) == {-1, 0, 1}, sym
        on = f[f.signal != 0]
        assert (on.stop_pct > 0).all() and (on.stop_pct < 1).all()
        assert ((on.target_pct > 0) | on.target_pct.isna()).all()


def cut_points(frame, interval):
    """Cuts right after entries and exits, plus (within the day) on the first bar, mid-morning and the last bar."""
    changes = np.flatnonzero(frame.signal.diff().fillna(0).to_numpy())
    cuts = set(changes[np.linspace(0, len(changes) - 1, 12).astype(int)]) | {len(frame) // 3, len(frame) // 2}
    if interval != "1d":
        starts = np.flatnonzero(ind.bar_of_day(frame).to_numpy() == 0)
        for start in starts[[5, len(starts) // 2, -3]]:
            cuts |= {start, start + 3, start - 1}
    return sorted(int(c) for c in cuts)


@pytest.mark.parametrize("id,interval", CASES)
def test_no_look_ahead(id, interval):
    """What the strategy says on a bar must not depend on bars that come later."""
    strategy, prices = load_strategy(id), saved_prices(id, interval)
    full = strategy.signals(prices)
    for sym, df in prices.items():
        for cut in cut_points(full[sym], interval):
            part = strategy.signals({sym: df.iloc[:cut + 1]})[sym]
            pd.testing.assert_frame_equal(part, full[sym].iloc[:cut + 1])


def test_breakout_trades_once_per_side_per_day_and_never_early_or_late():
    prices = saved_prices("opening_range_breakout", "5m")
    for f in load_strategy("opening_range_breakout").signals(prices).values():
        day = f.index.normalize()
        fresh = f.signal.ne(f.signal.groupby(day).shift(fill_value=0)) & (f.signal != 0)
        assert fresh.groupby([day, f.signal]).sum().max() == 1
        minute = f.index.hour * 60 + f.index.minute
        assert (minute[fresh] >= 600).all() and (minute[fresh] < 720).all()
        assert (f.signal[ind.bar_of_day(f) == 0] == 0).all()


@pytest.mark.parametrize("id", PRESETS)
def test_pine_matches_settings(id):
    """The TradingView version has the same settings and defaults, and the shared account rules."""
    s = load_strategy(id)
    pine = s.pine
    assert pine and pine.startswith("//@version=6")
    for text in ("initial_capital = 100000", "commission_value = 0.1", "pyramiding = 0", "strategy.exit("):
        assert text in pine
    inputs = {label: (float(default), float(lo), float(hi)) for default, label, lo, hi in
              re.findall(r'input\.(?:int|float)\(([\d.]+), "([^"]+)", minval = ([\d.]+), maxval = ([\d.]+)', pine)}
    for spec in s.meta["params"].values():
        assert inputs[spec["label"]] == (spec["default"], spec["min"], spec["max"])
