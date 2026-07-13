"""The autonomous trading engine.

Runs in its own thread, forever. Every tick it refreshes candles, manages the
open position (take-profit / stop-loss / momentum / time exits) and looks for
new entries. Every operation is wrapped in recovery logic: a network blip or
exchange outage backs off and retries — the loop itself can never die.
"""
import logging
import threading
import time
from datetime import datetime, timezone

from . import indicators
from .broker import BrokerError, MarketData, make_broker
from .state import BotState
from .strategy import Strategy, StrategyParams
from .utils import fmt_money, fmt_pct

log = logging.getLogger("zecher.engine")

MAX_BACKOFF = 300  # seconds


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class Engine(threading.Thread):
    def __init__(self, cfg: dict, state: BotState, notify=None):
        super().__init__(name="zecher-engine", daemon=True)
        self.cfg = cfg
        self.state = state
        self.notify = notify or (lambda text: None)
        self.strategy = Strategy(StrategyParams.from_dict(cfg.get("strategy", {})))
        self.market = MarketData(cfg)
        self._broker = None
        self._broker_mode = None
        self._stop_event = threading.Event()
        self._backoff = 0
        self._error_streak = 0
        self._daily_guard_notified = ""
        self.last_price = None
        self.last_tick = None

    # ---------------- controls (called from Telegram) ----------------

    def start_trading(self):
        self.state.set("running", True)
        log.info("Trading STARTED (%s mode)", self.cfg.get("mode"))

    def pause_trading(self):
        self.state.set("running", False)
        log.info("Trading PAUSED")

    def set_mode(self, mode: str):
        """Switch paper/live. Refuses while a position is open."""
        if self.state.position:
            raise BrokerError("Close the open position first (pause and wait for exit).")
        self.cfg["mode"] = mode
        self._broker = None  # rebuilt lazily with the new mode
        log.info("Mode switched to %s", mode)

    def broker(self):
        if self._broker is None or self._broker_mode != self.cfg.get("mode"):
            self._broker = make_broker(self.cfg, self.state)
            self._broker_mode = self.cfg.get("mode")
        return self._broker

    def stop(self):
        self._stop_event.set()

    # ---------------- main loop ----------------

    def run(self):
        log.info("Engine thread started")
        while not self._stop_event.is_set():
            try:
                if self._backoff:
                    time.sleep(min(self._backoff, MAX_BACKOFF))
                self.tick()
                if self._error_streak >= 3:
                    self.notify("✅ Connection recovered — bot is back to normal.")
                self._backoff = 0
                self._error_streak = 0
            except Exception as e:  # noqa: BLE001 - the loop must never die
                self._error_streak += 1
                self._backoff = min(max(self._backoff * 2, 10), MAX_BACKOFF)
                log.exception("Tick failed (streak %d): %s", self._error_streak, e)
                if self._error_streak == 3:
                    self.notify(
                        "⚠️ Having trouble reaching the exchange — retrying "
                        "automatically. Your funds and settings are safe."
                    )
            self._stop_event.wait(self.cfg.get("poll_seconds", 10))
        log.info("Engine thread stopped")

    # ---------------- one tick ----------------

    def tick(self):
        self.last_tick = time.time()
        position = self.state.position
        # Paused + no open trade: nothing to do. Paused WITH an open trade:
        # keep managing it (stop-loss/take-profit still apply) — we just
        # don't open new ones.
        if not self.state.running and not position:
            return
        timeframe = self.cfg["timeframe"]
        candles = self.market.candles(timeframe, limit=300)
        if not candles or len(candles) < 10:
            raise BrokerError("Exchange returned too little candle data.")
        closed = candles[:-1]  # last row is the still-forming candle
        current_price = float(candles[-1][4])
        self.last_price = current_price
        closes = [float(c[4]) for c in closed]

        if position:
            self._manage_position(position, closed, closes, current_price)
        elif self.state.running:
            self._look_for_entry(closed, closes, current_price)

    # ---------------- position management ----------------

    def _manage_position(self, position, closed, closes, current_price):
        last_ts = int(closed[-1][0])
        candles_held = position.get("candles_held", 0)
        if last_ts > position.get("last_seen_candle", position["entry_candle"]):
            candles_held += 1
            self.state.update_position(candles_held=candles_held, last_seen_candle=last_ts)

        rsi_vals = indicators.rsi(closes, self.strategy.p.rsi_period)
        decision = self.strategy.check_exit(
            entry_price=position["entry_price"],
            candles_held=candles_held,
            price_low=current_price,
            price_high=current_price,
            current_price=current_price,
            current_rsi=rsi_vals[-1],
        )
        if decision is None:
            return

        broker = self.broker()
        proceeds, fill, fee = broker.sell(position["qty"], current_price)
        pnl = proceeds - position["cost"]
        pnl_pct = 100.0 * pnl / position["cost"] if position["cost"] else 0.0
        trade = {
            "entry_time": position["entry_time"],
            "exit_time": _now_iso(),
            "entry_price": position["entry_price"],
            "exit_price": fill,
            "qty": position["qty"],
            "cost": position["cost"],
            "proceeds": proceeds,
            "pnl": round(pnl, 8),
            "pnl_pct": round(pnl_pct, 4),
            "reason": decision.reason,
            "mode": broker.mode,
        }
        self.state.close_position(trade)
        emoji = "✅" if pnl >= 0 else "🛑"
        labels = {
            "take-profit": "Take-profit hit",
            "stop-loss": "Stop-loss hit",
            "rsi-target": "Momentum target reached",
            "time-exit": "Time limit reached",
        }
        stats = self.state.stats()
        self.notify(
            f"{emoji} Trade closed — {labels.get(decision.reason, decision.reason)}\n"
            f"Sold {position['qty']:.4f} ZEC @ {fmt_money(fill)}\n"
            f"Profit: {fmt_money(pnl)} ({fmt_pct(pnl_pct)})\n"
            f"Record: {stats['wins']}W / {stats['losses']}L "
            f"({stats['win_rate']:.1f}% wins)"
        )
        log.info("Closed trade: %s", trade)

    # ---------------- entries ----------------

    def _look_for_entry(self, closed, closes, current_price):
        last_ts = int(closed[-1][0])
        if last_ts <= int(self.state.get("last_entry_candle") or 0):
            return  # already evaluated this candle
        self.state.set("last_entry_candle", last_ts, persist=False)

        max_daily = self.cfg["risk"]["max_daily_losses"]
        if self.state.daily_losses_today() >= max_daily:
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if self._daily_guard_notified != today:
                self._daily_guard_notified = today
                self.notify(
                    f"🛡️ Safety pause: {max_daily} losing trades today. "
                    "No new trades until tomorrow (UTC). Existing rules still apply."
                )
            return

        if not self.strategy.entry_signal(closes):
            return

        broker = self.broker()
        balance = broker.quote_balance()
        spend = balance * self.cfg["risk"]["position_pct"] / 100.0
        try:
            qty, fill, fee = broker.buy(current_price, spend)
        except BrokerError as e:
            log.warning("Entry skipped: %s", e)
            self.notify(f"⚠️ Wanted to buy the dip but couldn't: {e}")
            return
        cost = spend if broker.mode == "paper" else qty * fill + fee
        tp, sl = self.strategy.levels(fill)
        position = {
            "side": "long",
            "qty": qty,
            "entry_price": fill,
            "cost": cost,
            "entry_fee": fee,
            "entry_time": _now_iso(),
            "entry_candle": int(closed[-1][0]),
            "last_seen_candle": int(closed[-1][0]),
            "candles_held": 0,
            "tp": tp,
            "sl": sl,
            "mode": broker.mode,
        }
        self.state.open_position(position)
        self.notify(
            f"📈 Bought the dip! {qty:.4f} ZEC @ {fmt_money(fill)}\n"
            f"🎯 Target: {fmt_money(tp)}  |  🛑 Safety stop: {fmt_money(sl)}"
        )
        log.info("Opened position: %s", position)

    # ---------------- reporting ----------------

    def status_snapshot(self) -> dict:
        """Everything the Telegram UI needs, in one safe read."""
        position = self.state.position
        stats = self.state.stats()
        price = self.last_price
        equity = None
        balance = None
        mode = self.cfg.get("mode", "paper")
        if mode == "paper":
            balance = self.state.paper_balance
            equity = balance
            if position and price:
                equity = balance + position["qty"] * price
        unrealized_pct = None
        if position and price:
            unrealized_pct = 100.0 * (price - position["entry_price"]) / position["entry_price"]
        return {
            "running": self.state.running,
            "mode": mode,
            "exchange": self.market.active_exchange,
            "price": price,
            "balance": balance,
            "equity": equity,
            "position": position,
            "unrealized_pct": unrealized_pct,
            "stats": stats,
            "daily_losses": self.state.daily_losses_today(),
            "healthy": self._error_streak < 3,
        }
