from pathlib import Path

from llm_gateway.recording.cleanup import ContentCleanup
from llm_gateway.storage.database import Database


def clean(
    database: Database, config_file: Path = Path("/missing"), steps: int | None = None
) -> int:
    cleanup = ContentCleanup(config_file, first_after=0)
    taken = 0
    while cleanup.seconds_until_due() == 0 and taken != steps:
        cleanup.advance(database)
        taken += 1
    return taken
