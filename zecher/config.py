"""Configuration: a single friendly config.json in the project folder."""
import json
import os
import tempfile
from copy import deepcopy

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

DEFAULTS = {
    "telegram_token": "",
    "owner_chat_id": None,          # locked to the first person who presses /start
    "mode": "paper",                # "paper" or "live"
    "symbol": "ZEC/USDT",
    "timeframe": "5m",
    "poll_seconds": 10,
    "exchange": "binance",
    "exchange_fallbacks": ["binance", "mexc", "kucoin", "okx", "kraken"],
    "symbol_overrides": {"kraken": "ZEC/USD"},
    "api_key": "",
    "api_secret": "",
    "paper_starting_balance": 100.0,
    "fee_pct": 0.1,                 # taker fee per side
    "slippage_pct": 0.05,
    "notifications": True,
    "strategy": {},                  # StrategyParams overrides, filled by backtester
    "risk": {
        "position_pct": 90.0,        # % of balance used per trade
        "max_daily_losses": 3,       # stop opening trades after N losing trades in a day
        "min_notional_usd": 10.0,    # exchange minimum order size guard
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str = CONFIG_PATH) -> dict:
    """Load config merged over defaults. Creates the file if missing."""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                user = json.load(f)
        except (json.JSONDecodeError, OSError):
            # Corrupted config: keep a copy, fall back to defaults
            try:
                os.replace(path, path + ".broken")
            except OSError:
                pass
            user = {}
    else:
        user = {}
    cfg = _merge(DEFAULTS, user)
    if not os.path.exists(path):
        save(cfg, path)
    return cfg


def save(cfg: dict, path: str = CONFIG_PATH) -> None:
    """Atomic write so a crash mid-save can never corrupt the config."""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
