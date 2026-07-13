"""Technical indicators in pure Python (no numpy/pandas needed).

All functions take a list of floats and return a list of the same length,
with None for positions where the indicator has not warmed up yet.
"""
import math


def sma(values, period):
    n = len(values)
    out = [None] * n
    if period <= 0 or n < period:
        return out
    window_sum = sum(values[:period])
    out[period - 1] = window_sum / period
    for i in range(period, n):
        window_sum += values[i] - values[i - period]
        out[i] = window_sum / period
    return out


def ema(values, period):
    n = len(values)
    out = [None] * n
    if period <= 0 or n < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1)
    prev = seed
    for i in range(period, n):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values, period=14):
    """Wilder's RSI."""
    n = len(values)
    out = [None] * n
    if n <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        delta = values[i] - values[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period

    def _calc(g, l):
        if l == 0:
            return 100.0
        rs = g / l
        return 100.0 - 100.0 / (1.0 + rs)

    out[period] = _calc(avg_gain, avg_loss)
    for i in range(period + 1, n):
        delta = values[i] - values[i - 1]
        gain = delta if delta > 0 else 0.0
        loss = -delta if delta < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _calc(avg_gain, avg_loss)
    return out


def bollinger(values, period=20, num_std=2.0):
    """Returns (middle, upper, lower) band lists."""
    n = len(values)
    mid = sma(values, period)
    upper = [None] * n
    lower = [None] * n
    for i in range(period - 1, n):
        window = values[i - period + 1 : i + 1]
        m = mid[i]
        variance = sum((v - m) ** 2 for v in window) / period
        sd = math.sqrt(variance)
        upper[i] = m + num_std * sd
        lower[i] = m - num_std * sd
    return mid, upper, lower
