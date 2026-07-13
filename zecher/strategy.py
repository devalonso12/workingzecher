"""High-win-rate mean-reversion strategy for ZEC.

Core idea: buy short-term panic dips (oversold RSI + price piercing the lower
Bollinger Band), then exit quickly on a small bounce. The take-profit is much
closer than the stop-loss, so the large majority of trades close as winners;
the stop-loss and time-exit exist to cap the rare trade that keeps falling.
"""
from dataclasses import dataclass, field, asdict
from typing import Optional, Tuple

from . import indicators


@dataclass
class StrategyParams:
    rsi_period: int = 14
    rsi_buy_below: float = 30.0
    bb_period: int = 20
    bb_std: float = 2.0
    require_bb: bool = True          # also require close below lower Bollinger Band
    take_profit_pct: float = 1.2     # small, frequently-hit target
    stop_loss_pct: float = 4.0       # wide, rarely-hit safety net
    rsi_exit_above: float = 60.0     # bail out on momentum recovery
    max_hold_candles: int = 48       # time-based exit (48 x 5m = 4 hours)
    trend_ema_period: int = 200
    require_uptrend: bool = False    # only buy dips when above long EMA

    @classmethod
    def from_dict(cls, d: dict) -> "StrategyParams":
        known = {f: d[f] for f in cls.__dataclass_fields__ if f in d}
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def warmup(self) -> int:
        """Closed candles needed before signals are valid."""
        base = max(self.rsi_period + 1, self.bb_period)
        if self.require_uptrend:
            base = max(base, self.trend_ema_period)
        return base + 5


@dataclass
class ExitDecision:
    reason: str        # "stop-loss" | "take-profit" | "rsi-target" | "time-exit"
    price: float


class Strategy:
    def __init__(self, params: StrategyParams):
        self.p = params

    # ---------------- entries ----------------

    def entry_signal(self, closes) -> bool:
        """True if the most recent CLOSED candle triggers a buy."""
        p = self.p
        if len(closes) < p.warmup:
            return False
        rsi_vals = indicators.rsi(closes, p.rsi_period)
        if rsi_vals[-1] is None or rsi_vals[-1] >= p.rsi_buy_below:
            return False
        if p.require_bb:
            _, _, lower = indicators.bollinger(closes, p.bb_period, p.bb_std)
            if lower[-1] is None or closes[-1] > lower[-1]:
                return False
        if p.require_uptrend:
            trend = indicators.ema(closes, p.trend_ema_period)
            if trend[-1] is None or closes[-1] < trend[-1]:
                return False
        return True

    # ---------------- exits ----------------

    def levels(self, entry_price: float) -> Tuple[float, float]:
        """(take_profit_price, stop_loss_price) for a given entry."""
        tp = entry_price * (1 + self.p.take_profit_pct / 100.0)
        sl = entry_price * (1 - self.p.stop_loss_pct / 100.0)
        return tp, sl

    def check_exit(
        self,
        entry_price: float,
        candles_held: int,
        price_low: float,
        price_high: float,
        current_price: float,
        current_rsi: Optional[float],
    ) -> Optional[ExitDecision]:
        """Evaluate exit rules. Stop-loss is checked first (conservative:
        if a candle spans both levels we assume the worst)."""
        tp, sl = self.levels(entry_price)
        if price_low <= sl:
            return ExitDecision("stop-loss", sl)
        if price_high >= tp:
            return ExitDecision("take-profit", tp)
        if current_rsi is not None and current_rsi >= self.p.rsi_exit_above:
            return ExitDecision("rsi-target", current_price)
        if candles_held >= self.p.max_hold_candles:
            return ExitDecision("time-exit", current_price)
        return None
