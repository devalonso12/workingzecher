# 🤖 ZECHER — Autonomous ZEC Trading Bot

ZECHER trades Zcash (ZEC) for you, automatically, and you control everything
from Telegram with buttons. No technical knowledge needed after setup.

## What it does

It watches the ZEC price 24/7. When panic selling pushes the price sharply
below its normal range (oversold RSI + a break below the lower Bollinger
Band), it buys the dip. The moment the price bounces a little, it sells for a
small profit. Small, frequent wins — with a safety stop on every trade and a
daily circuit-breaker if the market misbehaves.

It starts in **practice mode**: it trades live prices with pretend money so
you can watch it work risk-free. One button switches to real money when
you're convinced.

---

# 🚀 How to run it — step by step

## Part 1 — Install Python (one time, ~5 minutes)

*If Python is already installed on this computer, skip to Part 2.*

1. Open your web browser and go to **https://python.org/downloads**
2. Click the big yellow **"Download Python 3.x"** button.
3. Open the file it downloaded.
4. ⚠️ **IMPORTANT:** On the very first screen of the installer, tick the
   checkbox at the bottom that says **"Add Python to PATH"**. Don't skip this!
5. Click **"Install Now"** and wait for it to finish, then click **Close**.

## Part 2 — Install the bot's libraries (one time, ~2 minutes)

1. Open the **ZECHER folder** (the folder this README is in).
2. Click once on the **address bar** at the top of the folder window
   (the bar showing the folder location).
3. Type `cmd` and press **Enter**. A black window opens.
4. Copy this line, paste it into the black window, and press **Enter**:
   ```
   pip install -r requirements.txt
   ```
5. Wait until you see lines saying "Successfully installed ...". You can
   close the black window now.

## Part 3 — Create your Telegram bot (one time, ~2 minutes)

This gives YOU a private bot in your own Telegram. Nobody else can use it.

1. Open **Telegram** on your phone or computer.
2. In the search bar, type **@BotFather** and open it (it has a blue
   checkmark — it's Telegram's official bot-maker).
3. Press **Start**, then send it this message: `/newbot`
4. It asks for a **name** — type anything you like, e.g. `My ZEC Trader`.
5. It asks for a **username** — type something ending in "bot",
   e.g. `myzectrader_bot` (if taken, try another).
6. BotFather replies with a message containing your **token** — a long code
   that looks like:
   `1234567890:AAAbbbCCCdddEEEfffGGGhhhIIIjjjKKK`
7. **Copy that token** (tap/click it to copy). Keep it secret — anyone with
   this token can control your bot.

## Part 4 — First start (one time, ~1 minute)

1. In the ZECHER folder, **double-click `START_BOT.bat`**.
   *(If Windows shows a blue "protected your PC" popup: click "More info",
   then "Run anyway". It's your own bot.)*
2. A window opens and asks for your token. **Right-click → Paste** the token
   from Part 3, then press **Enter**.
3. The window says the bot is **ONLINE**. Leave this window open — this
   window IS the bot. Minimize it if it's in the way.
4. Go back to Telegram, open **your bot** (search for the username you
   created, e.g. `@myzectrader_bot`) and send it: `/start`
5. The bot greets you and shows the button menu. **You are now the owner** —
   it will refuse to talk to anyone else.

## Part 5 — Start trading (practice money)

1. In Telegram, press **▶️ Start trading**.
2. That's it. The bot now watches ZEC around the clock and messages you
   whenever it buys or sells. It's using **pretend money** ($100), so
   nothing is at risk.
3. Press **📊 Status** anytime to see what it's doing, **📜 Trade history**
   to see results, **⚙️ Settings** to change how much it invests per trade.

💡 **Recommendation:** let it practice for at least a week. If you like the
results, move to Part 6.

## Part 6 — Going LIVE with real money (optional)

⚠️ Only use money you can afford to lose. Start small ($50–$200).

1. Create an account at **binance.com** (or mexc.com) and deposit some
   **USDT** into your **Spot** wallet.
2. On the exchange website, find **API Management** (usually under your
   profile icon). Create a new API key:
   - ✅ Enable: **Spot Trading** and **Reading**
   - ❌ Do NOT enable: **Withdrawals** (never!)
3. You get two codes: an **API Key** and a **Secret**. Copy both.
4. In Telegram, send your bot one message in this exact shape:
   ```
   keys YOUR_API_KEY YOUR_API_SECRET
   ```
   (the word "keys", a space, the key, a space, the secret)
5. The bot confirms it saved them — now **delete your message** so the codes
   aren't left sitting in your chat.
6. Press the **🔴 Switch to LIVE money** button, read the warning, confirm.
7. Press **▶️ Start trading**. You're live. The bot messages you on every
   real trade.

To go back to practice at any time, press **🧪 Switch to practice mode**.

## Everyday use

| You want to... | Do this |
|---|---|
| Start / stop the bot's trading | ▶️ / ⏸️ buttons in Telegram |
| See what it's doing right now | 📊 Status |
| Check your money | 💰 Balance |
| See past trades | 📜 Trade history |
| Change how much it invests per trade | ⚙️ Settings |
| Restart after the computer rebooted | Double-click `START_BOT.bat` again |
| Shut the bot down completely | Close the black bot window (or Ctrl+C in it) |

The computer must stay **on** with the bot window open for trading to
happen. If the bot crashes, the window restarts it automatically within
5 seconds. Your balance, open trade, and history are saved on disk — nothing
is lost between restarts.

## If something goes wrong (troubleshooting)

- **"python is not recognized"** when starting → Python wasn't added to
  PATH. Reinstall Python (Part 1) and tick **"Add Python to PATH"**.
- **Bot window closes instantly** → do Part 2 again (libraries missing).
- **"Your Telegram token was rejected"** → the token was mistyped. Open
  `config.json` with Notepad, fix the `"telegram_token"` line (keep the
  quotes), save, and double-click `START_BOT.bat` again.
- **Bot doesn't reply in Telegram** → is the black bot window still open on
  the computer? If not, double-click `START_BOT.bat`.
- **"⚠️ Having trouble reaching the exchange"** message → internet or
  exchange hiccup. The bot retries by itself and tells you when it recovers.
  Nothing to do.
- **Someone else wants to control the bot** → they can't. Only the first
  account that sent /start is accepted. To transfer ownership, open
  `config.json` in Notepad, set `"owner_chat_id": null`, save, restart the
  bot, and have the new person send /start first.
- Still stuck? Look at `logs\zecher.log` — the newest lines at the bottom
  say what happened.

## Tuning the strategy (optional, technical)

The strategy parameters in `config.json` were fitted on 180 days of real ZEC
history (87–91% backtest win rate). To re-fit on the latest data
(recommended every few weeks), open a `cmd` window in this folder and run:

```
python backtest.py --tune --apply
```

Run the test suite with: `python -m pytest tests/ -q`

## Files

- `config.json` — all settings (token, keys, strategy). Keep it private.
- `state.json` — balance, open position, trade history. Auto-saved.
- `logs/zecher.log` — what the bot has been doing, for troubleshooting.

## Honest notes

- Past performance (including the backtest win rate) never guarantees future
  results. The strategy is built so most trades close green, but the rare
  stop-loss is bigger than a single win — the daily circuit-breaker and wide
  stop exist to manage exactly that.
- Only trade money you can afford to lose. Start in practice mode.
