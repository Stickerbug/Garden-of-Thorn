"""Classify replay references in newly sent and historical chat messages."""

from collections.abc import Callable, Iterable, Mapping, MutableMapping
from contextlib import AbstractContextManager
from datetime import datetime, timedelta, timezone
import re
from typing import Generic, TypeVar


# Keep the reference shape aligned with the shared chat client.
CHAT_REPLAY_REF_PATTERN = re.compile(r'(?<![\w-])[RP]-\d{5}(?![\w-])')
CHAT_REPLAY_REF_MAX_PER_MESSAGE = 8
CHAT_REPLAY_REF_RECHECK_MAX = 25
CHAT_REPLAY_RECENT_WINDOW_DAYS = 30
_Connection = TypeVar('_Connection')


class ChatReplayReferences(Generic[_Connection]):
    def __init__(
        self,
        *,
        db_available: Callable[[], bool],
        connect: Callable[[], AbstractContextManager[_Connection]],
        load_recent_prefixes: Callable[[_Connection, list[int], str], Mapping[int, str | None]],
        log: Callable[[str, str], object],
    ) -> None:
        self._db_available = db_available
        self._connect = connect
        self._load_recent_prefixes = load_recent_prefixes
        self._log = log

    def validate(self, refs: Iterable[object]) -> dict[str, bool]:
        ref_ids: dict[str, int] = {}
        for raw in refs:
            ref = str(raw or '').strip().upper()
            if ref not in ref_ids and CHAT_REPLAY_REF_PATTERN.fullmatch(ref):
                ref_ids[ref] = int(ref[2:])
        validity = dict.fromkeys(ref_ids, False)
        if not validity or not self._db_available():
            return validity
        cutoff = (datetime.now(timezone.utc) - timedelta(days=CHAT_REPLAY_RECENT_WINDOW_DAYS)).strftime(
            '%Y-%m-%dT%H:%M:%SZ',
        )
        try:
            with self._connect() as conn:
                try:
                    prefixes = self._load_recent_prefixes(conn, list(dict.fromkeys(ref_ids.values())), cutoff)
                except Exception:
                    if len(ref_ids) == 1:
                        raise
                    # On a failed batch, retain results through the first failing reference.
                    for ref, replay_id in ref_ids.items():
                        prefixes = self._load_recent_prefixes(conn, [replay_id], cutoff)
                        validity[ref] = prefixes.get(replay_id) == ref[0]
                else:
                    for ref, replay_id in ref_ids.items():
                        validity[ref] = prefixes.get(replay_id) == ref[0]
        except Exception as exc:
            self._log('error', f'chat replay ref validation failed: {exc}')
        return validity

    def attach(self, chat_data: MutableMapping[str, object], text: object) -> MutableMapping[str, object]:
        try:
            refs = CHAT_REPLAY_REF_PATTERN.findall(str(text or ''))[:CHAT_REPLAY_REF_MAX_PER_MESSAGE]
            if refs:
                validity = self.validate(refs)
                if validity:
                    chat_data['replay_refs'] = {
                        'v': [ref for ref, found in validity.items() if found],
                        'p': [ref for ref, found in validity.items() if not found],
                    }
        except Exception as exc:
            self._log('error', f'attach chat replay refs failed: {exc}')
        return chat_data
