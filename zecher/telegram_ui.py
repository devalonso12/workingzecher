"""Telegram control panel. Designed so someone with zero technical knowledge
can run the bot entirely by tapping buttons.

The first person to send /start becomes the owner; everyone else is locked
out. Trade alerts are pushed to the owner automatically.
"""
import asyncio
import logging
import queue

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import config as config_mod
from .broker import BrokerError
from .utils import fmt_money, fmt_pct

log = logging.getLogger("zecher.telegram")

notify_queue: "queue.Queue[str]" = queue.Queue()


def notify(text: str):
    """Thread-safe: the engine thread calls this to alert the owner."""
    notify_queue.put(text)


# ---------------------------------------------------------------- helpers


def _is_owner(cfg, update: Update) -> bool:
    owner = cfg.get("owner_chat_id")
    chat = update.effective_chat
    return owner is not None and chat is not None and chat.id == owner


def _main_menu(engine) -> InlineKeyboardMarkup:
    running = engine.state.running
    mode = engine.cfg.get("mode", "paper")
    mode_label = "🔴 Switch to LIVE money" if mode == "paper" else "🧪 Switch to practice mode"
    rows = [
        [
            InlineKeyboardButton(
                "⏸️ Pause trading" if running else "▶️ Start trading",
                callback_data="pause" if running else "start",
            )
        ],
        [
            InlineKeyboardButton("📊 Status", callback_data="status"),
            InlineKeyboardButton("💰 Balance", callback_data="balance"),
        ],
        [
            InlineKeyboardButton("📜 Trade history", callback_data="history"),
            InlineKeyboardButton("⚙️ Settings", callback_data="settings"),
        ],
        [InlineKeyboardButton(mode_label, callback_data="mode")],
        [InlineKeyboardButton("❓ How does this work?", callback_data="help")],
    ]
    return InlineKeyboardMarkup(rows)


def _settings_menu(cfg) -> InlineKeyboardMarkup:
    pct = cfg["risk"]["position_pct"]
    notif = "🔔 Alerts: ON" if cfg.get("notifications", True) else "🔕 Alerts: OFF"

    def mark(p):
        return " ✅" if abs(pct - p) < 0.01 else ""

    rows = [
        [InlineKeyboardButton(f"🐢 Careful (50% per trade){mark(50)}", callback_data="risk_50")],
        [InlineKeyboardButton(f"⚖️ Balanced (75% per trade){mark(75)}", callback_data="risk_75")],
        [InlineKeyboardButton(f"🚀 Full power (90% per trade){mark(90)}", callback_data="risk_90")],
        [InlineKeyboardButton(notif, callback_data="notif_toggle")],
        [InlineKeyboardButton("🔄 Reset practice account", callback_data="reset_confirm")],
        [InlineKeyboardButton("⬅️ Back to menu", callback_data="menu")],
    ]
    return InlineKeyboardMarkup(rows)


def _status_text(engine) -> str:
    s = engine.status_snapshot()
    mode = "🧪 Practice (paper)" if s["mode"] == "paper" else "🔴 LIVE (real money)"
    state = "▶️ Trading" if s["running"] else "⏸️ Paused"
    lines = ["🤖 ZECHER — your ZEC trading bot", ""]
    lines.append(f"Mode: {mode}")
    lines.append(f"State: {state}")
    if not s["healthy"]:
        lines.append("⚠️ Reconnecting to exchange…")
    if s["price"]:
        lines.append(f"ZEC price: {fmt_money(s['price'])} (via {s['exchange']})")
    if s["balance"] is not None:
        lines.append(f"💵 Cash: {fmt_money(s['balance'])}")
    if s["equity"] is not None and s["position"]:
        lines.append(f"📊 Account value: {fmt_money(s['equity'])}")
    pos = s["position"]
    if pos:
        lines.append("")
        lines.append(f"📈 Open trade: {pos['qty']:.4f} ZEC @ {fmt_money(pos['entry_price'])}")
        if s["unrealized_pct"] is not None:
            lines.append(f"   Currently: {fmt_pct(s['unrealized_pct'])}")
        lines.append(f"   🎯 Target {fmt_money(pos['tp'])} | 🛑 Stop {fmt_money(pos['sl'])}")
    else:
        lines.append("📭 No open trade — watching for the next dip.")
    st = s["stats"]
    lines.append("")
    if st["total_trades"]:
        lines.append(
            f"🏆 Record: {st['wins']} wins / {st['losses']} losses "
            f"({st['win_rate']:.1f}% win rate)"
        )
        lines.append(f"💰 Total profit: {fmt_money(st['total_pnl'])}")
    else:
        lines.append("🏆 No completed trades yet.")
    return "\n".join(lines)


def _history_text(engine) -> str:
    trades = engine.state.recent_trades(10)
    if not trades:
        return "📜 No trades yet. Press ▶️ Start trading and I'll take it from here."
    lines = ["📜 Last trades (newest first):", ""]
    for t in reversed(trades):
        emoji = "✅" if t["pnl"] >= 0 else "🛑"
        lines.append(
            f"{emoji} {fmt_money(t['pnl'])} ({fmt_pct(t['pnl_pct'])}) — "
            f"{t['reason']} — {t['exit_time']}"
        )
    st = engine.state.stats()
    lines.append("")
    lines.append(
        f"Overall: {st['wins']}W / {st['losses']}L ({st['win_rate']:.1f}%) — "
        f"total {fmt_money(st['total_pnl'])}"
    )
    return "\n".join(lines)


HELP_TEXT = (
    "❓ How ZECHER works\n\n"
    "I watch the ZEC price around the clock. When panic sellers push the "
    "price sharply below its normal range, I buy the dip. As soon as the "
    "price bounces back a little, I sell for a small profit. Many small "
    "wins add up.\n\n"
    "Every trade has a safety stop, and if a day goes badly I stop trading "
    "until tomorrow.\n\n"
    "Buttons:\n"
    "▶️ Start / ⏸️ Pause — turn trading on or off\n"
    "📊 Status — what I'm doing right now\n"
    "💰 Balance — your money\n"
    "📜 History — past trades\n"
    "⚙️ Settings — how much to invest per trade\n"
    "🧪/🔴 Mode — practice with fake money, or trade real money\n\n"
    "Tip: let me run in practice mode for a week first. If you like the "
    "results, switch to live."
)


# ---------------------------------------------------------------- handlers


def build_application(cfg: dict, engine) -> Application:
    async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat = update.effective_chat
        if cfg.get("owner_chat_id") is None:
            cfg["owner_chat_id"] = chat.id
            config_mod.save(cfg)
            await update.message.reply_text(
                "👋 Welcome! You are now the owner of this bot — only you can "
                "control it.\n\nI trade ZEC automatically: I buy panic dips and "
                "sell the bounce for small, frequent profits.\n\nYou're in "
                "🧪 practice mode with pretend money, so nothing is at risk. "
                "Press ▶️ Start trading to watch me work!",
                reply_markup=_main_menu(engine),
            )
            return
        if not _is_owner(cfg, update):
            await update.message.reply_text("🔒 Sorry, this is a private bot.")
            return
        await update.message.reply_text(_status_text(engine), reply_markup=_main_menu(engine))

    async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not _is_owner(cfg, update):
            await q.answer("🔒 This is a private bot.", show_alert=True)
            return
        data = q.data
        await q.answer()
        text, markup = await _route(data)
        if text is not None:
            try:
                await q.edit_message_text(text, reply_markup=markup)
            except Exception:  # message unchanged or too old — send a new one
                await context.bot.send_message(cfg["owner_chat_id"], text, reply_markup=markup)

    async def _route(data: str):
        menu = _main_menu(engine)
        if data == "start":
            engine.start_trading()
            return ("✅ Trading is ON. I'll message you whenever I buy or sell.\n\n"
                    + _status_text(engine), _main_menu(engine))
        if data == "pause":
            engine.pause_trading()
            extra = ""
            if engine.state.position:
                extra = ("\n\n⚠️ Note: you have an open trade. I keep managing "
                         "it until it closes; I just won't open new ones.")
            return ("⏸️ Trading is PAUSED." + extra, _main_menu(engine))
        if data == "status" or data == "menu":
            return (_status_text(engine), menu)
        if data == "balance":
            s = engine.status_snapshot()
            if s["mode"] == "paper":
                txt = (f"💰 Practice balance: {fmt_money(s['balance'])}"
                       + (f"\n📊 Including open trade: {fmt_money(s['equity'])}"
                          if s["position"] and s["equity"] is not None else ""))
            else:
                try:
                    bal = await asyncio.to_thread(engine.broker().quote_balance)
                    txt = f"💰 Exchange balance (free USDT): {fmt_money(bal)}"
                except Exception as e:  # noqa: BLE001
                    txt = f"⚠️ Couldn't fetch exchange balance: {e}"
            return (txt, menu)
        if data == "history":
            return (_history_text(engine), menu)
        if data == "settings":
            return ("⚙️ Settings\n\nHow much of your balance should each trade "
                    "use?", _settings_menu(cfg))
        if data.startswith("risk_"):
            pct = float(data.split("_")[1])
            cfg["risk"]["position_pct"] = pct
            config_mod.save(cfg)
            return (f"✅ Each trade will now use {pct:.0f}% of your balance.",
                    _settings_menu(cfg))
        if data == "notif_toggle":
            cfg["notifications"] = not cfg.get("notifications", True)
            config_mod.save(cfg)
            word = "ON 🔔" if cfg["notifications"] else "OFF 🔕"
            return (f"Alerts are now {word}.", _settings_menu(cfg))
        if data == "reset_confirm":
            return ("🔄 Reset the practice account back to "
                    f"{fmt_money(cfg['paper_starting_balance'])} and clear history?",
                    InlineKeyboardMarkup([
                        [InlineKeyboardButton("✅ Yes, reset it", callback_data="reset_do")],
                        [InlineKeyboardButton("⬅️ No, go back", callback_data="settings")],
                    ]))
        if data == "reset_do":
            if engine.state.position:
                return ("⚠️ Can't reset while a trade is open. Pause and wait "
                        "for it to close first.", _settings_menu(cfg))
            engine.state.set("paper_balance", float(cfg["paper_starting_balance"]), persist=False)
            engine.state.set("trades", [], persist=False)
            engine.state.set("daily", {"date": "", "losses": 0, "pnl": 0.0}, persist=False)
            engine.state.set("stats", {"wins": 0, "losses": 0, "total_pnl": 0.0})
            return ("✅ Practice account reset to "
                    f"{fmt_money(cfg['paper_starting_balance'])}.", menu)
        if data == "mode":
            if cfg.get("mode") == "live":
                try:
                    engine.set_mode("paper")
                except BrokerError as e:
                    return (f"⚠️ {e}", menu)
                config_mod.save(cfg)
                return ("🧪 Back to practice mode. No real money will be used.",
                        _main_menu(engine))
            if not cfg.get("api_key") or not cfg.get("api_secret"):
                return ("🔴 To trade real money I need your exchange API keys.\n\n"
                        f"1. Log in to {cfg['exchange'].title()} and create an API "
                        "key with SPOT TRADING permission only (never enable "
                        "withdrawals!)\n"
                        "2. Send me a message like this:\n\n"
                        "keys YOUR_API_KEY YOUR_API_SECRET\n\n"
                        "3. Delete that message afterwards.\n"
                        "Then press the LIVE button again.", menu)
            return ("⚠️ You are about to trade with REAL money on "
                    f"{cfg['exchange'].title()}.\n\nI will trade automatically "
                    "using your USDT balance. Only continue with money you can "
                    "afford to lose.",
                    InlineKeyboardMarkup([
                        [InlineKeyboardButton("🔴 Yes, go LIVE", callback_data="mode_live_go")],
                        [InlineKeyboardButton("⬅️ Stay in practice", callback_data="menu")],
                    ]))
        if data == "mode_live_go":
            try:
                engine.set_mode("live")
                bal = await asyncio.to_thread(engine.broker().quote_balance)
            except (BrokerError, Exception) as e:  # noqa: BLE001
                engine.cfg["mode"] = "paper"
                engine._broker = None
                return (f"⚠️ Couldn't switch to live: {e}", menu)
            config_mod.save(cfg)
            return (f"🔴 LIVE MODE ON. Free USDT on the exchange: {fmt_money(bal)}.\n"
                    "Press ▶️ Start trading when ready.", _main_menu(engine))
        if data == "help":
            return (HELP_TEXT, menu)
        return (None, None)

    async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not _is_owner(cfg, update):
            return
        text = (update.message.text or "").strip()
        parts = text.split()
        if len(parts) == 3 and parts[0].lower() == "keys":
            cfg["api_key"], cfg["api_secret"] = parts[1], parts[2]
            config_mod.save(cfg)
            await update.message.reply_text(
                "🔑 API keys saved. Now DELETE your message above for safety, "
                "then press the 🔴 LIVE button in the menu.",
                reply_markup=_main_menu(engine),
            )
            return
        await update.message.reply_text(
            "Use the buttons below to control me 👇", reply_markup=_main_menu(engine)
        )

    async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
        log.exception("Telegram handler error", exc_info=context.error)

    async def _notifier(app: Application):
        """Forward engine alerts to the owner. Runs forever inside PTB's loop."""
        while True:
            try:
                text = notify_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(1)
                continue
            chat_id = cfg.get("owner_chat_id")
            if chat_id and cfg.get("notifications", True):
                try:
                    await app.bot.send_message(chat_id, text)
                except Exception as e:  # noqa: BLE001 - alerts must never kill the loop
                    log.warning("Failed to send alert: %s", e)
                    await asyncio.sleep(5)

    async def post_init(app: Application):
        app.create_task(_notifier(app))

    application = (
        Application.builder().token(cfg["telegram_token"]).post_init(post_init).build()
    )
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CallbackQueryHandler(on_button))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)
    return application
