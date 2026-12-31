# TradingView: what the free plan gives you

Checked on 30 December 2026. Plans change, so look at the [pricing page](https://www.tradingview.com/pricing/) before relying on this.

## Free "Basic" plan

| Item | Free plan | Source |
|---|---|---|
| Pine Editor (where strategy code goes) | Included | [pricing](https://www.tradingview.com/pricing/) |
| Saving your own private scripts | Scripts you save are stored on TradingView's servers | [first steps](https://www.tradingview.com/pine-script-docs/primer/first-steps/) |
| Publishing scripts for others | I could not confirm this for the free plan | [publishing rules](https://www.tradingview.com/support/solutions/43000590599-script-publishing-rules/) |
| Running a strategy and seeing its report | Included, basic figures only. No advanced figures, no CSV or Excel export | [pricing](https://www.tradingview.com/pricing/) |
| Indicators per chart | 2 | [pricing](https://www.tradingview.com/pricing/) |
| Historical bars (candles) per chart | 5,000 | [bar limits](https://www.tradingview.com/support/solutions/43000480679-historical-intraday-data-bars-and-limits-explained/) |
| Intraday bar sizes | Standard preset sizes. No custom sizes, no second bars | [pricing](https://www.tradingview.com/pricing/) |
| Price alerts | 3, each lasting 1 month | [pricing](https://www.tradingview.com/pricing/) |
| Technical alerts, **including alerts from a script or strategy** | Not included | [pricing](https://www.tradingview.com/pricing/), [what counts as technical](https://www.tradingview.com/support/solutions/43000520149-introduction-to-tradingview-alerts/) |
| US stock prices | Real time, but from one exchange (Cboe), so they can differ slightly from the main exchange | [US data](https://www.tradingview.com/support/solutions/43000473924-is-us-stock-market-data-free-by-default/) |

I could not confirm whether the Nasdaq 100 index or your gold symbol is real time or delayed on the free plan. Check the label on the chart.

## What needs a paid plan

| Feature | Needs | Source |
|---|---|---|
| Alerts from your strategy, webhooks (messages sent to another program) | Essential or higher. Webhooks also need two-step login | [pricing](https://www.tradingview.com/pricing/), [webhooks](https://www.tradingview.com/support/solutions/43000529348/) |
| More bars | 10,000 (Essential, Plus), 20,000 (Premium), 40,000 (Ultimate) | [pricing](https://www.tradingview.com/pricing/) |
| Second bars | Plus or higher | [pricing](https://www.tradingview.com/pricing/) |
| Deep Backtesting (testing over all history, not only what is on the chart) | Premium or higher | [pricing](https://www.tradingview.com/pricing/), [what it is](https://www.tradingview.com/support/solutions/43000666199/) |

Cheapest paid plan (Essential), as of 30 December 2026: the [pricing page](https://www.tradingview.com/pricing/) showed this computer a "special price" of **C$19.95 a month billed yearly (C$239.40 a year)**. The same page's hidden data lists US$14.95 month to month and US$12.95 a month billed yearly. Your checkout price may differ, and taxes may apply.

## Using an exported strategy (free plan)

1. Sign in at [tradingview.com](https://www.tradingview.com/) and open a chart for the symbol and bar size you want.
2. Open **Pine Editor** and start a new strategy.
3. Delete everything in the editor and paste the code from this app. Its first line should read `//@version=6`.
4. Click **Save**, then **Add to chart** ([guide](https://www.tradingview.com/pine-script-docs/primer/first-steps/)). If you already have 2 indicators on the chart, remove one.
5. Open the **Strategy Report** (older name: Strategy Tester) to see profit, losses and the list of trades ([how to start](https://www.tradingview.com/support/solutions/43000764138-tradingview-strategy-report-how-to-start/)).
6. Open the strategy's settings (gear icon). **Inputs** holds the strategy's own numbers. **Properties** holds starting money, order size, commission (broker fee) and slippage ([properties](https://www.tradingview.com/support/solutions/43000628599-strategy-properties/)). Check that these match what you set in this app.

Menu names may differ a little from what you see.

## Why TradingView's results may not match this app

- **Whole shares only.** TradingView does not buy part of a share, and this app does. With $1,000 most trades would round down to zero shares, so exported scripts start with $100,000. Compare percentages, not dollars.
- **Different price source.** Free US stock prices come from Cboe ([source](https://www.tradingview.com/support/solutions/43000473924-is-us-stock-market-data-free-by-default/)).
- **Different amount of history.** A longer or shorter period gives different trades ([bar limits](https://www.tradingview.com/support/solutions/43000480679-historical-intraday-data-bars-and-limits-explained/)).
- **Dividends.** TradingView has an on/off setting that changes past prices for dividends ([source](https://www.tradingview.com/support/solutions/43000590597-how-to-adjust-data-for-dividends/)). Yahoo also offers an "adjusted close" ([source](https://help.yahoo.com/kb/SLN28256.html)).
- **What happens inside one candle.** A test only sees each candle's open, high, low and close, so it has to guess the order of prices. TradingView uses its own rules for that guess ([broker emulator](https://www.tradingview.com/pine-script-docs/concepts/strategies/)).

## How far back minute data goes

The TradingView column is my estimate from the 5,000-bar limit, for US stocks in normal market hours. Gold trades nearly all day, so it reaches back much less. The Yahoo column is what was measured for this app on 30 December 2026.

| Bar size | TradingView free (estimate) | Yahoo free (measured) |
|---|---|---|
| 1 minute | about 13 trading days | about 8 days |
| 5 minutes | about 64 trading days (3 months) | 60 days |
| 15 minutes | about 9 months | 60 days |
| 30 minutes | about 1.5 years | 60 days |
| 1 hour | about 2.8 years | from 2 February 2024 |
| Daily | about 20 years | from 2005 |

The free plan also has no minute-by-minute history in Bar Replay, its practice playback tool ([pricing](https://www.tradingview.com/pricing/)).

## A free source with longer minute history, for later

**Alpaca, Basic market data plan** ([official page](https://docs.alpaca.markets/us/docs/about-market-data-api)). Nothing was signed up for.

- Price: free, with an account.
- Covers US stocks and ETFs. It does not list gold or index prices there.
- History: since 2016.
- Live feed: IEX only (one exchange). Past data from all exchanges is limited to anything older than the latest 15 minutes; check the page for the exact terms.
- Limits: 200 history requests a minute, live updates for 30 symbols.

I did not check other providers.
