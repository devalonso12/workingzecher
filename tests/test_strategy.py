from zecher.strategy import Strategy, StrategyParams


def make_dip_series(n=60, base=100.0, dip_len=8, dip_step=1.5):
    """Gentle wiggle then a sharp multi-candle sell-off at the end."""
    closes = []
    for i in range(n - dip_len):
        closes.append(base + (0.2 if i % 2 == 0 else -0.2))
    price = base
    for _ in range(dip_len):
        price -= dip_step
        closes.append(price)
    return closes


def params(**over):
    return StrategyParams.from_dict(
        {"rsi_period": 14, "rsi_buy_below": 30.0, "bb_period": 20,
         "bb_std": 2.0, "require_bb": True, "take_profit_pct": 1.0,
         "stop_loss_pct": 4.0, "rsi_exit_above": 60.0,
         "max_hold_candles": 48, "require_uptrend": False, **over}
    )


def test_entry_fires_on_panic_dip():
    strat = Strategy(params())
    closes = make_dip_series()
    assert strat.entry_signal(closes) is True


def test_no_entry_on_calm_market():
    strat = Strategy(params())
    closes = [100 + (0.3 if i % 2 == 0 else -0.3) for i in range(60)]
    assert strat.entry_signal(closes) is False


def test_no_entry_without_warmup():
    strat = Strategy(params())
    assert strat.entry_signal([100.0, 99.0, 98.0]) is False


def test_uptrend_filter_blocks_downtrend():
    strat = Strategy(params(require_uptrend=True, trend_ema_period=30))
    closes = make_dip_series(n=80)          # ends well below its EMA
    assert strat.entry_signal(closes) is False


def test_levels_math():
    strat = Strategy(params(take_profit_pct=1.0, stop_loss_pct=4.0))
    tp, sl = strat.levels(100.0)
    assert abs(tp - 101.0) < 1e-9
    assert abs(sl - 96.0) < 1e-9


def test_exit_take_profit():
    strat = Strategy(params(take_profit_pct=1.0))
    d = strat.check_exit(100.0, 1, price_low=100.5, price_high=101.2,
                         current_price=101.2, current_rsi=50.0)
    assert d is not None and d.reason == "take-profit"
    assert abs(d.price - 101.0) < 1e-9


def test_exit_stop_loss_beats_take_profit():
    # candle spans both levels -> conservative: stop-loss wins
    strat = Strategy(params(take_profit_pct=1.0, stop_loss_pct=4.0))
    d = strat.check_exit(100.0, 1, price_low=95.0, price_high=102.0,
                         current_price=98.0, current_rsi=50.0)
    assert d.reason == "stop-loss"


def test_exit_rsi_target():
    strat = Strategy(params(rsi_exit_above=60.0))
    d = strat.check_exit(100.0, 1, price_low=100.2, price_high=100.5,
                         current_price=100.4, current_rsi=65.0)
    assert d.reason == "rsi-target"


def test_exit_time_limit():
    strat = Strategy(params(max_hold_candles=10))
    d = strat.check_exit(100.0, 10, price_low=99.5, price_high=100.5,
                         current_price=100.0, current_rsi=50.0)
    assert d.reason == "time-exit"


def test_no_exit_when_nothing_triggers():
    strat = Strategy(params())
    d = strat.check_exit(100.0, 1, price_low=99.8, price_high=100.3,
                         current_price=100.1, current_rsi=45.0)
    assert d is None
