"""Assertions on both the live and restored roots, through old readers and SQL."""

from __future__ import annotations

import gzip
import json
import re
import struct
import zlib
from contextlib import closing
from pathlib import Path
from typing import Any

from snapshot_support import Storage, file_entry, file_set, require_equal, sha256
from synthetic_fixture import ACCOUNTS, MOD, PNG, TITLE, App, Fixture


def read_accounts(app: App, fixture: Fixture) -> list[dict[str, Any]]:
    db = app.db
    accounts = []
    for (name, password, player_id), uid, method in zip(
        ACCOUNTS, (fixture.alice, fixture.bob), ("scrypt", "pbkdf2:sha256:600000"), strict=True,
    ):
        owner, err = db.verify_user(name, password)
        require_equal(err, None, "synthetic login")
        require_equal((owner["id"], owner["player_id"]), (uid, player_id), "stable account keys")
        bad_owner, bad_err = db.verify_user(name, password + "-wrong")
        require_equal((bad_owner is None, bool(bad_err)), (True, True), "incorrect password rejected")
        with closing(db.get_db_connection()) as conn:
            row = conn.execute("SELECT username, username_lower, password_hash FROM users WHERE id=?",
                               (uid,)).fetchone()
        require_equal((row["username"], row["username_lower"]), (name, name.lower()), "account name and lookup key")
        stored = row["password_hash"]
        scheme = stored.split("$", 1)[0]
        require_equal(scheme.split(":", 1)[0] if method == "scrypt" else scheme, method,
                      "stored verifier generation")
        accounts.append({"id": uid, "player_id": player_id, "scheme": scheme,
                         "password_hash_sha256": sha256(stored.encode("utf-8"))})
    return accounts


def read_assets(app: App, f: Fixture) -> dict[str, Any]:
    db = app.db
    free = db.get_user_thorn_dew(f.alice)
    golden = db.get_user_golden_dew(f.alice)
    require_equal(free, {"free": 37, "paid": 0, "total": 37}, "free/paid dew balances")
    require_equal(golden, 11, "historical grant plus golden dew")
    gold_tx = db.list_user_thorn_dew_transactions(f.alice, currency="golden_dew")
    dew_tx = db.list_user_thorn_dew_transactions(f.alice)
    require_equal([(r["source_id"], r["free_delta"], r["balance_free_after"]) for r in gold_tx],
                  [("s0-gold", 9, 11), ("paid_thorn_dew_v1", 2, 2)], "gold ledger")
    require_equal([(r["source_id"], r["paid_delta"], r["balance_paid_after"]) for r in dew_tx],
                  [("s0-free", 0, 0), ("spend", -120, 130), ("credit", 250, 250)], "old ledger rows")
    with closing(db.get_db_connection()) as conn:
        marker = conn.execute("SELECT paid_earned, golden_granted FROM golden_dew_migration WHERE user_id=?",
                              (f.alice,)).fetchone()
    require_equal(tuple(marker), (250, 2), "old dew migration receipt")
    title = db.get_user_title_center(f.alice)
    require_equal(title["equipped"], [TITLE], "owner's equipped title")
    title_row = next(item for item in title["items"] if item["id"] == TITLE)
    require_equal(title_row["quantity"], 2, "owned title quantity")
    return {"dew": free, "golden": golden, "migration": list(marker), "title": title_row,
            "dew_transaction_ids": [row["id"] for row in dew_tx],
            "gold_transaction_ids": [row["id"] for row in gold_tx]}


def read_story(app: App, f: Fixture, bank: int) -> dict[str, Any]:
    db = app.db
    run = db.get_active_story_run(f.alice)
    require_equal((run["id"], run["user_id"], run["state_version"], run["content_version"],
                   run["state"]["current_node_id"], run["manual_save_count"]),
                  (f.run, f.alice, 2, app.story.STORY_CONTENT_VERSION, "s0_node_next", 1), "story state identity")
    action = db.get_story_run_action(f.alice, f.run, "s0-action-1")
    require_equal((action["sequence"], action["action_type"], json.loads(action["payload_json"])),
                  (1, "move", {"slot": 1}), "story action sequence and payload")
    require_equal(db.get_story_run_action(f.bob, f.run, "s0-action-1"), None, "action owner link")
    saves = db.list_story_manual_saves(f.alice, f.run)
    require_equal([(r["run_id"], r["slot_index"], r["source_state_version"], r["node_id"]) for r in saves],
                  [(f.run, 0, 2, "s0_node_next")], "manual save keys")
    progress = db.get_story_progress(f.alice)
    require_equal(progress["characters"]["common_flower"]["clears"]["easy"],
                  {"standard": 1, "boss_rush": 0}, "story progress")
    require_equal(db.get_story_bank(f.alice), bank, "story bank")
    with closing(db.get_db_connection()) as conn:
        histories = app.history.list_history(conn, f.bob)
        history = app.history.get_history_detail(conn, f.bob, f.history)
        require_equal(app.history.get_history_detail(conn, f.alice, f.history), None, "history owner link")
    require_equal([(r["run_id"], r["result"], r["content_version"]) for r in histories],
                  [(f.history, "abandoned", "s0-prior-content-v1")], "old-version history")
    require_equal([card["def_id"] for card in history["deck"]], ["s0_card"], "history card data")
    require_equal(history["route"]["visited"][0]["event_id"], "s0_event", "history route data")
    return {"run": run, "action": action, "saves": saves, "progress": progress,
            "bank": bank, "history": history}


def read_replays(app: App, storage: Storage, f: Fixture) -> dict[str, Any]:
    replays = {}
    external_paths = []
    with closing(app.db.get_db_connection()) as conn:
        for rid in (f.external, f.inline):
            row = conn.execute("SELECT * FROM match_replays WHERE id=?", (rid,)).fetchone()
            mid = row["match_id"]
            match = conn.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
            owners = [r[0] for r in conn.execute(
                "SELECT user_id FROM match_participants WHERE match_id=? ORDER BY user_id", (mid,),
            )]
            require_equal(owners, [f.alice, f.bob], "match participants")
            require_equal(json.loads(match["player_ids_json"]), owners, "match history ids")
            require_equal(json.loads(match["summary_json"])["mod_hash"], row["mod_hash"], "match Mod key")
            item = app.replay.get_replay(rid)
            require_equal((item["id"], item["match_id"], item["players"]),
                          (rid, mid, [a[0] for a in ACCOUNTS]), "native replay reader identity")
            package = app.replay.build_replay_download_package(rid)
            data = package["payload"]
            magic = b"GTNRPL1\n"
            require_equal(data[:len(magic)], magic, "replay package magic")
            start = len(magic) + 4
            end = start + struct.unpack_from(">I", data, len(magic))[0]
            header = json.loads(data[start:end])
            compressed = data[end:]
            raw = zlib.decompress(compressed)
            raw_hash = sha256(raw)
            require_equal((header["replay_id"], header["match_id"], header["replay_sha256"],
                           header["replay_size"], package["sha256"]),
                          (rid, mid, raw_hash, len(compressed), raw_hash), "package header")
            require_equal((row["replay_sha256"], row["replay_size"]),
                          (raw_hash, len(compressed)), "replay row raw digest and compressed size")
            if rid == f.external:
                require_equal(mid, f.match, "external replay's match id")
                path = row["replay_blob_path"]
                digest = sha256(compressed)
                if not isinstance(path, str) or not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{12}-[0-9a-f]{32}\.zlib", path):
                    raise AssertionError(f"expected external content-qualified key, got {path!r}")
                require_equal(path[:15], f"{digest[:2]}/{digest[2:14]}", "object key fingerprint")
                require_equal(row["replay_blob"], b"", "external replay leaves no inline blob")
                require_equal((storage.replays / path).read_bytes(), compressed, "external blob bytes")
                external_paths.append(path)
            else:
                require_equal(row["replay_blob_path"], None, "inline replay has no external key")
                require_equal(row["replay_blob"], compressed, "legacy inline replay bytes")
            replay = json.loads(raw)
            require_equal((replay["meta"]["match_id"], replay["meta"]["mod_hash"], replay["actions"][0]["action"]),
                          (mid, row["mod_hash"], "s0-move"), "replay timeline metadata")
            deps = {}
            for kind, digest in conn.execute(
                "SELECT dep_type, dep_hash FROM replay_dependencies WHERE replay_id=? ORDER BY dep_type", (rid,),
            ):
                table = {"card_defs": "replay_card_def_snapshots", "community_mod": "replay_mod_blobs"}[kind]
                size, blob = conn.execute(f"SELECT json_size, json_blob FROM {table} WHERE sha256=?",
                                          (digest,)).fetchone()
                require_equal((size, sha256(blob)), (len(blob), digest), f"{kind} dependency content")
                payload = json.loads(blob)
                if kind == "community_mod":
                    require_equal((digest, payload), (row["mod_hash"], MOD), "Mod dependency identity")
                else:
                    require_equal([c["id"] for c in payload["cards"]], ["s0_card"], "card snapshot ids")
                deps[kind] = digest
            require_equal(sorted(deps), ["card_defs", "community_mod"] if rid == f.external else ["community_mod"],
                          "replay dependency keys")
            replays[str(rid)] = {"match_id": mid, "owners": owners, "object": row["replay_blob_path"],
                                 "raw_sha256": raw_hash, "compressed": {"bytes": len(compressed),
                                 "sha256": sha256(compressed)}, "dependencies": deps}
    require_equal(list(file_set(storage.replays)), external_paths, "replay object inventory")
    hold = app.replay.replay_hold_info(f.external)
    require_equal((hold["replay_id"], hold["expires_at"], hold["reason"]),
                  (f.external, None, "s0 recovery hold"), "persistent replay hold")
    return {"replays": replays, "hold": hold}


def read_other_objects(app: App, storage: Storage, f: Fixture) -> dict[str, Any]:
    with closing(app.db.get_db_connection()) as conn:
        row = conn.execute("SELECT * FROM feedback_attachments WHERE id=?", (f.attachment,)).fetchone()
        require_equal((row["token"], row["uploader_user_id"], row["issue_id"], row["size_bytes"]),
                      (f.attachment_token, f.alice, f.issue, len(PNG)), "attachment DB ownership and length")
        issue = app.feedback.get_public_issue(viewer_user_id=f.alice, issue_id=f.issue)
        require_equal(issue["replay_id"], app.replay.get_replay(f.external)["replay_ref"], "issue replay reference")
        require_equal(app.attachment.attachments_for_issue(f.issue), [{
            "url": f"/feedback-attachments/{f.attachment_token}", "mime": "image/png", "size_bytes": len(PNG),
        }], "issue attachment listing")
        original_path, mime = app.attachment.open_attachment_file(f.attachment_token)
        path = storage.attachments / row["filename"]
        require_equal((Path(original_path).resolve(), mime), (path, "image/png"), "native attachment open")
        require_equal(path.read_bytes(), PNG, "attachment bytes")
        require_equal(list(file_set(storage.attachments)), [row["filename"]], "attachment object inventory")

        revisions = dict(conn.execute("SELECT revision_id, snapshot_sha256 FROM title_catalog_revisions"))
        head = conn.execute("SELECT current_revision_id FROM title_catalog_state WHERE singleton_id=1").fetchone()[0]
    title_payload_hashes = {}
    seen_revisions = set()
    daily_files = 0
    for path_entry in sorted(storage.titles.iterdir()):
        payload = gzip.decompress(path_entry.read_bytes())
        if not payload.endswith(b"\n"):
            raise AssertionError("expected native title backup newline")
        digest = sha256(payload[:-1])
        revision_match = re.fullmatch(r"revision-([0-9]+)-[0-9TZ]+\.json\.gz", path_entry.name)
        if revision_match:
            revision = int(revision_match[1])
            seen_revisions.add(revision)
        else:
            if not path_entry.name.startswith("daily-"):
                raise AssertionError(f"unexpected title object: {path_entry.name}")
            daily_files += 1
            revision = head
        require_equal(digest, revisions[revision], "title backup matches DB revision")
        title_payload_hashes[path_entry.name] = {"revision": revision, "payload_sha256": digest}
    require_equal(seen_revisions, set(revisions), "title revision coverage")
    require_equal(daily_files, 1, "title daily backup coverage")
    return {"attachment": {"id": f.attachment, "issue": f.issue, "owner": f.alice,
                           "key": row["filename"], **file_entry(path)},
            "title_current_revision": head, "title_files": title_payload_hashes}


def capture_readers(app: App, storage: Storage, f: Fixture, bank: int) -> dict[str, Any]:
    return {"accounts": read_accounts(app, f), "assets": read_assets(app, f), "story": read_story(app, f, bank),
            **read_replays(app, storage, f), **read_other_objects(app, storage, f)}
