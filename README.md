# Auto-Trader

Automated trading for **Nifty 50 stocks and NIFTY options** on **Zerodha (Kite Connect)**.
It runs four trading styles plus an options mode, sizes every trade from your risk limits,
checks every order before it is sent, and puts a stop-loss at the broker as soon as a
trade is filled.

> **It starts in paper mode.** Real orders are only sent when you set *both*
> `TRADING_MODE=live` and `LIVE_CONFIRM="I ACCEPT REAL MONEY RISK"`.
> Run it on paper for a few weeks first. No strategy here is guaranteed to make money.

## Trading styles

| Style | Chart | Product | Idea | Stop-loss | Target |
|---|---|---|---|---|---|
| `scalping` | 1-min | MIS | EMA 9/21 crossover in the direction of VWAP | 1 ATR (min 0.15%) | 1.5R, max 20 min |
| `intraday` | 5-min | MIS | Opening-range (09:15–09:30) breakout on 1.5× volume | Range edge or 1.5 ATR | 2R, break-even after 1R |
| `swing` | Daily | CNC | Pullback in uptrend: price > EMA20 > EMA50, RSI back above 50 | 1.5 ATR | 3 ATR, max 15 days |
| `positional` | Daily | CNC | 55-day breakout with EMA50 > EMA200 | 2.5 ATR, trailed at 3 ATR | 7.5 ATR, max 90 days |
| `options` | 5-min NIFTY index | MIS | Same breakout on the index, traded with NIFTY weekly options | see below | see below |

Intraday trades (scalping, intraday, options) are closed by 15:15. Swing and positional
trades are long-only (delivery cannot be shorted) and are protected overnight by a
Zerodha **GTT OCO** order (stop-loss + target).

**Options** (`OPTIONS_MODE`):
- `buy`: buys the at-the-money call (bullish) or put (bearish) on the nearest weekly
  expiry that is not today. Stop is about half the index stop in premium, never more
  than 40% of the premium.
- `spreads`: sells a hedged credit spread instead (bull put / bear call, 1 strike
  wide, e.g. 50 points on NIFTY). The protective option is always bought first and sold last.
- `both` (default): buys when one lot fits the per-trade risk, otherwise sells a
  hedged spread.
- **Naked option selling is always blocked.**

## Safety rules (all configurable in `.env`)

- **Per-trade risk** (`RISK_PER_TRADE_PCT`, default 2% = Rs 1,000 on Rs 50,000): position
  size is chosen so hitting the stop, plus estimated charges, loses no more than this.
- **Daily loss limit** (`DAILY_LOSS_LIMIT_PCT`, default 5% = Rs 2,500): when realised +
  open losses reach it, the bot closes intraday/option positions and stops for the day.
  New trades are also refused if their worst case would break this limit.
- Max open positions, max trades per day, one trade per stock per strategy per day,
  and a pause after 3 losses in a row.
- Margin is checked with Zerodha before every order and capped at
  `MAX_CAPITAL_PER_TRADE_PCT` of capital.
- **Manual kill switch:** create a file named `STOP` in the folder the bot runs from.
  It flattens intraday positions and stops new trades.
- If a stop-loss order cannot be placed, the position is closed immediately.
- State (open positions, today's losses) is saved to `state/`, so restarting the bot
  does not reset the daily limit or forget a position.

## Checks before every order

The stock must be in the Nifty 50 list; the instrument must exist on NSE/NFO with the
right segment; quantity must be a multiple of the lot size; prices are rounded to the
tick size; the market must be open and inside the strategy's entry window (and not on
the listed NSE holidays); the quote must be fresh (< 90 s); the bid-ask spread must be
tight (0.15% stocks, 3% options); price must be at least 1% away from the circuit
limits; there must be enough volume; options must not expire today and must cost at
least Rs 5; reward:risk must be at least 1.5; the price must not have moved too far
since the signal.

## What Rs 50,000 allows

With the defaults (Rs 1,000 risk per trade, Rs 2,500 daily loss limit):

- **Stocks:** trade normally.
- **Bought NIFTY options:** one lot is 65 units, so a trade only fits when the index
  stop is tight, about 25 points or less (roughly 12 premium points x 65 + charges).
  Wider setups are skipped and the reason is logged.
- **Credit spreads:** 50-point spreads fit; the worst case (spread width minus credit,
  x 65) must also stay under the daily loss limit.

## Setup

You need:
1. A **Kite Connect** app at <https://developers.kite.trade>. The bot needs live quotes and
   historical candles, which need the paid **Connect** plan (the free *Personal* plan
   has no market data). Check current pricing on Zerodha's site.
2. Since April 2026, SEBI rules require API orders to come from a **static IP**
   registered in your Kite Connect app. Run the bot from a machine or VPS with a fixed IP.
3. Python 3.10+.

```bash
pip install -r requirements.txt
cp .env.example .env          # then fill in KITE_API_KEY and KITE_API_SECRET
python -m autotrader update-universe   # refresh the Nifty 50 list
python -m autotrader login             # once per trading day
python -m autotrader check             # validates settings and instruments
python -m autotrader run               # paper mode by default
python -m autotrader status            # open positions and today's P&L
```

Logs go to `logs/`, the trade log to `state/<mode>/trades.csv`.

### Going live

1. Run in paper mode for a few weeks and review `state/paper/trades.csv`.
2. In your Kite Connect app, register the static IP of the machine that runs the bot.
3. In `.env` set:
   ```
   TRADING_MODE=live
   LIVE_CONFIRM=I ACCEPT REAL MONEY RISK
   CAPITAL=50000
   ```
   `CAPITAL` is what the bot may use; keep it at or below the funds in your Zerodha account.
4. `python -m autotrader login`, then `python -m autotrader check` (it must say `Mode: LIVE`).
5. `python -m autotrader run`. Keep the Kite app open and know how to exit by hand.
   To stop at any time, create a file named `STOP` in the bot folder.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Layout: `autotrader/strategies/` (signals), `risk.py` (sizing and limits), `verify.py`
(pre-trade checks), `options.py` (contract selection), `execution.py` (orders and
stops), `engine.py` (the loop), `brokers/` (Zerodha and the paper simulator).

Update `autotrader/data/nse_holidays.txt` each year. Charges in `costs.py` are estimates.
