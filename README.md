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

## What powers the chat
There are two versions, and the label at the top of the chat shows which one is answering.

- **Claude** understands any idea you can describe, asks about what is missing, and writes the strategy. It needs an API key from the [Claude Console](https://platform.claude.com/keys/api-keys): open the file `.env` in this folder with Notepad (copy `.env.example` if it is not there), paste the key after `ANTHROPIC_API_KEY=`, and save. The app picks it up without a restart. What you type is sent to Anthropic, and each answer uses a little of your API credit.
- **Guided** needs no key and is free. It is not an AI: it recognises the indicators and phrases listed in its replies, asks about anything missing, and tells you which part of a sentence it could not use. It answers when there is no key, and you can choose it on the Build page.

Whichever one writes the strategy, the app itself checks the code, tests it in a separate process and refuses to save it when it fails or looks at future prices. The numbers always come from that test. The key stays in `.env` on this PC and is never sent to GitHub.

## Saving your strategies to GitHub
Every strategy you save is a file in `lab/strategies/user`. The app also sends it to GitHub by itself: it makes a new branch with only that strategy (Python, Pine Script and test result) and opens a pull request. Nothing reaches the main branch until you press **Merge** on it.

- It uses the GitHub sign-in on this PC (`gh auth login`) of the account that owns the repository, set in `lab/config.py`.
- The repository is public, so the strategy is visible to anyone as soon as it is sent. Text that looks like an email address, a key, a phone number or a folder on your PC is held back, and the app tells you.
- Offline or signed out? The strategy is still saved on this PC, and the app tries again the next time it starts.
- Your password, chats, practice accounts and downloaded prices are never sent.

## For developers
`CONTRACT.md` describes the parts and how they fit. Run the tests with `.venv\Scripts\python.exe -m pytest -q`.

Tests on past prices are not a promise about the future, and nothing here is financial advice.
