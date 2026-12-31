from lab.indicators import atr, crosses_above, crosses_below, ema, hold_between, signal_frame

META = {
    "id": "ema_cross", "name": "EMA Crossover", "category": "Trend", "style": "Swing",
    "description": "Follows the trend: buys when the recent average price climbs above the longer average, and shorts when it drops below.",
    "rules": [
        "Buy when the fast average (last 9 bars) crosses above the slow average (last 21 bars).",
        "Short when the fast average crosses below the slow average.",
        "Get out with a small loss if the price moves against the trade by 2 times its normal bar-to-bar range (ATR).",
        "Take the profit if the price moves in favour of the trade by 4 times that range, so a win is about twice the size of a loss.",
        "If neither happens, stay in until the averages cross the other way, then switch sides.",
    ],
    "symbols": ["SPY", "QQQ", "GLD"], "symbols_editable": True, "interval": "1d", "intervals": ["60m", "1d"],
    "direction": "both", "flat_at_close": False,
    "params": {
        "fast": {"default": 9, "min": 3, "max": 50, "step": 1, "label": "Fast average (bars)"},
        "slow": {"default": 21, "min": 10, "max": 200, "step": 1, "label": "Slow average (bars)"},
        "atr_len": {"default": 14, "min": 5, "max": 50, "step": 1, "label": "Normal range: bars to average (ATR)"},
        "stop_atr": {"default": 2.0, "min": 0.5, "max": 6.0, "step": 0.5, "label": "Stop-loss distance (x normal range)"},
        "target_atr": {"default": 4.0, "min": 0.5, "max": 12.0, "step": 0.5, "label": "Profit target distance (x normal range)"},
    },
}


def generate(prices, params):
    if params["fast"] >= params["slow"]:
        raise ValueError("The fast average must use fewer bars than the slow average")
    out = {}
    for sym, df in prices.items():
        fast, slow = ema(df["close"], params["fast"]), ema(df["close"], params["slow"])
        signal = hold_between(long_entry=crosses_above(fast, slow), short_entry=crosses_below(fast, slow))
        usual_move = atr(df, params["atr_len"]) / df["close"]
        out[sym] = signal_frame(signal, stop_pct=params["stop_atr"] * usual_move, target_pct=params["target_atr"] * usual_move)
    return out
