"""Rules and packaged list for allocating player IDs."""

import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TextIO

PLAYER_ID_ALPHABET = '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ'
PLAYER_ID_RE = re.compile(r'^[0-9A-HJ-NP-Z]{6}$')
DEFAULT_PLAYER_ID_BLACKLIST_PATH = Path(__file__).absolute().with_name('playerid_blacklist.txt')
LEGACY_PLAYER_ID_BLACKLIST_PATH = DEFAULT_PLAYER_ID_BLACKLIST_PATH.parents[2] / 'playerid_blacklist.txt'


def _open_blacklist(path: str | Path) -> TextIO:
    try:
        return open(path, 'r', encoding='utf-8', errors='ignore')
    except FileNotFoundError:
        # An older installation may still pass the original absolute path.
        if os.path.abspath(path) != str(LEGACY_PLAYER_ID_BLACKLIST_PATH):
            raise
        return DEFAULT_PLAYER_ID_BLACKLIST_PATH.open(encoding='utf-8', errors='ignore')


def read_player_id_blacklist(path: str | Path) -> tuple[str, ...]:
    items = set()
    try:
        with _open_blacklist(path) as handle:
            for line in handle:
                token = line.strip().upper()
                if token and len(token) <= 6:
                    items.add(token)
    except OSError:
        return ()
    return tuple(sorted(items, key=lambda value: (-len(value), value)))


def is_valid_player_id(
    player_id: object,
    *,
    pattern: re.Pattern[str],
    blacklist: Callable[[], Iterable[str]],
) -> bool:
    text = str(player_id or '').strip().upper()
    if not pattern.fullmatch(text):
        return False
    for idx in range(len(text) - 1):
        if text[idx] == text[idx + 1]:
            return False

    digit_run = 0
    letter_run = 0
    for ch in text:
        if ch.isdigit():
            digit_run += 1
            letter_run = 0
        else:
            letter_run += 1
            digit_run = 0
        if digit_run > 3 or letter_run > 2:
            return False

    for idx in range(len(text) - 2):
        segment = text[idx:idx + 3]
        if not segment.isdigit():
            continue
        numbers = [int(ch) for ch in segment]
        if numbers[1] - numbers[0] == 1 and numbers[2] - numbers[1] == 1:
            return False
        if numbers[1] - numbers[0] == -1 and numbers[2] - numbers[1] == -1:
            return False

    for bad in blacklist():
        if bad in text:
            return False
    return True
