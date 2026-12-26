import json
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from llm_gateway.recording.call import Gap
from llm_gateway.storage.database import Database
from tests.support.api import USD, noon, save_call
from tests.support.cleanup import clean

if __name__ == "__main__":
    file = Path(sys.argv[1])
    file.parent.mkdir(parents=True, exist_ok=True)
    seed = json.load(sys.stdin)
    with closing(Database(file)) as database:
        for order, call in enumerate(seed["calls"]):
            usd = call.pop("usd", None)
            cost = None if usd is None else int(Decimal(usd) * USD)
            save_call(database, noon(call.pop("days_ago", 0)) + order, cost, **call)
        clean(database)
        database.save_gaps([Gap("claude", "queue_full", "", noon(0))] * seed.get("gaps", 0))
