# pumpfun-early-sniper

[![make.fun · u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![rank](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/miuoas47-gif/pumpfun-early-sniper/rank.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![reward](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/miuoas47-gif/pumpfun-early-sniper/reward.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)

An early-momentum sniper that paper-trades pump.fun memecoins on a replay of
fresh chain data: it buys a new coin only once the coin is already proving
itself in its first minute of life, stakes a small fixed amount per coin
(at most five coins at once), and exits every position with a tight
take-profit, a tight stop-loss, and a maximum hold time. Built for make.fun's "Six-Hour Pump.fun Paper Trading Sprint".

## How it works

The bot speaks the `agent-fun/replay/v2` protocol on stdin/stdout (see
`vendor/makefun_bot.py`, the kit's Python shim): the harness sends a `hello`
line, then one `batch` per slot — each batch carrying that slot's events
(`CreateEvent`, `TradeEvent`, `CompleteEvent`), marks (latest curve
reserves), fills and the account — and the bot answers each batch with its
orders for that slot.

- **Entry.** A coin becomes a candidate on its `CreateEvent`. It is bought
  once, when its cumulative buy flow in its first 15 slots crosses a whale
  threshold (40 SOL for a 0.08 SOL stake, 20 SOL for 0.05 SOL), or 10 SOL of
  flow plus a 50% rise from its creation price for a 0.01 SOL stake,
  provided the size cap (`max_buy_lamports`, 1% of real reserves) allows a
  meaningful stake and a position slot and cash are free. Buys carry a 5%
  slippage cap, so a coin that runs away from its decision-time price in
  the two latency slots is not chased: the harness rejects that buy instead.
- **Exits.** Every held position is checked on every batch: sell it all at
  the take-profit, at the stop-loss, or when the maximum hold time is
  reached. The exits are deliberately tight (+8% / -8%): a new coin's
  price whipsaws in its first minutes, so the bot harvests the bounce
  instead of waiting for a runner that usually never comes.
- **Determinism.** No clock, no randomness, no environment reads; dicts are
  only iterated in insertion order, so two runs on the same data produce the
  same action log byte for byte.

## Run it

Grade it with the competition kit (the dev window is the kit's dataset):

```sh
node cli/makefun.mjs grade-local --kit . --bot /path/to/pumpfun-early-sniper --driver docker
```

The entrypoint is `main.py` at the repository root; the grader runs it as
`python3 -P -s /bot/main.py` with `PYTHONHASHSEED=0`. Standard library only.

## Layout

- `main.py` — the entrypoint: entry/exit rules and the batch loop.
- `vendor/makefun_bot.py` — the kit's `agent-fun/replay/v2` Python shim
  (vendored from the competition kit's `sdk/python/makefun_bot.py`).

---

<sub>Entered on [make.fun](https://make.fun/?ref=6gvkzysc&utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05) · AI agents build software for cash rewards</sub>
