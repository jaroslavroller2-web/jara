> Independent critique written on 9 Dec 2026 by four reviewer agents (quant, risk, investor,
> Czech legal/tax), with the key numbers fact-checked. Kept as written. Not financial or tax advice.
>
> **What changed in the bot after this review** (see README):
> - paper mode now charges a fee on every simulated transaction (`paper_tx_cost_sol`);
> - account-wide safety stop `max_drawdown_pct` (default 40 %) and `reset-equity` command;
> - daily "bot is alive" message (`heartbeat_hours`);
> - live mode closes empty token accounts after a sale to recover ~0.002 SOL rent;
> - no re-buy of a sold token (`rebuy_cooldown_min`), auto-pause of traders who dump on copiers;
> - unconfirmed transactions are tracked instead of double-selling or booking phantom losses;
> - historical replay with 5/15/60 s delays (`python -m copytrader replay`, §7.1): how much of
>   the trader's per-trade return a copy keeps, the crowd pump after his buys, and the 50 % rule;
> - paper fills re-quote after `paper_fill_delay_sec` (default 3 s) and fail like a reverted swap
>   (fee only) when the price ran past `slippage_bps`; the paper fee is now 0.002 SOL per
>   transaction; `trades.csv` has structured columns (position id, reason, premium, slippage,
>   delays, fee, trader exit gap). The paper measurement window restarts from this change.
>
> Corrections: the bot already had a total exposure cap (`max_total_sol`) and a position cap
> (`max_open_positions`) when this was written; the review's "no limit on total exposure" refers
> to the defaults (1 SOL = the whole bankroll), which is fair.
> Not done yet: VPS hardening.

# Verdict: copy-trading Solana memecoin traders with 1 SOL

## 1. Bottom line

**Score: 2.5 / 10.** The four reviews scored it 2 (quant), 2.5 (risk), 2 (investor) and 3 (legal/tax). Their average is 2.4. I rounded it up slightly because the engineering is better than most beginner bots.

As a way to make money, this plan most likely loses. Copying late, with $6 tickets, behind a trader that ~161K people follow, makes the expected value per trade plausibly negative. My estimate is -2% to -20% per trade, from unsourced inputs. The safeguards are good, but they only slow the loss. Treat it as ~$62-75 of tuition for learning Solana tooling, not as income.

---

## 2. The math: what $62 realistically does in 3 months

**Cost of one copied round trip on a 0.1 SOL ticket**

| Item | Amount | % of ticket | Status |
|---|---|---|---|
| Pump.fun bonding-curve fee, 1.25% per side | ~0.0025 SOL | 2.5% | sourced |
| PumpSwap fee instead (0.30-1.25% per side) | 0.0006-0.0025 SOL | 0.6-2.5% | sourced |
| Priority fee + Jito tip for 2-3 transactions | 0.001-0.004 SOL | 1-4% | estimate (GMGN suggests 0.002-0.005 SOL per trade) |
| Token account rent, ~0.00204 SOL | refundable only if the bot closes the account | 2% if not closed | sourced |
| Failed or retried transactions | still pay fees | 0-2% | estimate |
| **Total fixed costs** | **~0.004-0.009 SOL** | **~4-9%, up to ~10%** | estimate |
| Late entry and late exit (crowding) | depends on the trader | a few % for multi-hour holds; 10-30%+ for 5-minute scalps | **unsourced estimate** |

**What this means for each trader**
- **Orangie's one observed trade:** +11% gross, minus 4-9% costs, leaves about 0% to +6% net, and that is before any entry penalty. One trade proves nothing.
- **Orangie only.** About 0.67 trades/day, so ~60 copies in 3 months.
  - Fixed costs alone: 60 × 0.004-0.009 = **~0.25-0.55 SOL**, which is 25-55% of the bankroll (estimate).
  - His gross edge has to beat that after the copy penalty, just to break even.
- **Euris.** 6 buys/day, median hold of 5 minutes.
  - Pure fees: ~0.02-0.04 SOL/day (0.04-0.06 if rent is not reclaimed or transactions fail).
  - That empties the account in about **4-7 weeks from fees alone**. A 60-second delay is 20% of his whole holding period.
- **Volume.** Copying all 7-8 traders means 300-600 copies per quarter. Fixed costs alone would be larger than the bankroll.

**Expected value**
- Per trade: -2% to -20% (estimate).
- Over 200-400 copies, turnover is $1,240-2,480 and the expected result is -$25 to -$200.
- In practice that means the account is wiped out or the stops trigger. The loss is capped at the $62 deposited, not at -$200.

**3-month scenarios (all estimates)**

| Scenario | Probability (est.) | Result |
|---|---|---|
| Best | 5-10% | One or two big winners, for example a 10x with half sold at 2x (+0.5 SOL on one ticket). Ends at ~2-4 SOL, about +$60 to +$250. |
| Base | 60-75% | Costs, late entries and a few rugs wear it down: -0.4 to -1.0 SOL (-$25 to -$62). With Euris-style traders included, the bankroll is very likely gone within 1-2 months. |
| Worst | 20-30% | -1 SOL, plus lost time and any top-ups. If the key is reused or stolen, the loss can exceed $62. |

**Statistics**
- Memecoin returns vary hugely from trade to trade (assumed spread 60-100% per trade).
- Telling a +10% edge apart from noise takes about **150-400 trades**. At Orangie's pace (~20/month) that is 7-20 months.
- 100 paper trades cannot prove an edge of that size.

---

## 3. Top 5 problems (most serious first)

**1. No measurable edge, and costs plus latency are larger than any plausible edge. (Fatal)**
- *Why:*
  - A copier gets the leader's return minus late-entry cost, late-exit cost and 4-9% fixed costs.
  - Base rates show how thin the edge is. CoinGecko counted 73.3% of pump.fun wallets profitable in April 2026 (realized profit only), but 65.1% of those made just $1-500.
  - An older Dune snapshot (Jan 2025) shows only ~0.4% of wallets ever realized more than $10k.
  - The bot's own rule allows entries up to 30% above the leader's price. After such an entry, the leader needs about +30% plus costs before the copy breaks even.
- *Fix:* None in code. Only measurement can show whether an edge exists. Drop Euris and anyone else who holds for less than ~1 hour.

**2. You are the crowd's exit liquidity, and the public wallet may be a showcase account. (Major)**
- *Why:*
  - About 161K FOMO followers (your own observation) get alerts on each buy. You are faster than people following by hand, but slower than paid copy bots (GMGN/Axiom style) using Jito.
  - Bitquery: of $752.5M in large pump.fun gains (Oct 2025 - Aug 2026), only ~26% passed checks for conventional trading. 51% came from selling tokens that had been transferred in.
  - These are allegations only, not proven:
    - Bubblemaps alleges Cupsey used ~30 linked wallets to take ~$1.74M from copiers.
    - Community sleuths claim a dormant wallet tied to Orangie made $1.13M on $DONT. No court docket was found.
  - A $500 USDC trade every 1.5 days fits a showcase wallet more than a main trading account.
- *Fix (partial):*
  - Replay the leader's past buys and measure how much the price rose 5, 15 and 30 seconds after each one.
  - Treat a token transfer out of the leader's wallet as a sell signal.
  - Prefer slow traders with few followers.

**3. Sizing and exits do not protect the bankroll. (Major)**
- *Why:*
  - There is no limit on total exposure: 10 tickets is 100% of capital.
  - The daily loss limit of 0.3 SOL is 30% of the bankroll, so about 4 bad days reaches zero.
  - The -60% stop is checked by polling. Rugs gap straight to -90% or worse.
  - A sleeping Mac skips stops, take-profits, the leader's sells and the 72-hour exits. Overnight sleep alone is ~33% of every day.
  - The public RPC allows 100 requests per 10 s per IP (40 per 10 s for a single method), and the Solana docs say it is not for production use.
- *Fix:*
  - Tickets of 0.05 SOL.
  - At most 4 open positions and at most 0.3 SOL deployed.
  - Keep 0.05 SOL as a fee reserve.
  - Never hold the same token twice.
  - Permanent stop at 0.6 SOL.
  - Close token accounts after exit to recover rent.
  - Reconcile open positions on startup and send a heartbeat alert.
  - Keep the Mac awake (`caffeinate`/`pmset`) or use a VPS. A VPS costs ~€4.35-6 per month, which is 6.5-10% of the bankroll per month.

**4. Key security and AI-written code. (Major, and the only way to lose more than $62)**
- *Why:*
  - Malicious PyPI packages have targeted Solana keys: "semantic-types" (Jan 2025), a "solana-py" typosquat (1,100+ downloads), and the TrapDoor and FakeFix campaigns (May-June 2026).
  - AI-written trading code tends to fail in specific places: decoding the leader's trades (worse here, because he trades USDC through FOMO's routing), rounding in proportional sells, retries that buy twice, and slippage defaults left wide open.
- *Fix:*
  - Use a fresh wallet that only ever holds the test SOL.
  - Pin `solana`/`solders` and every other dependency with hashes.
  - Allow network calls only to the RPC, Jupiter and DEX Screener.
  - Write unit tests on recorded FOMO/USDC transactions.
  - Add protection against duplicate orders and a hard cap on slippage.

**5. Paper mode will overstate results. (Major)**
- *Why:* A Jupiter quote at detection time leaves out:
  - the delay before the transaction lands,
  - failed transactions,
  - other copiers buying in the same slot,
  - sandwich attacks,
  - priority fees and tips,
  - tokens that cannot be sold.

  Estimate: paper results will run ~5-20 percentage points per trade better than live (unsourced).
- *Fix:*
  - Re-quote after a realistic delay (detection time plus 2-5 s).
  - Subtract 0.003-0.006 SOL per round trip for priority fees and tips, plus rent if it is not reclaimed.
  - Count any sell that fails or quotes nothing as -100%.
  - Log the price gap to the leader on every trade.

Also important:
- **Behavior.** The questions about withdrawing to fiat, adding X/Reddit signals and making "more money" are the classic setup for topping up after a lucky week. X and Reddit signals arrive even later than on-chain signals, so they make the latency problem worse.
- **Tax.** High trading volume creates a tax problem; see section 5.

---

## 4. What is genuinely good

- Capital is limited to money he can afford to lose: ~1 SOL, about $62 at the plan's price (SOL was nearer ~$73 in late Nov 2026).
- Paper mode comes first.
- The safeguards are the right kinds of checks, and more than most beginners write:
  - mint/freeze authority and Token-2022 checks,
  - a honeypot round-trip test,
  - a $10k minimum liquidity filter,
  - a cap on how far the price may have run before buying,
  - a maximum hold time,
  - daily and per-trader stops.

  The thresholds are too loose. A cap on total exposure, a fee reserve and a kill switch are missing. Each of these takes about a day to add.
- The bot trades in SOL, not USDC. That avoids the stablecoin (e-money token) tax trap.
- The real return is skills: Solana transactions, RPC, Jupiter, on-chain data. Those are worth more than the bankroll.

---

## 5. Czech tax and legal must-knows

Confirm with a Czech daňový poradce (tax adviser). Items marked [uncertain] are not settled.

- **CZK 100,000 exemption.**
  - It is measured on gross yearly proceeds from crypto transfers, not on profit.
  - It is a cliff: exceed it by CZK 1 and all of that year's crypto income becomes taxable. The tax is on the gain: proceeds minus acquisition cost.
  - The limit resets on 1 Jan. For 2025 it counted from 15 Feb 2025.
- **Crypto-to-crypto swaps count as transfers** under the GFŘ (Czech tax authority) guidance of 29 Apr 2026 and the KDP coordination committee. [uncertain] Whether the SOL leg of each *buy* counts has not been explicitly confirmed. The conservative reading is yes.
  - One 0.1 SOL leg is ~CZK 137 at ~22.16 CZK/USD. A round trip is ~CZK 230-275.
  - That reaches the limit after ~365-435 round trips: about 2-2.4 months at Euris's pace.
  - Orangie alone is roughly CZK 55-70k per year (estimate), under the limit but close if partial sells are added.
- **Tax rate:** 15% up to CZK 1,762,812 (2026), 23% above that. A loss in this income category (§10) cannot be set against salary and cannot be carried forward.
- **Duty to file** depends on gross income, so it can apply **even if you made a net loss**:
  - more than CZK 20,000 of other income if you are an employee who signed the payroll tax declaration,
  - more than CZK 50,000 of taxable income in general.

  Exempt income does not count toward these thresholds.
- **Records to keep for every live trade:** timestamp, transaction signature, amounts, the USD price × the ČNB USD/CZK rate, and the cost basis. Choose FIFO or average cost and use it consistently. Log all of this from the first live trade; rebuilding it later is painful.
- **The 3-year holding exemption** (cap CZK 40M) cannot apply, because the bot holds for at most 72 hours.
- **USDC and other e-money tokens** are excluded from both exemptions. Disposing of them is taxable from the first crown, but the gain is about zero because they trade at peg. Keep the bot trading in SOL.
- **Cashing out to fiat** must go through a MiCA-licensed provider, Czech or passported from another EU state. The transition period ended 1 Jul 2026; there are 11 Czech licensees.
  - Expect KYC.
  - The wallet-ownership check applies above €1,000.
  - Under DAC8, the exchange reports your 2026 trades to the tax office (Czech draft deadline 30 Apr 2027).
  - [uncertain] Funds that have touched memecoins may trigger AML questions.
- **FOMO:** its operator and licence status are unknown. Keep no balance there; use it only to see what traders do.
- **Selling the bot or its signals, or managing other people's money,** needs a trade licence and possibly MiCA authorization.
- **On DEX memecoins, MiCA gives you no protection.** After a rug pull there is effectively nobody to recover money from (estimate).

---

## 6. Go / no-go criteria

**Before any live money, every one of these must hold in paper mode:**

1. **At least 150 closed paper round trips** over at least 8 weeks, copying at most 2 traders. No trader with a median hold under 1 hour.
2. **The simulation is realistic:**
   - fills re-quoted after the real delay (detection time plus 2-5 s),
   - minus 0.003-0.006 SOL per round trip for fees and tips,
   - minus rent where it is not reclaimed,
   - unsellable tokens counted as -100%.
3. **Average net result of at least +15% per trade after all costs**, with the lower bound of a 95% bootstrap confidence interval above 0. The bar is high on purpose: with only 150 trades, a smaller edge cannot be told apart from noise.
4. **Still profitable without the single best trade.**
5. **Simulated 1 SOL bankroll:** net result at least +0.3 SOL, maximum drawdown no more than 30%.
6. **Copy quality:** median entry no more than 5% above the leader's fill, and median exit no more than 5% below the leader's exit.
7. **Reliability:** at least 99% uptime over the period, zero missed sells, zero duplicate orders.
8. **Tax:** projected gross proceeds for the calendar year under CZK 80,000, or a plan to file a tax return.

**Live pilot if all of the above pass:**
- 0.05 SOL tickets, at most 0.3 SOL deployed, 0.05 SOL fee reserve.
- 50 trades.
- Live results must stay within 5 percentage points per trade of paper results.

**Stop immediately and permanently if any of these happen:**
- **Paper:** after 100 trades the average net is below 0, or the median entry penalty is above 10%.
- **Live:**
  - the wallet drops to 0.6 SOL or below,
  - 2 losing weeks in a row,
  - live results trail paper by more than 5 percentage points per trade over 30 trades,
  - any missed exit, duplicate buy or unexplained transaction (halt and investigate),
  - any top-up or ticket increase in the first 3 months, which breaks the rules,
  - a fixed end date, for example 3 months after going live, whatever the result.

---

## 7. If I were you

1. **Do not go live now. Build a replay first, not months of paper trading.**
   - Pull Orangie's on-chain trade history (as long as it exists) and simulate copies with 5, 15 and 60 s delays and realistic costs.
   - This takes a few hours and answers "does any edge survive the delay?" faster than 7-20 months of paper trading.
   - If the copy keeps less than half of the leader's return per trade, stop there.
2. **Narrow the scope.**
   - Drop Euris and every scalper.
   - Paper-trade only Orangie plus at most one slow wallet with few followers.
   - Ignore X and Reddit signals; they arrive too late.
3. **Harden before any live test:**
   - a fresh dedicated wallet,
   - dependencies pinned with hashes,
   - the risk caps from section 3,
   - closing token accounts after exit,
   - reconciling positions on startup and a heartbeat alert,
   - a tax log exported per trade,
   - a VPS, or keep the Mac awake.
4. **Write the rules down now:** no top-ups, no bigger tickets, a permanent stop at 0.6 SOL, and an end date. Then follow them.
5. **If the goal is money, a different business is better.**
   - Estimated 40-80 hours for build and monitoring. At the Czech minimum wage (CZK 134.40/h) that is CZK 5,400-10,750, which is 4-8× the bankroll.
   - Better uses of the same time:
     - an honest public write-up of the experiment ("I copy-traded a famous wallet with $62: the real numbers"),
     - paid clipping or short-form editing work,
     - freelance bot or tooling work.

     None of these puts capital at risk, and they can grow. The trading bot cannot, because any edge shrinks as size grows, and it depends on FOMO, the traders and free RPCs.
   - If you just want crypto exposure that is efficient for Czech tax, buying SOL and holding it for more than 3 years is the structurally favoured route. That is a statement of tax structure, not a recommendation to buy.
