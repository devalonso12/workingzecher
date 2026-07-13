"""Persistent bot state: balance, open position, trade history, stats.

Saved atomically to state.json so the bot survives restarts and crashes
without losing track of money or positions. All mutations go through a lock
because the trading engine (thread) and Telegram UI (asyncio) both read it.
"""
import json
import os
import tempfile
import threading
from copy import deepcopy
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(BASE_DIR, "state.json")

_DEFAULT = {
    "running": False,
    "paper_balance": None,          # set from config on first run
    "position": None,               # open position dict or None
    "trades": [],                   # closed trades, newest last
    "stats": {"wins": 0, "losses": 0, "total_pnl": 0.0},
    "daily": {"date": "", "losses": 0, "pnl": 0.0},
    "last_entry_candle": 0,         # candle ts we last evaluated an entry on
}


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class BotState:
    def __init__(self, path: str = STATE_PATH, starting_balance: float = 100.0):
        self._path = path
        self._lock = threading.RLock()
        self._data = deepcopy(_DEFAULT)
        self._load()
        if self._data.get("paper_balance") is None:
            self._data["paper_balance"] = float(starting_balance)
            self.save()

    # ---------------- persistence ----------------

    def _load(self):
        if not os.path.exists(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            base = deepcopy(_DEFAULT)
            base.update(loaded)
            self._data = base
        except (json.JSONDecodeError, OSError):
            # Corrupted state: preserve the evidence, start fresh
            try:
                os.replace(self._path, self._path + ".broken")
            except OSError:
                pass

    def save(self):
        with self._lock:
            snapshot = deepcopy(self._data)
        directory = os.path.dirname(self._path) or "."
        fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2)
            os.replace(tmp, self._path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    # ---------------- accessors ----------------

    def get(self, key, default=None):
        with self._lock:
            return deepcopy(self._data.get(key, default))

    def set(self, key, value, persist: bool = True):
        with self._lock:
            self._data[key] = value
        if persist:
            self.save()

    @property
    def running(self) -> bool:
        return bool(self.get("running"))

    @property
    def position(self):
        return self.get("position")

    @property
    def paper_balance(self) -> float:
        return float(self.get("paper_balance") or 0.0)

    # ---------------- trading mutations ----------------

    def open_position(self, position: dict):
        with self._lock:
            self._data["position"] = position
        self.save()

    def update_position(self, **fields):
        with self._lock:
            if self._data["position"] is not None:
                self._data["position"].update(fields)
        self.save()

    def close_position(self, trade: dict):
        """Record a finished trade and update stats."""
        with self._lock:
            self._data["position"] = None
            self._data["trades"].append(trade)
            # keep the file small: last 500 trades on disk
            self._data["trades"] = self._data["trades"][-500:]
            stats = self._data["stats"]
            if trade["pnl"] >= 0:
                stats["wins"] += 1
            else:
                stats["losses"] += 1
            stats["total_pnl"] = round(stats["total_pnl"] + trade["pnl"], 8)
            self._roll_daily_locked()
            self._data["daily"]["pnl"] = round(self._data["daily"]["pnl"] + trade["pnl"], 8)
            if trade["pnl"] < 0:
                self._data["daily"]["losses"] += 1
        self.save()

    def adjust_paper_balance(self, delta: float):
        with self._lock:
            self._data["paper_balance"] = round(self._data["paper_balance"] + delta, 8)
        self.save()

    # ---------------- daily loss guard ----------------

    def _roll_daily_locked(self):
        if self._data["daily"].get("date") != _today():
            self._data["daily"] = {"date": _today(), "losses": 0, "pnl": 0.0}

    def daily_losses_today(self) -> int:
        with self._lock:
            self._roll_daily_locked()
            return int(self._data["daily"]["losses"])

    # ---------------- reporting ----------------

    def stats(self) -> dict:
        s = self.get("stats")
        total = s["wins"] + s["losses"]
        s["total_trades"] = total
        s["win_rate"] = (100.0 * s["wins"] / total) if total else 0.0
        return s

    def recent_trades(self, n: int = 10):
        trades = self.get("trades") or []
        return trades[-n:]
