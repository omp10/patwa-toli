# PATWA TOLI A+ ULTRA: client demo script

A click-by-click walkthrough of the admin panel, with what to say at each step.
Plan on about 25 minutes, plus questions. Lines in *italics* are what to click or point at; the
plain lines are what to say.

---

## Before the call (5 minutes)

- Start the stack: `docker compose up -d`, then open http://localhost:3000.
- Sign in as the admin user in one tab. Keep a second browser profile signed in as the viewer,
  for the roles demo.
- Check the top-right pills: **Market open**, and **Mock data** or real data.
  - If the market is closed, say so up front: "Live numbers move during market hours; today I'll
    show the recorded session and a backtest."
- Have one finished backtest in the list, and at least one closed paper trade.
- Close any toasts so the screen is clean.

---

## 1. Opening: what the product is (1 minute)

*Sign-in page on screen.*

> "PATWA TOLI is an automated decision and paper-trading system for NIFTY options. Every minute
> it reads the market, scores how bullish or bearish it is across several timeframes, and when a
> setup is strong enough it picks the best CALL or PUT contract and takes a simulated trade, with
> the stop-loss, targets and trailing stop already set.
>
> Three things to know up front:
> 1. It only **buys** options, so the most any trade can lose is the premium paid.
> 2. It's **paper trading**: real market logic, simulated money. No order reaches the exchange.
> 3. Every decision, trade and setting change is **recorded and can be explained afterwards**."

*Sign in.*

---

## 2. The layout (1 minute)

*Point at the sidebar, then the top bar, then the price strip.*

> "On the left: Trading pages, Research pages and System pages. Users only see the pages their
> role allows.
>
> At the top of every page are the status pills: whether the market is open, whether data is live
> or mock, and that we're in PAPER mode.
>
> Under that is the price strip, the same on every page: NIFTY, NIFTY futures and India VIX (the
> market's fear gauge), then the system's current view of direction, its timeframe, the session,
> data health, strategy version, today's P&L and open positions. Whatever page you're on, you
> know the state of the system at a glance."

---

## 3. Dashboard: the core (7 minutes)

### 3a. Paper trading and the kill switch

*Top card on the Dashboard.*

> "This is the trading account: today's P&L, split into realized and unrealized, the daily loss
> limit, capital, how much of it is in use, open positions against the maximum allowed, and
> losses in a row.
>
> The red **KILL SWITCH** stops all new entries immediately and asks for a reason, which goes
> into the audit log. The system also turns it on by itself, for example when the daily loss
> limit is hit. If market data goes bad, new entries are blocked automatically and the card says
> so. After a run of losses there's a cooldown period, shown here too."

*If a position is open, point at the Open positions table.*

> "Each open position shows its stop, which switches to a trailing stop as price moves in our
> favour, plus target 1 (part of the position is booked there, and a tick appears), target 2 and
> live P&L. An operator can close a position by hand; it closes at the current bid."

### 3b. The decision

*Scroll to the Decision panel.*

> "This is the brain. Every minute the system scores the market twice, once for bullish and once
> for bearish, out of 100.
> - **85 or more is A+**, the strongest setups.
> - **75 or more is Qualified.**
> - If the two scores are too close, the answer is **NO TRADE**. The system is built to stay out
>   of a choppy market.
>
> It also shows *why*: which indicators and timeframes pushed the score up or down. Nothing is a
> black box."

### 3c. Contract selection

*Point at the BUY CALL / BUY PUT cards with their checklists.*

> "When it's bullish or bearish, it still has to choose *which* option, and that matters as much
> as direction. Every candidate strike goes through nine checks:
> - **liquidity, spread and depth**: can we get in and out at a fair price;
> - **delta, gamma, theta and vega**: will the option actually move with NIFTY, and is time decay
>   or inflated volatility working against us;
> - **premium**: how many lots fit the risk budget;
> - **expiry**: days left.
>
> It scores each check and picks the best. Here it chose an in-the-money call because it scored
> better than the at-the-money one, and it sized the position so a stop-out can't lose more than
> the budget allows."

### 3d. Chart, timeframes and option chain

*Scroll through the chart, the multi-timeframe table and the option chain.*

> "The chart shows NIFTY with the system's entries and exits marked. The timeframe table shows
> whether the 3, 5, 10 and 15-minute views agree; agreement makes the signal stronger.
>
> At the bottom is the full option chain: every strike with price, bid and ask, volume, open
> interest and its change, implied volatility and all the Greeks. It's the same data the system
> uses to choose contracts."

---

## 4. Trades (2 minutes)

*Click **Trades**. Use the status filter. Click a trade row.*

> "Every paper trade the system has taken: entry time, contract, entry price, current price,
> quantity, stop, both targets, trailing stop, realized and unrealized P&L, how long it was held,
> and why it closed. Click one and you see its full history: the signal, the order, each partial
> exit and the final exit. You can trace any rupee of P&L back to the decision that caused it."

---

## 5. Performance (3 minutes)

*Click **Performance**. Set a date range; change one filter, e.g. CALL/PUT.*

> "This is the report card. All P&L here is **after costs**: brokerage, STT, exchange fees, GST
> and stamp duty are all included. That's the honest number.
>
> Top row: net P&L, number of signals and trades, win rate, average win and loss, profit factor,
> expectancy, max drawdown, the longest winning and losing streaks, average holding time, total
> costs and return on capital.
>
> Then the equity curve, the drawdown from peak and daily P&L.
>
> Then the breakdowns, which answer questions like: do CALLs work better than PUTs, which setup
> type pays, which timeframe, which market condition, which exit type, which hour of the day, and
> which strategy version did best. Every filter at the top cuts the whole page."

**Talking point:**

> "Don't judge by win rate alone. A system winning 40% of the time can be very profitable if its
> wins are bigger than its losses. Profit factor and expectancy tell that story."

---

## 6. Backtesting (3 minutes)

*Click **Backtesting**. Open a finished run.*

> "Before we change any setting for real, we test it on history. You choose a date range,
> timeframes, score thresholds, risk per trade, stop-loss, trailing start, maximum holding time,
> slippage and brokerage, and it replays the strategy minute by minute.
>
> Two guards against fooling ourselves:
> - **out-of-sample**: part of the data is held back and never used for tuning;
> - **walk-forward**: tune on one window, test on the next, and repeat.
>
> The result compares timeframes side by side, then shows full statistics and an equity curve for
> each."

*If the run shows the yellow synthetic-data warning:*

> "This warning matters. This run used simulated option prices, so it proves the machinery works,
> not that the strategy makes money. Once real Angel One data is connected, backtests run on real
> history."

---

## 7. Reports (2 minutes)

*Click **Reports**. Pick Daily Trading, then View, then PDF.*

> "There are fifteen ready-made reports, including daily, weekly and monthly performance, bullish
> and bearish signals, A+ setups, the NO-TRADE analysis, risk management, timeframe comparison,
> contract selection, backtests, system health and signal follow-through. Each one opens on screen
> and downloads as PDF, Excel or CSV.
>
> Below that is **Replay a decision**: paste any decision ID and the system re-runs it on the
> exact market data it saw. With the original settings it reproduces the same answer; with a
> newer version it shows what that version *would* have decided. That's how we answer 'why did
> it do that?'"

---

## 8. Alerts and notifications (2 minutes)

*Click **Alerts**. Show the list, the level filter and the Notify me about list. Scroll to
Telegram and email notifications.*

> "Everything important becomes an alert: new A+ setups, signals, entries, stops, targets, the
> trailing stop activating, risk blocks, the daily loss limit, the kill switch, data failures and
> recoveries. Each is tagged critical, warning or info, and pops up on screen as it happens.
>
> On the right you choose which alerts you care about. Below, the same alerts go to **Telegram**
> and **email**, each with its own minimum level. For example, Telegram for everything and email
> for warnings and up.
>
> There's an **end-of-day PDF report**, sent automatically at a time you choose, and a
> **watchdog** that messages you if the database or a service stops, and again when it
> recovers."

*If Telegram and email show "not configured":*

> "Those switch on as soon as the bot and mail details are added on the server. They're kept in
> the server's settings file and never shown in the browser."

---

## 9. Configuration (2 minutes)

*Click **Configuration**. Open thresholds, then risk.*

> "Every setting of the strategy lives here: indicator weights, score thresholds, timeframes,
> Greeks limits, contract rules and risk limits.
>
> Changes are **versioned**. When you edit something, Review changes shows old against new; you
> add a note and it becomes a new version. The version history shows which one is active, and
> every change is in the audit log. Nobody can quietly change how the system trades.
>
> The recommended flow is: test in Backtesting, compare, then apply here."

---

## 10. Users, audit log and account (2 minutes)

*Click **Users**.*

> "Three roles:
> - **Admin**: everything, including users.
> - **Operator**: can run the system, use the kill switch, close positions, change settings and
>   run backtests, but can't manage users.
> - **Viewer**: read-only, for partners or investors.
>
> An admin can disable someone, reset their password, or sign them out of every device at once."

*Switch to the viewer tab and show that the buttons are gone.*

*Back as admin, click **Audit log**. Filter by Configuration changes, then Kill switch.*

> "Who did what, and when: every sign-in, failed sign-in, setting change, backtest and kill-switch
> use, with details. This is your compliance trail."

*Click **Account**.*

> "Each user can change their password or sign out everywhere."

---

## 11. Close (1 minute)

> "To sum up: the system watches NIFTY every minute, decides with a transparent score, picks the
> best contract by liquidity, Greeks and cost, sizes every trade to a fixed risk, and manages the
> exit by itself. It only buys options, so risk per trade is capped. Everything is paper-traded,
> net of costs, alerted, reported and audited.
>
> Next steps:
> 1. connect live Angel One data;
> 2. run it in paper mode on real markets for a few weeks;
> 3. review the Performance and Signal Follow-through reports together before deciding anything
>    further."

---

## Likely client questions

| Question | Answer |
|---|---|
| Does it place real orders? | No. It's paper-only by design: real market data, simulated orders. |
| How much can one trade lose? | At most the premium paid, and the position is sized so a stop-out stays within the risk-per-trade budget (set in Configuration). |
| What if the internet or data feed drops? | New entries are blocked automatically, a critical alert goes out, and the watchdog reports when things recover. |
| What stops a really bad day? | The daily loss limit turns on the kill switch automatically; losing streaks trigger a cooldown; open positions are capped. |
| Can we change the strategy? | Yes, in Configuration. Every change is versioned and audited, and should be backtested first. |
| Why didn't it trade today? | Look at the Decision panel and the NO-TRADE Analysis report. Usually the scores were too close, or a risk or liquidity check failed. |
| Why did it pick this strike? | The contract checklist shows the nine checks and their scores for each candidate. |
| Are the results real? | Paper results on real data, after all costs. Backtests marked "synthetic" only prove the machinery works. |
| Where does the data come from? | Angel One SmartAPI: live quotes, option chain and history. |
| Who can see what? | Admin, operator and viewer roles; every action is in the audit log. |
| Can we get reports by email? | Yes: the daily PDF by email or Telegram, plus 15 reports on demand. |

## Words to avoid

- "Guaranteed", "sure-shot" or "risk-free". It limits risk; it doesn't remove it.
- Any promise of returns. Results so far are paper and, until live data is connected, mock.
