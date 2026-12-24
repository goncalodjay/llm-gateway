import sqlite3
from contextlib import closing
from dataclasses import dataclass

from llm_gateway.config import Paths
from llm_gateway.pricing.cost import cost_of
from llm_gateway.pricing.rates import InvalidRates, Rates
from llm_gateway.pricing.rates_file import RatesFile, read_rates
from llm_gateway.storage.database import Database, NewerDatabase, OutdatedDatabase

BATCH = 500


class CannotReprice(Exception):
    pass


@dataclass(frozen=True)
class Repriced:
    resolved: int
    remaining: int


def reprice(paths: Paths) -> Repriced:
    if not paths.database.exists():
        return Repriced(0, 0)
    try:
        if paths.rates_file.exists():
            rates = read_rates(paths.rates_file)
        else:
            rates = RatesFile(paths.rates_file).current()
        with closing(Database(paths.database, access="update")) as database:
            return _reprice(database, rates)
    except InvalidRates as error:
        raise CannotReprice(str(error)) from error
    except OutdatedDatabase:
        raise CannotReprice(
            "La base es de una versión anterior: reinicia el gateway para actualizarla"
        ) from None
    except NewerDatabase:
        raise CannotReprice("La base es de una versión más reciente de llm-gateway") from None
    except (sqlite3.Error, OSError) as error:
        raise CannotReprice(f"No se pudieron actualizar los precios: {error}") from error


def _reprice(database: Database, rates: Rates) -> Repriced:
    resolved = remaining = 0
    last_id = ""
    while calls := database.calls_without_rate(after=last_id, limit=BATCH):
        costs = {call_id: cost_of(breakdown, rates) for call_id, breakdown in calls.items()}
        priced = {call_id: cost for call_id, cost in costs.items() if cost.picousd is not None}
        resolved += database.save_missing_costs(priced)
        remaining += len(costs) - len(priced)
        last_id = max(calls)
    return Repriced(resolved, remaining)
