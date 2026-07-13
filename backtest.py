"""Backtester + strategy tuner for ZECHER.

Downloads real ZEC/USDT candle history, replays the strategy over it exactly
like the live engine would trade it (fees + slippage included), and can
grid-search parameters for the highest win rate that is still profitable.

Usage:
  python backtest.py                 # test the params currently in config.json
  python backtest.py --tune          # grid-search and show the leaderboard
  python backtest.py --tune --apply  # ...and write the winner into config.json
  python backtest.py --days 120     # use more history
"""
import argparse
import itertools
import json
import os
import time

import ccxt

from zecher import config as config_mod
from zecher import indicators
from zecher.strategy import StrategyParams

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "data")


# ---------------------------------------------------------------- data


def fetch_history(cfg, days=90, timeframe="5m"):
    """Paginated OHLCV download with caching and exchange failover."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"zec_{timeframe}_{days}d.json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 6 * 3600:
        with open(cache, "r", encoding="utf-8") as f:
            return json.load(f)

    tf_ms = ccxt.Exchange.parse_timeframe(timeframe) * 1000
    since = int(time.time() * 1000) - days * 86_400_000
    names = list(dict.fromkeys([cfg["exchange"], *cfg.get("exchange_fallbacks", [])]))
    last_err = None
    for name in names:
        if not hasattr(ccxt, name):
            continue
        try:
            ex = getattr(ccxt, name)({"enableRateLimit": True, "timeout": 20000})
            symbol = cfg.get("symbol_overrides", {}).get(name, cfg["symbol"])
            rows = []
            cursor = since
            while True:
                batch = ex.fetch_ohlcv(symbol, timeframe, since=cursor, limit=1000)
                if not batch:
                    break
                rows.extend(batch)
                if len(batch) < 2:
                    break
                cursor = batch[-1][0] + tf_ms
                if cursor > time.time() * 1000:
                    break
            # de-duplicate and sort
            seen = {}
            for r in rows:
                seen[r[0]] = r
            rows = [seen[k] for k in sorted(seen)]
            if len(rows) < 500:
                raise RuntimeError(f"only {len(rows)} candles from {name}")
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(rows, f)
            print(f"Downloaded {len(rows)} x {timeframe} candles from {name}")
            return rows
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"  ({name} failed: {str(e)[:100]})")
    raise SystemExit(f"Could not download history from any exchange: {last_err}")


# ---------------------------------------------------------------- simulation


def simulate(candles, params: StrategyParams, cfg, starting_balance=100.0, cache=None):
    """Replay the strategy. Mirrors the live engine's rules candle-by-candle.

    `cache` (optional dict) memoizes indicator arrays across grid-search calls
    on the same candle set — the grid only varies thresholds, not periods.
    """
    fee = cfg["fee_pct"] / 100.0
    slip = cfg["slippage_pct"] / 100.0
    pos_pct = cfg["risk"]["position_pct"] / 100.0

    closes = [float(c[4]) for c in candles]
    highs = [float(c[2]) for c in candles]
    lows = [float(c[3]) for c in candles]

    if cache is None:
        cache = {}
    key = ("rsi", params.rsi_period)
    if key not in cache:
        cache[key] = indicators.rsi(closes, params.rsi_period)
    rsi_vals = cache[key]
    key = ("bb", params.bb_period, params.bb_std)
    if key not in cache:
        cache[key] = indicators.bollinger(closes, params.bb_period, params.bb_std)[2]
    bb_lower = cache[key]
    trend = None
    if params.require_uptrend:
        key = ("ema", params.trend_ema_period)
        if key not in cache:
            cache[key] = indicators.ema(closes, params.trend_ema_period)
        trend = cache[key]

    balance = starting_balance
    equity_peak = balance
    max_dd = 0.0
    trades = []
    i = params.warmup
    n = len(candles)

    while i < n - 1:
        r = rsi_vals[i]
        signal = r is not None and r < params.rsi_buy_below
        if signal and params.require_bb:
            signal = bb_lower[i] is not None and closes[i] <= bb_lower[i]
        if signal and params.require_uptrend:
            signal = trend[i] is not None and closes[i] >= trend[i]
        if not signal:
            i += 1
            continue

        # enter at the close of candle i (like the live bot entering on candle close)
        fill_buy = closes[i] * (1 + slip)
        spend = balance * pos_pct
        fee_buy = spend * fee
        qty = (spend - fee_buy) / fill_buy
        tp = fill_buy * (1 + params.take_profit_pct / 100.0)
        sl = fill_buy * (1 - params.stop_loss_pct / 100.0)

        exit_price = None
        reason = None
        j = i + 1
        while j < n:
            held = j - i
            if lows[j] <= sl:                       # worst case first
                exit_price, reason = sl, "stop-loss"
            elif highs[j] >= tp:
                exit_price, reason = tp, "take-profit"
            elif rsi_vals[j] is not None and rsi_vals[j] >= params.rsi_exit_above:
                exit_price, reason = closes[j], "rsi-target"
            elif held >= params.max_hold_candles:
                exit_price, reason = closes[j], "time-exit"
            if exit_price is not None:
                break
            j += 1
        if exit_price is None:                       # data ended mid-trade
            exit_price, reason, j = closes[n - 1], "data-end", n - 1

        fill_sell = exit_price * (1 - slip)
        proceeds = qty * fill_sell * (1 - fee)
        pnl = proceeds - spend
        balance += pnl
        trades.append({"pnl": pnl, "pnl_pct": 100 * pnl / spend, "reason": reason,
                       "entry_i": i, "exit_i": j})
        equity_peak = max(equity_peak, balance)
        dd = 100 * (equity_peak - balance) / equity_peak
        max_dd = max(max_dd, dd)
        i = j + 1

    wins = sum(1 for t in trades if t["pnl"] >= 0)
    losses = len(trades) - wins
    gross_win = sum(t["pnl"] for t in trades if t["pnl"] >= 0)
    gross_loss = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    return {
        "trades": len(trades),
        "wins": wins,
        "losses": losses,
        "win_rate": 100.0 * wins / len(trades) if trades else 0.0,
        "return_pct": 100.0 * (balance - starting_balance) / starting_balance,
        "final_balance": balance,
        "max_drawdown_pct": max_dd,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else float("inf"),
        "trade_list": trades,
    }


# ---------------------------------------------------------------- tuning


GRID = {
    "rsi_buy_below": [25.0, 30.0, 35.0],
    "require_bb": [True, False],
    "take_profit_pct": [0.6, 0.8, 1.0, 1.5],
    "stop_loss_pct": [3.0, 4.0, 6.0, 8.0],
    "rsi_exit_above": [55.0, 60.0, 70.0, 101.0],   # 101 = disabled
    "max_hold_candles": [36, 72, 144, 288],
    "require_uptrend": [False, True],
}


def tune(candles, cfg, min_trades=25):
    split = int(len(candles) * 0.7)
    train, test = candles[:split], candles[split:]
    train_cache, test_cache = {}, {}
    keys = list(GRID)
    results = []
    for combo in itertools.product(*(GRID[k] for k in keys)):
        overrides = dict(zip(keys, combo))
        params = StrategyParams.from_dict(overrides)
        r_train = simulate(train, params, cfg, cache=train_cache)
        if r_train["trades"] < min_trades or r_train["return_pct"] <= 0:
            continue
        r_test = simulate(test, params, cfg, cache=test_cache)
        results.append({
            "params": overrides,
            "train": r_train,
            "test": r_test,
            "score": min(r_train["win_rate"], r_test["win_rate"])
            if r_test["trades"] >= 5 and r_test["return_pct"] > 0 else 0.0,
        })
    results.sort(key=lambda r: (r["score"], r["train"]["win_rate"]), reverse=True)
    return results


def _print_result(label, r):
    print(f"  {label}: {r['trades']} trades | win rate {r['win_rate']:.1f}% "
          f"({r['wins']}W/{r['losses']}L) | return {r['return_pct']:+.1f}% | "
          f"max drawdown {r['max_drawdown_pct']:.1f}% | "
          f"profit factor {r['profit_factor']:.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--timeframe", default=None, help="e.g. 5m or 15m (default: config)")
    ap.add_argument("--tune", action="store_true")
    ap.add_argument("--apply", action="store_true", help="write best params to config.json")
    args = ap.parse_args()

    cfg = config_mod.load()
    timeframe = args.timeframe or cfg["timeframe"]
    cfg["timeframe"] = timeframe
    candles = fetch_history(cfg, days=args.days, timeframe=timeframe)
    span_days = (candles[-1][0] - candles[0][0]) / 86_400_000
    print(f"History: {len(candles)} candles covering {span_days:.0f} days\n")

    if not args.tune:
        params = StrategyParams.from_dict(cfg.get("strategy", {}))
        r = simulate(candles, params, cfg, cfg["paper_starting_balance"])
        print("Current config.json strategy over full history:")
        _print_result("full", r)
        reasons = {}
        for t in r["trade_list"]:
            reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
        print(f"  exits: {reasons}")
        return

    print("Tuning (70% train / 30% test split)...")
    results = tune(candles, cfg)
    if not results:
        print("No parameter set met the constraints. Try --days 120.")
        return
    print(f"\nTop 10 of {len(results)} qualifying parameter sets "
          "(score = worse of train/test win rate):\n")
    for rank, res in enumerate(results[:10], 1):
        print(f"#{rank}  score {res['score']:.1f}  {res['params']}")
        _print_result("train", res["train"])
        _print_result("test ", res["test"])
        print()

    best = results[0]
    if args.apply:
        cfg["strategy"] = {**cfg.get("strategy", {}), **best["params"]}
        config_mod.save(cfg)
        print(f"Applied to config.json (timeframe {timeframe}): {best['params']}")
        full = simulate(candles, StrategyParams.from_dict(cfg["strategy"]), cfg,
                        cfg["paper_starting_balance"])
        _print_result("full-history check", full)


if __name__ == "__main__":
    main()
