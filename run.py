"""ZECHER launcher.

Double-click START_BOT.bat (or run: python run.py).

First run walks you through connecting Telegram. After that it just starts:
the trading engine runs in a background thread, Telegram runs in the
foreground, and a supervisor restarts either one if it ever fails.
"""
import logging
import sys
import time

from zecher import config as config_mod
from zecher.engine import Engine
from zecher.state import BotState
from zecher.utils import setup_logging

log = logging.getLogger("zecher.main")

BANNER = r"""
  _______ _____ _   _ _____ ____
 |___  / ____/ __| | | | ____|  _ \
    / /|  _|| |  | |_| |  _| | |_) |
   / /_| |__| |__|  _  | |___|  _ <
  /____|_____\____|_| |_|_____|_| \_\
  Autonomous ZEC trading bot
"""


def first_run_wizard(cfg):
    """Ask for the Telegram token in plain language. Saves it to config.json."""
    print(BANNER)
    print("Welcome! One-time setup — this takes 2 minutes.\n")
    print("  1. Open Telegram and message  @BotFather")
    print("  2. Send it:  /newbot   and follow the steps (pick any name)")
    print("  3. BotFather gives you a TOKEN that looks like:")
    print("         1234567890:AAAbbbCCCdddEEEfffGGGhhh\n")
    while True:
        token = input("  Paste your token here and press Enter: ").strip()
        if token.count(":") == 1 and len(token) > 20:
            cfg["telegram_token"] = token
            config_mod.save(cfg)
            print("\n  Saved! Now open your bot in Telegram and send it: /start\n")
            return
        print("  That doesn't look like a token — please paste the whole thing.")


def main():
    setup_logging()
    cfg = config_mod.load()

    if not cfg.get("telegram_token"):
        try:
            first_run_wizard(cfg)
        except (EOFError, KeyboardInterrupt):
            print("\nSetup cancelled. Run START_BOT.bat again when ready.")
            return 1

    state = BotState(starting_balance=cfg["paper_starting_balance"])

    # Import here so a Telegram library problem still shows a clean error
    from zecher import telegram_ui

    engine = Engine(cfg, state, notify=telegram_ui.notify)
    engine.start()
    log.info("Engine running. Mode=%s Symbol=%s", cfg["mode"], cfg["symbol"])

    # Supervisor loop: if Telegram polling ever dies, rebuild and reconnect.
    failures = 0
    while True:
        try:
            app = telegram_ui.build_application(cfg, engine)
            print(BANNER)
            print("  Bot is ONLINE. Control it from Telegram (send /start to it).")
            print("  Keep this window open. Press Ctrl+C to shut down.\n")
            app.run_polling(drop_pending_updates=True, close_loop=False)
            log.info("Telegram polling stopped cleanly — shutting down.")
            engine.stop()
            return 0
        except KeyboardInterrupt:
            print("\nShutting down. Your balance and history are saved.")
            engine.stop()
            return 0
        except Exception as e:  # noqa: BLE001 - supervisor must survive anything
            failures += 1
            wait = min(10 * failures, 120)
            log.exception("Telegram layer crashed (restart #%d in %ds): %s",
                          failures, wait, e)
            if "InvalidToken" in type(e).__name__ or "Unauthorized" in str(e):
                print("\n  Your Telegram token was rejected. Fix it in config.json")
                print('  (the "telegram_token" line) and start the bot again.')
                engine.stop()
                return 1
            time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
