# Strategy Lab

Describe a trading idea in plain English, see how it would have done on past prices, and save it. It runs on your own PC and opens in the browser. It uses fake money only and has no connection to a broker.

## Start it
Double-click `start.bat`. The first run sets itself up, then http://127.0.0.1:8010 opens. The first time, you choose a password. Close the black window to stop the app.

## What it does
- **Strategies**: three starter strategies with real test results, plus the ones you save.
- **Does it work in real life?** Checks a strategy on later data, with doubled fees, with slightly different settings, and against simply holding.
- **Build by chat**: answers become a strategy in Python and in Pine Script for TradingView.
- **Practice**: follows a strategy on new prices with fake money.
- **Signals**: shows and announces new buy, short and close signals while the app is open.

## Rules built into every test
- The account starts with $1,000. One trade may lose at most 1% at its stop, all open trades together at most 5%, with no borrowing.
- Every buy and every sell costs 0.1%.
- A signal at the end of one bar trades at the start of the next bar. If a bar touches both the stop and the target, the test assumes the stop.
- Prices can jump past a stop, so a single loss can still be larger than 1%. The results count these.

All of these are in `lab/config.py`.

## How much history the free data has
| Bar size | Free history from Yahoo Finance |
|---|---|
| 1 day | since 2005 (tests use the last 10 years) |
| 1 hour | since about February 2024 |
| 5, 15 and 30 minutes | last 60 days |
| 1 minute | last 8 days |

Measured on 30 December 2026. The app keeps the bars it has already downloaded, so the short histories grow as you use it. A result on 60 days says much less than one on 10 years.

## Let Claude power the chat (optional)
The chat works without any key in Guided mode. To use Claude instead, copy `.env.example` to `.env`, put your Anthropic API key in it, and restart. `.env` is never saved to GitHub.

## For developers
`CONTRACT.md` describes the parts and how they fit. Run the tests with `.venv\Scripts\python.exe -m pytest -q`.

Tests on past prices are not a promise about the future, and nothing here is financial advice.
