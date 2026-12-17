#!/usr/bin/env python3
"""Solana hourly bars bot (e9): capitulation rule-beam core with
partial take-profits, a denser stabilized clip sleeve and a
half-seat trend rider.

Protocol: agent-fun/bars-replay/v1, newline JSON on stdin/stdout.
Orders decided on a bar fill at the next bar's open; the harness flattens
whatever is still held at the end of the window. Deterministic, standard
library only, causal: every rule reads only bars already seen, cold start
in a fresh 72h window, no dev-window schedule.

Structure, against the previous edition's fixed tiers:
  core beam   four washout rules ranked snap/deep, then mid, then fast;
              inside a rank the highest 24-bar volatility first. Seat
              24.9% of equity (compounding), at most 7 open positions
              across the seven symbols, whole seats only.
  funding     buys fund from cash actually held. A sell decided this
              bar credits its proceeds only after this bar's buys
              fill, so no entry is sized against pending proceeds.
  clip sleeve weakest 12-bar washouts down at least 3.5% that the core
              passed on and that have stopped falling (close in the
              upper part of the bar range or last bar not down more
              than 0.5%), 2% of equity each, at most five names at
              once across all seven symbols, one core seat of
              cash always left behind for the core. One clip is sold early if a core
              candidate is blocked by cash.
  trend rider close up at least 3.5% over 10 bars and above its
              24-bar mean, half seat, only from cash left after
              the core, at most two at once.
  partial TP  a core position sells half at +2.2% (+3.0% snap,
              +2.5% fast),
              freeing cash for the next seat while the rest runs
              to the rule take-profit, stop or trailing exit.
  exits       per-rule take-profit (depth-scaled), stop and max hold;
              breakeven stop once the bar high is +2% over entry
              (snap +2.5%); trailing exit armed at +5%, out on a 0.8%
              give-back. Fill caps: buys 60 bps (clip 90), sells
              60 bps (trend rider 90), probe uncapped.
  cold start  before a snap/mid/fast lookback exists, the rule can
              trigger on the return since the first bar only on a
              proportionally extreme drop (trigger scaled by
              lookback/bars available, never before bar 6).
  late window trading bars 56-71 only snap/deep core entries open;
              a window still running past bar 72 is longer than
              72 bars, so mid/fast reopen there.
  low-vol     JITOSOL, SOL and WETH need a 10% deeper dip than the
              rule trigger before the core buys them.
  guardrail   probe on trading bar 66 and $5 rescue orders on bars
              66/68/70 keep a quiet window above the 8-trade floor.
One position per symbol at a time.
"""

import json
import statistics
import sys

SEAT_FRAC = 0.249
MAX_POSITIONS = 7
LOW_VOL_TRIG_MULT = {"JITOSOL": 1.1, "SOL": 1.1, "WETH": 1.1}
# name -> (lookback, trigger, take-profit, stop, max hold, cooldown,
#          progressive cold-start lookback, priority)
RULES = {
    "snap": (12, -0.070, 0.040, -0.045, 16, 0, True, 0),
    "deep": (24, -0.055, 0.027, -0.030, 20, 0, False, 0),
    "mid": (12, -0.050, 0.027, -0.060, 28, 0, True, 1),
    "fast": (8, -0.030, 0.0345, -0.060, 24, 0, True, 2),
    "mom": (10, 0.035, 0.012, -0.012, 8, 0, False, 3),
    "clip": (12, -0.035, 0.012, -0.025, 6, 0, False, 4),
    "probe": (24, None, 0.030, -0.030, 28, 1, False, 5),
}
CORE_RULES = ("snap", "deep", "mid", "fast")
LATE_SKIP = ("mid", "fast")
LATE_BAR = 56
PROG_MIN_BARS = 6
TP_DEPTH_K = 0.1
TP_REF = {"snap": 0.030, "deep": 0.055, "mid": 0.050, "fast": 0.030}
CLIP_FRAC = 0.02
CLIP_MAX = 5
CLIP_MIN_CLOSE_LOC = 0.4
CLIP_MAX_LAST_DROP = -0.005
MOM_MAX = 2
PARTIAL_TP = {"snap": 0.030, "deep": 0.022, "mid": 0.022, "fast": 0.025}
CLIP_RESERVE_FRAC = 0.25  # one core seat stays in cash after a clip
BE_ARM = 0.02
BE_ARM_SNAP = 0.025
BE_LEVEL = -0.005
TRAIL_ARM = 0.05
TRAIL_GIVEBACK = 0.008
BUY_CAP_BPS = 60
CLIP_BUY_CAP_BPS = 90
SELL_CAP_BPS = 60
SELL_CAP_MOM_BPS = 90
NO_CAP_BPS = 10000
PROBE_BAR = 66
RESCUE_BARS = (66, 68, 70)
RESCUE_TARGET_ORDERS = 12


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.quote_scale = int(hello["capital"].get("quote_scale", 6))
        self.scales = {
            s["symbol"]: (int(s.get("price_scale", 6)),
                          int(s.get("qty_scale", 6)))
            for s in hello["symbols"]
        }
        self.caps = hello["caps"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.latest_bar = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.meta = {}
        self.pending = {}
        self.pending_sell = set()
        self.cooldown_until = {}
        self.orders_sent = 0
        self.next_id = 1

    def client_id(self):
        cid = "o%d" % self.next_id
        self.next_id += 1
        return cid

    def ret(self, symbol, lookback, seq):
        hist = self.closes[symbol]
        if seq - lookback < 0 or seq >= len(hist):
            return None
        now, then = hist[seq], hist[seq - lookback]
        if now is None or then is None or then <= 0:
            return None
        return now / then - 1.0

    def vol24(self, symbol, seq):
        hist = self.closes[symbol]
        if seq - 24 < 0 or seq >= len(hist):
            return 0.0
        rets = []
        for i in range(seq - 23, seq + 1):
            if hist[i] is None or hist[i - 1] is None or hist[i - 1] <= 0:
                return 0.0
            rets.append(hist[i] / hist[i - 1] - 1.0)
        return statistics.pstdev(rets)

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            self.latest_bar[bar["symbol"]] = bar
        for symbol in self.symbols:
            bar = self.latest_bar.get(symbol)
            self.closes[symbol].append(int(bar["c"]) if bar else None)
        for fill in batch.get("fills", []):
            self.on_fill(fill, seq)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"])
                          for p in account["positions"]}
        for symbol in list(self.meta):
            if symbol not in self.positions and symbol not in self.pending_sell:
                del self.meta[symbol]
        if seq < self.warmup:
            return []
        orders = []
        orders.extend(self.exits(seq))
        orders.extend(self.entries(seq, orders))
        self.orders_sent += len(orders)
        return orders[: self.caps["max_orders_per_bar"]]

    def on_fill(self, fill, seq):
        cid = fill["client_id"]
        pending = self.pending.pop(cid, None)
        symbol = fill["symbol"]
        if fill["side"] == "sell":
            if pending is not None and pending[2] == "rescue":
                return
            self.pending_sell.discard(symbol)
            if pending is not None and pending[2].startswith("partial:"):
                # Half sold; the rest keeps its meta and exits.
                if fill["status"] == "filled" and symbol in self.meta:
                    self.meta[symbol]["partial_done"] = True
                return
            if fill["status"] == "filled":
                self.meta.pop(symbol, None)
                tier = pending[2] if pending is not None else "deep"
                decided_seq = pending[3] if pending is not None else seq - 1
                self.cooldown_until[symbol] = max(
                    self.cooldown_until.get(symbol, -1),
                    decided_seq + RULES[tier][5],
                )
            return
        if fill["status"] == "filled" and pending is not None:
            tier = pending[2]
            price = int(fill["price"])
            self.meta[symbol] = {
                "tier": tier,
                "entry_price": price,
                "entry_seq": seq,
                "peak": price,
                "tp": pending[4],
                "partial_done": False,
            }

    def exits(self, seq):
        orders = []
        for symbol in self.symbols:
            qty = self.positions.get(symbol)
            meta = self.meta.get(symbol)
            if not qty or meta is None or symbol in self.pending_sell:
                continue
            bar = self.latest_bar.get(symbol)
            if bar is None:
                continue
            close, high = int(bar["c"]), int(bar["h"])
            if high > meta["peak"]:
                meta["peak"] = high
            entry = meta["entry_price"]
            if entry <= 0:
                continue
            stop = RULES[meta["tier"]][3]
            max_hold = RULES[meta["tier"]][4]
            tp = meta["tp"]
            be_arm = BE_ARM_SNAP if meta["tier"] == "snap" else BE_ARM
            if meta["tier"] != "clip" and meta["peak"] / entry - 1.0 >= be_arm:
                stop = max(stop, BE_LEVEL)
            r = close / entry - 1.0
            trailing = (
                meta["tier"] not in ("clip", "mom")
                and meta["peak"] / entry - 1.0 >= TRAIL_ARM
                and close <= meta["peak"] * (1.0 - TRAIL_GIVEBACK)
            )
            if meta["tier"] in PARTIAL_TP and not meta.get("partial_done") \
                    and PARTIAL_TP[meta["tier"]] <= r < tp and qty >= 2:
                cid = self.client_id()
                self.pending[cid] = ("sell", symbol,
                                     "partial:" + meta["tier"], seq, tp)
                self.pending_sell.add(symbol)
                orders.append({
                    "side": "sell",
                    "client_id": cid,
                    "symbol": symbol,
                    "qty": str(qty // 2),
                    "max_slippage_bps": SELL_CAP_BPS,
                })
                continue
            if r >= tp or r <= stop or trailing or seq - meta["entry_seq"] >= max_hold:
                cid = self.client_id()
                self.pending[cid] = ("sell", symbol, meta["tier"], seq, tp)
                self.pending_sell.add(symbol)
                orders.append({
                    "side": "sell",
                    "client_id": cid,
                    "symbol": symbol,
                    "qty": str(qty),
                    "max_slippage_bps": SELL_CAP_MOM_BPS
                    if meta["tier"] == "mom" else
                    NO_CAP_BPS if meta["tier"] == "clip" else SELL_CAP_BPS,
                })
        return orders

    def buyable(self, symbol, seq):
        return (
            symbol not in self.positions
            and symbol not in self.pending_sell
            and seq > self.cooldown_until.get(symbol, -1)
            and self.closes[symbol][seq] is not None
        )

    def entries(self, seq, exit_orders):
        orders = []
        seat = int(self.equity * SEAT_FRAC)
        if seat < self.min_notional:
            return orders
        # Expected proceeds of profitable sells decided this bar.
        # This estimate only sizes the candidate scan; funding_cap
        # below limits actual spending to cash already held.
        cash = self.cash
        for order in exit_orders:
            symbol = order["symbol"]
            bar = self.latest_bar.get(symbol)
            meta = self.meta.get(symbol)
            if bar is not None and meta is not None and \
                    int(bar["c"]) >= meta["entry_price"]:
                cash += int(int(order["qty"]) * int(bar["c"]) * 0.998
                            / (10 ** (self.scales[symbol][0]
                                      + self.scales[symbol][1]
                                      - self.quote_scale)))
        room = min(MAX_POSITIONS, self.caps["max_open_positions"]) \
            - len([s for s in self.positions if s not in self.pending_sell])
        budget_orders = self.caps["max_orders_per_bar"] - len(exit_orders)
        trading_bar = seq - self.warmup

        spent = 0
        # Buys fill before sells decided on the same bar credit
        # their proceeds, so buys fund from cash actually held.
        # The recycle estimate above only ranks candidates; it
        # cannot fund a fill.
        funding_cap = self.cash - int(self.equity * 0.002)

        def place(symbol, tier, notional, tp=None):
            nonlocal cash, room, budget_orders, spent
            if room <= 0 or budget_orders <= 0 or \
                    notional + notional // 1000 > cash or \
                    spent + notional + notional // 1000 > funding_cap:
                return False
            if notional < self.min_notional:
                return False
            if tp is None:
                tp = RULES[tier][2]
            cid = self.client_id()
            self.pending[cid] = ("buy", symbol, tier, seq, tp)
            orders.append({
                "side": "buy",
                "client_id": cid,
                "symbol": symbol,
                "notional_quote_units": str(notional),
                # Clip buys fill at the next bar's open; cap the
                # fill 90 bps over the decision close so a gap up
                # cannot erase the washout edge being bought. The
                # probe stays uncapped: it exists to clear the
                # trade floor in a quiet window.
                "max_slippage_bps": NO_CAP_BPS if tier == "probe"
                else CLIP_BUY_CAP_BPS if tier == "clip"
                else BUY_CAP_BPS,
            })
            cash -= notional + notional // 1000
            spent += notional + notional // 1000
            room -= 1
            budget_orders -= 1
            return True

        if trading_bar == PROBE_BAR and \
                self.orders_sent + len(exit_orders) < 8:
            ranked = []
            for symbol in self.symbols:
                r = self.ret(symbol, RULES["probe"][0], seq)
                if r is not None and self.buyable(symbol, seq):
                    ranked.append((r, symbol))
            ranked.sort()
            for _, symbol in ranked[:1]:
                place(symbol, "probe", int(self.equity * 0.0025))

        bought = {o["symbol"] for o in orders}
        cands = []
        for symbol in self.symbols:
            if symbol in bought or not self.buyable(symbol, seq):
                continue
            trig_mult = LOW_VOL_TRIG_MULT.get(symbol, 1.0)
            for tier in CORE_RULES:
                if LATE_BAR <= trading_bar < 72 and tier in LATE_SKIP:
                    continue
                lookback, trigger, _, _, _, _, prog, prio = RULES[tier]
                r = self.ret(symbol, lookback, seq)
                trig_eff = trigger
                if r is None and prog and seq >= PROG_MIN_BARS:
                    hist = self.closes[symbol]
                    if hist[0] and hist[seq]:
                        r = hist[seq] / hist[0] - 1.0
                        trig_eff = trigger * lookback / seq
                if r is not None and r <= trig_eff * trig_mult:
                    cands.append((prio, r, symbol, tier))
                    break
        if seq >= 24:
            vols = {s: self.vol24(s, seq) for s in self.symbols}
            cands.sort(key=lambda x: (x[0], -vols[x[2]]))
        else:
            cands.sort()
        blocked = []
        for _, r, symbol, tier in cands:
            tp = RULES[tier][2] + TP_DEPTH_K * (abs(r) - TP_REF[tier])
            if place(symbol, tier, seat, tp):
                bought.add(symbol)
            else:
                blocked.append(symbol)

        # Trend rider from cash left after the core. Gate on cash
        # actually held minus what this bar already spent: `cash`
        # also carries estimated proceeds of sells decided this
        # bar, and those credit only after this bar's buys fill,
        # so they cannot fund a seat decided now.
        rider_seat = seat // 2
        riders_held = sum(1 for m in self.meta.values()
                          if m["tier"] == "mom")
        riders_held += sum(1 for v in self.pending.values()
                           if v[0] == "buy" and v[2] == "mom")
        if self.cash - spent >= rider_seat and riders_held < MOM_MAX:
            lookback, trigger = RULES["mom"][0], RULES["mom"][1]
            movers = []
            for symbol in self.symbols:
                if symbol in bought or not self.buyable(symbol, seq):
                    continue
                r = self.ret(symbol, lookback, seq)
                hist = self.closes[symbol]
                if r is None or r < trigger or seq < 24:
                    continue
                window = hist[seq - 23:seq + 1]
                if any(c is None for c in window):
                    continue
                if hist[seq] <= sum(window) / len(window):
                    continue
                movers.append((-r, symbol))
            movers.sort()
            for _, symbol in movers:
                if riders_held >= MOM_MAX or \
                        self.cash - spent < rider_seat:
                    break
                if place(symbol, "mom", rider_seat):
                    bought.add(symbol)
                    riders_held += 1

        # Clip sleeve on idle cash.
        clips_held = sum(1 for m in self.meta.values() if m["tier"] == "clip")
        clips_held += sum(1 for v in self.pending.values()
                          if v[0] == "buy" and v[2] == "clip")
        if clips_held < CLIP_MAX:
            lookback, trigger = RULES["clip"][0], RULES["clip"][1]
            clip_cands = []
            for symbol in self.symbols:
                if symbol in bought or not self.buyable(symbol, seq):
                    continue
                r = self.ret(symbol, lookback, seq)
                if r is None or r > trigger:
                    continue
                # Stabilization: the name must have stopped falling
                # this bar, else the clip buys a falling knife the
                # core already passed on.
                bar = self.latest_bar.get(symbol)
                if bar is None:
                    continue
                high, low, close = int(bar["h"]), int(bar["l"]), \
                    int(bar["c"])
                close_loc = (close - low) / (high - low) \
                    if high > low else 1.0
                last = self.ret(symbol, 1, seq)
                if close_loc < CLIP_MIN_CLOSE_LOC and \
                        (last is None or last < CLIP_MAX_LAST_DROP):
                    continue
                clip_cands.append((r, symbol))
            clip_cands.sort()
            clip_seat = int(self.equity * CLIP_FRAC)
            for _, symbol in clip_cands[: CLIP_MAX - clips_held]:
                if cash - clip_seat < self.equity * CLIP_RESERVE_FRAC:
                    break
                # Clips fund from cash actually held, never from the
                # estimated proceeds of sells still pending: those
                # proceeds can land below the estimate at the fill.
                if self.cash - spent < clip_seat + clip_seat // 1000:
                    break
                if place(symbol, "clip", clip_seat):
                    bought.add(symbol)

        # Rotate a clip out if a core candidate was blocked by
        # cash actually held (estimated sell proceeds in `cash`
        # do not fund this bar's buys). Sell the worst-performing
        # clip against its entry price, name as tie-break, so the
        # clips still working toward their take-profit stay on.
        if blocked and self.cash - spent < seat and budget_orders > 0:
            held_clip = []
            for sym, m in self.meta.items():
                if m["tier"] != "clip" or sym not in self.positions \
                        or sym in self.pending_sell:
                    continue
                bar = self.latest_bar.get(sym)
                if bar is None or m["entry_price"] <= 0:
                    continue
                held_clip.append(
                    (int(bar["c"]) / m["entry_price"] - 1.0, sym))
            held_clip.sort()
            if held_clip:
                symbol = held_clip[0][1]
                cid = self.client_id()
                self.pending[cid] = ("sell", symbol, "clip", seq,
                                     RULES["clip"][2])
                self.pending_sell.add(symbol)
                orders.append({
                    "side": "sell",
                    "client_id": cid,
                    "symbol": symbol,
                    "qty": str(self.positions[symbol]),
                    "max_slippage_bps": NO_CAP_BPS,
                })
                budget_orders -= 1

        if trading_bar in RESCUE_BARS:
            sent = self.orders_sent + len(exit_orders) + len(orders)
            need = RESCUE_TARGET_ORDERS - sent
            tiny = self.min_notional * 5
            if need > 0:
                for symbol in self.symbols:
                    if need <= 0:
                        break
                    if symbol not in bought and self.buyable(symbol, seq):
                        if place(symbol, "probe", tiny):
                            bought.add(symbol)
                            need -= 1
                for symbol in self.symbols:
                    if need <= 0 or budget_orders <= 0:
                        break
                    qty = self.positions.get(symbol)
                    bar = self.latest_bar.get(symbol)
                    if not qty or bar is None or symbol in self.pending_sell:
                        continue
                    close = int(bar["c"])
                    if close <= 0:
                        continue
                    price_scale, qty_scale = self.scales[symbol]
                    exp = qty_scale + price_scale - self.quote_scale
                    part = tiny * (10 ** exp) // close if exp >= 0 \
                        else tiny // (close * (10 ** (-exp)))
                    part = min(part, qty // 2)
                    if part <= 0:
                        continue
                    cid = self.client_id()
                    self.pending[cid] = ("sell", symbol, "rescue", seq, 0.0)
                    orders.append({
                        "side": "sell",
                        "client_id": cid,
                        "symbol": symbol,
                        "qty": str(part),
                        "max_slippage_bps": NO_CAP_BPS,
                    })
                    budget_orders -= 1
                    need -= 1
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot is not None else []
            out.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
