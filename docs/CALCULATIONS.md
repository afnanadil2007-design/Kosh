# Calculation methods

## Goal method version 2

New scenarios preserve the existing formula and count complete anniversary months with month-end clamping: 31 January → 28 February (29 in a leap year) is one complete month. Old saved payloads retain kosh-goal-1 and their original frozen calculation; new results name kosh-goal-2. Allocation includes cash.


Domain arithmetic uses Python Decimal, not binary floating point. Inputs are bounded decimal strings. Internal arithmetic retains Decimal precision; reported INR uses two decimals, half-even rounding. Quantities retain their permitted increment. The simulation reports percentages to four decimals and ratios to two; presentation rounding does not feed subsequent equity or return calculations. Business dates are Indian dates and record timestamps UTC. Methods are ledger `kosh-ledger-1`, goal `kosh-goal-1`, and simulation `kosh-daily-1.0` in this release.

## Ledger and valuation

Cash = explicit opening cash + deposits + net distributions + net sale proceeds − purchases including fees − withdrawals − standalone fees + signed correction deltas. If opening cash is absent/unknown, cash stays unknown. Overselling or a known negative cash balance refuses approval. Holdings use average-cost basis: purchases add gross amount plus fee, sales release `prior basis × sold units / prior units`. Missing opening basis remains missing until the holding is fully disposed; it never becomes zero.

Market value = units × dated mark. Unrealized P&L = value − remaining basis, if both exist. Realized P&L = sale gross − sale fee − released basis. It is a cash amount from recorded sales, **not a portfolio return**. Total recorded equity requires known cash and a mark for every holding. “Known subtotal” adds known monetary components only and is explicitly not the total. No known components yields unavailable, not zero. Older-than-four-calendar-day marks propagate stale status into derived values; unresolved independent snapshot differences propagate disputed status. Missing inputs stay missing even when another input is stale.

Independent sample calculation (`statement-v1.csv`):

```text
Cash = 250000 − 120060 − 30015 − 15010 + 25000 + 820 − 35 + 12585
     = 123285
Equity units = 200 − 20 = 180
Released equity basis = 120060 × 20 / 200 = 12006
Remaining basis = 108054
Realized sale P&L = 12600 − 15 − 12006 = 579
Equity marked value = 180 × 640 = 115200
Equity unrealized = 115200 − 108054 = 7146
Bond = 300 × 102.40 = 30720; gold = 20 × 780 = 15600
Recorded total = 123285 + 115200 + 30720 + 15600 = 284805 INR
```

The total contains a stale gold mark; the numeric sum does not prove freshness. The cash correction fixture adds +5, preserving all eight earlier entries. The independent cash snapshot deliberately differing by +15 remains a dispute even after acknowledgment.

TWR needs valuation boundaries around external flows. MWR needs complete dated external flows and defensible opening/terminal valuations (plus a defined root-solving policy). This fixture does not establish such coverage. Both remain unavailable. Kosh does not divide P&L by net deposits or relabel sales as closed investment round trips.

## Goals: entered scenarios, not forecasts

Use complete months `n` from valuation date to target date (subtract one month when target day precedes current day). Valid horizon: 1–600 months. Target >0, monthly contribution ≥0, effective annual return −50% to 30%, effective annual inflation 0% to 20%. These are user-entered scenario bounds, not empirical estimates. The full book is the only scope.

With present balance `B`, target `T`, monthly contribution `C`, annual assumption `r`, inflation `i`:

```text
monthly rate j = (1 + r/100)^(1/12) − 1
G = (1+j)^n
A = (G−1)/j, or n when j=0
inflated target = T × (1+i/100)^(n/12)
scenario terminal value = B×G + C×A
required month-end contribution = max(0, (inflated target−B×G)/A)
nominal progress = 100×B/T
present nominal gap = max(0,T−B)
```

No tax or goal-specific costs are modeled. Unknown portfolio value withholds progress/gap/scenario results. Stale/disputed source status remains inspectable in the frozen valuation; a scenario does not resolve evidence problems.

Hand fixture: B=284805, T=500000, n=24, C=7500, r=i=0 → gap215195; progress56.96%; scenario464805; required monthly8966.46 INR. `test_zero_growth_contribution_fixture` checks these independently derived numbers.

## Daily SMA simulation

For close `p[t]`, SMA(k,t) uses closes t−k+1 through t only. Enter on fast crossing above slow while actually flat; exit on reverse crossing while actually invested. The signal uses the just-ended session and can fill only at the **next recorded session open**. No final-close fill is fabricated. Pre-period history warms indicators and the preceding crossover state; it is not scored. The pre-start close may schedule the first scored open. Each chronological segment restarts flat with the same capital; earlier bars warm indicators only.

Development is `[start, session before split]`; held-out is `[split,end]`. Both need ≥20 scored sessions; the start needs slow+1 prior sessions. Validation requires positive finite prices, unique increasing bars, exact instrument/timeframe, declared calendar coverage over warmup/scoring, in-window boundary sessions and supported adjustment policy. The calendar itself is synthetic, not evidence of real exchange completeness.

For quoted open `P`, slippage rate `s`, commission rate `c`, allocation `a`, step `q`:

```text
buy price = P×(1+s); sell price = P×(1−s)
buy budget = cash×a
buy units = floor(budget / (buy price×(1+c)) / q) × q
commission = executed notional×c
adverse slippage = units×abs(fill price−quoted open)
total modeled costs = commission + adverse slippage
```

Costs are reserved before sizing, including 100% allocation. Step is 1, 0.1 or 0.01 sample unit; capital1000–10000000 INR; allocation(0,1]; commission/slippage each0–100 bps. If no affordable increment exists, record the rejected entry and remain flat. Decisions use actual simulated holdings rather than precomputed imaginary positions. Cash cannot become negative from affordable entry sizing.

The independent first-entry fixture uses capital10000, next open5, commission10bps, adverse slippage5bps, step0.1. Price5.0025; gross-plus-fee unit cost5.0075025; affordable size is **1997.0** units. With zero costs and whole-unit step it is2000. Tests verify this, cost decomposition, rejected entries, causal prefixes and the held-out boundary.

Equity each close = cash + open units × close. Open positions are marked at final close without terminal sale costs. Fills and paired completed position episodes are separate dated tables; unfinished holdings are identified. The buy-and-hold reference enters at the first scored open using identical window, capital, allocation, costs, step and terminal marking. It does not post to the real ledger.

## Experiment metrics

- Net return = 100×(terminal equity/initial capital−1), with no experiment cash flows.
- Drawdown at t = 100×(peak equity through t−equity[t])/peak; initial cash is included in the peak. Maximum drawdown is the largest close-based drawdown, not intraday risk.
- Exposure = scored closes with a position / scored sessions. Closed trades count paired entry/exit episodes; fills count transactions.
- Daily returns include initial capital→first scored close and all later closes, from unrounded Decimal equity.
- Sharpe = mean return / population standard deviation × sqrt252, zero reference rate. Sortino = mean return / sqrt(mean(min(return,0)^2)) × sqrt252. Downside mean includes **all** observations, including zero contribution from nonnegative returns. A single loss does not disappear.
- Ratios require ≥60 returns, ≥2 completed trades and nonzero relevant deviation; otherwise return null plus an explicit reason. This is an interpretation threshold, not statistical proof.
- CAGR = 100×((terminal/initial)^(365.25/calendar days)−1), only for ≥365 days and positive terminal equity; otherwise unavailable. 252 is the declared synthetic annual session convention for ratios, not actual NSE session data.

Commission and slippage are both embedded in cash/net results and separately reported. Rounded component totals may differ from rounded combined total by one paisa. Fixed friction does not model spreads, liquidity, market impact, tax, settlement, halts or partial fills. Synthetic performance demonstrates accounting and timing only. Repeated tuning after viewing held-out results contaminates the interval; the UI counts prior completed evaluations and preserves every frozen/failed/completed record.

## Downside estimate, switched off

`downside.py` can fit a small linear quantile model to a fixed-weight basket and estimate how bad the
next five recorded sessions might be. It uses four features known at the close: the last return, the
five-session return, and the volatility and drawdown of the last 20. Training, development and final
dates are in that order, and labels that overlap a boundary are dropped.

On made-up prices, results fell below the model's 10% line on 2 of 110 final days, where about 11 were
expected. Its loss was lower than both simple baselines, but the line was in the wrong place. The app
therefore shows no risk figure, and `live_portfolio_estimate` always returns a blocked status. Real use
would need licensed price history and a new sealed test.
