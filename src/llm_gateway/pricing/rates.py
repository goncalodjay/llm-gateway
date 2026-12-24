import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from typing import Any

PICOUSD_PER_USD = 10**12
TOKENS_PER_PRICE = 10**6
LARGEST_PRICE = 10**6
PRICED_CATEGORIES = ("input", "cache_read", "cache_write_5m", "cache_write_1h", "output")
REQUIRED_PRICES = ("input", "output")
_DATE_SUFFIX = re.compile(r"-\d{8}$")

type Prices = Mapping[str, int]


class InvalidRates(Exception):
    pass


@dataclass(frozen=True)
class Tier:
    above_prompt_tokens: int
    prices: Prices


@dataclass(frozen=True)
class ModelRates:
    name: str
    prices: Prices
    tiers: tuple[Tier, ...]
    fast: Prices | None


@dataclass(frozen=True)
class Rates:
    models: Mapping[str, ModelRates]
    picousd_per_web_search: int | None

    def find(self, *names: str | None) -> ModelRates | None:
        for name in names:
            if name is not None:
                found = self.models.get(name) or self.models.get(_DATE_SUFFIX.sub("", name))
                if found is not None:
                    return found
        return None


def exact_decimal(text: str) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError(f"número fuera de rango: {text[:40]}") from None


def parse_rates(text: str) -> Rates:
    try:
        settings = tomllib.loads(text, parse_float=exact_decimal)
    except (ValueError, RecursionError) as error:
        raise InvalidRates(f"no es un TOML válido: {error}") from error
    _only_known(settings, ("tools", "models"), "")
    tools = _table(settings.get("tools", {}), "tools")
    _only_known(tools, ("web_search_per_1000",), "tools.")
    web_search = tools.get("web_search_per_1000")
    return Rates(
        models={
            name: _model(name, _table(table, f"models.{name}"))
            for name, table in _table(settings.get("models", {}), "models").items()
        },
        picousd_per_web_search=(
            None
            if web_search is None
            else _picousd(web_search, 1000, "tools.web_search_per_1000")
        ),
    )


def _model(name: str, table: dict[str, Any]) -> ModelRates:
    key = f"models.{name}"
    prices = _prices(table, key, ("tiers", "fast"))
    tiers = table.get("tiers", [])
    if not isinstance(tiers, list):
        raise InvalidRates(f"{key}.tiers debe ser una lista de tablas")
    fast = table.get("fast")
    return ModelRates(
        name=name,
        prices=prices,
        tiers=tuple(
            sorted(
                (_tier(tier, f"{key}.tiers[{number}]") for number, tier in enumerate(tiers)),
                key=lambda tier: tier.above_prompt_tokens,
            )
        ),
        fast=None if fast is None else _fast_prices(prices, fast, f"{key}.fast"),
    )


def _tier(value: Any, key: str) -> Tier:
    table = _table(value, key)
    threshold = table.get("above_prompt_tokens")
    if type(threshold) is not int or threshold < 0:
        raise InvalidRates(f"{key}.above_prompt_tokens debe ser un número entero de tokens")
    return Tier(threshold, _prices(table, key, ("above_prompt_tokens",)))


def _fast_prices(normal: Prices, value: Any, key: str) -> Prices:
    table = _table(value, key)
    _only_known(table, REQUIRED_PRICES, f"{key}.")
    fast = _prices(table, key, ())
    if normal["input"] == 0:
        return fast
    cached = {
        name: round(Decimal(price * fast["input"]) / normal["input"])
        for name, price in normal.items()
        if name not in REQUIRED_PRICES
    }
    return fast | cached


def _prices(table: dict[str, Any], key: str, other_keys: tuple[str, ...]) -> Prices:
    _only_known(table, (*PRICED_CATEGORIES, *other_keys), f"{key}.")
    for name in REQUIRED_PRICES:
        if name not in table:
            raise InvalidRates(f"falta {key}.{name}")
    return {
        name: _picousd(table[name], TOKENS_PER_PRICE, f"{key}.{name}")
        for name in PRICED_CATEGORIES
        if name in table
    }


def _picousd(price: Any, units: int, key: str) -> int:
    if type(price) not in (int, Decimal) or not Decimal(price).is_finite():
        raise InvalidRates(f"{key} debe ser un número")
    if price < 0:
        raise InvalidRates(f"{key} no puede ser negativo")
    if price > LARGEST_PRICE:
        raise InvalidRates(f"{key} es demasiado alto")
    try:
        with localcontext(traps=[Inexact]):
            picousd = Decimal(price) * PICOUSD_PER_USD / units
    except Inexact:
        picousd = None
    if picousd is None or picousd != picousd.to_integral_value():
        raise InvalidRates(f"{key} tiene demasiados decimales")
    return int(picousd)


def _table(value: Any, key: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidRates(f"{key} debe ser una tabla")
    return value


def _only_known(table: dict[str, Any], known: tuple[str, ...], prefix: str) -> None:
    for name in table:
        if name not in known:
            raise InvalidRates(f"{prefix}{name} no es una clave conocida")
