import math

from zecher.indicators import bollinger, ema, rsi, sma


def test_sma_basic():
    vals = [1, 2, 3, 4, 5]
    out = sma(vals, 3)
    assert out[:2] == [None, None]
    assert out[2] == 2.0
    assert out[4] == 4.0


def test_sma_short_input():
    assert sma([1, 2], 5) == [None, None]


def test_ema_seed_and_direction():
    vals = [10.0] * 10 + [20.0] * 10
    out = ema(vals, 5)
    assert out[4] == 10.0                    # seeded with SMA
    assert out[-1] > 15.0                    # pulled toward the new level
    assert out[-1] < 20.0


def test_rsi_all_gains_is_100():
    vals = list(range(1, 40))
    out = rsi(vals, 14)
    assert out[13] is None
    assert out[-1] == 100.0


def test_rsi_all_losses_near_zero():
    vals = list(range(40, 1, -1))
    out = rsi(vals, 14)
    assert out[-1] < 1.0


def test_rsi_flat_series():
    # no losses at all -> convention: RSI 100
    vals = [5.0] * 30
    out = rsi(vals, 14)
    assert out[-1] == 100.0


def test_rsi_known_value():
    # Classic textbook dataset (Wilder): RSI(14) of this series ~ 70.53
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42,
              45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    out = rsi(closes, 14)
    assert out[-1] is not None
    assert abs(out[-1] - 70.53) < 0.5


def test_bollinger_bands_sane():
    vals = [10, 11, 10, 11, 10, 11, 10, 11, 10, 11] * 3
    mid, upper, lower = bollinger([float(v) for v in vals], 20, 2.0)
    assert mid[-1] is not None
    assert lower[-1] < mid[-1] < upper[-1]
    # symmetric around the mean
    assert math.isclose(mid[-1] - lower[-1], upper[-1] - mid[-1], rel_tol=1e-9)


def test_bollinger_constant_series_zero_width():
    vals = [7.0] * 25
    mid, upper, lower = bollinger(vals, 20, 2.0)
    assert upper[-1] == lower[-1] == mid[-1] == 7.0
