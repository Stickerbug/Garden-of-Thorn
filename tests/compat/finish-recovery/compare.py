"""Real casual finish → owned SQLite/replay generation → frozen HTTPS read and next match ID."""
from __future__ import annotations

import argparse
from contextlib import closing, redirect_stdout
import importlib.util
import json
import os
from pathlib import Path
from secrets import token_hex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
COMPAT = HERE.parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(COMPAT / part) for part in ('host', 'data', 'match-finish')] + [str(HERE)]
from compare import PIN, check_oracle, configure, install_audit, load_replay_module  # shared host helpers
from match_wire import first_diff
from observations import FinishStorage, REWARD_CATALOG_DDL, REWARD_USER_COLUMNS, financial_view, match_waterline
from observations import expected_reward_schema, open_read, read_through_https, replay_payload, require_schema
from observations import schema_catalog, whole_database
from snapshot_support import Storage, file_manifest, json_bytes, require_equal, sha256

ARMS = ('oracle', 'oracle-repeat', 'candidate')
KEEP = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'TMPDIR'}
ACTIVE_CODE = (
    'app.py', 'db.py', 'cards.py', 'game_engine.py', 'gtn/storage/replay_core.py',
    'gtn/application/account_integrity.py', 'gtn/application/pvp_economy.py',
    'gtn/storage/rank_cards.py', 'gtn/storage/rank_settlement.py', 'gtn/transport/rank_http.py',
    'gtn/application/admin_jobs.py', 'gtn/application/battle_pass.py',
    'gtn/rules/story_engine.py', 'gtn/application/story/story_score.py', 'gtn/rules/story_verify.py',
    'gtn/rules/story_mode.py', 'gtn/transport/story_http.py', 'gtn/storage/story_progress.py',
    'gtn/storage/story_runs.py', 'gtn/application/story/solo_runs.py',
    'gtn/content/solo_local_bundle.py', 'gtn/content/worker_bundle.py',
    'gtn/content/story/__init__.py', 'gtn/content/story/story_content.py',
    'gtn/content/story/story_content_model.py', 'gtn/content/story/story_character_content.py',
    'gtn/content/story/story_events_12.py',
    'gtn/transport/thorn_dew_http.py', 'gtn/storage/thorn_dew_checkin.py',
    'gtn/transport/battle_pass_http.py', 'gtn/storage/title_shop.py',
    'gtn/transport/title_http.py', 'gtn/storage/title_editor.py',
    'gtn/application/story/story_local.py',
    'gtn/application/admin_community.py', 'gtn/storage/story_checkpoints.py',
    'gtn/application/admin_replay.py', 'gtn/storage/friendships.py',
    'gtn/infrastructure/ai_local_bridge.py', 'gtn/application/ai_training_capture.py',
    'gtn/storage/leaderboard.py', 'gtn/transport/leaderboard_http.py',
    'gtn/transport/keybindings_http.py', 'gtn/infrastructure/security.py',
    'gtn/storage/story_coop.py', 'gtn/transport/admin_console_http.py',
    'gtn/application/admin_commands.py', 'gtn/infrastructure/r2_mods.py',
    'gtn/__init__.py', 'gtn/application/replay_capture.py',
    'gtn/rules/__init__.py', 'gtn/rules/counter_resolution.py',
    'gtn/minigames/__init__.py', 'gtn/minigames/minigame_2048.py',
    'gtn/minigames/minigame_2048_service.py', 'gtn/minigames/minigame_registry.py',
    'gtn/minigames/minigame_suika_service.py', 'gtn/minigames/leisure_sessions.py',
    'gtn/minigames/leisure_ticket.py', 'gtn/minigames/leisure_ticket_settlement.py',
    'gtn/transport/leisure_ticket_http.py',
    'gtn/application/feedback/__init__.py', 'gtn/application/feedback/public_feedback.py',
    'gtn/application/feedback/feedback_attachments.py',
    'gtn/transport/public_feedback_http.py', 'gtn/storage/cosmetics/card_skins.py',
    'gtn/application/afdian_service.py', 'gtn/application/currency_risk.py',
    'gtn/application/mod_unlocks.py', 'gtn/transport/feedback_pages_http.py',
    'gtn/rules/rank_system.py', 'gtn/storage/story_history.py',
    'gtn/storage/chat_messages.py', 'gtn/transport/afdian_http.py',
    'gtn/storage/direct_messages.py', 'gtn/transport/legacy_feedback_http.py',
    'gtn/transport/social_http.py', 'gtn/storage/legacy_feedback.py',
    'gtn/content/story_coop_content.py', 'gtn/rules/story_coop_live.py',
    'gtn/rules/story_coop.py', 'gtn/rules/story_coop_combat.py', 'gtn/rules/story_coop_engine.py',
    'gtn/storage/match_projection.py', 'gtn/transport/replay_http.py',
    'gtn/application/story/__init__.py', 'gtn/application/story/story_admin.py',
    'gtn/application/story/story_discovery.py', 'gtn/rules/story_progress.py',
    'gtn/content/font_subsets.py', 'gtn/content/common_zh_chars.py',
    'game_engine_2v2.py', 'game_engine_urf.py', 'gtn/rules/turn_start.py',
    'gtn/transport/community_http.py', 'gtn/application/community_ops.py',
    'atomic_registry.py', 'gtn/rules/atomic_catalog.py', 'gtn/rules/attack_hit_scaling.py',
    'gtn/transport/minigame_http.py',
    'gtn/application/match_mode.py', 'gtn/application/room.py', 'gtn/application/ranked_availability.py',
    'gtn/rules/battle_log.py', 'gtn/rules/damage_log.py',
    'gtn/application/rematch.py', 'gtn/rules/infinite_pool.py', 'gtn/rules/team_projection.py',
    'gtn/application/match_launch.py', 'gtn/application/seat_refill.py',
    'gtn/storage/keybindings.py', 'gtn/storage/ordered_decks.py', 'gtn/storage/fancy_decks.py',
    'gtn/content/title_styles.py', 'gtn/content/title_shop_catalog.py',
    'gtn/storage/cosmetics/__init__.py', 'gtn/storage/cosmetics/backgrounds.py',
    'gtn/storage/cosmetics/eye_styles.py', 'gtn/storage/cosmetics/mouth_styles.py',
    'gtn/storage/cosmetics/player_skins.py', 'gtn/transport/cosmetics_http.py',
    'gtn/transport/account_progression_http.py', 'gtn/application/reward_status.py',
    'gtn/storage/achievements.py', 'gtn/application/achievement_flags.py',
    'gtn/transport/feedback_handling_http.py', 'gtn/transport/admin_stats_http.py',
    'gtn/storage/moderation.py', 'gtn/storage/card_stats.py', 'gtn/transport/account_integrity_http.py',
    'gtn/transport/auth_http.py', 'gtn/storage/card_shop.py',
    'gtn/transport/site_shell_http.py', 'gtn/transport/admin_auth_http.py', 'gtn/storage/titles.py',
    'gtn/transport/content_http.py', 'gtn/transport/admin_ops_http.py', 'gtn/storage/rank_gr.py',
    'gtn/transport/solo_local_http.py', 'gtn/transport/deck_http.py', 'gtn/transport/coop_demo_http.py',
    'gtn/transport/chat_socket.py', 'gtn/application/admin_console_aux.py', 'gtn/storage/admin_accounts.py',
    'gtn/rules/damage_types.py', 'gtn/rules/reality_events.py',
    'gtn/infrastructure/runtime_errors.py', 'gtn/infrastructure/runtime_budget.py',
    'gtn/application/admin_command_runtime.py', 'gtn/storage/schema.py',
    'gtn/transport/app_session_socket.py', 'gtn/storage/achievement_backfill.py',
    'gtn/storage/economy_ops.py', 'gtn/application/room_timing.py',
    'gtn/transport/game_action_socket.py', 'gtn/storage/user_accounts.py',
    'gtn/rules/formal_logic.py', 'gtn/rules/formal_logic_runtime.py',
    'gtn/rules/story_journal.py', 'gtn/rules/story_errors.py',
    'gtn/rules/story_cards.py', 'gtn/application/room_disconnect.py',
    'gtn/content/mod_i18n.py', 'gtn/application/chat_history_runtime.py',
    'gtn/content/card_i18n.py', 'gtn/application/mod_loadout_runtime.py',
    'gtn/rules/official_statuses.py', 'gtn/application/pending_response_projection.py',
    'gtn/content/text_moderation.py', 'gtn/application/room_match_loadout.py',
    'gtn/storage/user_roles.py',
    'gtn/application/chat_recall_runtime.py', 'gtn/storage/social_identity.py',
    'gtn/application/chat_input_runtime.py',
    'gtn/application/spectator_projection.py', 'gtn/storage/client_settings.py',
    'gtn/application/reconnect_candidates.py', 'gtn/storage/match_account_rebuild.py',
    'gtn/storage/match_records.py',
    'gtn/content/achievement_catalog.py', 'gtn/content/achievement_i18n.json',
)


def load_fixture(name: str, relative: str) -> Any:
    """Both accepted runners are called by unique aliases, never by executing their mains."""
    spec = importlib.util.spec_from_file_location(name, COMPAT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in KEEP}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL='')
    return env


def start_host(tree: Path, boot: Path, storage: Storage) -> tuple[Any, Any]:
    configure(boot, False)
    if storage.root != boot:
        storage.configure()
        os.environ['GTN_REPLAY_EXPORT_DIR'] = str(storage.replays)
    os.environ['GTN_INSTANCE_ID'] = 'synthetic-match-finish'
    sys.path.insert(0, str(tree))
    import eventlet

    eventlet.monkey_patch()
    import mod_loader

    # Same real extractor and relative asset URLs as the accepted finish fixture.
    mod_loader.STATIC_MOD_ASSET_DIR = str(boot / 'mod-card-art')
    import app as svc
    import db

    replay_core = load_replay_module(tree)
    assert all(Path(part.__file__).resolve().parent == tree for part in (svc, db))
    assert svc.DB_AVAILABLE and svc.socketio.async_mode == 'eventlet'
    require_equal(Path(db.DB_PATH).resolve(), storage.database, 'owned host database')
    require_equal(Path(replay_core.replay_blob_root()).resolve(), storage.replays, 'owned replay root')
    assert any((boot / 'mod-card-art').glob('*.svg')), 'production extractor did not use the owned asset cache'
    return svc, db


def freeze_finish(root: Path, tree: Path, finish: Any, forward: Any) -> dict[str, Any]:
    live, archive = FinishStorage(root / 'live'), Storage(root / 'archive')
    live.root.mkdir(exist_ok=False)
    svc, db = start_host(tree, live.root, live)
    with closing(db.get_db_connection()) as keeper, closing(open_read(live.database)) as pre_reader:
        require_equal(tuple(keeper.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()), (0, 0, 0),
                      'no earlier WAL frames at the start of this fixture')
        # Hold the pre-match read transaction until backup, so that committed
        # terminal rows are demonstrably newer than the main-file checkpoint.
        pre_reader.execute('BEGIN')
        require_equal(match_waterline(pre_reader), [0, 0, 0, 0], 'initial match/object waterline')
        trace = finish.run_case(svc, db)
        require_equal(match_waterline(pre_reader), [0, 0, 0, 0], 'pre-match read transaction did not advance')
        require_equal(match_waterline(keeper), [1, 2, 1, 1], 'committed real finish and settlement')
        wal = live.database.with_name(live.database.name + '-wal')
        assert wal.stat().st_size > 32, 'missing real committed WAL frames'
        main_only = root / 'main-only.sqlite'
        shutil.copyfile(live.database, main_only)
        with closing(open_read(main_only)) as main:
            require_equal(match_waterline(main), [0, 0, 0, 0], 'main file alone did not include the terminal writes')

        # All case inputs, terminal receipts and in-process participant reads
        # have returned. No app writer is started for another room or after
        # this point. A held reader is not a writer. Verify logical DB/object
        # state across backup; the subprocess then exits before old startup.
        logical = whole_database(live.database)
        ids = trace['summary']['player_ids']
        finance = financial_view(live.database, logical, ids)
        _, _, _, replay = replay_payload(live, trace)
        files = forward.freeze(keeper, live, archive)
        require_equal(files['objects']['replays'], {replay['key']: replay['file']}, 'exactly one same-generation replay')
        require_equal(files['objects'], file_manifest(live)['objects'], 'objects unchanged during archive freeze')
        require_equal(whole_database(live.database), logical, 'no logical writes during archive freeze')
        require_equal(whole_database(archive.database), logical, 'backup includes the exact committed WAL generation')
        require_equal(file_manifest(archive), files, 'archive remained intact after verification')
    db.release_wal_keeper()
    return {'trace': trace, 'logical': logical, 'files': files, 'replay': replay,
            'financial_sha256': sha256(json_bytes(finance)), 'wal_witness': [0, 1]}


def delta_tables(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    old, new = before['row_sha256'], after['row_sha256']
    return sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))


def append_one(db: Any, storage: Storage, before: dict[str, Any], trace: dict[str, Any]) -> int:
    """Exercise the frozen native AUTOINCREMENT write, not a second match or payout."""
    previous = before['sequence']['matches']
    require_equal(previous, trace['summary']['match_id'], 'old writer starts at the carried match high-water mark')
    with closing(open_read(storage.database)) as conn:
        original = conn.execute('SELECT * FROM matches WHERE id=?', (previous,)).fetchone()
        assert original is not None
    next_id = db.save_match_summary({'mode': 's5-finish-recovery-id-probe', 'ended_at': db.utc_now()})
    require_equal(next_id, previous + 1, 'frozen native write allocated a fresh match ID')
    after = whole_database(storage.database)
    require_equal(after['schema_sha256'], before['schema_sha256'], 'native append did not change schema')
    require_equal(after['sequence'], {**before['sequence'], 'matches': next_id}, 'only the matches sequence advanced')
    require_equal(delta_tables(before, after), ['matches'], 'native ID append wrote no other table')
    require_equal(after['row_counts'], {**before['row_counts'], 'matches': 1 + before['row_counts']['matches']},
                  'only one new native match row')
    with closing(open_read(storage.database)) as conn:
        require_equal(conn.execute('SELECT * FROM matches WHERE id=?', (previous,)).fetchone(),
                      original, 'prior real terminal row not overwritten')
        require_equal(conn.execute('SELECT mode FROM matches WHERE id=?', (next_id,)).fetchone()[0],
                      's5-finish-recovery-id-probe', 'one marker row in the disposable restored library')
    return next_id


def recover_closed_writer(root: Path, proof: dict[str, Any], finish: Any, forward: Any) -> dict[str, Any]:
    archive, restored = (Storage(root / tag) for tag in ('archive', 'restored'))
    forward.restore(archive, restored, proof['files'])
    require_equal(whole_database(restored.database), proof['logical'], 'pre-boot restored SQLite schema, rows and sequences')
    boot = root / 'old-host'
    boot.mkdir(exist_ok=False)
    svc, db = start_host(ORACLE.resolve(strict=True), boot, restored)
    trace = proof['trace']
    ids = trace['summary']['player_ids']
    boot_state = whole_database(restored.database)
    require_equal(boot_state['schema_sha256'], proof['logical']['schema_sha256'], 'old startup schema')
    require_equal(boot_state['pragma'], proof['logical']['pragma'], 'old startup SQLite modes')
    finance = financial_view(restored.database, boot_state, ids)
    require_equal(sha256(json_bytes(finance)), proof['financial_sha256'], 'frozen startup preserved financial and ID state')
    replay = replay_payload(restored, trace)
    require_equal(replay[3], proof['replay'], 'the exact external replay in the same restored generation')
    tls_adapter = load_fixture('finish_recovery_tls', 'reconnect/probe.py').TLSListener
    seats, rewards_ddl, https_state = read_through_https(svc, root / 'gtn-reconnect-tls', tls_adapter, finish.NAMES,
                                                       finish.PASSWORD, trace, finance, replay, restored.database, boot_state)
    read_state = whole_database(restored.database)
    require_equal(read_state, https_state, 'exact final DB state after the HTTPS listener closed')
    # The HTTPS observer already checked the exact possible DDL during the
    # rewards GET. Login auth/device bookkeeping is separate from asset rows.
    require_equal(read_state['pragma'], boot_state['pragma'], 'old HTTPS SQLite modes')
    check_equal(finance, financial_view(restored.database, read_state, ids), 'frozen HTTPS financial/replay rows')
    require_equal(file_manifest(restored)['objects'], proof['files']['objects'], 'frozen HTTP did not rewrite any restored object')
    next_id = append_one(db, restored, read_state, trace)
    require_equal(file_manifest(restored)['objects'], proof['files']['objects'], 'native append did not write an object')
    require_equal(file_manifest(archive), proof['files'], 'the anchored source generation remained unchanged')
    db.release_wal_keeper()
    return {'seats': seats, 'next_match_id': next_id, 'restored_from_wal': True,
            'rewards_status_ddl': rewards_ddl,
            'boot_changed_tables': delta_tables(proof['logical'], boot_state),
            'http_changed_tables': delta_tables(boot_state, read_state)}


def internal_worker(mode: str, arm: str, root: Path, nonce: str) -> dict[str, Any]:
    root = root.resolve(strict=True)
    assert root.parent == Path(tempfile.gettempdir()).resolve(strict=True)
    assert root.name.startswith('gtn-finish-recovery-') and (root / 'owner').read_text(encoding='ascii') == nonce
    assert Path.cwd().resolve() == root and arm in ARMS
    work = root / arm
    assert work.resolve(strict=True) == work and work.is_dir()
    install_audit(work)
    finish = load_fixture('finish_recovery_match', 'match-finish/compare.py')
    forward = load_fixture('finish_recovery_forward', 'recovery-forward/compare.py')
    if mode == 'produce':
        tree = CANDIDATE if arm == 'candidate' else ORACLE
        return freeze_finish(work, tree.resolve(strict=True), finish, forward)
    assert mode == 'recover'
    return recover_closed_writer(work, json.load(sys.stdin), finish, forward)


def invoke(mode: str, arm: str, root: Path, nonce: str, req: dict[str, Any]) -> dict[str, Any]:
    argv = (sys.executable, '-I', '-X', 'utf8', '-B', str(Path(__file__).resolve()),
            '--worker', mode, arm, str(root), nonce)
    result = subprocess.run(argv, cwd=root, env=environment(), input=json_bytes(req), capture_output=True,
                            timeout=175 if mode == 'produce' else 50)
    if result.returncode:
        raise RuntimeError(f'{arm}/{mode}: exit {result.returncode}\n{result.stderr[-11000:].decode("utf-8", errors="replace")}')
    return json.loads(result.stdout)


def issue_certificate(root: Path) -> None:
    pwsh = shutil.which('pwsh')
    if not pwsh:
        raise RuntimeError('the existing temporary loopback CA helper requires PowerShell 7.4+')
    root.mkdir(exist_ok=False)
    result = subprocess.run((pwsh, '-NoLogo', '-NoProfile', '-NonInteractive', '-File',
                             str(COMPAT / 'reconnect' / 'loopback-cert.ps1'), '-OutputDirectory', str(root)),
                            cwd=root, env=environment(), capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError(f'temporary loopback CA helper: exit {result.returncode}\n'
                           + result.stderr[-4000:].decode('utf-8', errors='replace'))


def offline_check_reward_schema() -> None:
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)')
        conn.execute('CREATE TABLE unrelated (id INTEGER)')
        before = schema_catalog(conn)
        expected, added = expected_reward_schema(before)
        require_equal(added, [name for name, _, _ in REWARD_USER_COLUMNS], 'offline added users columns')
        require_equal(sorted(expected.keys() - before.keys()), ['card_skin_catalog', 'sqlite_autoindex_card_skin_catalog_1'],
                      'offline exact catalog and index additions')
        for name, column, _ in REWARD_USER_COLUMNS:
            conn.execute(f'ALTER TABLE users ADD COLUMN {name} {column}')
        conn.execute(REWARD_CATALOG_DDL)
        require_schema(schema_catalog(conn), expected, 'offline expected DDL')
        require_equal(expected_reward_schema(expected), (expected, []), 'offline next rewards read changes nothing')
        for sql, unexpected in (('ALTER TABLE users ADD COLUMN unexpected TEXT', 'users'),
                                ('CREATE INDEX unexpected_index ON unrelated(id)', 'unexpected_index'),
                                ('CREATE TABLE unexpected_table (id INTEGER)', 'unexpected_table')):
            conn.execute('SAVEPOINT extra_ddl')
            conn.execute(sql)
            try:
                require_schema(schema_catalog(conn), expected, 'offline unexpected DDL')
            except AssertionError as exc:
                assert repr(unexpected) in str(exc)
            else:
                raise AssertionError('offline schema guard accepted ' + unexpected)
            finally:
                conn.execute('ROLLBACK TO extra_ddl')
                conn.execute('RELEASE extra_ddl')


def offline_check() -> dict[str, Any]:
    """Tiny SQL/object test: no host imports, cookies, network or real match."""
    forward = load_fixture('finish_recovery_forward', 'recovery-forward/compare.py')
    finish = load_fixture('finish_recovery_match', 'match-finish/compare.py')
    assert callable(finish.run_case) and finish.PIN == PIN
    assert callable(load_fixture('finish_recovery_tls', 'reconnect/probe.py').TLSListener)
    with tempfile.TemporaryDirectory(prefix='gtn-finish-recovery-offline-') as name:
        root = Path(name).resolve(strict=True)
        live, archive, restored = FinishStorage(root / 'live'), Storage(root / 'archive'), Storage(root / 'restored')
        live.root.mkdir()
        for folder in (live.attachments, live.replays, live.titles):
            folder.mkdir()
        with closing(sqlite3.connect(live.database)) as keeper:
            assert keeper.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal'
            keeper.execute('CREATE TABLE receipt (id INTEGER PRIMARY KEY AUTOINCREMENT, amount INTEGER)')
            keeper.commit()
            keeper.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            keeper.execute('INSERT INTO receipt(amount) VALUES (90)')
            keeper.commit()
            (live.replays / 'synthetic.bin').write_bytes(b'gtn-finish-recovery-offline-only')
            assert live.database.with_name(live.database.name + '-wal').stat().st_size > 32
            files = forward.freeze(keeper, live, archive)
        forward.restore(archive, restored, files)
        with closing(sqlite3.connect(restored.database)) as conn:
            assert conn.execute('SELECT * FROM receipt').fetchall() == [(1, 90)]
        try:
            forward.restore(archive, restored, files)
        except FileExistsError:
            require_equal(file_manifest(restored), files, 'offline restore did not clobber the target')
        else:
            raise AssertionError('offline restore clobbered the occupied target')
    offline_check_reward_schema()
    assert 'app' not in sys.modules and 'db' not in sys.modules
    return {'offline': 'PASS', 'app_imported': False, 'real_game': False, 'network': False,
            'reward_schema_guard': 'PASS', 'unexpected_ddl_rejected': 3}


def check_equal(old: dict[str, Any], new: dict[str, Any], label: str) -> None:
    difference = first_diff(old, new, path=label)
    assert difference is None, difference


def main() -> None:
    assert sys.flags.dont_write_bytecode and __debug__, 'use -I -X utf8 -B (without optimization)'
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--offline-check', action='store_true', help='no app import or network')
    actions.add_argument('--aa-only', action='store_true', help='run two complete frozen arms only')
    actions.add_argument('--worker', nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.offline_check:
        report = offline_check()
    elif args.worker:
        assert sys.flags.isolated
        with redirect_stdout(sys.stderr):
            report = internal_worker(args.worker[0], args.worker[1], Path(args.worker[2]), args.worker[3])
    else:
        assert sys.flags.isolated, 'start the coordinator with the isolated interpreter'
        oracle = ORACLE.resolve(strict=True)
        assert oracle != CANDIDATE
        check_oracle(oracle)
        identity = {name: sha256((CANDIDATE / name).read_bytes()) for name in ACTIVE_CODE}
        started = perf_counter()
        arms = ARMS[:2] if args.aa_only else ARMS
        with tempfile.TemporaryDirectory(prefix='gtn-finish-recovery-') as name:
            root = Path(name).resolve(strict=True)
            nonce = token_hex(16)
            (root / 'owner').write_text(nonce, encoding='ascii')
            trace, recovered, reported = None, None, {}
            for arm in arms:
                arm_start = perf_counter()
                work = root / arm
                work.mkdir(exist_ok=False)
                proof = invoke('produce', arm, root, nonce, {})
                # Stop at the first producer difference before operating an old reader.
                if trace is not None:
                    check_equal(trace, proof['trace'], f'{arm}/terminal')
                produced = perf_counter()
                issue_certificate(work / 'gtn-reconnect-tls')
                observation = invoke('recover', arm, root, nonce, proof)
                if recovered is not None:
                    check_equal(recovered, observation, f'{arm}/restored')
                else:
                    trace, recovered = proof['trace'], observation
                reported[arm] = {'finish_seconds': round(produced - arm_start, 3),
                                 'recovery_seconds': round(perf_counter() - produced, 3)}
                print(f'{arm}: equal; {reported[arm]}', file=sys.stderr, flush=True)
            assert trace is not None and recovered is not None
            report = {'status': 'PASS', 'oracle': PIN, 'candidate_source_sha256': identity,
                      'arms': reported, 'wall_seconds': round(perf_counter() - started, 3),
                      'normalized_finish_sha256': sha256(json_bytes(trace)),
                      'normalized_recovery_sha256': sha256(json_bytes(recovered)),
                      'wal_main_vs_backup_terminal_rows': proof['wal_witness'],
                      'observed': recovered, 'match_rewards': trace['records']['reward_participants'],
                      'match_id': trace['summary']['match_id'], 'replay_id': trace['summary']['replay_id']}
        check_oracle(oracle)
        require_equal({name: sha256((CANDIDATE / name).read_bytes()) for name in ACTIVE_CODE}, identity,
                      'candidate source did not change during the lease')
    print(json_bytes(report).decode('utf-8'))


if __name__ == '__main__':
    main()
