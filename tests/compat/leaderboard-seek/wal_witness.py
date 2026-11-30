"""One synthetic timeline; confirms that unchanged transaction markers aren't enough."""

from __future__ import annotations

import shutil
from contextlib import closing
from pathlib import Path
from types import ModuleType

from check import equal, normalized
from seek import page_sql, row_name_style


def compare_visibility(db: ModuleType, template: Path, directory: Path) -> dict:
    ids = (1, 3)  # Both own active prism; they originally chose ink-night and prism-dusk.
    old_segments = ("ink-night", "prism-dusk")
    new_segment = "prism-first"
    report = {}
    for mode in ("legacy", "seek"):
        path = directory / f"visibility-{mode}.sqlite3"
        shutil.copyfile(template, path)
        db.DB_PATH = str(path)
        with closing(db.get_db_connection()) as reader, closing(db.get_db_connection()) as writer:
            reader.execute("PRAGMA query_only=ON")
            equal(reader.execute("PRAGMA journal_mode").fetchone()[0], "wal", "visibility WAL mode")
            equal(reader.in_transaction, False, "no explicit reader transaction")
            writes: list[str] = []
            writer.set_trace_callback(writes.append)

            def publish() -> None:
                with writer:
                    changed = writer.execute("""
                        UPDATE user_title_preferences
                        SET name_title_id='prism', name_segment_id='prism-first'
                        WHERE user_id IN (?, ?)
                        """, ids).rowcount
                    equal(changed, 2, "both preferences updated together")

            def read_segment(uid: int) -> str:
                return db._title_name_style_conn(reader, uid)["segment_id"]

            if mode == "legacy":
                first = read_segment(ids[0])  # First old SELECT has finished.
                publish()
                observed = (first, read_segment(ids[1]))
                expected = (old_segments[0], new_segment)
            else:
                with closing(reader.execute(page_sql(len(ids)), ids)) as cursor:
                    # CPython sqlite3 execute() steps to first result before returning its cursor.
                    # Commit while that SELECT is still active, before stepping to the next row.
                    publish()
                    styles = {row["page_user_id"]: row_name_style(db, row) for row in cursor}
                observed = tuple(styles[uid]["segment_id"] for uid in ids)
                expected = old_segments
            equal(observed, expected, f"{mode} statement visibility: {observed!r} vs {expected!r}")
            fresh = tuple(read_segment(uid) for uid in ids)
            equal(fresh, (new_segment, new_segment), f"{mode} fresh reads see the same commit")
            equal(reader.in_transaction, False, "no leftover reader transaction")
            transaction = [normalized(sql) for sql in writes
                           if sql.split()[0] in {"BEGIN", "COMMIT", "ROLLBACK"}]
            equal(transaction, ["BEGIN", "COMMIT"], f"{mode} one atomic writer commit")
        report[mode] = {"page_user_ids": ids, "segments_during": observed,
                        "segments_after": fresh, "writer_transaction": ["BEGIN", "COMMIT"]}
    return report
