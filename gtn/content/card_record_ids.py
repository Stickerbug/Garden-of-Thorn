"""Card IDs used by existing decks, match snapshots and game clients."""

import json
from pathlib import Path


_RECORD_IDS: dict[str, str] = json.loads(
    Path(__file__).with_name('card_record_ids.json').read_text(encoding='utf-8')
)


def card_record_id(resource_id: str) -> str:
    return _RECORD_IDS.get(resource_id, resource_id)
