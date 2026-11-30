"""Reproduce the rejected change in memory, never in the application checkout."""

from __future__ import annotations

import importlib.util
import sys
import tokenize
from pathlib import Path
from types import ModuleType

FLAG = "GTN_LEADERBOARD_BATCH_APPEARANCE"

_REPLACEMENTS = (
    (
        "GR_TOTAL_MIN_GAMES = 20\nGR_2V2_FACTOR",
        "GR_TOTAL_MIN_GAMES = 20\n"
        "_LEADERBOARD_BATCH_APPEARANCE = os.environ.get('GTN_LEADERBOARD_BATCH_APPEARANCE') == '1'\n"
        "GR_2V2_FACTOR",
    ),
    (
        """        titles_by_user = _equipped_titles_by_user_conn(conn, [row['id'] for row in rows])
        name_styles_by_user = {
            int(row['id']): _title_name_style_conn(conn, row['id']) for row in rows
        }
        conn.commit()""",
        """        user_ids = [row['id'] for row in rows]
        # The batch helper drops nonpositive IDs; the old name-style query does not.
        if _LEADERBOARD_BATCH_APPEARANCE and len(user_ids) > 1 and all(uid > 0 for uid in user_ids):
            identities = public_identity_batch_conn(conn, user_ids)
            titles_by_user = {uid: identity['equipped_titles'] for uid, identity in identities.items()}
            name_styles_by_user = {uid: identity['name_style'] for uid, identity in identities.items()}
        else:
            titles_by_user = _equipped_titles_by_user_conn(conn, user_ids)
            name_styles_by_user = {
                int(row['id']): _title_name_style_conn(conn, row['id']) for row in rows
            }
        conn.commit()""",
    ),
)


def load_rejected_trial(path: Path) -> ModuleType:
    with tokenize.open(path) as file:
        source = file.read()
    for old, trial in _REPLACEMENTS:
        if source.count(old) != 1:
            raise ValueError("db.py no longer has the reviewed rejected-trial seam")
        source = source.replace(old, trial, 1)
    spec = importlib.util.spec_from_file_location("db", path)
    if spec is None or "db" in sys.modules:
        raise RuntimeError("rejected trial must be the first db import in an isolated worker")
    module = importlib.util.module_from_spec(spec)
    sys.modules["db"] = module
    exec(compile(source, str(path), "exec", dont_inherit=True), module.__dict__)
    return module
