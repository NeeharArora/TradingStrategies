from lab.indicators import atr, hold_between, rsi, signal_frame, sma

META = {
    "id": "rsi_reversal", "name": "RSI Reversal", "category": "Mean reversion", "style": "Swing",
    "description": "Buys short dips while the long-term trend is up, and shorts short jumps while the long-term trend is down.",
    "rules": [
        "The long-term trend is up when the price is above its average of the last 200 bars, and down when it is below.",
        "Buy when the trend is up and the 2-bar RSI falls below 10, which means a sharp short dip.",
        "Short when the trend is down and the 2-bar RSI rises above 90, which means a sharp short jump.",
        "Take the profit when the RSI comes back past 50, which means the dip or the jump is over.",
        "Get out with a small loss if the price moves against the trade by 2.5 times its normal bar-to-bar range (ATR).",
        "Get out after 10 bars if nothing else has happened.",
    ],
    "symbols": ["SPY", "QQQ", "GLD"], "symbols_editable": True, "interval": "1d", "intervals": ["60m", "1d"],
    "direction": "both", "flat_at_close": False,
    "params": {
        "rsi_len": {"default": 2, "min": 2, "max": 30, "step": 1, "label": "RSI length (bars)"},
        "low": {"default": 10, "min": 1, "max": 45, "step": 1, "label": "Buy when RSI is below"},
        "high": {"default": 90, "min": 55, "max": 99, "step": 1, "label": "Short when RSI is above"},
        "exit_level": {"default": 50, "min": 46, "max": 54, "step": 1, "label": "Get out when RSI is back past"},
        "trend_len": {"default": 200, "min": 20, "max": 300, "step": 10, "label": "Long-term average (bars)"},
        "atr_len": {"default": 14, "min": 5, "max": 50, "step": 1, "label": "Normal range: bars to average (ATR)"},
        "stop_atr": {"default": 2.5, "min": 0.5, "max": 6.0, "step": 0.5, "label": "Stop-loss distance (x normal range)"},
        "max_bars": {"default": 10, "min": 1, "max": 60, "step": 1, "label": "Longest time in a trade (bars)"},
    },
}


def generate(prices, params):
    out = {}
    for sym, df in prices.items():
        close = df["close"]
        score, trend = rsi(close, params["rsi_len"]), sma(close, params["trend_len"])
        signal = hold_between(
            long_entry=(close > trend) & (score < params["low"]), long_exit=score > params["exit_level"],
            short_entry=(close < trend) & (score > params["high"]), short_exit=score < params["exit_level"],
            max_bars=params["max_bars"])
        out[sym] = signal_frame(signal, stop_pct=params["stop_atr"] * atr(df, params["atr_len"]) / close)
    return out
