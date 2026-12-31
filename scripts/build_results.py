"""Backtest every strategy with its default settings and save the results the app shows.

Run: .venv/Scripts/python.exe scripts/build_results.py [strategy_id ...]
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab import config                                  # noqa: E402
from lab.engine import backtest_strategy                # noqa: E402
from lab.strategy import list_strategies                # noqa: E402


def oddities(m: dict) -> list[str]:
    """Results this good (or empty) usually mean a bug, so say so."""
    out = []
    if not m["num_trades"]:
        out.append("no trades")
    if (m.get("sharpe") or 0) > 3:
        out.append(f"Sharpe {m['sharpe']:.1f}")
    if (m.get("win_rate") or 0) > 0.85:
        out.append(f"win rate {m['win_rate']:.0%}")
    if (m.get("cagr") or 0) > 0.5 or m["total_return"] > 10:
        out.append(f"return {m['total_return']:.0%}")
    return out


def main(only: list[str]) -> int:
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    failed = 0
    for s in list_strategies():
        if only and s.id not in only:
            continue
        try:
            result = backtest_strategy(s)
            text = json.dumps(result, allow_nan=False)
        except Exception as e:                          # one broken strategy must not stop the others
            failed += 1
            print(f"{s.id}: FAILED: {type(e).__name__}: {e}")
            continue
        path = config.RESULTS_DIR / f"{s.id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)                           # the app never reads a half-written file
        m, odd = result["metrics"], oddities(result["metrics"])
        print(f"{s.id}: {result['period_text']}; return {m['total_return']:.1%}, before fees {m['return_before_fees']:.1%}, "
              f"worst drop {m['max_drawdown']:.1%}, win rate {m['win_rate'] or 0:.0%}, Sharpe {m['sharpe']}"
              + (f"  CHECK THIS: {', '.join(odd)}" if odd else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
