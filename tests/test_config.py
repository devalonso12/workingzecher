import json

from zecher import config as config_mod


def test_load_creates_file_with_defaults(tmp_path):
    path = str(tmp_path / "config.json")
    cfg = config_mod.load(path)
    assert cfg["mode"] == "paper"
    assert cfg["symbol"] == "ZEC/USDT"
    with open(path, "r", encoding="utf-8") as f:
        assert json.load(f)["mode"] == "paper"


def test_user_values_survive_and_merge(tmp_path):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"mode": "live", "risk": {"position_pct": 50.0}}, f)
    cfg = config_mod.load(path)
    assert cfg["mode"] == "live"
    assert cfg["risk"]["position_pct"] == 50.0
    assert cfg["risk"]["max_daily_losses"] == 3      # default kept


def test_corrupted_config_falls_back_to_defaults(tmp_path):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write("{broken json")
    cfg = config_mod.load(path)
    assert cfg["mode"] == "paper"


def test_save_round_trip(tmp_path):
    path = str(tmp_path / "config.json")
    cfg = config_mod.load(path)
    cfg["telegram_token"] = "123:abc"
    config_mod.save(cfg, path)
    assert config_mod.load(path)["telegram_token"] == "123:abc"
