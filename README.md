# Trading Agent

An automatic **paper-trading** agent (pretend money: CAD 10,000) that studies the whole US market
and trades whatever passes its rules: long or short, shares or options, plus micro futures and crypto.
It runs by itself on GitHub's free computers at no cost:

- every 5 minutes while US markets can be open, Monday to Friday
- every 30 minutes, all week, for crypto, futures and news

**Page:** https://mxmedits.github.io/trading-agent.2/ (add it to your iPhone home screen).
**Alerts:** every trade, stop, target, earnings read and halt is posted to the issue
"Trading agent alerts", which GitHub sends to you in its app and by email.

It never places a real order. There is no broker code in this repository.

## What it studies

| market | how |
| --- | --- |
| every US-listed stock (about 6,000) | read each market morning before the open; the liquid ones (over $20M a day, $5 or more) ranked for buys and shorts; the best 100 rescanned every 10 minutes from 9:50 AM to 2:55 PM New York |
| ETFs | every US-listed ETF read weekly; the 300 most traded, without leveraged, inverse or volatility funds, join the daily screen |
| options | strong stock ideas (80+ points) may buy a call or a put instead of shares, 2 to 6 weeks out, near the money, liquid only |
| Canadian stocks and ETFs | about 70 large TSX companies and 12 main TSX ETFs, bought in Canadian dollars (no currency cost), buy-only for now, Canadian holidays respected |
| futures | micro S&P 500, Nasdaq, Dow, Russell, gold, silver, oil, bitcoin, ether, euro, long or short, only when one contract fits the 5% risk and the margin cap |
| crypto | the 100 largest coins without stablecoins, wrapped copies, meme coins or exchange tokens, long only |

## Judgement

- **News:** each headline about the company or coin is read by the open-source finance-news model
  `mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis` (Apache-2.0), on GitHub's computer.
- **Fundamentals:** sales and profit growth, price/earnings, debt, free cash flow and analysts' targets (Nasdaq);
  for close calls, the numbers the company filed with the SEC take over (the pack's earnings analyst).
- **Earnings:** report dates (Nasdaq); after a report, profit against forecast, sales growth, and the tone and
  outlook of the company's own press release from the SEC.
- **Congress:** every new House trade report, read from the PDF.
- **Time machine:** 10,000 replays before every trade (the Day Trader pack's 5-minute replay for breakouts and breakdowns).
- **Sizing:** every stock or ETF buy is whole shares, sized by the pack's Budget Manager inside four limits
  (max loss, position cap, max order, cash); a stop too far away means no trade, not a smaller one.
- **Tickets:** the pack's Order Executor writes the plain ticket for each paper buy (shares, stop, target,
  max loss). It never records a yes and never contacts a broker.
- **Market clock and alerts:** the pack's NYSE clock double-checks the market is open before a stock trade,
  and a phone alert goes out when anything held moves a lot in a day (4% stocks, 6% crypto, 2.5% futures).
- **Same bet:** a new trade is blocked when it moves with something already held, in the same direction, 80% of the time.
- **Calendar:** on inflation (CPI) and jobs report mornings (BLS schedule), no stock trades before 10:30 and no futures 8:00 to 9:30.
- **Shorts:** only when Interactive Brokers' public list shows shares to borrow, at under 20% a year; the real fee is charged.
- **Options data:** Nasdaq first, Cboe's free delayed quotes when Nasdaq has none; bought at the ask, sold at the bid.

## Intraday bots

Six bots run the 1-minute rules from Nick Fischer's "QQQ bots" reel, one per market:

| bot | trades | how |
| --- | --- | --- |
| Options | QQQ, SPY, IWM | calls and puts expiring the next trading day, priced from Cboe's delayed quotes and implied volatility |
| Stocks | NVDA, TSLA, AAPL, MSFT, AMZN, META, GOOGL, AMD, AVGO, PLTR, NFLX, MU | shares, long or short |
| ETFs | DIA, SMH, XLK, XLF, XLE, XLV, TLT, EEM | shares, long or short |
| Futures | micro S&P 500, Nasdaq, Dow, Russell, euro | 8:00 AM to 3:55 PM New York, long or short |
| Commodities | micro gold, silver, crude oil | same hours as futures |
| Crypto | BTC, ETH, SOL, XRP, DOGE | around the clock, buys only |

- **Signals**, on each closed 1-minute candle with the 9, 21 and 50 EMAs and VWAP: VWAP cross, EMA50 cross,
  opening-range break (first 15 minutes, once each way a day) and trend continuation (EMAs stacked, a pullback to the 9 EMA).
- **Filters**: trend (no buys while the 50 EMA falls, no puts or shorts while it rises), chop (no trades after 4 VWAP
  crossings in 30 minutes), RSI past 75 / 25, and costs (no trade when buying and selling costs over a quarter of the risk).
- **Exits**: a stop on every trade (1.5 one-minute ranges), a take profit at 1:3 (VWAP cross, EMA50 cross, opening-range
  break) or 1:4 (trend continuation), a profit lock (+0.25R once up 1R), a trailing stop (1R behind the best price from
  +1.5R), 30/90-minute time stops, flat 5 minutes before the close. (Dec 2 2026 test of 1:2, 1:3, 1:4 and mixes on the
  last month: this mix did best, still without a reliable edge.)
- **Brakes**: 1% of the bots' study money at risk a trade ("Medium"); each bot stops for the day at -2% or +3%, or after 15 trades.
  The account's own limits still apply: the 15% open-risk cap, the -5% day and -10% week pauses, CPI/jobs mornings and Fed afternoons.
- **Every trade logs** why it bought: the setup, the EMAs, VWAP and the gap to it, RSI, the price in and out, and how long it held.
- The agent checks in every 5 minutes; each check plays through the candles that closed since the last one, using only what was
  known at each close. New trades only on candles from the last 35 minutes.
- **Last month's test** (Nov 27 2026, 20 trading days, the same code): about 1,000 trades, 51% winners, between +$59 and -$401
  on CAD 10,000 depending on the start hour: break-even at best. Options did best, futures and commodities lost, crypto never traded
  (Kraken's 0.4% fee each way is bigger than a 1-minute move). Turning the filters off (like the reel's "QQQ OG") made about +$2,000,
  almost all from options; small rule changes swung results by thousands, so none of this is a proven edge.
  It reruns every Saturday on the latest 30 days and shows on the page.

Change the controls in `config.json` under `"intraday"`, e.g. `{"controls": {"risk": "low", "style": "trend"}, "bots": {"crypto": {"on": false}}}`.

## Strategy switches, the buy-and-hold test and risk

On the main page, under **Strategies**, every strategy has an on/off switch, and the agent's own daily setups and each
intraday bot have their own. Tap one and it acts in a minute or two, with nothing opening GitHub (see "Your devices"
below).

Every strategy also has to earn its place:
- **The test:** it trades the account only if its backtest, after costs, beat simply holding the S&P 500 (SPY) over the
  same dates. On Dec 2 2026: RSI(5) pullback +16.5% a year vs +10.7% since 1994 (trading); the daily setups -17.8% vs
  +24.4% over two years (not trading).
- **Risk:** 2% of the account a trade until the strategy has 50 closed live trades with a positive average result,
  then the account's 5%.
- **The intraday bots** trade their own study money (CAD 10,000 from Dec 2 2026) and never the account. Before that they
  traded the account: 109 trades, -$733.

## Levels and closing a trade yourself

Every holding on the main page shows its position size (shares, contracts or coins, its value and share of the account),
the risk at the stop (dollars and share of the account), its entry, the price now, the stop loss and the take profit,
each with its % and dollar result, a bar placing them side by side, and the risk : reward (1:2 for RSI(5) and the daily setups, 1:3 or 1:4
for the bots). The strategy charts draw the same levels live on each open trade.

**Close trade:** tap it, then tap again to confirm. Within a minute or two the agent sells at the market price, or
queues it for the next open if that market is closed (crypto never closes), and the page shows what it did. Bot trades
close at their next 1-minute candle.

### Your devices (how a tap reaches the agent without GitHub)

The first time you close a trade or flip a switch, your browser makes its own signing key (WebCrypto, P-256). The
private half can't be copied out of the browser. Each tap is signed and posted to the agent's topic on ntfy.sh, a free
relay. While it waits for its next check, the agent's runner looks at that topic every 15 seconds and starts a check as
soon as a command arrives; the check acts only on commands signed by a device it trusts, at most 6 hours old, each once.
- The first device to pair is trusted by itself, and the agent says so in the alerts and under Strategies → devices.
- Any later device asks to pair and waits until you tap **Approve** on a paired one. **Remove** takes a device off.
- If a device you don't recognise is ever paired, open an issue titled `Reset phones` on this repository: the agent
  forgets every device and the next one to tap pairs itself. Issues with `close: SYMBOL` or `switch: rsi5=off` also
  still work as a backup. Only the owner's issues count.

## Strategy charts

**Page:** https://mxmedits.github.io/trading-agent.2/charts.html (linked from the main page as "Strategy charts").
Every trade is drawn on the chart of the strategy that made it, the moment it's made, and again when it closes:

- RSI(5) pullback: daily price with the 200-day average, the RSI(5) pane with its 30 / 50 / 60 lines and the four
  readings it used circled, the safety stop, and the rules ticked off with their values.
- Intraday bots: the 1-minute chart with EMA 9 / 21 / 50 and VWAP, RSI(14) with the 25 / 75 limits, the stop and
  quick target, and the setup, EMA order, VWAP gap and RSI at the buy.
- Daily setups: daily price with the 20- and 50-day averages, RSI(14), stop and target, and the rule checks it passed.

Charts are saved to `docs/charts.json` (open trades plus the last 30 closed per strategy), apart from the main records.
A new strategy only needs a chart builder in `charts.py`; the page draws any chart in that shape.

## Strategy lab

`lab.py` is a research desk that runs every hour in its own workflow (`lab.yml`); its page is **Strategy lab**
(`docs/lab.html`). Four agents:

- **Scout** builds a strategy from blocks (10 entries such as RSI dips, down streaks, new highs or average crossovers;
  an optional trend filter; 6 exits such as a fixed number of days, an RSI bounce, a trailing low or an ATR stop and
  target) for one of six market baskets: US index ETFs, US sector ETFs, large US stocks, crypto, gold/oil/bonds and
  Canadian stocks. That makes about 32,000 combinations. It never tests one twice and tries families that keep dying
  less and less.
- **Backtester** runs it on every symbol in the basket since its first day on Yahoo: signal at the close, fill at the
  next open, the agent's costs (0.1% a side for stocks and ETFs, 0.8% for crypto) and a stop on every trade.
- **Critic** tries to kill it. In order: too few trades (under 30), loses money after costs (profit factor under 1.1),
  could be luck (t-statistic under 2), fails out of sample (the first 60% or last 40% of the years losing), works on
  too few markets (under 60%). Those kill on their own. Three softer tests, dies if costs double, buy-and-hold does
  better (risk-adjusted, on most markets) and breaks when a setting moves a notch, flag a strategy when one fails and
  kill it when two do.
- **Forward tester** gives every survivor a bot with $10,000 of study money. It trades the strategy on new days only,
  exactly as the backtest would (checked: a year replayed through a bot gives the same trades). After 20 live trades a
  bot losing badly (profit factor under 0.8 or down 30%) is retired. Bots never touch the account or a broker.

Each death updates the lessons shown on the page. Switch research or any bot off from the page; it applies at the
next hourly run. Files: `docs/lab.json` (the page) and `docs/lab_tested.json` (every strategy tested).

**From a bot to the account.** A bot that makes money over 30 or more live trades with a profit factor of 1.2 or
better is marked proven. From then on its orders are published in `docs/lab.json`, and the agent (`lab_account`)
acts on them through the same checks as every other trade: position counts, the 15% open-risk cap, the daily loss
limit, trade limits, earnings dates, the same-bet check. Stocks and ETFs buy in the morning after the signal day;
crypto after the UTC close. It risks 2% a trade until 50 live account trades show an edge, sells on the strategy's own
exit rule, and keeps its stop and take profit like any position. A strategy the critic retires sells what it holds.
Switches: "Strategy lab on the account" on the Strategies panel, and one per proven strategy on the lab page.

**Market mood** (checked every morning before the open, on the lab page and in the office): the S&P 500's trend,
fear (VIX), the fear curve (VIX9D against VIX), credit (high-yield against Treasury bonds), breadth (sector ETFs above
their 50-day average), the dollar, 10-year yields, Bitcoin's trend and gold. Each reads bullish, neutral or bearish; the
total gives Risk-on, Calm, Thin ice, Risk-off, Stress or Liquidity squeeze. In Stress, lab strategies open no new
account trades.

**The brain** (lab page): a map of everything the lab knows: markets, building blocks, the critic's tests, survivors,
near misses and lessons, linked by what was tried together.

## The office

`docs/office.html` is a 3D view of the whole agent (three.js): eleven glass rooms around the brain, one per desk:
the lab's scout, backtester, critic and forward tester, market mood, research and news, quant, risk, trader, portfolio
manager and the intraday bots. A room lights up when its desk worked in the last few minutes, and data flows down the
corridors to the brain. Tap a room for its latest work. It reads the same records as the other pages.


## RSI(5) pullback strategy

From quantifiedstrategies.com, run on the whole market: every liquid US stock and ETF (about 1,800 a day), the TSX
list and the top 100 coins. Buy at the close when the 5-day RSI is under 30 after falling three days in a row, from
under 60 three days earlier, with the price above its 200-day average.

**Exits (since Dec 2 2026):** a stop 3 average daily ranges under the entry (never more than 15%), a take profit at twice
that risk (1:2), and a 20-trading-day limit. The original sold when the 5-day RSI closed back over 50; with a fixed
take profit that exit is dropped. Open trades from the first rules moved to these levels on Dec 2.

- Each market morning it reads a year of daily closes for every liquid symbol and keeps the ones two days into a
  pullback; at 3:50 PM New York it checks them with live prices (12:50 PM on early-close days). Coins are checked after
  midnight UTC, when their day closes. If a close check is missed, yesterday's signals are acted on at the next open.
- Same account rules as every trade: 2% risk at the stop until proven, 25% of the sleeve per position, six stock/ETF
  slots, 4 entries a day, the 15% open-risk cap, no stock held into earnings, no repeat of a bet already held.
- Most oversold first when there are more signals than free slots. Not switched off by the 8-trade rule.

**Risk : reward test (Dec 2 2026, same 400 symbols since each one's first day):** with the RSI exit, a take profit never
gets reached, so it changes nothing. Without it: a 1:2 take profit with a 3-range stop made +13.6% a year since 1994
and +11.0% since 2015 as a six-slot account (the first rules: +16.1% and +8.4%; the S&P 500: +10.7% and +13.0%).
1:3 and 1:4 did better before 2015 and worse after; choosing 1:2, 1:3 or 1:4 per trade by the room to the recent high
did worse than a flat 1:2. It now wins about 54% of trades (was 71%) but makes about twice as much per trade
(+1.2% vs +0.6%), holding about 16 days. On crypto it's about break-even.

**First rules' since-inception test** (Nov 30 2026, 402 of today's most traded symbols, every day Yahoo has, 0.1% cost
each way, 0.8% for coins): about 30,000 trades, 71% winners, +0.6% a trade. SPY alone since 1993: 92 trades, 89% winners,
+1.3% a trade. Bitcoin since 2014: 40 trades, 70% winners. As one account holding six at a time since 1994: +16% a
year with a worst drop of 41% (S&P 500: +10.7%, 55%), but since 2015 only +8.4% a year against the S&P's +13%. The
list is today's survivors, so the past looks better than it was. It reruns every other Sunday; results show on the page.

## Risk and the backtest

Each trade risks 2% of the account until its strategy has 50 closed live trades with an edge, then up to 5% (your choice, Nov 18 2026), with at most 15% at risk across all open trades.
The agent pauses after losing 5% in a day or 10% in a week, and stops for good at -15%. A stock or ETF position is
also capped at 25% of its currency's share of the account, so most stock trades risk well under 5%.

`backtest.py` replays the agent's own daily rules over the last two years of prices for about 400 symbols, every
Saturday (and once soon after it was added), and the results show on the page. What it found on Nov 18 2026:

- the old rules lost money: stops half a day's range away were hit by normal noise
- stops two daily ranges away roughly broke even, so the agent now uses them
- pullback trades lost money in both years, so that setup is switched off
- easing the score bar on cautious days and selling half at +1R both made results worse, so neither is used
- none of the versions shows a reliable edge: at 1% risk the best was about break-even; at 5% risk the agent hit
  the -15% stop in one of the two universes tested

The backtest can't see past headlines or company numbers, can't replay opening-range day trades or options, and uses
today's list of companies. Run it by hand from Actions with the command `backtest`.

**Trading floor:** nine desks (Research, News, Analyst, Strategy, Quant, Risk, Trader, the Portfolio manager and the intraday bots)
report each real step of a run to each other, one line at a time: scans, headlines, scores, replays, risk checks, fills
and exits. The code writes every line from what it just did; no AI chat, no cost. Tap Replay on the page to watch the
latest check play out.

The rules are listed in full on the page under "How it decides".

## Real money

Set in `config.json` under `live`: at most **CAD 1,000** in total, about **$10 risked per trade**.
Switch every new real trade off at once with `"enabled": false` (edit the file in the GitHub app).

**Crypto on Kraken, fully automatic (budget $300).** Buys only (Kraken offers Canadians no margin or
derivatives). Every buy is protected at once by a stop-loss order resting at Kraken, so it works even
between runs. Real buying stops if real losses reach 15%. Every order carries the agent's own tag, so it
never sells coins you bought yourself. Only coins Kraken sells for Canadian dollars can be bought for
real (in November 2026: BTC, ETH, SOL, XRP, DOGE, PEPE, XDC); the paper book still trades the top 100.

To switch it on: in Kraken, Settings → API → create a key with only *Query Funds*, *Query Open Orders &
Trades*, *Query Closed Orders & Trades*, *Create & Modify Orders* and *Cancel/Close Orders* (never
*Withdraw*), then add two repository secrets on github.com: `KRAKEN_API_KEY` and `KRAKEN_API_SECRET`.
The agent checks the key each day and refuses to trade if it could withdraw money.

**Stocks and ETFs on Questrade, approved by you (budget $700).** Questrade lets only partner companies
place orders by program. The agent writes each long trade as a signal in `docs/state.json`
(`live.stocks`); Claude's Questrade connection sends it to your Questrade app, and nothing happens
unless you approve it there. Needs an active self-directed Questrade account with push-to-approve set up.

## One optional setting: reading companies' own earnings reports

The SEC asks every program to give a contact email. To let the agent read press releases from the SEC,
add a repository secret on github.com: **Settings → Secrets and variables → Actions → New repository secret**,
name `SEC_CONTACT`, value: your email. It is only sent to the SEC and never appears in the code.
It also turns on the SEC's filed numbers (sales, margins, profit per share) for close calls.
Without it, earnings are judged from Nasdaq's numbers and the earnings headlines.

## Running it by hand, or stopping it

GitHub app or github.com → this repository → **Actions → agent → Run workflow** (`run`, `selftest`, `probe` or `backtest`).
To stop it: **Actions → agent → ⋯ → Disable workflow**.

## Files

| file | what |
| --- | --- |
| `agent.py` | the trading logic: one run per call |
| `backtest.py` | the two-year backtest of the agent's own daily rules |
| `intraday.py` | the six intraday bots (the reel's 1-minute rules) and their one-month backtest |
| `charts.py` | each trade's strategy chart, saved to `docs/charts.json` for `docs/charts.html` |
| `switches.py` | the on/off switches, the backup GitHub-issue requests and the 2%-until-proven risk rule |
| `lab.py` | the strategy lab: scout, backtester, critic, forward-test bots, market mood, orders for proven strategies |
| `docs/office.html`, `docs/lab.html` | the 3D office and the strategy lab pages |
| `commands.py` | closes and switches from your page: signed on your device, relayed through ntfy.sh, checked by the agent |
| `strategies.py` | the RSI(5) pullback strategy: rules, the morning list, the close check and the since-inception test |
| `floor.py` | the trading floor: the nine desks and what they say to each other |
| `core.py` | clock, free data sources, judgement, paper-trading maths, storage, alerts |
| `config.json` | fallback lists and the names used to match headlines |
| `docs/state.json` | everything it knows: cash, holdings, trades, history (written by each run) |
| `docs/index.html` | the page (published from the `gh-pages` branch) |
| `docs/charts.html` | the strategy charts page (also on `gh-pages`) |
| `.github/workflows/agent.yml` | the schedule |
| `requirements.txt` | the news model's libraries (installed on GitHub's computer) |
| `pack/` | all eleven [Day Trader skill pack](https://github.com/Jakeschincariol/day-trader-skill) tools (MIT, commit `3d0f4ef`) |

Data: Yahoo Finance (prices, headlines), Nasdaq (earnings, fundamentals, options), CoinGecko (coin list),
SEC (press releases), US House Clerk (Congress). All free, unofficial where noted, and delayed.
Paper results use real market prices and modelled costs. Not financial advice.
