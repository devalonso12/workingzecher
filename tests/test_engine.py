"""Engine tests with a fake market: prove entries, exits, the daily-loss
guard, and crash recovery work end to end without touching the network."""
import pytest

from zecher.engine import Engine
from zecher.state import BotState

TF_MS = 5 * 60 * 1000


class FakeMarket:
    """Stands in for MarketData; serves scripted candles."""

    def __init__(self, closes):
        self.set_closes(closes)
        self.active_exchange = "fake"

    def set_closes(self, closes):
        self._rows = [
            [i * TF_MS, c, c * 1.001, c * 0.999, c, 10.0]
            for i, c in enumerate(closes)
        ]

    def candles(self, timeframe, limit=300):
        return self._rows[-limit:]

    def price(self):
        return self._rows[-1][4]


def dip_closes(n=60, dip_len=8, step=1.5, base=100.0):
    closes = [base + (0.2 if i % 2 == 0 else -0.2) for i in range(n - dip_len)]
    price = base
    for _ in range(dip_len):
        price -= step
        closes.append(price)
    return closes


@pytest.fixture
def cfg():
    return {
        "mode": "paper",
        "symbol": "ZEC/USDT",
        "timeframe": "5m",
        "poll_seconds": 1,
        "exchange": "binance",
        "exchange_fallbacks": [],
        "symbol_overrides": {},
        "paper_starting_balance": 100.0,
        "fee_pct": 0.1,
        "slippage_pct": 0.05,
        "notifications": True,
        "strategy": {"rsi_period": 14, "rsi_buy_below": 30.0, "bb_period": 20,
                     "bb_std": 2.0, "require_bb": True, "take_profit_pct": 1.0,
                     "stop_loss_pct": 4.0, "rsi_exit_above": 60.0,
                     "max_hold_candles": 48, "require_uptrend": False},
        "risk": {"position_pct": 90.0, "max_daily_losses": 3, "min_notional_usd": 10.0},
    }


def make_engine(cfg, tmp_path, closes):
    state = BotState(path=str(tmp_path / "state.json"), starting_balance=100.0)
    notes = []
    engine = Engine(cfg, state, notify=notes.append)
    engine.market = FakeMarket(closes)
    state.set("running", True)
    return engine, state, notes


def test_engine_opens_position_on_dip(cfg, tmp_path):
    closes = dip_closes() + [87.0]          # last row = still-forming candle
    engine, state, notes = make_engine(cfg, tmp_path, closes)
    engine.tick()
    pos = state.position
    assert pos is not None
    assert pos["qty"] > 0
    assert state.paper_balance == pytest.approx(10.0)   # 90% deployed
    assert any("Bought the dip" in n for n in notes)


def test_engine_takes_profit(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, notes = make_engine(cfg, tmp_path, closes)
    engine.tick()
    entry = state.position["entry_price"]

    # price bounces above the take-profit target
    engine.market.set_closes(dip_closes() + [entry * 1.02])
    engine.tick()
    assert state.position is None
    stats = state.stats()
    assert stats["wins"] == 1 and stats["losses"] == 0
    assert stats["total_pnl"] > 0
    assert any("Trade closed" in n for n in notes)


def test_engine_stops_out(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, notes = make_engine(cfg, tmp_path, closes)
    engine.tick()
    entry = state.position["entry_price"]

    engine.market.set_closes(dip_closes() + [entry * 0.94])   # below the stop
    engine.tick()
    assert state.position is None
    stats = state.stats()
    assert stats["losses"] == 1
    assert stats["total_pnl"] < 0


def test_engine_only_enters_once_per_candle(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, _ = make_engine(cfg, tmp_path, closes)
    engine.tick()
    pos1 = state.position
    # simulate the position being closed externally, same candle data
    state.set("position", None)
    engine.tick()
    assert state.position is None            # no re-entry on the same candle


def test_daily_loss_guard_blocks_entries(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, notes = make_engine(cfg, tmp_path, closes)
    for _ in range(3):
        state.close_position({"pnl": -1.0, "pnl_pct": -1.0, "reason": "stop-loss",
                              "entry_time": "t", "exit_time": "t"})
    engine.tick()
    assert state.position is None
    assert any("Safety pause" in n for n in notes)


def test_paused_engine_does_nothing(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, _ = make_engine(cfg, tmp_path, closes)
    state.set("running", False)
    engine.tick()
    assert state.position is None


def test_paused_engine_still_manages_open_position(cfg, tmp_path):
    """Pausing must not abandon an open trade — the stop-loss still fires."""
    closes = dip_closes() + [87.0]
    engine, state, _ = make_engine(cfg, tmp_path, closes)
    engine.tick()
    entry = state.position["entry_price"]

    state.set("running", False)                               # user hits Pause
    engine.market.set_closes(dip_closes() + [entry * 0.94])   # price collapses
    engine.tick()
    assert state.position is None                             # stop-loss fired
    assert state.stats()["losses"] == 1


def test_engine_survives_market_outage(cfg, tmp_path):
    """A network error mid-run must not kill the loop thread."""
    closes = dip_closes() + [87.0]
    engine, state, notes = make_engine(cfg, tmp_path, closes)

    class DeadMarket:
        active_exchange = "dead"

        def candles(self, timeframe, limit=300):
            raise ConnectionError("network is down")

    engine.market = DeadMarket()
    engine.state.set("running", True)
    # run() body equivalent: tick must raise, loop must catch — emulate 3 loops
    for _ in range(3):
        try:
            engine.tick()
        except Exception:
            engine._error_streak += 1
    assert engine._error_streak == 3
    # engine still usable after market recovers
    engine.market = FakeMarket(closes)
    engine.tick()
    assert state.position is not None


def test_mode_switch_blocked_with_open_position(cfg, tmp_path):
    from zecher.broker import BrokerError
    closes = dip_closes() + [87.0]
    engine, state, _ = make_engine(cfg, tmp_path, closes)
    engine.tick()
    assert state.position is not None
    with pytest.raises(BrokerError):
        engine.set_mode("live")


def test_status_snapshot_shape(cfg, tmp_path):
    closes = dip_closes() + [87.0]
    engine, state, _ = make_engine(cfg, tmp_path, closes)
    engine.tick()
    s = engine.status_snapshot()
    assert s["running"] is True
    assert s["mode"] == "paper"
    assert s["position"] is not None
    assert s["equity"] == pytest.approx(
        state.paper_balance + s["position"]["qty"] * s["price"]
    )
