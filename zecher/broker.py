"""Market data feed and order execution.

- MarketData: pulls candles/prices from the configured exchange and rotates
  to fallback exchanges automatically if one goes down.
- PaperBroker: simulated fills against real live prices (fees + slippage
  modelled) using the paper balance stored in BotState.
- LiveBroker: real spot market orders through ccxt.
"""
import logging
import time

import ccxt

log = logging.getLogger("zecher.broker")


class BrokerError(Exception):
    """Raised with a human-friendly message when an order cannot be placed."""


def _restrict_to_spot(client):
    """Only load spot markets. Some exchanges (e.g. Binance) otherwise hit
    their futures/options endpoints too on load_markets, so a timeout on an
    endpoint we don't even use could fail the whole data fetch."""
    fm = client.options.get("fetchMarkets")
    if isinstance(fm, dict) and "types" in fm:
        types = fm["types"]
        if isinstance(types, list):
            fm["types"] = ["spot"]
        elif isinstance(types, dict):
            fm["types"] = {"spot": True}
    elif isinstance(fm, list):
        client.options["fetchMarkets"] = ["spot"]
    client.options["defaultType"] = "spot"


class MarketData:
    """Candle/price feed with automatic exchange failover."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        names = list(dict.fromkeys([cfg["exchange"], *cfg.get("exchange_fallbacks", [])]))
        self._names = [n for n in names if hasattr(ccxt, n)]
        self._clients = {}
        self._active = 0  # index into self._names

    def _client(self, name: str):
        if name not in self._clients:
            klass = getattr(ccxt, name)
            client = klass({"enableRateLimit": True, "timeout": 20000})
            _restrict_to_spot(client)
            self._clients[name] = client
        return self._clients[name]

    def _symbol_for(self, name: str) -> str:
        return self.cfg.get("symbol_overrides", {}).get(name, self.cfg["symbol"])

    @property
    def active_exchange(self) -> str:
        return self._names[self._active]

    def _with_failover(self, what: str, fn):
        """Try the active exchange, then rotate through the others."""
        last_err = None
        for attempt in range(len(self._names)):
            idx = (self._active + attempt) % len(self._names)
            name = self._names[idx]
            try:
                result = fn(self._client(name), self._symbol_for(name))
                if idx != self._active:
                    log.warning("Market data failed over to %s", name)
                    self._active = idx
                return result
            except Exception as e:  # noqa: BLE001 - any network/exchange error rotates
                last_err = e
                log.warning("%s via %s failed: %s", what, name, str(e)[:120])
        raise BrokerError(f"All exchanges unreachable while fetching {what}: {last_err}")

    def candles(self, timeframe: str, limit: int = 300):
        """OHLCV rows [ts, open, high, low, close, volume], oldest first."""
        return self._with_failover(
            "candles", lambda ex, sym: ex.fetch_ohlcv(sym, timeframe, limit=limit)
        )

    def price(self) -> float:
        ticker = self._with_failover("price", lambda ex, sym: ex.fetch_ticker(sym))
        return float(ticker["last"])


class PaperBroker:
    """Simulated trading with the same interface as LiveBroker."""

    def __init__(self, cfg: dict, state):
        self.cfg = cfg
        self.state = state
        self.fee = cfg["fee_pct"] / 100.0
        self.slip = cfg["slippage_pct"] / 100.0

    @property
    def mode(self) -> str:
        return "paper"

    def quote_balance(self) -> float:
        return self.state.paper_balance

    def buy(self, price: float, spend_quote: float):
        """Returns (qty, avg_fill_price, fee_paid). Deducts spend from balance."""
        balance = self.state.paper_balance
        if spend_quote > balance:
            spend_quote = balance
        min_notional = self.cfg["risk"]["min_notional_usd"]
        if spend_quote < min_notional:
            raise BrokerError(
                f"Balance too small to trade: need at least ${min_notional:.2f}, "
                f"have ${balance:.2f}."
            )
        fill = price * (1 + self.slip)
        fee_paid = spend_quote * self.fee
        qty = (spend_quote - fee_paid) / fill
        self.state.adjust_paper_balance(-spend_quote)
        return qty, fill, fee_paid

    def sell(self, qty: float, price: float):
        """Returns (proceeds_quote, avg_fill_price, fee_paid). Credits balance."""
        fill = price * (1 - self.slip)
        gross = qty * fill
        fee_paid = gross * self.fee
        proceeds = gross - fee_paid
        self.state.adjust_paper_balance(proceeds)
        return proceeds, fill, fee_paid


class LiveBroker:
    """Real spot market orders via ccxt."""

    def __init__(self, cfg: dict, state):
        self.cfg = cfg
        self.state = state
        name = cfg["exchange"]
        if not hasattr(ccxt, name):
            raise BrokerError(f"Unknown exchange '{name}'.")
        if not cfg.get("api_key") or not cfg.get("api_secret"):
            raise BrokerError(
                "Live mode needs exchange API keys. In Telegram, send:\n"
                "keys YOUR_API_KEY YOUR_API_SECRET"
            )
        klass = getattr(ccxt, name)
        self.ex = klass(
            {
                "apiKey": cfg["api_key"],
                "secret": cfg["api_secret"],
                "enableRateLimit": True,
                "timeout": 30000,
            }
        )
        _restrict_to_spot(self.ex)
        self.symbol = cfg.get("symbol_overrides", {}).get(name, cfg["symbol"])
        self._markets_loaded = False

    @property
    def mode(self) -> str:
        return "live"

    def _ensure_markets(self):
        if not self._markets_loaded:
            self.ex.load_markets()
            self._markets_loaded = True

    def quote_balance(self) -> float:
        self._ensure_markets()
        quote = self.symbol.split("/")[1]
        bal = self.ex.fetch_balance()
        return float(bal.get("free", {}).get(quote, 0.0) or 0.0)

    def buy(self, price: float, spend_quote: float):
        self._ensure_markets()
        available = self.quote_balance()
        if spend_quote > available:
            spend_quote = available
        min_notional = self.cfg["risk"]["min_notional_usd"]
        if spend_quote < min_notional:
            raise BrokerError(
                f"Exchange balance too small: need at least ${min_notional:.2f}, "
                f"have ${available:.2f} free."
            )
        qty = float(self.ex.amount_to_precision(self.symbol, spend_quote / price))
        for attempt in range(3):
            try:
                order = self.ex.create_order(self.symbol, "market", "buy", qty)
                break
            except (ccxt.NetworkError, ccxt.RequestTimeout) as e:
                if attempt == 2:
                    raise BrokerError(f"Buy order failed after retries: {e}") from e
                time.sleep(2 * (attempt + 1))
            except ccxt.BaseError as e:
                raise BrokerError(f"Exchange rejected buy order: {e}") from e
        return self._order_result(order, fallback_qty=qty, fallback_price=price)

    def sell(self, qty: float, price: float):
        self._ensure_markets()
        # Never ask to sell more than we actually hold (fee rounding, dust).
        try:
            base = self.symbol.split("/")[0]
            free = float(self.ex.fetch_balance().get("free", {}).get(base, 0.0) or 0.0)
            if 0 < free < qty:
                qty = free
        except Exception:  # noqa: BLE001 - balance check is best-effort
            pass
        qty = float(self.ex.amount_to_precision(self.symbol, qty))
        for attempt in range(3):
            try:
                order = self.ex.create_order(self.symbol, "market", "sell", qty)
                break
            except (ccxt.NetworkError, ccxt.RequestTimeout) as e:
                if attempt == 2:
                    raise BrokerError(f"Sell order failed after retries: {e}") from e
                time.sleep(2 * (attempt + 1))
            except ccxt.BaseError as e:
                raise BrokerError(f"Exchange rejected sell order: {e}") from e
        filled_qty, fill_price, fee = self._order_result(
            order, fallback_qty=qty, fallback_price=price
        )
        proceeds = filled_qty * fill_price - fee
        return proceeds, fill_price, fee

    def _order_result(self, order, fallback_qty, fallback_price):
        """Normalize a ccxt order into (qty, avg_price, fee_in_quote).

        Exchanges like Binance charge market-buy fees in the BASE asset —
        we actually receive fewer coins than 'filled' says. Report the net
        quantity so a later sell never asks for coins we don't own.
        """
        try:
            fetched = self.ex.fetch_order(order["id"], self.symbol)
            if fetched:
                order = fetched
        except Exception:  # noqa: BLE001 - some exchanges don't support fetch_order
            pass
        qty = float(order.get("filled") or order.get("amount") or fallback_qty)
        avg = float(order.get("average") or order.get("price") or fallback_price)
        base = self.symbol.split("/")[0]
        fee_info = order.get("fee") or {}
        if fee_info.get("cost"):
            cost = float(fee_info["cost"])
            if fee_info.get("currency") == base:
                qty -= cost          # fee was taken out of the coins we bought
                fee = cost * avg
            else:
                fee = cost
        else:
            fee = qty * avg * (self.cfg["fee_pct"] / 100.0)
            if order.get("side") == "buy":
                qty *= 1 - self.cfg["fee_pct"] / 100.0  # assume base-asset fee
        return qty, avg, fee


def make_broker(cfg: dict, state):
    if cfg.get("mode") == "live":
        return LiveBroker(cfg, state)
    return PaperBroker(cfg, state)
