"""Prices: everything here runs offline on made-up files, except the last test."""
import os
import socket
import threading

import pandas as pd
import pytest

from lab import config, data

T = pd.Timestamp
WED = "2026-12-30"          # a normal Wednesday; the 26th and 27th are a weekend


def bars(index, price=100.0, volume=1000.0):
    index = pd.DatetimeIndex(index).as_unit("us").rename("date")
    return pd.DataFrame({"open": price, "high": price + 1, "low": price - 1, "close": price, "volume": volume}, index=index, dtype=float)


def day_bars(day, minutes=5, **kw):
    return bars(pd.date_range(f"{day} 09:30", f"{day} 15:59", freq=f"{minutes}min"), **kw)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """An empty price folder, a clock we set, and a fake Yahoo that counts its calls."""
    class Lab:
        folder = tmp_path / "prices"
        now = T(f"{WED} 19:00")
        yahoo = {}
        calls = []

        def save(self, symbol, interval, df, saved=None):
            self.folder.mkdir(exist_ok=True)
            path = self.folder / f"{symbol}_{interval}.csv"
            df.to_csv(path)
            self.age(path, saved or self.now)

        def age(self, path, when):
            seconds = T(when).tz_localize(data.NEW_YORK).timestamp()
            os.utime(path, (seconds, seconds))

    lab = Lab()
    lab.yahoo, lab.calls = {}, []

    def download(symbol, interval):
        lab.calls.append((symbol, interval))
        if (symbol, interval) not in lab.yahoo:
            raise data.DataError("Could not download.")
        return lab.yahoo[(symbol, interval)]

    monkeypatch.setattr(config, "PRICES_DIR", lab.folder)
    monkeypatch.setattr(data, "_now", lambda: lab.now)
    monkeypatch.setattr(data, "_download", download)
    data._frames.clear()
    data._errors.clear()
    return lab


# ---------------------------------------------------------------- reading

def test_frames_share_one_index_and_have_the_agreed_shape(lab):
    days = pd.bdate_range("2026-12-01", WED)
    lab.save("SPY", "1d", bars(days))
    lab.save("BRK-B", "1d", bars(days[5:].delete(3), price=50))
    prices = data.get_prices(["spy", "brk.b", "SPY"])
    assert list(prices) == ["SPY", "BRK-B"]
    a, b = prices.values()
    assert a.index.equals(b.index) and a.index.equals(days[5:].delete(3))
    assert a.index.name == "date" and a.index.tz is None and a.index.is_monotonic_increasing
    assert list(a.columns) == ["open", "high", "low", "close", "volume"] and set(map(str, a.dtypes)) == {"float64"}
    assert lab.calls == []


def test_start_and_end_include_both_days(lab):
    lab.save("SPY", "5m", pd.concat([day_bars("2026-12-28"), day_bars("2026-12-29"), day_bars(WED)]))
    df = data.get_prices("SPY", "5m", start="2026-12-29", end="2026-12-29")["SPY"]
    assert (df.index[0], df.index[-1]) == (T("2026-12-29 09:30"), T("2026-12-29 15:55"))
    df = data.get_prices("SPY", "5m", start="2026-12-29T10:00", end="2026-12-29T11:00")["SPY"]
    assert (df.index[0], df.index[-1]) == (T("2026-12-29 10:00"), T("2026-12-29 11:00"))


def test_changing_a_result_does_not_change_the_cache(lab):
    lab.save("SPY", "1d", bars(pd.bdate_range("2026-12-01", WED)))
    df = data.get_prices(["SPY"])["SPY"]
    df["close"] = 0.0
    df.iloc[0, 0] = 0.0
    assert data.get_prices(["SPY"])["SPY"].iloc[0, :4].tolist() == [100, 101, 99, 100]


@pytest.mark.parametrize("bad", ["../SPY", "..", "A/B", "A\\B", "C:", "", None, "SPY\n../X", "TOOLONGNAME", "SPY?x=1", "GC=F", "^GSPC", "É", 5])
def test_bad_symbols_never_reach_a_file_or_yahoo(lab, bad):
    with pytest.raises(data.DataError):
        data.get_prices([bad])
    with pytest.raises(data.DataError):
        data._path(bad, "1d")
    check = data.validate_symbol(bad)
    assert check["ok"] is False and check["message"]
    assert lab.calls == [] and not lab.folder.exists()


def test_other_bad_requests_get_plain_messages(lab):
    lab.save("SPY", "1d", bars(pd.bdate_range("2026-12-01", WED)))
    lab.save("OLD", "1d", bars(pd.bdate_range("2020-01-01", "2020-02-01")))
    for args in ([], "1d"), (["SPY"], "7m"), (["SPY"], "../1d"), (["SPY"], "1d", "hello"), (["SPY"], "1d", "2030-01-01"), (["SPY", "OLD"],):
        with pytest.raises(data.DataError):
            data.get_prices(*args)


# ---------------------------------------------------------------- downloading and merging

def test_missing_file_is_downloaded_once_and_a_failure_is_explained(lab):
    lab.yahoo["SPY", "1d"] = bars(pd.bdate_range("2026-12-01", WED))
    data.get_prices(["SPY"])
    data.get_prices(["SPY"], refresh=True)              # just downloaded: ignored
    assert lab.calls == [("SPY", "1d")]
    for _ in range(3):
        with pytest.raises(data.DataError, match="Could not download"):
            data.get_prices(["NOPE"])
    assert lab.calls.count(("NOPE", "1d")) == 1


def test_failed_refresh_uses_the_saved_file(lab):
    lab.save("SPY", "1d", bars(pd.bdate_range("2026-12-01", "2026-12-28")), saved="2026-12-28 20:00")
    assert data.get_prices(["SPY"])["SPY"].index[-1] == T("2026-12-28")
    data.get_prices(["SPY"])
    assert len(lab.calls) == 1
    assert data.refresh_all(["SPY"], ["1d"])["errors"] == ["Could not download."]


def test_daily_refresh_replaces_everything_but_not_with_a_partial_answer(lab):
    days = pd.bdate_range("2026-11-02", "2026-12-28")
    lab.save("SPY", "1d", bars(days, price=100), saved="2026-12-28 20:00")
    lab.yahoo["SPY", "1d"] = bars(pd.bdate_range("2026-11-02", WED), price=99)     # a dividend moved all old prices
    df = data.get_prices(["SPY"])["SPY"]
    assert (df.close == 99).all() and df.index[-1] == T(WED)

    lab.save("QQQ", "1d", bars(days), saved="2026-12-28 20:00")
    lab.yahoo["QQQ", "1d"] = bars([WED])
    assert len(data.get_prices(["QQQ"])["QQQ"]) == len(days)


def test_intraday_refresh_grows_the_history_and_new_values_win(lab):
    lab.save("SPY", "5m", pd.concat([day_bars("2026-12-28"), day_bars("2026-12-29")]), saved="2026-12-29 20:00")
    lab.yahoo["SPY", "5m"] = pd.concat([day_bars("2026-12-29", price=101), day_bars(WED, price=101)])
    df = data.get_prices(["SPY"], "5m")["SPY"]
    assert len(df) == 3 * 78 and not df.index.duplicated().any()
    assert (df.close[:"2026-12-28"] == 100).all() and (df.close["2026-12-29":] == 101).all()
    assert len(pd.read_csv(lab.folder / "SPY_5m.csv")) == 3 * 78
    assert not list(lab.folder.glob("*.tmp")) and not list(lab.folder.glob(".*.tmp"))


def test_merge_after_a_split_puts_old_bars_on_the_new_scale():
    old = pd.concat([day_bars("2026-12-28", price=1000.0), day_bars("2026-12-29", price=1000.0)])
    merged = data._merge(old, pd.concat([day_bars("2026-12-29", price=100.0), day_bars(WED, price=100.0)]))
    assert len(merged) == 3 * 78 and merged.close.tolist() == pytest.approx([100.0] * 234)
    assert merged.volume.iloc[0] == pytest.approx(10_000)


def test_merge_never_mixes_two_price_scales():
    old = pd.concat([day_bars("2026-12-28", price=1000.0), day_bars("2026-12-29", price=1000.0)])
    muddled = day_bars("2026-12-29", price=100.0)
    muddled.iloc[::2, :4] *= 3
    assert data._merge(old, muddled).equals(muddled)                               # no single factor: start again
    assert data._merge(old, day_bars(WED, price=100.0)).index[0] == T(f"{WED} 09:30")   # nothing shared, big jump
    assert len(data._merge(old, day_bars(WED, price=1010.0))) == 3 * 78           # nothing shared, normal move
    odd = day_bars("2026-12-29", price=1000.0)
    odd.iloc[3, :4] *= 2
    assert len(data._merge(old, odd)) == 2 * 78                                    # one corrected bar is not a split


def test_a_copy_is_kept_when_intraday_history_starts_again(lab):
    lab.save("SPY", "5m", day_bars("2026-09-01", price=1000.0), saved="2026-09-01 20:00")
    lab.yahoo["SPY", "5m"] = day_bars(WED, price=100.0)
    assert len(data.get_prices(["SPY"], "5m")["SPY"]) == 78
    assert len(pd.read_csv(lab.folder / "SPY_5m.csv.old")) == 78


def test_tidy_keeps_finished_regular_hours_bars_only():
    index = pd.DatetimeIndex([f"{WED} {t}" for t in ("09:25", "09:30", "11:35", "11:40", "11:43:27", "16:00")]).tz_localize(data.NEW_YORK).tz_convert("UTC")
    raw = pd.DataFrame({"Open": 10.0, "High": 9.99, "Low": 9.0, "Close": 10.0, "Volume": None}, index=index)
    df = data._tidy(raw, "5m", T(f"{WED} 11:43:30"))
    assert [t.strftime("%H:%M") for t in df.index] == ["09:30", "11:35"]
    assert (df.high == 10).all() and (df.volume == 0).all()


def test_forming_bar_is_dropped():
    def left(index, interval, now):
        return len(data._drop_forming(bars(index), interval, T(now)))
    assert left(["2026-12-29", WED], "1d", f"{WED} 15:59") == 1
    assert left(["2026-12-29", WED], "1d", f"{WED} 16:00") == 2
    assert left([f"{WED} 14:30", f"{WED} 15:30"], "60m", f"{WED} 15:59") == 1
    assert left([f"{WED} 14:30", f"{WED} 15:30"], "60m", f"{WED} 16:00") == 2       # the last hourly bar is half an hour


# ---------------------------------------------------------------- when to ask Yahoo again

@pytest.mark.parametrize("interval,last,now,tried,saved,stale", [
    # daily
    ("1d", "2026-12-29", f"{WED} 15:00", None, None, False),                            # today is not finished
    ("1d", "2026-12-29", f"{WED} 16:01", f"{WED} 09:00", f"{WED} 09:00", True),
    ("1d", "2026-12-25", "2026-12-27 12:00", None, None, False),                        # Sunday: Friday is the last session
    ("1d", "2026-12-24", "2026-12-27 12:00", "2026-12-27 11:45", "2026-12-27 11:45", False),   # holiday Friday, just tried
    ("1d", "2026-12-24", "2026-12-27 12:00", "2026-12-27 11:25", "2026-12-27 11:25", True),
    ("1d", WED, f"{WED} 16:30", f"{WED} 16:02", f"{WED} 16:02", True),                  # closing prices were not final yet
    ("1d", WED, f"{WED} 19:00", f"{WED} 16:30", f"{WED} 16:30", False),
    # while the market is open
    ("5m", f"{WED} 10:55", f"{WED} 11:04", f"{WED} 11:00", f"{WED} 11:00", False),      # nothing new is finished
    ("5m", f"{WED} 10:55", f"{WED} 11:06", f"{WED} 11:00", f"{WED} 11:00", True),
    ("5m", f"{WED} 10:55", f"{WED} 11:08", f"{WED} 11:06", f"{WED} 11:00", False),      # tried after that bar finished
    ("1m", f"{WED} 10:58", f"{WED} 11:01", f"{WED} 11:00", f"{WED} 11:00", False),      # never more often than 2 minutes
    ("1m", f"{WED} 10:58", f"{WED} 11:02", f"{WED} 11:00", f"{WED} 11:00", True),
    ("60m", f"{WED} 09:30", f"{WED} 11:31", f"{WED} 10:45", f"{WED} 10:45", True),
    ("5m", "2026-12-29 15:55", f"{WED} 11:00", f"{WED} 10:45", f"{WED} 10:45", False),  # Yahoo has nothing today: holiday
    ("5m", "2026-12-29 15:55", f"{WED} 09:32", None, "2026-12-29 17:00", False),        # first bar not finished
    # after the close
    ("5m", f"{WED} 15:50", f"{WED} 16:03", f"{WED} 15:56", f"{WED} 15:56", True),
    ("5m", f"{WED} 15:55", f"{WED} 22:00", f"{WED} 16:25", f"{WED} 16:25", False),      # once is enough
    ("5m", f"{WED} 12:55", f"{WED} 22:00", f"{WED} 16:25", f"{WED} 16:25", False),      # half day
    ("60m", f"{WED} 15:30", f"{WED} 22:00", f"{WED} 16:25", f"{WED} 16:25", False),
])
def test_stale(interval, last, now, tried, saved, stale):
    assert data._is_stale(interval, T(last), T(now), tried and T(tried), saved and T(saved)) is stale


def test_threads_share_one_download(lab):
    lab.yahoo["SPY", "1d"] = bars(pd.bdate_range("2026-12-01", WED))
    results = []
    threads = [threading.Thread(target=lambda: results.append(len(data.get_prices(["SPY"])["SPY"]))) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [22] * 12 and len(lab.calls) == 1


# ---------------------------------------------------------------- status

def test_status_and_refresh_all(lab):
    assert data.data_status() == {"symbols": [], "last_date": None, "source": data.SOURCE}
    lab.save("AAA", "1d", bars(pd.bdate_range("2026-12-01", WED)))
    lab.save("SPY", "5m", day_bars("2026-12-29"), saved="2026-12-29 17:00")
    (lab.folder / "notes.csv").write_text("not prices")
    lab.yahoo["SPY", "5m"] = day_bars(WED)
    status = data.refresh_all(["SPY", "../x"], ["5m"])
    assert [(r["symbol"], r["interval"], r["rows"]) for r in status["symbols"]] == [("SPY", "5m", 156), ("AAA", "1d", 22)]
    assert status["symbols"][0]["last"] == f"{WED}T15:55" and status["symbols"][1]["last"] == WED
    assert status["last_date"] == WED and len(status["errors"]) == 1


def _online():
    try:
        socket.create_connection(("query1.finance.yahoo.com", 443), timeout=3).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _online(), reason="no internet connection")
def test_live_download(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PRICES_DIR", tmp_path)
    data._errors.clear()
    for interval in ("1d", "5m"):
        df = data.get_prices(["SPY"], interval)["SPY"]
        assert len(df) > 1000 and df.notna().all().all() and (df.high >= df.low).all()
    check = data.validate_symbol("ZZZZQX")
    assert check["ok"] is False and "ZZZZQX" in check["message"]
