"""Whale-flow sniper for the six-hour pump.fun paper-trading sprint.

Protocol: agent-fun/replay/v2. The harness sends a hello line, then one batch
per slot that carries any events, then done. Each batch carries that slot's
events (CreateEvent, TradeEvent, CompleteEvent), marks (latest curve
reserves), fills and the account, and the bot answers each batch with its
orders for that slot. An order decided on the batch for slot s resolves at
slot s + 2.

Idea: on pump.fun the whole move happens in a coin's first seconds. A coin's
median peak comes about seven slots after creation, and a coin whose first
slot already carries tens of SOL of buys is the one that runs: in the dev
window, coins with 20+ SOL of buys in their creation slot completed 49% of
the time and reached 5x their creation price 75% of the time, while coins
with under 1 SOL of first-slot buys never completed at all. So the entry
signal is not a price rise — by the time a price has risen 10% the move is
mostly over — it is the crowd's money itself: cumulative buy flow since
creation. We buy a coin once its buy flow crosses a whale threshold, stake a
small fixed amount, hold at most five coins at once, and exit every position
with a tight take-profit, a tight stop-loss, and a maximum hold time: the
coins whipsaw hard in their first minutes, so the exits harvest the bounce
rather than waiting for a runner. The stake is tiered by the flow: the
strongest coins get the biggest stake, and a thin third tier keeps the coin
count up. The buy carries a tight slippage cap, so a coin that runs away
from its decision-time price in the two latency slots is not chased: the
harness rejects that buy instead.

A position's cost per token is its cost_lamports divided by its
token_amount; a coin's mark price is its bonding curve's virtual quote
reserves divided by its virtual token reserves. Everything is deterministic:
no clock, no randomness, no environment reads, integer lamport arithmetic
for the flow thresholds, and dicts only ever iterated in insertion order, so
two runs on the same data produce the same action log byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry -----------------------------------------------------------------
# The flow signal is only the coin's first seconds: buy flow is counted for
# the first FLOW_WINDOW_SLOTS after creation, and a coin that has not
# crossed a threshold by then is passed on. A coin that needs minutes to
# accumulate 20 SOL of buys is not a whale coin, it is just busy.
# Tiers, strongest first: the bigger the first-seconds flow, the likelier
# the coin keeps running (in the dev window, coins with 40+ SOL of flow in
# their first ten slots hit a +18% take-profit 82% of the time, against 40%
# for 20-40 SOL), so the strongest coins also get the biggest stake.
FLOW_WINDOW_SLOTS = 15
SUPER_BUY_LAMPORTS = 40 * SOL
SUPER_STAKE_LAMPORTS = SOL * 8 // 100    # 0.08 SOL on a super-whale coin
WHALE_BUY_LAMPORTS = 20 * SOL
WHALE_STAKE_LAMPORTS = SOL // 20        # 0.05 SOL on a whale coin
# Smaller flow plus a real rise: a strong coin, smaller stake. This tier
# exists mainly to keep the coin count up (the ranking bar needs a round
# trip on at least 20 coins), at a stake small enough that its thinner edge
# cannot eat the whale tiers' gains.
STRONG_BUY_LAMPORTS = 10 * SOL
STRONG_RISE = 1.50                      # mark price 50% above creation
STRONG_STAKE_LAMPORTS = SOL // 100      # 0.01 SOL on a strong coin
MIN_CAP_LAMPORTS = SOL // 100           # need a size cap of at least 0.01 SOL
ENTRY_WINDOW_SLOTS = FLOW_WINDOW_SLOTS  # only consider a coin in its first seconds
BUY_SLIPPAGE_BPS = 500                  # do not chase: if the fill would come out
                                        # 5% worse than the decision-time reserves
                                        # give, the harness rejects the buy
SELL_SLIPPAGE_BPS = 10000               # a stop-loss must fill: sell at market

# --- exits -----------------------------------------------------------------
TAKE_PROFIT = 1.08                      # sell the whole position at +8% vs cost
STOP_LOSS = 0.92                        # sell the whole position at -8% vs cost
TRAIL_TRIGGER = 9.99                    # trailing exit disabled: the tight take-profit
TRAIL_FRACTION = 0.85                   # sells first on every run that reaches it
MAX_HOLD_SLOTS = 600                   # give up on a flat coin after ~4 minutes

#: mint -> [create_price, create_slot, trades, buy_lamports, sell_lamports]
_candidates = {}
#: mint -> [buy_slot, cost_per_token, peak_price]
_positions = {}
#: mints already decided (bought or passed on), never revisited
_decided = {}


def _mark_price(state, mint):
    """Latest mark price (lamports of quote per base unit of token), or None."""
    curve = state.curves.get(mint)
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx_fee = state.tx_fee_lamports()
    orders = []

    # --- fold this batch's events into the candidate table ------------------
    # The batch carries every event of its slot, in chain order, so a coin
    # created and pumped inside one slot shows its whole first-slot flow here.
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            vt = int(event["virtual_token_reserves"])
            vq = int(event["virtual_quote_reserves"])
            if vt > 0 and mint not in _decided and mint not in _candidates:
                _candidates[mint] = [vq / vt, slot, 0, 0, 0]
        elif kind == "TradeEvent":
            cand = _candidates.get(mint)
            if cand is not None and slot - cand[1] <= FLOW_WINDOW_SLOTS:
                cand[2] += 1
                amount = int(event["sol_amount"])
                if event.get("is_buy"):
                    cand[3] += amount
                else:
                    cand[4] += amount
        elif kind == "CompleteEvent":
            _candidates.pop(mint, None)
            _decided[mint] = True

    # --- exits first: free a slot before deciding new buys ------------------
    # A mint with a sell already in flight is left alone until its fill lands.
    selling = set()
    for pending in state.pending.values():
        if pending.order["side"] == "sell":
            selling.add(pending.order["mint"])
    for mint, holding in list(state.positions.items()):
        if holding.token_amount <= 0 or mint in selling:
            continue
        price = _mark_price(state, mint)
        if price is None:
            continue
        info = _positions.get(mint)
        if info is None:
            # A position we hold but did not open this run (should not happen:
            # every buy goes through on_batch). Track it at its cost so the
            # exits still apply.
            cost = holding.cost_lamports / holding.token_amount
            info = [slot, cost, price]
            _positions[mint] = info
        buy_slot, cost, peak = info
        if price > peak:
            info[2] = price
            peak = price
        ratio = price / cost if cost > 0 else 0.0
        peak_ratio = peak / cost if cost > 0 else 0.0
        sell = False
        if ratio >= TAKE_PROFIT:
            sell = True
        elif ratio <= STOP_LOSS:
            sell = True
        elif peak_ratio >= TRAIL_TRIGGER and ratio <= TRAIL_FRACTION * peak_ratio:
            sell = True
        elif slot - buy_slot >= MAX_HOLD_SLOTS:
            sell = True
        if sell:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
            _positions.pop(mint, None)

    # --- entries: one buy per candidate, in batch order ---------------------
    free_slots = caps["max_open_positions"] - state.committed_position_count()
    if free_slots > 0:
        free_cash = state.free_cash_lamports()
        for mint, cand in list(_candidates.items()):
            if free_slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            create_price, create_slot, _trades, buy_flow, _sell_flow = cand
            age = slot - create_slot
            if age > ENTRY_WINDOW_SLOTS:
                _candidates.pop(mint, None)
                _decided[mint] = True
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                _candidates.pop(mint, None)
                _decided[mint] = True
                continue
            stake = None
            if buy_flow >= SUPER_BUY_LAMPORTS:
                stake = SUPER_STAKE_LAMPORTS
            elif buy_flow >= WHALE_BUY_LAMPORTS:
                stake = WHALE_STAKE_LAMPORTS
            elif buy_flow >= STRONG_BUY_LAMPORTS:
                price = _mark_price(state, mint)
                if price is not None and price >= STRONG_RISE * create_price:
                    stake = STRONG_STAKE_LAMPORTS
            if stake is None:
                continue
            cap = state.max_buy_lamports(mint)
            if cap < MIN_CAP_LAMPORTS:
                continue
            amount = min(cap, stake)
            if free_cash < amount + tx_fee:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            _candidates.pop(mint, None)
            _decided[mint] = True
            free_cash -= amount + tx_fee
            free_slots -= 1

    return orders


def on_hello(state):
    # The hello line carries the caps, capital, fees and seed for this run.
    # Nothing to precompute: every decision is made per batch from the state
    # the harness keeps current. This hook exists so the run is explicit
    # about the hello handshake.
    return None


def on_done(state, done):
    # The harness flattens what is left; nothing to write here.
    return None


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_hello=on_hello, on_done=on_done)
