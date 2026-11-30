"""Run the checked-in synthetic probes; no installation, production URL or data input."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT.with_name('GTN-audit-source')
PIN = '0e233ac09f5f1802488981a897b0900b59b7fc7d'
CANDIDATE_FINGERPRINT = 'gtn-candidate-v2'
PROXY_CONTRACT = 'a2c28abfe9eb0a1d67e4ad742c53019156c1692c61a6e2d1d6376ed6ed5d1fe9'
TEAM_WIRE_CONTRACT = '4e644226f4a4f66f7f18f63fde1a326592dce2e0f768bad2da34aecf2914ca5e'
FINISH_RECOVERY_SOURCES = (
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
COMPAT = ROOT / 'tests' / 'compat'
SYSTEM_KEYS = {
    'PATH', 'PATHEXT', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC',
    'TMP', 'TEMP', 'TMPDIR', 'HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA',
    'PROGRAMDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'LANG', 'LC_ALL',
}
SKIPS = re.compile(r'^OK \(skipped=\d+\)$|(?:^|\s)\d+ skipped(?:,|\s|$)', re.MULTILINE)


@dataclass(frozen=True)
class Gate:
    name: str
    argv: tuple[str, ...] | None
    required_option: str | None = None
    timeout: int = 180
    dependencies: tuple[str, ...] = ()


def clean_environment() -> dict[str, str]:
    return {
        **{key: value for key, value in os.environ.items() if key.upper() in SYSTEM_KEYS},
        'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONNOUSERSITE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_NO_LAZY_FETCH': '1', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_ALLOW_PROTOCOL': '',
    }


def python(executable: str | Path, *argv: str) -> tuple[str, ...]:
    # Both switches propagate to an interpreter that does not inherit this runner's config.
    return (str(executable), '-X', 'utf8', '-B', *argv)


def gates(args: argparse.Namespace) -> list[Gate]:
    audit = sys.executable
    browser = args.browser_python
    asgi = args.asgi_python
    run_id = f'gate-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}'
    edge = ('--edge', str(args.edge)) if args.edge else ()
    prefix = 'tests/compat/'
    return [
        Gate('gate-scheduler', python(audit, prefix + 'test_local_gates.py')),
        Gate('timing-unit', python(audit, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                                 prefix + 'transport/test_http_timing.py')),
        Gate('log-unit', python(audit, '-m', 'unittest', 'discover', '-v', '-s', prefix + 'delivery')),
        Gate('rule-oracle', python(audit, prefix + 'rules/compare.py')),
        Gate('shared-counter', python(audit, '-I', prefix + 'shared-counter/compare.py'), timeout=150),
        Gate('turn-start', python(audit, '-I', prefix + 'turn-start/probe.py'), timeout=150),
        Gate('atomic-registry', python(audit, '-I', prefix + 'atomic-registry/compare.py'), timeout=150),
        Gate('attack-hit-scaling', python(audit, '-I', prefix + 'attack-hit-scaling/compare.py'), timeout=150),
        Gate('prediction-trace', python(audit, prefix + 'prediction/check.py')),
        Gate('prediction-unit', python(audit, prefix + 'prediction/check.py', '--suite', 'candidate')),
        Gate('behavior-regression', python(audit, prefix + 'regression.py')),
        Gate('structure-regression', python(audit, prefix + 'regression.py', '--structure')),
        Gate('minigame-regression', python(audit, prefix + 'regression.py', '--minigames')),
        Gate('minigame-package', python(audit, '-I', prefix + 'minigame-package/compare.py'), timeout=210),
        Gate('community-regression', python(audit, prefix + 'regression.py', '--community')),
        Gate('cosmetics-regression', python(audit, prefix + 'regression.py', '--cosmetics')),
        Gate('leisure-feedback-regression', python(audit, prefix + 'regression.py', '--leisure-feedback')),
        Gate('feedback-assets-regression', python(audit, prefix + 'regression.py', '--feedback-assets')),
        Gate('feedback-services-regression', python(audit, prefix + 'regression.py', '--feedback-services')),
        Gate('chat-story-sponsor-regression', python(audit, prefix + 'regression.py', '--chat-story-sponsor')),
        Gate('legacy-social-story-regression', python(audit, prefix + 'regression.py', '--legacy-social-story')),
        Gate('social-coop-regression', python(audit, prefix + 'regression.py', '--social-coop')),
        Gate('replay-match-regression', python(audit, prefix + 'regression.py', '--replay-match')),
        Gate('admin-replay-coop-regression', python(audit, prefix + 'regression.py', '--admin-replay-coop')),
        Gate('admin-catalog-r2-regression', python(audit, prefix + 'regression.py', '--admin-catalog-r2')),
        Gate('rank-economy-regression', python(audit, prefix + 'regression.py', '--rank-economy')),
        Gate('leaderboard-keybindings-regression', python(audit, prefix + 'regression.py', '--leaderboard-keybindings')),
        Gate('admin-jobs-pass-regression', python(audit, prefix + 'regression.py', '--admin-jobs-pass')),
        Gate('pass-title-ai-regression', python(audit, prefix + 'regression.py', '--pass-title-ai')),
        Gate('title-story-local-regression', python(audit, prefix + 'regression.py', '--title-story-local')),
        Gate('admin-community-story-checkpoints-regression',
             python(audit, prefix + 'regression.py', '--admin-community-story-checkpoints')),
        Gate('admin-replay-friendships-regression', python(audit, prefix + 'regression.py', '--admin-replay-friendships')),
        Gate('dew-story-regression', python(audit, prefix + 'regression.py', '--dew-story')),
        Gate('story-boundary-dew-regression', python(audit, prefix + 'regression.py', '--story-boundary-dew')),
        Gate('story-run-storage-regression', python(audit, prefix + 'regression.py', '--story-run-storage')),
        Gate('solo-story-boundary-regression', python(audit, prefix + 'regression.py', '--solo-story-boundary')),
        Gate('account-progression-regression', python(audit, prefix + 'regression.py', '--account-progression')),
        Gate('integrity-cosmetics-regression', python(audit, prefix + 'regression.py', '--integrity-cosmetics')),
        Gate('admin-feedback-minigame-regression', python(audit, prefix + 'regression.py', '--feedback-admin-minigame')),
        Gate('auth-regression', python(audit, prefix + 'regression.py', '--auth-regression')),
        Gate('site-shell-title-regression', python(audit, prefix + 'regression.py', '--site-shell-title')),
        Gate('content-admin-regression', python(audit, prefix + 'regression.py', '--content-admin')),
        Gate('decks-story-coop-regression', python(audit, prefix + 'regression.py', '--decks-story-coop')),
        Gate('batch34-slices-regression', python(audit, prefix + 'regression.py', '--batch34-slices')),
        Gate('batch35-runtime-regression', python(audit, prefix + 'regression.py', '--batch35-runtime')),
        Gate('batch36-runtime-regression', python(audit, prefix + 'regression.py', '--batch36-runtime')),
        Gate('batch37-runtime-regression', python(audit, prefix + 'regression.py', '--batch37-runtime')),
        Gate('batch38-runtime-regression', python(audit, prefix + 'regression.py', '--batch38-runtime')),
        Gate('batch39-runtime-regression', python(audit, prefix + 'regression.py', '--batch39-runtime')),
        Gate('batch40-runtime-regression', python(audit, prefix + 'regression.py', '--batch40-runtime')),
        Gate('batch41-runtime-regression', python(audit, prefix + 'regression.py', '--batch41-runtime')),
        Gate('batch42-runtime-regression', python(audit, prefix + 'regression.py', '--batch42-runtime')),
        Gate('batch43-runtime-regression', python(audit, prefix + 'regression.py', '--batch43-runtime')),
        Gate('batch44-runtime-regression', python(audit, prefix + 'regression.py', '--batch44-runtime')),
        Gate('batch45-runtime-regression', python(audit, prefix + 'regression.py', '--batch45-runtime')),
        Gate('batch46-runtime-regression', python(audit, prefix + 'regression.py', '--batch46-runtime')),
        Gate('batch47-runtime-regression', python(audit, prefix + 'regression.py', '--batch47-runtime')),
        Gate('batch48-runtime-regression', python(audit, prefix + 'regression.py', '--batch48-runtime')),
        Gate('batch49-runtime-regression', python(audit, prefix + 'regression.py', '--batch49-runtime')),
        Gate('batch52-match-records', python(audit, prefix + 'regression.py', '--batch52-match-records')),
        Gate('story-content-scenarios', python(audit, prefix + 'content/compare_content.py',
                                             '--scenario', 'story-solo', '--scenario', 'coop-public', '--scenario', 'coop-engine')),
        Gate('content-oracle', python(audit, prefix + 'content/compare_content.py')),
        Gate('data-oracle', python(audit, '-I', prefix + 'data/snapshot_restore.py', '--source', 'oracle')),
        Gate('data-candidate', python(audit, '-I', prefix + 'data/snapshot_restore.py', '--source', 'candidate')),
        Gate('recovery-oracle', python(audit, '-I', prefix + 'recovery/check_synthetic_sqlite_pack.py', '--source', 'oracle')),
        Gate('recovery-candidate', python(audit, '-I', prefix + 'recovery/check_synthetic_sqlite_pack.py', '--source', 'candidate')),
        Gate('object-epoch-oracle', python(audit, '-I', prefix + 'object-epoch/check.py', '--source', 'oracle')),
        Gate('object-epoch-candidate', python(audit, '-I', prefix + 'object-epoch/check.py', '--source', 'candidate')),
        Gate('recovery-forward', python(audit, '-I', prefix + 'recovery-forward/compare.py')),
        Gate('blocking-lane', python(audit, '-I', prefix + 'blocking-lane/test_blocking_lane.py')),
        Gate('pong-port', python(audit, '-I', prefix + 'asgi/test_latency_pong.py', '--verify-current')),
        Gate('maintenance-port', python(asgi, '-I', prefix + 'maintenance-port/test_maintenance_notice.py',
                                        '--http', '--verify-current') if asgi else None, '--asgi-python'),
        Gate('host-wire', python(audit, prefix + 'host/compare.py', '--wire', '--timing-enabled')),
        Gate('match-wire', python(audit, prefix + 'host/match_wire.py', '--aa', '--with-log-adapter'), timeout=300),
        Gate('team-wire-aa', python(audit, prefix + 'team-wire/probe.py', '--loopback', 'oracle-aa')
             if args.with_reconnect else None, '--with-reconnect', 150),
        Gate('team-wire-ab', python(audit, prefix + 'team-wire/probe.py', '--loopback', 'candidate',
                                      '--oracle-aa-sha', TEAM_WIRE_CONTRACT)
             if args.with_reconnect else None, '--with-reconnect', 150, dependencies=('team-wire-aa',)),
        Gate('room-clock', python(audit, prefix + 'coalescer/probe.py'), timeout=300),
        Gate('room-mix-baseline', python(audit, prefix + 'coalescer/mix.py'), timeout=300),
        Gate('match-finish', python(audit, prefix + 'match-finish/compare.py', '--aa'), timeout=260),
        Gate('finish-recovery-unit', python(audit, '-I', prefix + 'finish-recovery/compare.py', '--offline-check')),
        Gate('finish-recovery', python(audit, '-I', prefix + 'finish-recovery/compare.py')
             if args.with_finish_recovery else None, '--with-finish-recovery', 900),
        Gate('replay-capture', python(audit, prefix + 'replay-capture/probe.py'), timeout=240),
        Gate('replay-errors', python(audit, prefix + 'replay-errors/compare.py')),
        Gate('leaderboard-contract', python(audit, '-I', prefix + 'leaderboard/check.py', '--check-only')),
        Gate('leaderboard-seek', python(audit, '-I', prefix + 'leaderboard-seek/probe.py')),
        Gate('ui-fixture', python(audit, '-m', 'unittest', 'discover', '-s', prefix + 'ui', '-p', 'test_fixture.py')),
        Gate('proxy-host-unit', python(audit, '-m', 'unittest', 'discover', '-s', prefix + 'proxy-host',
                                       '-p', 'test_bridge.py')),
        Gate('host-reconnect', python(audit, prefix + 'reconnect/probe.py')
             if args.with_reconnect else None, '--with-reconnect', 320),
        Gate('proxy-host-aa', python(audit, prefix + 'proxy-host/probe.py', '--stage', 'aa')
             if args.with_reconnect else None, '--with-reconnect', 360),
        Gate('proxy-host-ab', python(audit, prefix + 'proxy-host/probe.py', '--stage', 'ab', '--expect-aa',
                                     PROXY_CONTRACT)
             if args.with_reconnect else None, '--with-reconnect', 360, dependencies=('proxy-host-aa',)),
        Gate('startup-fixture', python(audit, '-m', 'unittest', 'discover', '-s', prefix + 'startup', '-p', 'test_startup_fixture.py')),
        Gate('pack-import-unit', python(audit, prefix + 'pack-cache/test_import_cache.py')),
        Gate('pack-import-wire', python(audit, prefix + 'pack-cache/probe.py', '--namespace-layout',
                                       '--samples', '2'), timeout=260),
        Gate('release-tree', python(audit, prefix + 'release-tree/check.py'), timeout=420),
        Gate('ui-compare', python(browser, '-m', 'unittest', 'discover', '-s', prefix + 'ui', '-p', 'test_compare.py')
             if browser else None, '--browser-python'),
        Gate('ui-pixels', python(browser, prefix + 'ui/probe.py', '--run', run_id, '--samples', '2', *edge)
             if browser else None, '--browser-python', 360),
        Gate('card-capability-unit', python(browser, prefix + 'card-capabilities/probe.py', '--check')
             if browser else None, '--browser-python'),
        Gate('card-capabilities', python(browser, prefix + 'card-capabilities/probe.py', '--run', run_id + '-cap', *edge)
             if browser else None, '--browser-python', 540),
        Gate('hand-current', python(browser, prefix + 'render-hand/probe.py', '--run', run_id + '-hand',
                                     '--samples', '2', *edge) if browser else None, '--browser-python', 360),
        Gate('browser-match-default', python(browser, prefix + 'browser-match/run.py', '--run', run_id + '-match',
                                             '--host-python', audit, '--candidate-default', *edge)
             if browser else None, '--browser-python', 600),
        Gate('touch-lifecycle-unit', python(audit, '-m', 'pytest', '-q',
                                             prefix + 'browser-match/test_touch_lifecycle.py')),
        Gate('browser-match-lifecycle', python(browser, prefix + 'browser-match/run.py', '--run', run_id + '-touch',
                                                '--host-python', audit, '--candidate-default',
                                                '--touch-lifecycle-contract', *edge)
              if browser else None, '--browser-python', 600),
        Gate('chat-text', python(browser, prefix + 'security/test_shared_chat_report.py')
             if browser else None, '--browser-python'),
        Gate('banner-pixels', python(browser, prefix + 'web-build/probe.py', '--run', run_id + '-banner', *edge)
             if browser else None, '--browser-python', 240),
        Gate('startup-browser', python(browser, prefix + 'startup/run.py', '--run', run_id + '-startup', '--experiment', *edge)
             if browser else None, '--browser-python', 600),
        Gate('training-worker', python(browser, '-I', prefix + 'worker-browser/run.py',
                                       '--packer-python', audit, '--with-import-cache', '--namespace-layout', *edge)
             if browser and args.edge else None, '--browser-python and --edge', 480),
        Gate('story-worker', python(browser, '-I', prefix + 'story-worker/run.py', '--server-python', audit, *edge)
             if browser and args.edge else None, '--browser-python and --edge', 480),
        Gate('story-source-pack', python(audit, '-I', prefix + 'story-source-pack/run.py', '--node', str(args.node))
             if args.node else None, '--node (24+)', 260),
        Gate('training-pack', python(audit, prefix + 'packaging/compare.py', '--namespace-layout',
                                     '--samples', '1', '--node', str(args.node))
             if args.node else None, '--node', 480),
        Gate('banner-es5', (str(args.node), '--expose-internals', prefix + 'web-build/check-es5.cjs')
             if args.node else None, '--node'),
        Gate('banner-build', (str(args.node), str(args.pnpm), '--dir', 'web', 'run', 'check')
             if args.node and args.pnpm else None, '--node and --pnpm'),
        Gate('asgi-latency', python(asgi, '-I', prefix + 'asgi/compare.py')
             if asgi else None, '--asgi-python'),
    ]


def git(where: Path, *args: str) -> bytes:
    return subprocess.run(('git', '--no-optional-locks', '--no-lazy-fetch', '--no-replace-objects',
                           '-c', 'core.fsmonitor=false', '-C', str(where), *args),
                          check=True, env=clean_environment(), capture_output=True, timeout=20).stdout


def check_git() -> tuple[str, str]:
    if not ORACLE.is_dir() or ORACLE.resolve() == ROOT:
        raise RuntimeError('A separate sibling GTN-audit-source is required')
    if git(ORACLE, 'rev-parse', 'HEAD').strip().decode('ascii') != PIN or git(
            ORACLE, 'status', '--porcelain=v1', '--untracked-files=all'):
        raise RuntimeError(f'Oracle must be clean at {PIN}: {ORACLE}')
    return candidate_fingerprint(ROOT)


def raw_diff_names(raw: bytes) -> list[bytes]:
    if not raw:
        return []
    fields = raw.split(b'\0')
    if (fields[-1] != b'' or len(fields) % 2 != 1
            or any(not field.startswith(b':') for field in fields[:-1:2])
            or any(not field for field in fields[1::2])):
        raise RuntimeError('Malformed Git raw diff (expected one path per record)')
    return fields[1::2]


def candidate_fingerprint(root: Path) -> tuple[str, str]:
    """Identify HEAD, Git-visible index/mode changes, and actual changed file bytes."""
    head = git(root, 'rev-parse', 'HEAD').strip().decode('ascii')
    args = ('diff', '--raw', '-z', '--no-abbrev', '--no-renames', '--no-ext-diff', '--no-textconv',
            '--no-color', '--ignore-submodules=none')
    changed = git(root, *args, 'HEAD', '--')
    staged = git(root, *args, '--cached', 'HEAD', '--')
    untracked = git(root, 'ls-files', '--others', '--exclude-standard', '-z')
    names = set(raw_diff_names(changed) + raw_diff_names(staged) + untracked.split(b'\0')) - {b''}
    # Domain-separated records keep the index identity even if the worktree has
    # the same bytes. Ignored probe output is deliberately excluded; not a lock.
    digest = hashlib.sha256(CANDIDATE_FINGERPRINT.encode('ascii') + b'\0' + bytes.fromhex(head))
    for raw in (changed, staged):
        digest.update(len(raw).to_bytes(8, 'big') + raw)
    for name in sorted(names):
        path = root / os.fsdecode(name)
        digest.update(len(name).to_bytes(4, 'big') + name)
        if path.is_symlink():
            digest.update(b'L' + hashlib.sha256(os.fsencode(os.readlink(path))).digest())
        elif not path.exists():
            digest.update(b'-')
        elif path.resolve().is_relative_to(root) and path.is_file():
            with path.open('rb') as stream:
                digest.update(b'F' + hashlib.file_digest(stream, 'sha256').digest())
        else:
            raise RuntimeError('Cannot fingerprint unsupported candidate path: ' + os.fsdecode(name))
    return head, digest.hexdigest()


def final_json_line(output: str) -> dict:
    # A probe may write progress to stderr, merged here with stdout; the
    # terminal receipt alone is a compact single line on success.
    item = json.loads(output.rstrip('\r\n').rsplit('\n', 1)[-1])
    if not isinstance(item, dict):
        raise ValueError('expected a JSON object receipt')
    return item


def team_wire_receipt(name: str, output: str) -> dict:
    frozen = name == 'team-wire-aa'
    expected_mode = 'oracle-aa' if frozen else 'candidate'
    expected_arms = ('oracle', 'oracle-repeat') if frozen else ('candidate-off', 'candidate-on')
    doc = final_json_line(output)
    if (doc.get('oracle_sha') != PIN or doc.get('mode') != expected_mode
            or doc.get('contract_sha256') != TEAM_WIRE_CONTRACT):
        raise ValueError('unexpected team contract')
    arms = doc['arms']
    if not isinstance(arms, list) or len(arms) != len(expected_arms):
        raise ValueError('missing team arms')
    expected_counts = {'guests': 4, 'rooms': 2, 'plays': 2, 'responses': 2,
                       'direct_refills': 8, 'packets': 66}
    for arm, label, enabled in zip(arms, expected_arms, (False, not frozen), strict=True):
        if (not isinstance(arm, dict) or arm.get('arm') != label or arm.get('feature_active') is not enabled
                or arm.get('coalesce_ms') != 60 or arm.get('adapter_calls') != 0
                or arm.get('legacy_log_calls') != 32 or arm.get('counts') != expected_counts):
            raise ValueError('unexpected team arm contract')
    return {'team_wire_sha256': TEAM_WIRE_CONTRACT, 'team_wire_arm_counts': expected_counts}


def finish_recovery_receipt(output: str, root: Path) -> dict:
    doc = final_json_line(output)
    if (doc.get('status') != 'PASS' or doc.get('oracle') != PIN
            or doc.get('wal_main_vs_backup_terminal_rows') != [0, 1]
            or set(doc['arms']) != {'oracle', 'oracle-repeat', 'candidate'}):
        raise ValueError('unexpected finish-recovery contract')
    if any(set(value) != {'finish_seconds', 'recovery_seconds'} for value in doc['arms'].values()):
        raise ValueError('incomplete finish-recovery arms')
    ids = (doc['match_id'], doc['replay_id'])
    observed = doc['observed']
    seats = observed['seats']
    if (any(type(value) is not int or value < 1 for value in ids)
            or observed.get('restored_from_wal') is not True
            or observed.get('next_match_id') != ids[0] + 1
            or not isinstance(seats, list) or len(seats) != 2
            or any(not isinstance(seat, dict) or seat.get('verified_secure_session') is not True for seat in seats)):
        raise ValueError('missing restored finish, verified seats or next ID')
    sources = {}
    for name in FINISH_RECOVERY_SOURCES:
        with (root / name).open('rb') as stream:
            sources[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    if doc.get('candidate_source_sha256') != sources:
        raise ValueError('finish-recovery receipt is not from this candidate')
    digests = {name: doc[name] for name in ('normalized_finish_sha256', 'normalized_recovery_sha256')}
    if any(not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value) for value in digests.values()):
        raise ValueError('missing finish-recovery digests')
    return {'finish_recovery': {**digests, 'candidate_source_sha256': sources, 'verified_seats': len(seats),
                                'match_id': ids[0], 'replay_id': ids[1], 'next_match_id': observed['next_match_id'],
                                'wal_main_vs_backup_terminal_rows': [0, 1]}}


def run(gate: Gate, verbose: bool) -> dict:
    if gate.argv is None:
        result = {'gate': gate.name, 'status': 'NOT_RUN', 'reason': f'requires {gate.required_option}'}
        print(f'NOT_RUN {gate.name}: {result["reason"]}', flush=True)
        return result
    print(f'RUN     {gate.name}', flush=True)
    started = time.monotonic()
    output = ''
    code = None
    reason = None
    evidence = {}
    try:
        env = clean_environment()
        if gate.name == 'banner-build':
            # The bundled runtime need not be on the caller's PATH. pnpm run
            # launches the pinned compiler and byte check using the same Node.
            env['PATH'] = str(Path(gate.argv[0]).parent) + os.pathsep + env.get('PATH', '')
        done = subprocess.run(gate.argv, cwd=ROOT, env=env, shell=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
                              errors='replace', timeout=gate.timeout)
        output, code = done.stdout or '', done.returncode
        if code != 0:
            reason = 'nonzero exit'
        elif SKIPS.search(output):
            reason = 'unexpected skip (not a pass)'
        elif gate.name in ('proxy-host-aa', 'proxy-host-ab'):
            marker = f'{gate.name[-2:].upper()} PASS {PROXY_CONTRACT}'
            if output.strip().splitlines()[-1:] != [marker]:
                reason = 'missing or changed frozen proxy contract (not a pass)'
            else:
                evidence = {'proxy_contract_sha256': PROXY_CONTRACT}
        elif gate.name in ('team-wire-aa', 'team-wire-ab'):
            try:
                evidence = team_wire_receipt(gate.name, output)
            except (ValueError, TypeError, KeyError):
                reason = 'missing or changed four-seat contract (not a pass)'
        elif gate.name == 'finish-recovery':
            try:
                evidence = finish_recovery_receipt(output, ROOT)
            except (ValueError, TypeError, KeyError, AttributeError):
                reason = 'missing or changed finish-recovery contract (not a pass)'
        elif gate.name == 'release-tree':
            try:
                receipt = json.loads(output)
                tree = receipt['temporary_git_tree']
                if (receipt['base'] != PIN or not re.fullmatch('[a-f0-9]{40}', tree)
                        or receipt['real_index_staged_paths'] != 0):
                    raise ValueError('unexpected Git tree receipt')
                evidence = {'release_tree': receipt}
            except (ValueError, TypeError, KeyError):
                reason = 'invalid clean-tree receipt (not a pass)'
    except subprocess.TimeoutExpired as exc:
        payload = exc.stdout or ''
        output = payload.decode('utf-8', errors='replace') if isinstance(payload, bytes) else payload
        reason = f'exceeded {gate.timeout}s gate budget'
    except OSError as exc:
        reason = str(exc)
    status = 'FAIL' if reason else 'PASS'
    if (verbose or reason) and output:
        print(output if verbose else output[-8000:], end='' if output.endswith('\n') else '\n', flush=True)
    wall = round(time.monotonic() - started, 3)
    print(f'{status:7s} {gate.name} ({wall:.3f} s)' + (f': {reason}' if reason else ''), flush=True)
    return {'gate': gate.name, 'status': status, 'wall_seconds': wall, 'exit_code': code, 'reason': reason, **evidence}


def run_in_order(checks: list[Gate], verbose: bool) -> list[dict]:
    results = {}
    for gate in checks:
        if gate.name in results or set(gate.dependencies) - results.keys():
            raise RuntimeError(f'invalid gate order: {gate.name}')
        unmet = [name for name in gate.dependencies if results[name]['status'] != 'PASS']
        if gate.argv is not None and unmet:
            reason = 'prerequisite did not pass: ' + ', '.join(unmet)
            print(f'NOT_RUN {gate.name}: {reason}', flush=True)
            results[gate.name] = {'gate': gate.name, 'status': 'NOT_RUN', 'reason': reason}
        else:
            results[gate.name] = run(gate, verbose)
    return list(results.values())


def existing_file(value: str) -> Path:
    path = Path(value).resolve()
    if not path.is_file():
        raise argparse.ArgumentTypeError(f'Expected an installed executable, got {value!r}')
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='list available gates without running them')
    parser.add_argument('--only', action='append', metavar='GATE', help='repeat to run a subset; omitted gates are not covered')
    parser.add_argument('--browser-python', type=existing_file, help='existing Python with Playwright, Jinja2, Pillow')
    parser.add_argument('--edge', type=existing_file, help='installed Edge for UI probes (same as their default otherwise)')
    parser.add_argument('--node', type=existing_file, help='installed Node for Worker and classic script checks')
    parser.add_argument('--pnpm', type=existing_file, help='installed pnpm script; web dev dependencies already installed offline')
    parser.add_argument('--with-reconnect', action='store_true',
                        help='include four-seat WS, direct and one-hop verified local TLS (PowerShell 7.4+ for TLS)')
    parser.add_argument('--with-finish-recovery', action='store_true',
                         help='include the separate three-arm WAL/ordinary HTTPS recovery (PowerShell 7.4+)')
    parser.add_argument('--asgi-python', type=existing_file, help='separate Python with the pinned ASGI transport-probe deps')
    parser.add_argument('--verbose', action='store_true', help='show complete sanitized synthetic probe output')
    parser.add_argument('--report', type=Path, help='optional new JSON receipt outside both checked trees')
    args = parser.parse_args()
    if args.report:
        args.report = args.report.resolve()
        if (args.report.exists() or not args.report.parent.is_dir()
                or any(args.report.is_relative_to(tree) for tree in (ROOT, ORACLE.resolve()))):
            parser.error('--report must be a new file with an existing parent outside both checked trees')
    if args.edge and not args.browser_python:
        parser.error('--edge needs --browser-python')
    if args.pnpm and not args.node:
        parser.error('--pnpm needs --node')
    checks = gates(args)
    if args.list:
        for gate in checks:
            print(gate.name + (f' [{gate.required_option}]' if gate.required_option else ''))
        return 0
    if args.only:
        names = set(args.only)
        by_name = {gate.name: gate for gate in checks}
        if names - by_name.keys():
            parser.error(f'unknown gate(s): {", ".join(sorted(names - by_name.keys()))}')
        for gate in checks:
            if gate.name not in names:
                continue
            if gate.argv is None:
                parser.error(f'{gate.name} requires {gate.required_option}')
            prerequisites = set(gate.dependencies) - names
            if prerequisites:
                required_only = ', '.join('--only ' + name for name in sorted(prerequisites))
                parser.error(f'{gate.name} requires {required_only} in the same run')
        checks = [gate if gate.name in names else Gate(gate.name, None, 'selection by --only') for gate in checks]
    candidate_head, candidate_diff = check_git()
    result = run_in_order(checks, args.verbose)
    if check_git() != (candidate_head, candidate_diff):
        result.append({'gate': 'clean-run', 'status': 'FAIL', 'reason': 'candidate changed during run'})
    report = {'oracle': PIN, 'candidate_head': candidate_head, 'candidate_changes_sha256': candidate_diff,
              'candidate_fingerprint_scheme': CANDIDATE_FINGERPRINT,
              'candidate_mode': 'working tree; checked before and after, not locked', 'gate_results': result}
    print('SUMMARY ' + json.dumps(report, ensure_ascii=False, sort_keys=True), flush=True)
    if args.report:
        with args.report.open('x', encoding='utf-8', newline='\n') as out:
            out.write(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    return int(any(item['status'] == 'FAIL' for item in result))


if __name__ == '__main__':
    raise SystemExit(main())
