"""Only a test-seam variant of the frozen page appearance read; never imported by the app."""

from __future__ import annotations

import inspect
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from types import ModuleType
from unittest.mock import patch


SELECT_PREFIX = "SELECT p.user_id AS page_user_id,"
_OLD_SITE = """        name_styles_by_user = {
            int(row['id']): _title_name_style_conn(conn, row['id']) for row in rows
        }
"""
_PAGE_SITE = """        name_styles_by_user = _seek_page_names(conn, [row['id'] for row in rows])
"""


def page_sql(size: int) -> str:
    if not 2 <= size <= 100:
        raise ValueError("only leaderboard pages of 2..100 ranked rows can use the seek")
    bindings = ",".join(["(?)"] * size)
    return f"""{SELECT_PREFIX} p.name_title_id, p.name_segment_id, c.*
        FROM (VALUES {bindings}) AS page
        CROSS JOIN user_title_preferences p ON p.user_id = page.column1
        CROSS JOIN user_titles ut ON ut.user_id = p.user_id
            AND ut.title_id = p.name_title_id AND ut.quantity > 0
        CROSS JOIN title_catalog c ON c.title_id = p.name_title_id AND c.active = 1
    """


def row_name_style(db: ModuleType, row: sqlite3.Row) -> dict | None:
    # Same style normalization, segment lookup, and projection as the frozen helper.
    style = db._title_style_from_row(row)
    segment = db.title_style_segment(style, row['name_segment_id'])
    if not segment:
        return None
    return {
        'title_id': str(row['name_title_id'] or ''),
        'segment_id': str(segment.get('id') or ''),
        'title_name': str(row['name'] or ''),
        'segment_text': str(segment.get('text') or ''),
        'paint': segment.get('paint') or {},
    }


def page_names(db: ModuleType, conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, dict | None]:
    if len(ids) < 2:
        return {uid: db._title_name_style_conn(conn, uid) for uid in ids}
    return {row['page_user_id']: row_name_style(db, row)
            for row in conn.execute(page_sql(len(ids)), tuple(ids))}


@contextmanager
def variant(db: ModuleType, enabled: bool) -> Iterator[None]:
    if not enabled:
        yield
        return
    source = inspect.getsource(db.list_leaderboard)
    if source.count(_OLD_SITE) != 1:
        raise AssertionError("leaderboard preference seam no longer matches the reviewed reader")
    edited = source.replace(_OLD_SITE, _PAGE_SITE, 1)
    local = {}
    exec(compile(edited, f"{db.__file__} [isolated leaderboard seek]", "exec", dont_inherit=True),
         db.__dict__, local)
    with patch.multiple(db, list_leaderboard=local["list_leaderboard"],
                        _seek_page_names=partial(page_names, db), create=True):
        yield
