"""Logging and small helpers shared across the bot."""
import logging
import logging.handlers
import os
import sys

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")


def setup_logging(level=logging.INFO):
    """Console + rotating file logging. Safe to call more than once."""
    # Windows consoles often default to cp1252, which crashes on emoji.
    # Force UTF-8 (with replacement) so no message can ever kill the bot.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    root = logging.getLogger()
    if getattr(root, "_zecher_configured", False):
        return root
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(fmt)

    filelog = logging.handlers.RotatingFileHandler(
        os.path.join(LOG_DIR, "zecher.log"),
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    filelog.setFormatter(fmt)

    root.setLevel(level)
    root.addHandler(console)
    root.addHandler(filelog)
    # Quiet down noisy third-party loggers
    for noisy in ("httpx", "httpcore", "telegram", "apscheduler", "ccxt"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._zecher_configured = True
    return root


def fmt_money(x: float) -> str:
    return f"${x:,.2f}"


def fmt_pct(x: float) -> str:
    sign = "+" if x >= 0 else ""
    return f"{sign}{x:.2f}%"
