"""Synthetic data only. Calls the selected worktree's existing storage APIs."""

from __future__ import annotations

import base64
import importlib
import json
import sys
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from snapshot_support import require_equal, sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from story_source_layout import check_story_rule_origins, select_story_rule_layout

COMMIT = "0e233ac09f5f1802488981a897b0900b59b7fc7d"
NOW = datetime(2026, 11, 26, 4, 34, 56, tzinfo=timezone.utc)
STAMP = "2026-11-26T04:34:56Z"
ACCOUNTS = (("S0SnapshotAlice", "s0-synthetic-alice-password", "704A82"),
            ("S0SnapshotBob", "s0-synthetic-bob-password", "704A83"))
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jMO4AAAAASUVORK5CYII=",
)
MOD = {"name": "S0 synthetic dependency", "cards": [{"id": "s0_card"}]}
TITLE = "s0.snapshot.title"


@dataclass(frozen=True)
class App:
    db: ModuleType
    story: ModuleType
    coop: ModuleType
    history: ModuleType
    replay: ModuleType
    feedback: ModuleType
    attachment: ModuleType

    @classmethod
    def import_from(cls, source: Path) -> App:
        coop_layouts = (
            ("story_coop_live", "story_coop_content"),
            ("gtn_rules.story_coop_live", "gtn_content.story_coop_content"),
            ("gtn.rules.story_coop_live", "gtn.content.story_coop_content"),
        )

        def coop_path(name: str) -> Path:
            return source.joinpath(*name.split(".")).with_suffix(".py")

        present_coop = [names for names in coop_layouts
                        if any(path.exists() or path.is_symlink() for path in map(coop_path, names))]
        require_equal(len(present_coop), 1, "exactly one cooperative story layout")
        live, content = present_coop[0]
        for name in (live, content):
            path = coop_path(name)
            require_equal(path.is_file() and path.resolve() == path, True, f"cooperative module present: {name}")

        history_layouts = (
            ("story_history", source / "story_history.py"),
            ("gtn_storage.story_history", source / "gtn_storage" / "story_history.py"),
            ("gtn.storage.story_history", source / "gtn" / "storage" / "story_history.py"),
        )
        history = [spec for spec in history_layouts if spec[1].is_file()]
        require_equal(len(history), 1, "exactly one story history layout")
        replay_layouts = (
            ("replay_core", source / "replay_core.py"),
            ("gtn.storage.replay_core", source / "gtn" / "storage" / "replay_core.py"),
        )
        replay = [spec for spec in replay_layouts if spec[1].exists() or spec[1].is_symlink()]
        require_equal(len(replay), 1, "exactly one replay layout")
        replay_name, replay_path = replay[0]
        require_equal(replay_path.is_file() and replay_path.resolve() == replay_path, True,
                      f"replay module present: {replay_name}")
        feedback = ("public_feedback", "feedback_attachments")
        layouts = (Path("."), Path("gtn_application/feedback"), Path("gtn/application/feedback"))
        present = [layout for layout in layouts
                   if any((source / layout / f"{name}.py").exists() for name in feedback)]
        require_equal(len(present), 1, "exactly one feedback layout")
        layout = present[0]
        rule_layout = select_story_rule_layout(source)
        specs = [("db", source / "db.py"), rule_layout["story_mode"]]
        specs.extend(((live, coop_path(live)), history[0], replay[0]))
        for leaf in feedback:
            name = ".".join((*layout.parts, leaf))
            path = source / layout / f"{leaf}.py"
            require_equal(path.is_file(), True, f"feedback module present: {name}")
            specs.append((name, path))
        modules = []
        for name, path in specs:
            module = importlib.import_module(name)
            require_equal(Path(module.__file__).resolve(), path, f"module origin: {name}")
            modules.append(module)
        # The selected live module must have loaded its same-layout compiler.
        origin = getattr(sys.modules.get(content), "__file__", None)
        require_equal(Path(origin).resolve() if origin else None, coop_path(content), f"module origin: {content}")
        for names in coop_layouts:
            if names != (live, content):
                for name in names:
                    require_equal(name in sys.modules, False, f"unselected cooperative module: {name}")
        for other, _ in replay_layouts:
            if other != replay_name:
                require_equal(other in sys.modules, False, f"unselected replay module: {other}")
        check_story_rule_origins(rule_layout, required=("story_mode",))
        return cls(*modules)

    def init(self) -> None:
        self.db.init_db(self.story.STORY_CONTENT_VERSION, self.coop.COOP_STORY_CONTENT_VERSION,
                        self.story.STORY_RULES_VERSION)


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


@contextmanager
def fixed_inputs(app: App):
    """Freeze application timestamps and fixture identifiers, not persistence code."""
    import werkzeug.security

    candidates = iter(account[2] for account in ACCOUNTS)
    run_tokens = iter(("11" * 16, "22" * 16))
    salts = iter(("StagedS0Salt00001", "StagedS0Salt00002", "StagedS0Salt00003"))
    rng_uuids = iter(UUID(int=i) for i in range(1, 10))
    attachment_tokens = iter(("S0SnapshotAttch0000001", "S0SnapshotAttch0000002"))
    real_token_hex = app.db.secrets.token_hex

    def token_hex(nbytes=None):
        return next(run_tokens) if nbytes == 16 else real_token_hex(nbytes)

    with ExitStack() as stack:
        stack.enter_context(patch.object(app.db, "datetime", FrozenDateTime))
        title_storage = getattr(app.db, "_titles_storage", None)
        if title_storage is not None:
            # The relocated backup writer reads its own module's clock.
            stack.enter_context(patch.object(title_storage, "datetime", FrozenDateTime))
        stack.enter_context(patch.object(app.feedback, "_utc_now", lambda: NOW))
        stack.enter_context(patch.object(app.db, "_make_player_id_candidate", lambda: next(candidates)))
        stack.enter_context(patch.object(app.db.secrets, "token_hex", token_hex))
        stack.enter_context(patch.object(app.replay, "uuid", SimpleNamespace(uuid4=lambda: next(rng_uuids))))
        stack.enter_context(patch.object(app.attachment, "secrets", SimpleNamespace(
            token_urlsafe=lambda count: next(attachment_tokens),
        )))
        stack.enter_context(patch.object(werkzeug.security, "gen_salt", lambda length: next(salts)))
        yield


@dataclass(frozen=True)
class Fixture:
    alice: int
    bob: int
    run: str
    history: str
    match: int
    external: int
    inline: int
    issue: int
    attachment: int
    attachment_token: str
    deleted_match_seq: int


def seed_legacy_dew(app: App, uid: int) -> None:
    # Today's write API converts paid dew into golden dew immediately. Seed only
    # these old-format rows directly; exercise migration through the actual init.
    db = app.db
    with closing(db.get_db_connection()) as conn:
        conn.execute("UPDATE users SET thorn_dew_paid = 130 WHERE id = ?", (uid,))
        conn.executemany(
            """INSERT INTO user_currency_transactions (
                user_id, currency, free_delta, paid_delta, reason, source_type,
                source_id, balance_free_after, balance_paid_after, admin_username, created_at
            ) VALUES (?, 'thorn_dew', 0, ?, 'synthetic pre-conversion', 's0_legacy', ?, 0, ?, '', ?)""",
            [(uid, delta, ref, after, STAMP) for delta, ref, after in (
                (250, "credit", 250), (-120, "spend", 130),
            )],
        )
        conn.commit()
    app.init()


def story_state(version: str, seed: str) -> dict:
    return {
        "content_version": version, "rules_version": 1, "phase": "map", "journey_seed": seed,
        "character_id": "common_flower", "difficulty": "easy", "journey_mode": "standard",
        "stage": 1, "current_floor": 2, "current_node_id": "s0_node", "biome": "garden",
        "map": {"floors": [], "edges": []},
        "journey_route": [{"stage": 1, "floor": 2, "type": "event", "event_id": "s0_event"}],
        "player": {"health": 20, "max_health": 40, "gold": 19,
                   "deck": [{"def_id": "s0_card", "upgraded": True}], "relics": ["s0_relic"]},
    }


def seed(app: App) -> Fixture:
    db, replay = app.db, app.replay
    a, err = db.create_user(*ACCOUNTS[0][:2])
    require_equal(err, None, "create modern account")
    b, err = db.create_user(*ACCOUNTS[1][:2])
    require_equal(err, None, "create representative legacy account")
    alice, bob = a["id"], b["id"]
    from werkzeug.security import generate_password_hash

    # Preserve an explicit historical-format verifier as bytes, not a rehash on restore.
    previous_hash = generate_password_hash(ACCOUNTS[1][1], method="pbkdf2:sha256:600000")
    with closing(db.get_db_connection()) as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (previous_hash, bob))
        conn.commit()
    seed_legacy_dew(app, alice)
    _, err = db.adjust_user_thorn_dew(alice, free_delta=37, source_type="admin_command", source_id="s0-free")
    require_equal(err, None, "free dew fixture")
    _, err = db.adjust_user_golden_dew(alice, 9, source_type="s0", source_id="s0-gold")
    require_equal(err, None, "golden dew fixture")
    _, title_center, err = db.admin_grant_user_title(
        str(alice), "S0 Snapshot", "#3F78AA", title_id=TITLE, equip=True, source_ref="s0", quantity=2,
    )
    require_equal(err, None, "grant fixture title")
    require_equal(title_center["_catalog_update"]["backup_errors"], [], "title backup generation")

    version = app.story.STORY_CONTENT_VERSION
    state = story_state(version, "s0-active")
    run, created = db.create_story_run(alice, "s0-active", version, state)
    require_equal(created, True, "create active story")
    run_id = run["id"]
    advanced = {**state, "current_floor": 3, "current_node_id": "s0_node_next"}
    run, result = db.commit_story_run_action(alice, run_id, 1, "s0-action-1", "move", {"slot": 1}, advanced)
    if run is None or run["state_version"] != 2:
        raise AssertionError(f"story action was not committed: {result}")
    saved, result = db.create_story_manual_save(alice, run_id, 2)
    if saved is None:
        raise AssertionError(f"manual story save failed: {result}")
    require_equal(db.set_story_bank(alice, 23), 23, "story bank deposit")
    require_equal(db.record_story_completion(
        source_kind="solo", source_id="s0-prior-completion", user_id=alice,
        character_id="common_flower", difficulty="easy",
    ), True, "story progress completion receipt")

    archived_state = story_state("s0-prior-content-v1", "s0-old-history")
    history, created = db.create_story_run(bob, "s0-old-history", archived_state["content_version"], archived_state)
    require_equal(created, True, "create old-version story run")
    require_equal(db.abandon_story_run(bob, history["id"]), True, "archive prior story run")

    mod_raw = replay._json_bytes(MOD)
    mod_sha = sha256(mod_raw)
    summary = {
        "mode": "duel", "players": [ACCOUNTS[0][0], ACCOUNTS[1][0]],
        "player_ids": [alice, bob], "winner_name": ACCOUNTS[0][0], "winner_index": 0,
        "started_at": "2026-11-26T04:34:00Z", "ended_at": STAMP, "duration_seconds": 56,
        "rounds": 3, "result": "finished", "mod_source": "community", "mod_hash": mod_sha,
        "community_mod_name": MOD["name"], "community_mod_snapshots": [{
            "sha256": mod_sha, "name": MOD["name"], "author": "S0", "version": "v0", "json": MOD,
        }],
        "replay": {"actions": [{"i": 1, "t": 7, "action": "s0-move"}]},
    }
    match = db.save_match_summary(summary)
    cards = {"s0_card": SimpleNamespace(id="s0_card", name_en="Synthetic Card")}
    external = replay.save_replay_snapshot(match, summary, card_defs=cards, game_version="s0-v1", git_sha=COMMIT)
    inline_summary = {**summary, "mode": "s0-inline-legacy"}
    inline_match = db.save_match_summary(inline_summary)
    with patch.object(replay, "REPLAY_EXTERNAL_BLOBS_ENABLED", False):
        inline = replay.save_replay_snapshot(inline_match, inline_summary, game_version="s0-v0", git_sha=COMMIT)
    require_equal(replay.hold_replay(external, days=None, reason="s0 recovery hold", created_by="s0")["replay_id"],
                  external, "replay hold")
    issue = app.feedback.create_public_issue(
        alice, kind="bug", title="S0 synthetic report", body="S0 synthetic attachment",
        replay_id=replay.get_replay(external)["replay_ref"], game_version="s0-v1",
    )["id"]
    attachment, url = app.attachment.save_attachment(alice, PNG, declared_name="synthetic.png")
    app.attachment.attach_to_issue(attachment, issue)
    # Delete the newest match to stand up a real sqlite_sequence vs MAX(id) gap.
    deleted_match_seq = db.save_match_summary({"mode": "s0-deleted", "ended_at": STAMP})
    with closing(db.get_db_connection()) as conn:
        conn.execute("DELETE FROM matches WHERE id = ?", (deleted_match_seq,))
        conn.commit()
    return Fixture(alice, bob, run_id, history["id"], match, external, inline, issue,
                   attachment, url.rsplit("/", 1)[-1], deleted_match_seq)
