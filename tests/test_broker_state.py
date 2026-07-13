import json
import os

import pytest

from zecher.broker import BrokerError, PaperBroker
from zecher.state import BotState


@pytest.fixture
def cfg():
    return {
        "fee_pct": 0.1,
        "slippage_pct": 0.05,
        "risk": {"position_pct": 90.0, "max_daily_losses": 3, "min_notional_usd": 10.0},
    }


@pytest.fixture
def state(tmp_path):
    return BotState(path=str(tmp_path / "state.json"), starting_balance=100.0)


def test_paper_buy_deducts_balance_and_charges_fees(cfg, state):
    broker = PaperBroker(cfg, state)
    qty, fill, fee = broker.buy(price=100.0, spend_quote=50.0)
    assert state.paper_balance == 50.0
    assert fill == pytest.approx(100.05)          # slippage applied
    assert fee == pytest.approx(0.05)             # 0.1% of 50
    assert qty == pytest.approx((50.0 - 0.05) / 100.05)


def test_paper_round_trip_flat_price_loses_only_costs(cfg, state):
    broker = PaperBroker(cfg, state)
    qty, _, _ = broker.buy(price=100.0, spend_quote=90.0)
    proceeds, _, _ = broker.sell(qty, price=100.0)
    # flat market round trip should cost roughly fees+slippage (~0.3%)
    loss_pct = 100 * (90.0 - proceeds) / 90.0
    assert 0.1 < loss_pct < 0.5
    assert state.paper_balance == pytest.approx(10.0 + proceeds)


def test_paper_buy_rejects_dust_balance(cfg, state):
    state.set("paper_balance", 5.0)
    broker = PaperBroker(cfg, state)
    with pytest.raises(BrokerError):
        broker.buy(price=100.0, spend_quote=5.0)


def test_paper_buy_caps_spend_at_balance(cfg, state):
    broker = PaperBroker(cfg, state)
    broker.buy(price=100.0, spend_quote=500.0)     # asks for more than it has
    assert state.paper_balance == 0.0


def test_state_persists_across_restart(tmp_path):
    path = str(tmp_path / "state.json")
    s1 = BotState(path=path, starting_balance=100.0)
    s1.open_position({"qty": 1.0, "entry_price": 50.0, "cost": 50.0})
    s1.set("running", True)

    s2 = BotState(path=path, starting_balance=100.0)
    assert s2.running is True
    assert s2.position["entry_price"] == 50.0
    assert s2.paper_balance == 100.0


def test_state_survives_corrupted_file(tmp_path):
    path = str(tmp_path / "state.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write("{this is not json!!!")
    s = BotState(path=path, starting_balance=77.0)
    assert s.paper_balance == 77.0                 # fresh start
    assert os.path.exists(path + ".broken")        # evidence preserved


def test_close_position_updates_stats_and_daily(tmp_path):
    s = BotState(path=str(tmp_path / "state.json"), starting_balance=100.0)
    s.open_position({"qty": 1.0, "entry_price": 50.0, "cost": 50.0})
    s.close_position({"pnl": 1.5, "pnl_pct": 3.0, "reason": "take-profit",
                      "entry_time": "t", "exit_time": "t"})
    s.close_position({"pnl": -2.0, "pnl_pct": -4.0, "reason": "stop-loss",
                      "entry_time": "t", "exit_time": "t"})
    stats = s.stats()
    assert stats["wins"] == 1 and stats["losses"] == 1
    assert stats["win_rate"] == 50.0
    assert stats["total_pnl"] == pytest.approx(-0.5)
    assert s.daily_losses_today() == 1
    assert s.position is None


def test_state_file_is_valid_json_after_save(tmp_path):
    path = str(tmp_path / "state.json")
    s = BotState(path=path, starting_balance=100.0)
    s.set("running", True)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["running"] is True
