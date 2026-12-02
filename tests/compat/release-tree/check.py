"""Build and smoke-test a disposable Git tree; never stage, commit or deploy GTN-next."""

from __future__ import annotations

import ast
from contextlib import closing, redirect_stdout
from datetime import datetime
import gzip
import hashlib
import importlib
import inspect
import io
import json
import lzma
import os
import re
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
from unittest.mock import patch
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
COMPAT = HERE.parent
sys.path.insert(0, str(COMPAT))
from run_local_gates import ORACLE, PIN, ROOT, check_git, clean_environment, git
from story_source_layout import (
    CONTENT_PACKAGE_MARKER, MOVED_CONTENT_ROOTS, SERVER_SOURCE_PATHS, STORY_SOURCE_NAMES,
    STORY_RULE_ROOTS, STORY_RULE_MODULES, STORY_MODE_IMPORT_REWRITE, STORY_JOURNAL_SOURCES,
    STORY_CARD_SOURCES, STORY_CONTENT_IMPORT_REWRITE, STORY_MODEL_IMPORT_REWRITE,
    checked_candidate_story_sources,
)

ATOM_TOOL_NAMES = (
    'dump_mod_card.py', 'find_dead_atoms.py', 'find_op_calls.py', 'list_atoms.py', 'show_atom.py',
    'smoke_all_cards.py',
)
RETIRED_ATOM_INSPECTORS = frozenset({'find_dead_atoms.py', 'list_atoms.py', 'show_atom.py'})
RETIRED_ATOM_TOOLS = (
    frozenset('.codex-tmp/' + name for name in ATOM_TOOL_NAMES)
    | frozenset('tools/atom_tools/' + name for name in RETIRED_ATOM_INSPECTORS)
)
RETIRED_CONTENT_PATCH_TOOLS = frozenset({
    'tools/allcards14_i18n.py',
    'tools/allcards14_i18n_missing.py',
    'tools/apply_allcards_balance_14.py',
    'tools/apply_allcards_events_14.py',
    'tools/apply_allcards_i18n_14.py',
    'tools/apply_missing_translations.py',
    'tools/build_void_dlc_cards.py',
    'tools/fix_locale_card_names.py',
    'tools/fix_markup_spacing.py',
    'tools/mark_dlc_entertainment.py',
    'tools/migrate_removed_atomic_ops.py',
    'tools/normalize_dlc_card_art.py',
    'tools/normalize_self_destroy_wording.py',
    'tools/patch_dual_addend_texts.py',
    'tools/patch_spec_conformance.py',
    'tools/patch_text_redundancy.py',
    'tools/patch_yinyang_skin_fit.py',
    'tools/refactor_card_atoms.py',
    'tools/refactor_rules/README.md',
    'tools/refactor_rules/round1_bio_sewers.py',
    'tools/refactor_rules/round1_desert_garden.py',
    'tools/refactor_rules/round1_jungle_jurassic.py',
    'tools/refactor_rules/round1_ocean.py',
    'tools/refactor_rules/round1_void_dlc.py',
    'tools/refactor_rules/round1_void_main.py',
    'tools/refactor_rules/round2_capabilities.py',
    'tools/refactor_rules/round2_capabilities_b.py',
    'tools/remove_engine_atoms.py',
})
RETIRED_RENDER_PROBES = frozenset({
    'tools/render_dual_addend_smoke.py',
    'tools/render_gallery_smoke.py',
    'tools/render_sts2_motion_smoke.py',
})
RETIRED_COPYRIGHT_TOOLS = frozenset({
    'tools/build_copyright_manual.py',
    'tools/build_copyright_source.py',
})
RETIRED_VOID_TOOLS = frozenset('.codex-tmp/' + name for name in (
    'check_void_actions.py', 'list_void_actions.py', 'prune_void_actions.py', 'show_action_branch.py',
))
RETIRED_SCRATCH_PROBES = frozenset('.codex-tmp/' + name for name in (
    'atoms_dump.txt',
    'debug_card.py',
    'debug_diamond.py',
    'debug_fusion_probe.py',
    'debug_lightning.py',
    'dump_atoms.py',
    'dump_card_steps.py',
    'explore_choices.py',
    'explore_choose_hand.py',
    'explore_default_choice.py',
    'explore_engine_create.py',
    'explore_eval_value.py',
    'explore_formats.py',
    'explore_handle_response.py',
    'explore_last_damage.py',
    'explore_mods.py',
    'explore_response.py',
    'explore_same_name.py',
    'explore_types.py',
    'explore_v2_assign.py',
    'explore_v2_exec.py',
    'explore_v2_helpers.py',
    'explore_v2_status.py',
    'explore_v2ui.py',
    'explore_v2ui2.py',
    'fix_charge_filter.py',
    'fix_cyanide_target.py',
    'inspect_mod.py',
    'list_advanced_ops.py',
    'list_ops.py',
    'list_rules.py',
    'list_void_action_calls.py',
    'migrate_hit_callbacks.py',
    'show_deal_damage.py',
    'show_void_cards.py',
))
RETIRED_DOCS = frozenset({
    'docs/MULTIPLAYER_STORY_MODE.md',
    'THIRD_PARTY_NOTICES.md',
    'docs/COOP_ENGINE_REWRITE_PLAN.md', 'docs/aegis/plans/2026-11-13-story-local-engine.md',
    'docs/aegis/plans/2026-11-19-tips-system.md',
    'docs/GTN接入哔哩哔哩Toy技术调研.md', 'docs/images/gtn-toy-architecture.png',
    'docs/交接-卡专用原子重构.md', 'docs/交接-总览.md', 'docs/伤害预测排查-2026-09-29.md',
    'docs/原子全量清单.md', 'docs/原子参数表.md', 'docs/原子收敛与扩展计划.md',
    'docs/原子长尾与合并建议.md', 'docs/反馈中心与14号表格处理计划.md',
    'docs/更新日志-2026-11-12-草稿.md', 'docs/表格14差异清单.md', 'docs/默认值差异判定清单.md',
    'docs/赛季-塔之诅咒-素材清单.md',
    'docs/合成大花花-移植方案.md', 'docs/合成大花花-美术清单.md',
})
RETIRED_DEPLOY_ASSETS = frozenset({
    'scripts/BLUE_GREEN_DEPLOY.md', 'scripts/blue_green_prepare.sh', 'scripts/blue_green_status.sh',
    'scripts/blue_green_switch_nginx.sh', 'scripts/gtn-blue-green.service.template',
    'scripts/gtn_prepare_next.sh', 'scripts/gtn_stop_idle_instance.sh', 'scripts/gtn_switch_next.sh',
    'scripts/systemd/gtn-release-next-healthcheck.service', 'scripts/systemd/gtn-release-next-healthcheck.timer',
    'tests/test_blue_green_deploy_contract.py',
})
MODERATION_VENDOR = 'third_party/moderation/sensitive-stop-words'
MODERATION_CORPORA = frozenset({'广告.txt', '政治类.txt', '涉枪涉爆违法信息关键词.txt', '网址.txt', '色情类.txt'})
MODERATION_ARCHIVE = f'{MODERATION_VENDOR}/word-lists.zip'
SOCKET_IO_CLIENT_SOURCE = 'static/vendor/socket.io.min.js'
RETIRED_UNUSED_ASSETS = frozenset({
    'static/css/game.css',
    f'{SOCKET_IO_CLIENT_SOURCE}.map',
    f'{MODERATION_VENDOR}/stopword.dic',
    *(f'{MODERATION_VENDOR}/{name}' for name in MODERATION_CORPORA),
})
RETIRED_SOLO_ASSETS = frozenset({
    'static/js/solo-local.js', 'static/js/solo-local-worker.js',
    'tests/test_solo_local_api.py', 'tests/test_solo_local_bundle.py',
    'tests/test_solo_local_frontend.py', 'tests/test_solo_local_parity.py', 'tests/test_solo_local_runner.py',
    *('static/vendor/pyodide/' + name for name in (
        'README.md', 'console-v2.html', 'console.html', 'ffi.d.ts', 'package.json', 'pyodide-lock.json',
        'pyodide.asm.esm.js', 'pyodide.asm.wasm', 'pyodide.d.ts', 'pyodide.esm.js', 'pyodide.js',
        'pyodide.js.map', 'pyodide.mjs.map', 'python_stdlib.zip',
    )),
})
RETIRED_SOLO_ENDPOINTS = (
    ('GET', '/api/solo-local-runtime'), ('POST', '/api/solo-local-community'),
    ('POST', '/api/solo-local-achievement'),
)

TRACKED = frozenset({
    '.gitignore',
    'README.md',
    'docs/README.md',
    'docs/模组编辑器设计.md',
    'static/audio/README.md',
    'docs/卡图尺寸规范.md',
    'mods/Bio Cards Addition.gtnmod',
    'mods/Desert Cards Addition.gtnmod',
    'mods/Desert Cards DLC.gtnmod',
    'mods/Factory Cards Addition.gtnmod',
    'mods/Garden Cards Addition.gtnmod',
    'mods/Hel Cards Addition.gtnmod',
    'mods/Jungle Cards Addition.gtnmod',
    'mods/Jungle Cards DLC.gtnmod',
    'mods/Jurassic Cards Addition.gtnmod',
    'mods/Ocean Cards Addition.gtnmod',
    'mods/Vanilla Cards.gtnmod',
    'mods/Void Card Addition.gtnmod',
    'mods/Void Cards DLC.gtnmod',
    'static/css/admin.css', 'static/css/experimental-ui.css', 'static/css/feedback_center.css', 'static/css/style.css',
    'static/css/backgrounds.css', 'static/css/community.css',
    'static/css/minigame_2048.css', 'static/css/minigame_hub.css',
    'static/data/moderation_rules.json',
    'static/js/admin.js', 'static/js/card_exporter.js', 'static/js/community.js', 'static/js/feedback_center.js',
    'static/js/suika_core.js',
    SOCKET_IO_CLIENT_SOURCE,
    'static_version.txt',
    'templates/adminpage.html',
    'tests/preview_server_smoke.py',
    'tests/test_ai_1v1_gate.py',
    'tests/test_desert_new_cards.py',
    'tests/test_minimal_hand_layout_contract.py',
    'tests/test_pregame_security.py',
    'tests/test_2v2_draft_overpick.py',
    'tests/test_status_immunity_application.py',
    'tools/export_cards_xlsx.py',
    'tools/op_long_tail_report.py',
    'mods/Arctic Cards Addition.gtnmod',
    'tests/test_feedback_78_autoplay_queue.py', 'tests/test_feedback_78_queue_invariants.py',
    *('tools/atom_tools/' + name for name in ATOM_TOOL_NAMES if name not in RETIRED_ATOM_INSPECTORS),
    'docs/引擎原子与数据步骤清单.md', 'tools/atom_parameter_table.py',
    'docs/状态总表.md', 'docs/自定义状态能力与官方状态原子化.md',
    'tools/sync_achievement_locales.py',
    'static/js/game.js', 'static/js/season-settlement.js', 'templates/index.html', 'templates/story.html',
    'tests/local_solo_browser_check.js',
    'tests/test_solo_isolation.py',
    'tests/local_e2e_coop_playable.py', 'tests/test_effect_choice_cards.py',
    'tests/test_feedback_173_blind_after_combat.py', 'tests/test_feedback_60_brutal_repeat_card_selection.py',
    'tests/test_feedback_batch6_followups.py', 'tests/test_forge_and_real_status_stacks.py',
    'tests/test_lentil_flow.py', 'tests/test_mechanical_flower_pill.py', 'tests/test_poison_timing.py',
    'tests/test_story_manual_saves.py', 'tests/test_story_performance_hotspots.py', 'tests/test_story_ui_contract.py',
    'tests/test_dew_conversion.py',
    'tests/test_coop_engine_seats.py',
    'tests/test_counter_window_timing.py',
    'tests/test_allcards_balance_14.py',
    'tests/test_pending_response_timeout.py',
    'tests/test_response_equipment_target.py',
    'tests/test_sewers_balance_cards.py',
    'tests/test_play_prediction_sim_2026_09_29.py',
    'tests/test_feedback_100_rebound_exile.py',
    'tests/test_feedback_166_magic_quantum_swap.py',
    'tests/test_feedback_gb396_406.py',
    'tests/test_magic_gear.py',
    'tests/test_orbit_petal_no_stall.py',
    'tests/test_orbit_rotation_no_target.py',
    'tests/test_orbiter_summoner.py',
    'tests/test_poison_sting_target.py',
    'tests/test_self_damage_shield.py',
    'tests/test_story_characters.py',
    'tests/test_story_content_model.py',
    'tests/test_story_content_versioning.py',
    'tests/test_story_content_latency.py',
    'tests/test_story_enchantment_books.py',
    'tests/test_story_enchantment_damage_types.py',
    'tests/test_story_events_12.py',
    'tests/test_story_factory_v6.py',
    'tests/test_story_jungle_factory.py',
    'tests/test_story_mage_cards.py',
    'tests/test_story_mode_engine.py',
    'tests/test_story_perfection_keeps_modifiers.py',
    'tests/test_story_redesign.py',
    'tests/test_story_talent_icons.py',
    'tests/test_story_termite_family.py',
    'tests/test_story_workbook_v5.py',
    'tests/test_story_workbook_v7.py',
    'tests/test_yggdrasil_balance.py',
    'mod_runtime_v2.py', 'tests/test_reality_events.py', 'tests/test_coconut_damage_tracking.py',
    'tests/test_solo_isolation.py',
    'app.py', 'cards.py', 'db.py', 'game_engine.py', 'game_engine_2v2.py', 'mod_spec_v2.py',
    'tests/test_damage_shield_parity.py', 'tests/test_first_bloom_sewage.py', 'tests/test_first_player_opening.py',
    'tests/test_match_context_isolation.py',
    'tests/test_pregame_disconnect_timeout.py',
    'tests/test_turn_boundary_settlement.py',
    'tests/test_leisure_sessions.py', 'tests/test_leisure_ticket_resume_371.py',
    'tests/test_rank_card_pricing.py', 'tests/test_pvp_economy.py', 'tests/test_admin_console.py',
    'docs/ACCOUNT_INTEGRITY.md', 'docs/PVP_ECONOMY.md',
    'tests/test_negative_currency_gain.py', 'tests/test_reward_animation.py',
    'tests/test_achievement_ice_fire.py',
    'tests/test_account_integrity.py', 'tests/test_feedback_attachments.py',
    'tests/test_public_feedback.py', 'tests/test_public_feedback_console.py',
    'docs/API.md', 'tests/test_story_dev_permissions.py',
    'static/js/maintenance-banner.js',
    'static/js/shared-chat-actions.js', 'tests/test_damage_reduction_order.py',
    'tests/test_ai_training_capture.py', 'tests/test_changelog_state.py',
    'tests/test_ai_local_bridge.py', 'tests/test_battle_pass_buy_xp_contract.py',
    'tests/test_ai_local_session.py',
    'tests/test_story_local_api.py', 'tests/test_story_local_rollout.py', 'tests/test_story_local_routes.py',
    'tests/test_community_api.py', 'tests/test_community_ops_db.py', 'tests/test_community_ui.py',
    'tests/test_leisure_ticket.py', 'tests/test_minigame_2048_access.py', 'tests/test_minigame_2048_lobby.py',
    'tests/test_minigame_2048_parity.py', 'tests/test_minigame_2048_routes.py',
    'tests/test_minigame_2048_rules.py', 'tests/test_minigame_2048_service.py',
    'tests/test_minigame_console.py', 'tests/test_minigame_game_over_dew.py',
    'tests/test_minigame_lobby_return.py', 'tests/test_minigame_mode_split.py',
    'tests/test_minigame_suika_core.py', 'tests/test_minigame_suika_gate.py',
    'tests/test_minigame_suika_service.py',
    'tests/test_first_turn_recovery.py', 'tests/test_maintenance_banner.py', 'tests/test_spectator_presence.py',
    'tests/test_ordered_mode.py', 'tests/test_ranked_availability.py', 'tests/test_rematch_mod_snapshot.py',
    'scripts/dump_story_replay_corpus.py', 'tests/test_story_dev_no_dew_331.py',
    'tests/test_story_verify.py', 'scripts/backfill_pass_cosmetics.py', 'tests/test_battle_pass_console.py',
    'tests/test_backgrounds.py', 'tests/test_battle_pass.py', 'tests/test_battle_pass_buy_xp.py',
    'tests/test_eye_styles.py', 'tests/test_mouth_styles.py', 'tests/test_pass_cosmetic_backfill.py',
    'tests/test_player_skins_shop.py', 'tests/test_story_workbook_v9.py', 'tests/test_title_editor.py',
    'tests/test_title_shop.py', 'tests/test_tower_curse_assets.py',
    'tests/test_card_skins.py', 'tests/test_community_font_security.py',
    'tests/test_community_mod_security.py',
    'tests/test_afdian_service.py', 'tests/test_currency_risk.py', 'tests/test_mod_unlocks.py',
    'tests/test_invite_accept_feedback.py', 'tests/test_mod_cache_perf.py',
    'tests/test_rank_guardian_exemption.py', 'tests/test_rank_system.py', 'tests/test_rank_system_2026_10_02.py',
    'tests/test_ranked_mode_contract.py',
    'tests/test_gr_season_activity_reward.py',
    'tests/test_season_settlement_animation.py', 'tests/test_story_clear_settlement.py', 'tests/test_story_history.py',
    'tests/test_story_check_monitor.py', 'tests/test_api_documentation.py',
    'tests/test_story_admin_console.py', 'tests/test_story_discovery.py', 'tests/test_story_progress.py',
    'tests/test_coop_deck_ops.py', 'tests/test_coop_orchestration.py', 'tests/test_match_participants_index.py',
    'scripts/migrate_replay_blobs.py',
    'tests/test_replay_external_storage.py', 'tests/test_replay_card_play_recovery.py',
    'tests/test_leaderboard_single_board.py', 'tests/test_user_keybindings.py', 'tests/test_network_security.py',
    'tests/test_mod_settings_state.py',
    'tests/test_moderation_strengthened.py', 'tests/test_reserved_nickname_filter.py',
    'tests/test_formal_logic.py', 'tests/test_formal_logic_runtime.py', 'tests/test_unique_card_rule.py',
    'tools/atom_full_inventory.py', 'tools/family_inventory.py',
    'tests/test_pending_response_timeout.py', 'tests/test_mulligan_disconnect_pause.py',
    'tests/test_fated_draw_timeout.py',
    'static/js/story.js', 'static/js/story-clear-settlement.js',
    'tests/test_same_name_penalty_lifecycle.py',
    'mod_loader.py',
    'static/css/battle-pass.css', 'static/css/story.css',
    'scripts/build_moderation_rules.py',
    'tests/test_opening_events_and_blood_knife.py',
    'tests/test_bio_new_cards.py', 'tests/test_blazing_fire_turn_start.py',
    'tests/test_custom_status_coloring.py', 'tests/test_declarative_status_fields.py',
    'tests/test_official_dlc_split.py', 'tests/test_status_reference_validation.py',
    'tests/test_feedback_fixes_batch.py', 'tests/test_feedback_167_dna_queue_payload.py',
    'tests/test_void_dlc_cards.py', 'tests/test_secondary_attack_targeting.py',
    'tests/test_void_transform_and_nuke.py', 'tests/test_garden_new_cards.py',
    'tests/test_anka_prev_turn_restore.py',
    'tools/extract_card_text_rules.py', 'tools/extract_op_schema.py', 'tools/migrate_builtin_statuses.py',
    'tools/normalize_card_art.py', 'tools/restore_package_members.py', 'tools/sync_inline_card_text.py',
    'tools/mod_atom_report.py', 'tools/status_table.py', 'tools/sync_core_status_defs.py',
})
MINIGAME_ROOT = frozenset({
    'minigame_2048.py', 'minigame_2048_service.py', 'minigame_registry.py', 'minigame_suika_service.py',
})
MATCH_LEAVES = {
    'ranked_availability.py': 'gtn.application.ranked_availability',
    'fancy_decks.py': 'gtn.storage.fancy_decks',
    'ordered_decks.py': 'gtn.storage.ordered_decks',
}
RETIRED_DIAGNOSTIC_ARCHIVE = 'tools/legacy_diagnostics'
RETIRED_DIAGNOSTICS = frozenset({
    'tmp_debug_second.py', 'tmp_dump_sheet.py', 'tmp_read_xlsx.py',
    'tmp_repro_pill_bandage.py', 'tmp_sim_entangle.py', 'tmp_sim_missile.py', 'tmp_sim_missile2.py',
})
MODE_SLICES = frozenset({
    'gtn/application/rematch.py', 'gtn/rules/player_projection.py',
    'gtn/application/match_launch.py', 'gtn/application/seat_refill.py',
})
COSMETIC_LEAVES = {
    'title_styles.py': 'gtn.content.title_styles',
    'title_shop_catalog.py': 'gtn.content.title_shop_catalog',
    **{f'{name}.py': f'gtn.storage.cosmetics.{name}'
       for name in ('backgrounds', 'card_skins', 'eye_styles', 'mouth_styles', 'player_skins')},
}
FACE_STYLE_STORE = 'gtn/storage/cosmetics/face_styles.py'
SHOP_PAYMENTS_SOURCE = 'gtn/storage/shop_payments.py'
COSMETIC_SOURCES = frozenset({*(name.replace('.', '/') + '.py' for name in COSMETIC_LEAVES.values()),
                             'gtn/storage/cosmetics/__init__.py', FACE_STYLE_STORE, SHOP_PAYMENTS_SOURCE,
                             'gtn/transport/cosmetics_http.py'})
LEISURE_LEAVES = {f'{name}.py': f'gtn.minigames.{name}' for name in (
    'leisure_sessions', 'leisure_ticket', 'leisure_ticket_settlement',
)}
FEEDBACK_LEAVES = {f'{name}.py': f'gtn.application.feedback.{name}' for name in (
    'feedback_attachments', 'public_feedback',
)}
LEISURE_FEEDBACK_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in LEISURE_LEAVES.values()),
    *(name.replace('.', '/') + '.py' for name in FEEDBACK_LEAVES.values()),
    'gtn/application/feedback/__init__.py', 'gtn/transport/leisure_ticket_http.py',
})
FONT_LEAVES = {f'{name}.py': f'gtn.content.{name}' for name in ('common_zh_chars', 'font_subsets')}
FEEDBACK_ASSET_SOURCES = frozenset({*(name.replace('.', '/') + '.py' for name in FONT_LEAVES.values()),
                                    'gtn/transport/public_feedback_http.py'})
HOST_SERVICE_LEAVES = {f'{name}.py': f'gtn.application.{name}' for name in (
    'afdian_service', 'currency_risk', 'mod_unlocks',
)}
FEEDBACK_SERVICE_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in HOST_SERVICE_LEAVES.values()),
    'gtn/transport/feedback_pages_http.py',
})
RANK_STORY_LEAVES = {
    'rank_system.py': 'gtn.rules.rank_system',
    'story_history.py': 'gtn.storage.story_history',
}
CHAT_SPONSOR_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in RANK_STORY_LEAVES.values()),
    'gtn/storage/chat_messages.py', 'gtn/transport/afdian_http.py',
})
STORY_LEAVES = {
    'story_admin.py': 'gtn.application.story.story_admin',
    'story_discovery.py': 'gtn.application.story.story_discovery',
    'story_progress.py': 'gtn.rules.story_progress',
}
LEGACY_SOCIAL_STORY_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in STORY_LEAVES.values()),
    'gtn/application/story/__init__.py', 'gtn/storage/direct_messages.py',
    'gtn/transport/legacy_feedback_http.py',
})
COOP_LEAVES = {
    'story_coop_content.py': 'gtn.content.story_coop_content',
    'story_coop_live.py': 'gtn.rules.story_coop_live',
}
COOP_RULE_LEAVES = {f'{name}.py': f'gtn.rules.{name}' for name in (
    'story_coop', 'story_coop_combat', 'story_coop_engine',
)}
REPLAY_MATCH_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in COOP_RULE_LEAVES.values()),
    'gtn/storage/match_projection.py', 'gtn/transport/replay_http.py',
})
REPLAY_STORAGE_LEAVES = {'replay_core.py': 'gtn.storage.replay_core'}
R2_MOD_LEAVES = {'r2_mods.py': 'gtn.infrastructure.r2_mods'}
ECONOMY_LEAVES = {f'{name}.py': f'gtn.application.{name}' for name in ('account_integrity', 'pvp_economy')}
RANK_ECONOMY_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in ECONOMY_LEAVES.values()),
    'gtn/storage/rank_cards.py', 'gtn/storage/rank_settlement.py', 'gtn/transport/rank_http.py',
})
SECURITY_LEAVES = {'security.py': 'gtn.infrastructure.security'}
LEADERBOARD_KEYBINDINGS_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in SECURITY_LEAVES.values()),
    'gtn/storage/leaderboard.py', 'gtn/transport/leaderboard_http.py', 'gtn/transport/keybindings_http.py',
})
ADMIN_JOBS_PASS_SOURCES = frozenset({'gtn/application/admin_jobs.py', 'gtn/application/battle_pass.py'})
BATCH42_BATTLE_PASS_VIEW_SHA256 = '47a31aa83ff3ef2f9645642a5a974b70a51cd0eace66b4c5018f51ecf38347ff'
BATTLE_PASS_EXTENDED_SEASON_SHA256 = '2b1927c6dc1d67cfb34d85a04b65b884514834fd440737f1c7a127aba2bc2eae'
AI_HOST_LEAVES = {'ai_local_bridge.py': 'gtn.infrastructure.ai_local_bridge',
                  'ai_training_capture.py': 'gtn.application.ai_training_capture'}
AI_HOST_PREIMAGES = {
    'ai_local_bridge.py': ('e9e5f0203129bd03c6de80fe0094965f6f9d679465d65f5e7465ad77dfb261cc',
                           '96b65ac08c3fde1775276d59a59620380d00d4bcb0e446fd3fcceb4d5d3febc7', 1),
    'ai_training_capture.py': ('ac30a3de1448276817569d49c6c06d7513da14a053968fb8bae0c7cd0448b2a9',
                                '289a10e945e3b8777c15b897cee8996f120e84ab3d5329ee20f3a3531f73e491', 2),
}
PASS_TITLE_AI_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in AI_HOST_LEAVES.values()),
    'gtn/transport/battle_pass_http.py', 'gtn/storage/title_shop.py',
})
STORY_LOCAL_MODULE = 'gtn.application.story.story_local'
STORY_LOCAL_PREIMAGE = 'ed10bbd62b6bbe2e05d9e2d0575e1ea3ae91cfef1cf75d7ccc24b44f117537a1'
TITLE_STORY_LOCAL_SOURCES = frozenset({
    STORY_LOCAL_MODULE.replace('.', '/') + '.py',
    'gtn/transport/title_http.py', 'gtn/storage/title_editor.py',
})
RETIRED_DEMOS = frozenset({'coop_demo.py'})
SUBSET_FONT_CLI = 'gtn/infrastructure/subset_fonts.py'
ADMIN_COMMUNITY_STORY_SOURCES = frozenset({
    'gtn/application/admin_community.py', 'gtn/storage/story_checkpoints.py', SUBSET_FONT_CLI,
})
ADMIN_REPLAY_FRIENDSHIP_SOURCES = frozenset({
    'gtn/application/admin_replay.py', 'gtn/storage/friendships.py',
})
THORN_DEW_STORY_LEAVES = {
    'story_score.py': 'gtn.application.story.story_score',
    'story_verify.py': 'gtn.rules.story_verify',
}
THORN_DEW_STORY_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in THORN_DEW_STORY_LEAVES.values()),
    'gtn/transport/thorn_dew_http.py', 'gtn/storage/thorn_dew_checkin.py',
})
SOLO_STORY_APPLICATION = 'gtn.application.story.solo_runs'
STORY_BOUNDARY_SOURCES = frozenset({
    *(SERVER_SOURCE_PATHS[name] for name in MOVED_CONTENT_ROOTS | STORY_RULE_ROOTS),
    CONTENT_PACKAGE_MARKER, 'gtn/storage/story_progress.py', 'gtn/storage/story_runs.py',
    'gtn/transport/story_http.py', 'gtn/application/story/presence.py',
    SOLO_STORY_APPLICATION.replace('.', '/') + '.py',
})
ACCOUNT_PROGRESSION_MODULES = (
    'gtn.transport.account_progression_http', 'gtn.application.reward_status',
    'gtn.storage.achievements', 'gtn.application.achievement_flags',
)
ACCOUNT_PROGRESSION_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in ACCOUNT_PROGRESSION_MODULES)
FEEDBACK_ADMIN_MODULES = (
    'gtn.transport.feedback_handling_http', 'gtn.transport.admin_stats_http',
    'gtn.storage.moderation',
)
FEEDBACK_ADMIN_SOURCES = frozenset({
    'gtn/transport/feedback_handling_http.py', 'gtn/transport/admin_stats_http.py',
    'gtn/storage/moderation.py',
})
ACCOUNT_INTEGRITY_MODULES = (
    'gtn.transport.account_integrity_http', 'gtn.storage.card_stats',
)
ACCOUNT_INTEGRITY_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in ACCOUNT_INTEGRITY_MODULES)
AUTH_MODULES = ('gtn.transport.auth_http', 'gtn.storage.card_shop')
AUTH_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in AUTH_MODULES)
SITE_SHELL_MODULES = ('gtn.transport.site_shell_http', 'gtn.transport.admin_auth_http', 'gtn.storage.titles')
SITE_SHELL_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in SITE_SHELL_MODULES)
CONTENT_ADMIN_MODULES = (
    'gtn.transport.content_http', 'gtn.transport.admin_ops_http', 'gtn.storage.rank_gr',
)
CONTENT_ADMIN_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in CONTENT_ADMIN_MODULES)
DECKS_STORY_COOP_MODULES = (
    'gtn.transport.deck_http', 'gtn.transport.coop_demo_http',
)
DECKS_STORY_COOP_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in DECKS_STORY_COOP_MODULES)
BATCH34_SLICE_MODULES = (
    'gtn.transport.chat_socket', 'gtn.application.admin_console_aux',
    'gtn.storage.admin_accounts',
)
ROOT_LEAF_MOVES = {
    'damage_types.py': 'gtn.rules.damage_types',
    'reality_events.py': 'gtn.rules.reality_events',
    'runtime_errors.py': 'gtn.infrastructure.runtime_errors',
    'runtime_budget.py': 'gtn.infrastructure.runtime_budget',
}
BATCH34_SLICE_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in BATCH34_SLICE_MODULES),
    *(module.replace('.', '/') + '.py' for module in ROOT_LEAF_MOVES.values()),
})
BATCH35_RUNTIME_MODULES = ('gtn.application.admin_command_runtime', 'gtn.storage.schema')
BATCH35_RUNTIME_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in BATCH35_RUNTIME_MODULES)

BATCH36_RUNTIME_MODULES = (
    'gtn.transport.app_session_socket', 'gtn.storage.achievement_backfill',
    'gtn.storage.economy_ops', 'gtn.rules.game_engine_state',
)
BATCH36_RUNTIME_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in BATCH36_RUNTIME_MODULES)
BATCH36_FEEDBACK_LEAF_SHA256 = '4644c2e3acbc7dff5a04b1979907b7f6de5fe1c0b3edf7552cc250a7adfca281'
BATCH37_RUNTIME_MODULES = ('gtn.application.room_timing',)
BATCH37_RUNTIME_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in BATCH37_RUNTIME_MODULES)
BATCH38_RUNTIME_MODULES = (
    'gtn.transport.game_action_socket', 'gtn.storage.user_accounts',
    'gtn.rules.formal_logic', 'gtn.rules.formal_logic_runtime',
)
BATCH38_RUNTIME_SOURCES = frozenset(module.replace('.', '/') + '.py' for module in BATCH38_RUNTIME_MODULES)
BATCH39_HISTORY_PREIMAGE = '81b7617c632f5c836d4277b52c0eb4adfdf7b0c39a46a8242586c3b357931d38'
BATCH39_HISTORY_PROJECTED = 'c82efb09be92a157044fa3244a489923ec43946051b7ba5aaf94aaf1db210c8c'
BATCH40_RUNTIME_SOURCES = STORY_CARD_SOURCES | {'gtn/application/room_disconnect.py'}
BATCH41_LOCALE_SOURCE = 'gtn/content/mod_i18n.py'
BATCH41_LOCALE_SHA256 = 'e71977428577a0099f9096c6db7c3fb615ae028becf0c050e0a548b69217719b'
MOD_LOCALE_SHA256 = 'd5036c2ae60b003335b7835c0d2ed25f51cf23d4fbe9de1e95e03b041f1e107d'
BATCH41_CHAT_SOURCE = 'gtn/application/chat_history_runtime.py'
BATCH41_PASS_STYLE = 'static/css/battle-pass.css'
BATCH41_PASS_PREIMAGE = '0a66f5eb17ef6be3089d14d52eae9416f5d833caf27580f709cddece4ff08ba0'
BATCH41_PASS_FIXED = 'f4c471ccf0da18225c83bfed28aae421bc687d68f82cf0fe5e501f8624006a63'
BATCH42_CARD_LOCALE_SOURCE = 'gtn/content/card_i18n.py'
BATCH42_CARD_LOCALE_SHA256 = '6b32d45f33aea30819c9365bb1b625d491d9be555556888daafc85024fc15588'
BATCH42_MOD_LOADOUT_SOURCE = 'gtn/application/mod_loadout_runtime.py'
BATCH43_PROJECTION_SOURCE = 'gtn/application/pending_response_projection.py'
BATCH43_STATUS_SOURCE = 'gtn/rules/official_statuses.py'
BATCH43_STATUS_SHA256 = 'aa8b49ab76f791d4c6c6aeadf14d57c836aa9da3734867417d9ff0f3cd004519'
BATCH44_LOADOUT_SOURCE = 'gtn/application/room_match_loadout.py'
BATCH44_MODERATION_SOURCE = 'gtn/content/text_moderation.py'
BATCH44_MODERATION_PREIMAGE = 'bc356592769a99d28d27dc89c62b6273fa0a335cd6ebb2a59917d6ccf9054d9e'
BATCH44_MODERATION_SHA256 = 'aae24cf7ba63230dcc38128c1aa9765e1b761794ad898e5d5505091f34f62bf4'
BATCH45_V2_LOADOUT_SHA256 = '45e7c900ba589013174422f81b6ac46016699f9651cdc74f0cbc2bdda68aaca2'
BATCH45_USER_ROLE_SOURCE = 'gtn/storage/user_roles.py'
BATCH46_CHAT_RECALL_SOURCE = 'gtn/application/chat_recall_runtime.py'
BATCH46_SOCIAL_IDENTITY_SOURCE = 'gtn/storage/social_identity.py'
BATCH47_CHAT_INPUT_SOURCE = 'gtn/application/chat_input_runtime.py'
BATCH48_SPECTATOR_SOURCE = 'gtn/application/spectator_projection.py'
BATCH48_SETTINGS_SOURCE = 'gtn/storage/client_settings.py'
BATCH49_RECONNECT_SOURCE = 'gtn/application/reconnect_candidates.py'
BATCH49_REBUILD_SOURCE = 'gtn/storage/match_account_rebuild.py'
MATCH_RECORDS_SOURCE = 'gtn/storage/match_records.py'
ACHIEVEMENT_CATALOG_SOURCE = 'gtn/content/achievement_catalog.py'
ACHIEVEMENT_LOCALES_SOURCE = 'gtn/content/achievement_i18n.json.gz'
BATCH42_WRAP_STYLE = 'static/css/story.css'
BATCH42_WRAP_PREIMAGE = '4c8df93ad16ae3d5d616e1f7021c6fe812f5bca8394cfb918e47eef17e649a85'
BATCH42_WRAP_FIXED = 'abd5f4e9bb320781ccd73aa198f6b13dbe07e9cf9b4afe433c120c7d9cfa4112'
STORY_STYLE_SHA256 = '9d9cf5a2f5fab6b26e07337044c518ae496857fe0f46d1617606c36ba2ca8844'
BATCH40_STORY_UI_PREIMAGE = 'b2af4ced607f0878bee69d6ec72809451e7cd7c8f382654d1d9521a4c821a5ef'
STORY_CLIENT_SHA256 = 'a37a469a2e56e00d161b2b3488f994301f1d2a8fee7844f506908d873254946d'
STORY_CONTENT_MODULES = tuple(SERVER_SOURCE_PATHS[name].removesuffix('.py').replace('/', '.')
                              for name in STORY_SOURCE_NAMES if name in MOVED_CONTENT_ROOTS)
ADMIN_CATALOG_R2_SOURCES = frozenset({
    *(module.replace('.', '/') + '.py' for module in R2_MOD_LEAVES.values()),
    'gtn/application/admin_commands.py',
})
ADMIN_REPLAY_COOP_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in REPLAY_STORAGE_LEAVES.values()),
    'gtn/storage/story_coop.py', 'gtn/transport/admin_console_http.py',
})
SOCIAL_COOP_SOURCES = frozenset({
    *(name.replace('.', '/') + '.py' for name in COOP_LEAVES.values()),
    'gtn/storage/legacy_feedback.py', 'gtn/transport/social_http.py',
})
REMOVED_ROOT = (MINIGAME_ROOT | MATCH_LEAVES.keys() | COSMETIC_LEAVES.keys() | RETIRED_DIAGNOSTICS
                | LEISURE_LEAVES.keys() | FEEDBACK_LEAVES.keys() | FONT_LEAVES.keys()
                | HOST_SERVICE_LEAVES.keys() | RANK_STORY_LEAVES.keys() | STORY_LEAVES.keys()
                | COOP_LEAVES.keys() | COOP_RULE_LEAVES.keys() | REPLAY_STORAGE_LEAVES.keys()
                | R2_MOD_LEAVES.keys() | ECONOMY_LEAVES.keys() | SECURITY_LEAVES.keys()
                | AI_HOST_LEAVES.keys() | THORN_DEW_STORY_LEAVES.keys() | MOVED_CONTENT_ROOTS | RETIRED_DEMOS
                | STORY_RULE_ROOTS | {'community_ops.py', 'battle_pass.py', 'story_local.py', 'subset_fonts.py',
                                       'solo_local_bundle.py', 'solo_local_runner.py'} | set(ROOT_LEAF_MOVES)
                | {'formal_logic.py', 'formal_logic_runtime.py', 'mod_i18n.py', 'card_i18n.py', 'mod_validator_v2.py',
                   'achievement_i18n.json', 'HANDOFF.md', 'HANDOFF-2026-11-08.md', 'playerid_blacklist.txt',
                   'official_statuses.py', 'moderation.py', 'game_engine_urf.py', 'atomic_registry.py',
                   'engine_runtime_support.py', 'package.json', 'Procfile'})
RETIRED_MODE_ASSETS = frozenset({
    'static/assets/ui-icons/sell-equipment.svg',
    'tests/test_infinite_fire_mod_exclusions.py',
    'tests/test_urf_honey_stun.py',
    'tests/test_urf_rebound_response.py',
    'tests/test_urf_unique_draw.py',
    'tests/test_urf_untargetable_decay.py',
})
LEGACY_PACKAGE_DIRS = tuple(f'gtn_{name}' for name in (
    'application', 'content', 'infrastructure', 'minigames', 'rules', 'storage', 'transport',
))
EMPTY_MARKERS = frozenset({CONTENT_PACKAGE_MARKER,
                           'gtn/__init__.py', 'gtn/minigames/__init__.py', 'gtn/rules/__init__.py',
                           'gtn/storage/cosmetics/__init__.py', 'gtn/application/story/__init__.py'})
NEW_SOURCE = frozenset({
    'static/fonts/Kreadon-Home.subset.woff2',
    'tools/gtnmod_writer.py',
    'tests/test_retired_match_modes.py', 'tests/test_untargetable_decay.py',
    'third_party/NOTICES.md',
    MODERATION_ARCHIVE,
    'tests/test_deploy_scripts.py', 'docs/OLD_CHANGELOGS.txt', 'gtn/content/changelog.py',
    'docs/合成大花花.md',
    'AGENTS.md', 'gtn/__init__.py', *MODE_SLICES, *COSMETIC_SOURCES, *LEISURE_FEEDBACK_SOURCES, *FEEDBACK_ASSET_SOURCES,
    *FEEDBACK_SERVICE_SOURCES, *CHAT_SPONSOR_SOURCES, *LEGACY_SOCIAL_STORY_SOURCES, *SOCIAL_COOP_SOURCES,
    *REPLAY_MATCH_SOURCES, *ADMIN_REPLAY_COOP_SOURCES, *ADMIN_CATALOG_R2_SOURCES, *RANK_ECONOMY_SOURCES,
    *LEADERBOARD_KEYBINDINGS_SOURCES, *ADMIN_JOBS_PASS_SOURCES, *PASS_TITLE_AI_SOURCES,
    *TITLE_STORY_LOCAL_SOURCES, *ADMIN_COMMUNITY_STORY_SOURCES, *ADMIN_REPLAY_FRIENDSHIP_SOURCES,
    *THORN_DEW_STORY_SOURCES, *STORY_BOUNDARY_SOURCES, *ACCOUNT_PROGRESSION_SOURCES,
    *FEEDBACK_ADMIN_SOURCES, *ACCOUNT_INTEGRITY_SOURCES, *AUTH_SOURCES, *SITE_SHELL_SOURCES,
    *CONTENT_ADMIN_SOURCES, *DECKS_STORY_COOP_SOURCES, *BATCH34_SLICE_SOURCES, *BATCH35_RUNTIME_SOURCES,
    *BATCH36_RUNTIME_SOURCES, *BATCH37_RUNTIME_SOURCES, *BATCH38_RUNTIME_SOURCES, *STORY_JOURNAL_SOURCES,
    *BATCH40_RUNTIME_SOURCES, BATCH41_LOCALE_SOURCE, BATCH41_CHAT_SOURCE,
    'gtn/application/chat_replay_refs.py',
    'gtn/rules/card_state_copy.py', 'tests/test_native_card_state_copy.py',
    'gtn/rules/draft_options.py',
    'gtn/application/draft_projection.py', 'gtn/application/match_appearance.py',
    'gtn/storage/shop_selection.py',
    'tools/native_card_copy/card_state.c', 'tools/native_card_copy/pyproject.toml', 'tools/native_card_copy/setup.py',
    'gtn/rules/runtime_inputs.py', 'gtn/rules/status_events.py', 'gtn/rules/status_projection.py',
    'gtn/rules/player_snapshots.py', 'gtn/rules/prediction_outcome.py', 'gtn/rules/prediction.py',
    BATCH42_CARD_LOCALE_SOURCE, BATCH42_MOD_LOADOUT_SOURCE,
    BATCH43_PROJECTION_SOURCE, BATCH43_STATUS_SOURCE,
    BATCH44_LOADOUT_SOURCE, BATCH44_MODERATION_SOURCE,
    BATCH45_USER_ROLE_SOURCE, BATCH46_CHAT_RECALL_SOURCE, BATCH46_SOCIAL_IDENTITY_SOURCE,
    BATCH47_CHAT_INPUT_SOURCE,
    BATCH48_SPECTATOR_SOURCE, BATCH48_SETTINGS_SOURCE,
    BATCH49_RECONNECT_SOURCE, BATCH49_REBUILD_SOURCE,
    MATCH_RECORDS_SOURCE, 'gtn/application/solo_history.py', 'gtn/storage/replay_timeline.py',
    'gtn/application/match_eligibility.py',
    'gtn/application/match_outcome.py', 'gtn/application/automatic_counter.py',
    'gtn/application/response_recovery.py',
    'gtn/application/match_results.py',
    'gtn/application/match_summary.py',
    'gtn/application/admin_status.py', 'gtn/application/team_profiles.py',
    ACHIEVEMENT_CATALOG_SOURCE, ACHIEVEMENT_LOCALES_SOURCE,
    'tests/test_achievement_flag_projection.py', 'tests/test_card_pile_placement.py',
    'tests/test_player_id_rules.py',
    'gtn/application/__init__.py', 'gtn/application/community_ops.py', 'gtn/application/maintenance_notice.py',
    'gtn/application/match_mode.py', 'gtn/application/replay_capture.py', 'gtn/application/room.py',
    'gtn/rules/__init__.py', 'gtn/rules/atomic_catalog.py', 'gtn/rules/attack_damage.py',
    'gtn/rules/battle_log.py', 'gtn/rules/card_events.py', 'gtn/rules/card_flags.py', 'gtn/rules/card_play.py',
    'gtn/rules/card_filters.py', 'gtn/rules/card_movement.py', 'gtn/rules/card_transform.py', 'gtn/rules/card_uniqueness.py',
    'gtn/rules/counter_resolution.py', 'gtn/rules/damage_log.py',
    'gtn/rules/pile_placement.py', 'gtn/rules/queued_auto_play.py', 'gtn/rules/turn_start.py',
    'gtn/rust_rules/Cargo.toml', 'gtn/rust_rules/Cargo.lock', 'gtn/rust_rules/src/lib.rs',
    'gtn/rust_rules/build.rs', 'gtn/rust_rules/src/python_payload.rs',
    'gtn/rust_rules/src/python_packet_json.rs',
    'gtn/rules/direct_damage.py', 'gtn/rules/effect_targets.py', 'gtn/rules/effect_values.py', 'gtn/rules/equipment_placement.py',
    'gtn/rules/equipment_triggers.py',
    'gtn/rules/match_opening.py', 'gtn/rules/stat_events.py', 'gtn/rules/timed_effects.py', 'gtn/rules/turn_end.py',
    'gtn/rules/card_declarations.py', 'gtn/rules/declared_card_effects.py', 'gtn/rules/pending_card_effects.py',
    'gtn/rules/response_windows.py',
    *(name.replace('.', '/') + '.py' for name in MATCH_LEAVES.values()),
    'gtn/minigames/__init__.py', *('gtn/minigames/' + name for name in MINIGAME_ROOT),
    'gtn/content/__init__.py', 'gtn/content/mod_archive.py', 'gtn/content/mod_validation.py', 'gtn/content/player_ids.py',
    'gtn/content/playerid_blacklist.txt.xz',
    'gtn/infrastructure/__init__.py', 'gtn/infrastructure/blocking_lane.py',
    'gtn/storage/__init__.py', 'gtn/storage/keybindings.py', 'gtn/storage/synthetic_sqlite_pack.py',
    'gtn/transport/__init__.py', 'gtn/transport/community_http.py', 'gtn/transport/http_timing.py',
    'gtn/transport/latency_pong.py', 'gtn/transport/log_delivery.py', 'gtn/transport/minigame_http.py',
    'gtn/transport/minigame_presence_socket.py', 'gtn/transport/socket_packet.py',
    'web/.gitignore', 'web/package.json', 'web/pnpm-lock.yaml', 'web/src/maintenance-banner.ts',
    'web/static-artifact.cjs', 'web/tsconfig.json',
})
REQUIRED_PROBES = frozenset({
    'tests/test_story_coop_storage.py',
    'tests/compat/release-tree/check.py', 'tests/compat/run_local_gates.py',
    'tests/compat/host/compare.py', 'tests/compat/host/rust-opening-wire.py',
    'tests/compat/atomic-registry/compare.py', 'tests/compat/attack-hit-scaling/compare.py',
    'tests/compat/minigame-package/compare.py', 'tests/compat/minigame-package/scenario.py',
    'tests/compat/turn-start/probe.py', 'tests/compat/turn-start/oracle.json',
    'tests/compat/test_local_gates.py', 'tests/compat/blocking-lane/test_blocking_lane.py',
    'tests/compat/story-worker/api_fixture.py', 'tests/compat/story-worker/run.py',
    'tests/compat/story_source_layout.py',
    'tests/compat/browser_isolation.py', 'tests/compat/engine_rules_fixture.py',
    'tests/compat/team-wire/probe.py', 'tests/compat/team-wire/contract.py',
    'tests/compat/team-wire/fixture.py', 'tests/compat/team-wire/live.py',
    'tests/compat/finish-recovery/compare.py', 'tests/compat/finish-recovery/observations.py',
    'tests/compat/finish-recovery/runtime-sources.txt',
})
PROBE_SUFFIXES = frozenset({'.py', '.js', '.cjs', '.mjs', '.ps1', '.json', '.txt'})
PROBE_DIRECTORIES = frozenset({
    'asgi', 'atomic-registry', 'attack-hit-scaling', 'blocking-lane', 'browser-match', 'card-capabilities',
    'coalescer', 'content',
    'data', 'delivery', 'finish-recovery', 'host', 'leaderboard', 'leaderboard-seek', 'maintenance-port',
    'match-finish', 'minigame-package', 'object-epoch', 'prediction', 'prediction-copy',
    'projection', 'proxy-host', 'reconnect', 'recovery', 'recovery-forward', 'release-tree',
    'render-hand', 'replay-capture', 'replay-errors', 'rules', 'security', 'shared-counter', 'startup', 'state-delta',
    'story-worker', 'team-wire', 'text-fit', 'transport', 'ui', 'web-build',
})


def allowed(name: str) -> bool:
    path = PurePosixPath(name)
    parts = path.parts
    if name in NEW_SOURCE | REQUIRED_PROBES | {'tests/compat/regression.py'}:
        return True
    if len(parts) == 3 and parts[:2] == ('docs', 'refactor'):
        return path.suffix == '.md' and not path.name.startswith('.')
    return (len(parts) == 4 and parts[:2] == ('tests', 'compat') and parts[2] in PROBE_DIRECTORIES
            and (path.name == '.gitignore' or (not path.name.startswith('.') and path.suffix in PROBE_SUFFIXES)))


def utf8z(data: bytes) -> list[str]:
    if not data:
        return []
    assert data.endswith(b'\0')
    return data[:-1].decode('utf-8').split('\0')


def checked_names() -> tuple[set[str], set[str], set[str]]:
    assert git(ROOT, 'rev-parse', '--show-object-format').strip() == b'sha1'
    assert not git(ROOT, 'diff', '--cached', '--name-only', '-z', 'HEAD', '--'), 'real index changed; no staging expected'
    modified = utf8z(git(ROOT, 'diff', '--name-status', '--no-renames', '-z', 'HEAD', '--'))
    changes = dict(zip(modified[1::2], modified[::2], strict=True))
    removed = (REMOVED_ROOT | RETIRED_DOCS | RETIRED_ATOM_TOOLS | RETIRED_CONTENT_PATCH_TOOLS | RETIRED_SOLO_ASSETS
               | RETIRED_RENDER_PROBES | RETIRED_VOID_TOOLS | RETIRED_SCRATCH_PROBES | RETIRED_MODE_ASSETS
               | RETIRED_COPYRIGHT_TOOLS
               | RETIRED_DEPLOY_ASSETS | RETIRED_UNUSED_ASSETS | {'.vscode/settings.json', 'CHANGELOG.txt'})
    assert changes == ({name: 'M' for name in TRACKED} | {name: 'D' for name in removed}), (
        'unreviewed tracked scope', sorted(changes.items()), sorted(TRACKED), sorted(removed))
    for name in LEGACY_PACKAGE_DIRS:
        path = ROOT / name
        assert not path.exists() and not path.is_symlink(), ('old package remains', name)
    assert_no_retired_archive(ROOT)
    new = set(utf8z(git(ROOT, 'ls-files', '--others', '--exclude-standard', '-z')))
    assert NEW_SOURCE | REQUIRED_PROBES <= new, ('missing required path', sorted((NEW_SOURCE | REQUIRED_PROBES) - new))
    assert all(allowed(name) for name in new), ('unreviewed new scope', sorted(n for n in new if not allowed(n)))
    return set(TRACKED), new, set(removed)


def git_local(where: Path, *argv: str, payload: bytes | None = None) -> bytes:
    result = subprocess.run(
        ('git', '--no-optional-locks', '--no-lazy-fetch', '--no-replace-objects', '-C', str(where),
         '-c', 'core.autocrlf=false', '-c', 'core.fsmonitor=false', *argv),
        env=clean_environment(), input=payload, capture_output=True, timeout=90, check=False,
    )
    if result.returncode:
        raise RuntimeError(f'Git test-tree operation {argv[0]} failed ({result.returncode}): {result.stderr.decode("utf-8", "replace")}')
    return result.stdout


def assert_no_retired_archive(tree: Path) -> None:
    for name in sorted(RETIRED_DIAGNOSTICS | {'README.md'}):
        path = tree / RETIRED_DIAGNOSTIC_ARCHIVE / name
        assert not path.exists() and not path.is_symlink(), ('retired diagnostic copy remains', name)


def assemble(tree: Path, tracked: set[str], new: set[str], removed: set[str]) -> str:
    tree.mkdir()
    git_local(tree, 'init', '--quiet', '--template=', '--object-format=sha1')
    # Only the pinned oracle's existing object database is shared (read-only).
    # All new blobs, tree objects and index live in this disposable repository.
    alternate = Path(git(ORACLE, 'rev-parse', '--path-format=absolute', '--git-path', 'objects')
                     .decode('utf-8').strip()).resolve()
    assert alternate.is_dir() and alternate.is_relative_to(ORACLE.resolve())
    (tree / '.git/objects/info/alternates').write_bytes((alternate.as_posix() + '\n').encode('utf-8'))
    git_local(tree, 'read-tree', PIN)
    inventory = {}
    index_info = bytearray()
    for name in sorted(removed):
        path = ROOT / name
        assert not path.exists() and not path.is_symlink(), ('unexpected alias for removed path', name)
        index_info.extend(b'0 ' + b'0' * 40 + b'\t' + name.encode('utf-8') + b'\0')
    for name in sorted(tracked | new):
        path = ROOT / name
        assert path.is_file() and path.resolve() == path and not path.is_symlink(), name
        blob = path.read_bytes()
        size_limit = (3 if name == 'static/js/game.js' else 2) * 1024 * 1024
        assert len(blob) <= size_limit and (blob or name in EMPTY_MARKERS), ('unexpected file size', name)
        oid = git_local(tree, 'hash-object', '-w', '--stdin', payload=blob).strip()
        assert oid == hashlib.sha1(f'blob {len(blob)}\0'.encode('ascii') + blob).hexdigest().encode('ascii')
        index_info.extend(b'100644 ' + oid + b'\t' + name.encode('utf-8') + b'\0')
        inventory[name] = hashlib.sha256(blob).hexdigest()
    git_local(tree, 'update-index', '-z', '--index-info', payload=bytes(index_info))
    oid = git_local(tree, 'write-tree').decode('ascii').strip()
    diff = utf8z(git_local(tree, 'diff-tree', '-r', '--no-renames', '--name-status', '-z', PIN, oid))
    actual = dict(zip(diff[1::2], diff[::2], strict=True))
    assert actual == ({name: 'M' for name in tracked} | {name: 'A' for name in new}
                      | {name: 'D' for name in removed}), actual
    git_local(tree, 'checkout-index', '--all')
    base_count = len(utf8z(git(ORACLE, 'ls-tree', '-r', '--name-only', '-z', PIN)))
    assert len(utf8z(git_local(tree, 'ls-files', '-z'))) == base_count + len(new) - len(removed)
    assert all(not (tree / name).exists() for name in removed), 'retired path was resurrected'
    assert all(hashlib.sha256((tree / name).read_bytes()).hexdigest() == hexdigest
               for name, hexdigest in inventory.items()), 'materialization changed blob bytes'
    vendor_client = (ORACLE / SOCKET_IO_CLIENT_SOURCE).read_bytes()
    source_map_directive = b'//# sourceMappingURL=socket.io.min.js.map\n'
    assert vendor_client.endswith(source_map_directive), 'frozen Socket.IO debug directive differs'
    assert (tree / SOCKET_IO_CLIENT_SOURCE).read_bytes() == vendor_client.removesuffix(source_map_directive), (
        'unreviewed Socket.IO client changes')
    assert_no_retired_archive(tree)
    for path in ('gtn/content/solo_local_bundle.py', 'gtn/content/worker_bundle.py',
                 'gtn/transport/solo_local_http.py'):
        assert not (tree / path).exists(), ('retired local training source', path)
    # Pin the accepted extended S1 source and the exact subsequent ledger index additions.
    pass_source = (tree / 'gtn/application/battle_pass.py').read_bytes()
    for addition in (
        b'from gtn.storage.schema import STORY_XP_HISTORY_INDEX_SQL\n\n',
        b"    # The implicit rowid orders each user's positive entries by XP cursor.\n"
        b"    '''CREATE INDEX IF NOT EXISTS idx_battle_pass_xp_user_positive\n"
        b"        ON battle_pass_xp_ledger(user_id) WHERE xp > 0''',\n",
        b'    STORY_XP_HISTORY_INDEX_SQL,\n',
    ):
        assert pass_source.count(addition) == 1, 'unreviewed battle-pass ledger index'
        pass_source = pass_source.replace(addition, b'', 1)
    assert hashlib.sha256(pass_source).hexdigest() == BATTLE_PASS_EXTENDED_SEASON_SHA256, (
        'unreviewed battle-pass bytes')
    old_anchor, new_anchor = b'Path(__file__).resolve().parent)', b'Path(__file__).resolve().parents[2])'
    for root, module in sorted(AI_HOST_LEAVES.items()):
        old_hash, new_hash, count = AI_HOST_PREIMAGES[root]
        source = (ORACLE / root).read_bytes()
        path = module.replace('.', '/') + '.py'
        moved = (tree / path).read_bytes()
        assert hashlib.sha256(source).hexdigest() == old_hash and source.count(old_anchor) == count, root
        assert inventory[path] == new_hash and moved == source.replace(old_anchor, new_anchor), root
    story_source = (ORACLE / 'story_local.py').read_bytes()
    assert hashlib.sha256(story_source).hexdigest() == STORY_LOCAL_PREIMAGE
    old_data_root = b"os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')"
    new_data_root = b"os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'data'))"
    assert story_source.count(old_data_root) == 1
    story_path = tree.joinpath(*STORY_LOCAL_MODULE.split('.')).with_suffix('.py')
    verify_import = b'import story_verify'
    mode_import = b'import story_mode'
    assert story_source.count(verify_import) == story_source.count(mode_import) == 1
    assert story_path.read_bytes() == story_source.replace(old_data_root, new_data_root).replace(
        verify_import, b'from gtn.rules import story_verify').replace(
        mode_import, b'from gtn.rules import story_mode'), 'story local bytes differ'
    score_root, score_module = 'story_score.py', THORN_DEW_STORY_LEAVES['story_score.py']
    score_source = (ORACLE / score_root).read_bytes()
    previous = b'import battle_pass as _bp'
    assert score_source.count(previous) == 2
    assert tree.joinpath(*score_module.split('.')).with_suffix('.py').read_bytes() == score_source.replace(
        previous, b'from gtn.application import battle_pass as _bp'), 'story score bytes differ'
    checked_candidate_story_sources(tree, {name: (ORACLE / name).read_bytes() for name in STORY_SOURCE_NAMES})
    # GB-624/501: only the two read-only final deck view inputs change.
    for name, indent, instance_id in (
        ('static/js/story.js', b' ' * 28, b'h-${card.def_id}'),
        ('static/js/story-clear-settlement.js', b' ' * 8, b'settlement-${index}-${card.def_id}'),
    ):
        stated = (ORACLE / name).read_bytes()
        lines = (b'instance_id: `' + instance_id + b'`,', b'upgraded: card.upgraded,')
        anchor = b''.join(indent + line + b'\n' for line in lines)
        assert stated.count(anchor) == 1, ('frozen story deck anchor changed', name)
        added = (b'upgrade_level: card.upgrade_level,', b'generated: card.generated,')
        expected = stated.replace(anchor, anchor + b''.join(indent + line + b'\n' for line in added))
        actual = (tree / name).read_bytes()
        if name == 'static/js/story.js':
            assert hashlib.sha256(expected).hexdigest() == BATCH40_STORY_UI_PREIMAGE
            assert hashlib.sha256(actual).hexdigest() == STORY_CLIENT_SHA256, (
                'unreviewed story client delta', name)
        else:
            assert actual == expected, ('unreviewed story deck view change', name)
    locale_preimage = (ORACLE / 'mod_i18n.py').read_bytes()
    assert hashlib.sha256(locale_preimage).hexdigest() == BATCH41_LOCALE_SHA256
    assert inventory[BATCH41_LOCALE_SOURCE] == MOD_LOCALE_SHA256, 'unreviewed mod locale source bytes'
    assert gzip.decompress((tree / ACHIEVEMENT_LOCALES_SOURCE).read_bytes()) == (
        ORACLE / 'achievement_i18n.json'
    ).read_bytes(), 'achievement locale archive differs from frozen bytes'
    statuses = (ORACLE / 'official_statuses.py').read_bytes()
    assert hashlib.sha256(statuses).hexdigest() == BATCH43_STATUS_SHA256
    assert (tree / BATCH43_STATUS_SOURCE).read_bytes() == statuses, 'relocated official status table bytes differ'
    moderation = (ORACLE / 'moderation.py').read_bytes()
    old_base = b'BASE_DIR = os.path.dirname(os.path.abspath(__file__))\n'
    new_base = b'BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n'
    assert hashlib.sha256(moderation).hexdigest() == BATCH44_MODERATION_PREIMAGE
    assert moderation.count(old_base) == 1 and inventory[BATCH44_MODERATION_SOURCE] == BATCH44_MODERATION_SHA256
    assert (tree / BATCH44_MODERATION_SOURCE).read_bytes() == moderation.replace(old_base, new_base)
    rules_asset = 'static/data/moderation_rules.json'
    compact_rules = (tree / rules_asset).read_bytes()
    rules = json.loads(compact_rules)
    assert (json.dumps(rules, ensure_ascii=False, indent=2) + '\n').encode('utf-8') == (ORACLE / rules_asset).read_bytes(), (
        'unreviewed moderation policy content or order')
    assert compact_rules == (json.dumps(rules, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8'), (
        'moderation policy is not compact')
    with ZipFile(tree / MODERATION_ARCHIVE) as archive:
        assert sorted(archive.namelist()) == sorted(MODERATION_CORPORA), 'unexpected moderation archive member inventory'
        for name in MODERATION_CORPORA:
            assert archive.read(name) == (ORACLE / MODERATION_VENDOR / name).read_bytes(), (
                'archived moderation corpus differs from the frozen upstream bytes', name)
    card_locale = (ORACLE / 'card_i18n.py').read_bytes()
    assert hashlib.sha256(card_locale).hexdigest() == BATCH42_CARD_LOCALE_SHA256
    assert (tree / BATCH42_CARD_LOCALE_SOURCE).read_bytes() == card_locale, 'relocated card locale bytes differ'
    v2_loadout = (ORACLE / 'mod_loadout_v2.py').read_bytes()
    assert hashlib.sha256(v2_loadout).hexdigest() == BATCH45_V2_LOADOUT_SHA256
    # The sibling AI worker fingerprints and imports this root module.
    assert (tree / 'mod_loadout_v2.py').read_bytes() == v2_loadout, 'AI loadout root ABI bytes differ'
    smoke_source = (ORACLE / '.codex-tmp/smoke_all_cards.py').read_bytes()
    old_smoke_root = b'ROOT = pathlib.Path(__file__).resolve().parents[1]'
    new_smoke_root = b'ROOT = pathlib.Path(__file__).resolve().parents[2]'
    assert smoke_source.count(old_smoke_root) == 1
    assert (tree / 'tools/atom_tools/smoke_all_cards.py').read_bytes() == smoke_source.replace(
        old_smoke_root, new_smoke_root,
    ), 'unreviewed card smoke changes'
    story_style = (ORACLE / BATCH42_WRAP_STYLE).read_bytes()
    assert hashlib.sha256(story_style).hexdigest() == BATCH42_WRAP_PREIMAGE
    wrap_rule = b'.story-enemy-group.is-wrapped {\n  flex-wrap: wrap;\n  align-content: center;\n  row-gap: 2px;\n}'
    fixed_rule = wrap_rule[:-1] + (
        b'  /* Leave empty space over the hand transparent, not enemy hit targets. */\n'
        b'  pointer-events: none;\n}\n'
        b'/* Direct children are actors; keep later defeat-state pointer rules authoritative. */\n'
        b'.story-enemy-group.is-wrapped > * {\n'
        b'  pointer-events: auto;\n}')
    assert story_style.count(wrap_rule) == 1
    expected_style = story_style.replace(wrap_rule, fixed_rule)
    assert hashlib.sha256(expected_style).hexdigest() == BATCH42_WRAP_FIXED
    current_story_style = (tree / BATCH42_WRAP_STYLE).read_bytes()
    assert hashlib.sha256(current_story_style).hexdigest() == STORY_STYLE_SHA256, 'unreviewed story style change'
    compact_rule = re.search(rb'(?m)^\.story-enemy-group\.is-compact \{[^}]+\}', current_story_style)
    assert compact_rule and b'pointer-events: none;' in compact_rule[0]
    assert b'.story-enemy-group.is-compact > * { pointer-events: auto; }' in current_story_style
    # GB-611: the original styling is a byte-identical prefix; only the reviewed narrow-screen block is added.
    pass_preimage = (ORACLE / BATCH41_PASS_STYLE).read_bytes()
    pass_style = (tree / BATCH41_PASS_STYLE).read_bytes()
    assert hashlib.sha256(pass_preimage).hexdigest() == BATCH41_PASS_PREIMAGE
    assert pass_style.startswith(pass_preimage) and hashlib.sha256(pass_style).hexdigest() == BATCH41_PASS_FIXED
    font_source = (ORACLE / 'subset_fonts.py').read_bytes()
    assert hashlib.sha256(font_source).hexdigest() == 'f4fe2ba2c3f29e33e2b7ea891c6cfdc96a4dcd306aa62205c925ba6a108e9e1d'
    font_rewrites = (
        (b'from common_zh_chars import get_common_zh_chars',
         b'from gtn.content.common_zh_chars import get_common_zh_chars\n'
         b'from gtn.content.player_ids import (\n'
         b'    DEFAULT_PLAYER_ID_BLACKLIST_PATH,\n'
         b'    LEGACY_PACKAGED_PLAYER_ID_BLACKLIST_PATH,\n'
         b'    LEGACY_PLAYER_ID_BLACKLIST_PATH,\n'
         b')'),
        (b"os.path.normcase(os.path.join(PROJECT_DIR, 'playerid_blacklist.txt')),",
         b'os.path.normcase(DEFAULT_PLAYER_ID_BLACKLIST_PATH),\n'
         b'    os.path.normcase(LEGACY_PACKAGED_PLAYER_ID_BLACKLIST_PATH),\n'
         b'    os.path.normcase(LEGACY_PLAYER_ID_BLACKLIST_PATH),'),
        (b'PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))',
         b'PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))'),
    )
    for old, new in font_rewrites:
        assert font_source.count(old) == 1, old
        font_source = font_source.replace(old, new)
    current_font_cli = (tree / SUBSET_FONT_CLI).read_bytes()
    home_helper = current_font_cli[current_font_cli.index(b'def subset_home_font('):current_font_cli.index(b'def main():')]
    assert hashlib.sha256(home_helper).hexdigest() == (
        '999c151ae9e768d4b4aec1b964869474290502f966b4d9a0a784727c78d8e239'
    ), 'unreviewed homepage font subset selection'
    extra_font_rewrites = (
        (b"def subset_font(input_path, output_path, chars, flavor='woff2'):\n",
         b"def subset_font(input_path, output_path, chars, flavor='woff2', *, recalc_timestamp=True):\n"),
        (b'    font = TTFont(input_path)\n',
         b'    font = TTFont(input_path, recalcTimestamp=recalc_timestamp)\n'),
        (b'def main():', home_helper + b'def main():'),
        (b"        subset_font(regular_in, regular_out, chars, flavor='woff2')\n",
         b"        subset_font(regular_in, regular_out, chars, flavor='woff2')\n"
         b'        subset_home_font(regular_out)\n'),
    )
    for old, new in extra_font_rewrites:
        assert font_source.count(old) == 1, old
        font_source = font_source.replace(old, new)
    assert current_font_cli == font_source, 'relocated font CLI bytes differ'
    assert hashlib.sha256((tree / 'static/fonts/Kreadon-Home.subset.woff2').read_bytes()).hexdigest() == (
        '42b7235a0f6396596cc51e98aa3395fd0104679e23a5ba024a58aafe3dbd0ac1'
    ), 'unreviewed homepage font bytes'
    assert lzma.decompress((tree / 'gtn/content/playerid_blacklist.txt.xz').read_bytes()) == (
        ORACLE / 'playerid_blacklist.txt'
    ).read_bytes(), 'packaged player ID blacklist differs from the frozen bytes'
    cosmetic_store_reviews = {
        'backgrounds.py': (
            '4a1111f344990fe830946d97686291ba626e8aac22f7d233949ae7ad8d5e5de3',
            'a9d194e55e0e74ccf7bf3f557f4e5dddbefe6a5c67b9d0ef97982e79ec3fcb44',
        ),
        'eye_styles.py': (
            'b52d7662d6ed5e6619199e502d0363fb10eb995a044b078ae8e506aeb2bfa881',
            'b0ca8441e646585092b7cf6f440ca941578a2745e852ce037cd2831c21a9100c',
        ),
        'mouth_styles.py': (
            '214c09c38b5d99ce5092a26a6513f4d9447ef8b91e8cbf9e943110314cf70d12',
            '4bcb92212da1511f6c4df9e1cf5b77af9b41560a2c661053832526d9a8367285',
        ),
        'player_skins.py': (
            'c8faa8985b32337bb2a78ca390e99ac52278b0908ebc5e2c0258368359a90adb',
            '7f20acf8cc6b6daa581164b41a292d650788927d806280a65149b0fc3b76ac04',
        ),
    }
    for name, module in sorted(COSMETIC_LEAVES.items()):
        migrated = tree.joinpath(*module.split('.')).with_suffix('.py')
        source, actual = (ORACLE / name).read_bytes(), migrated.read_bytes()
        if name in cosmetic_store_reviews:
            frozen_digest, current_digest = cosmetic_store_reviews[name]
            assert hashlib.sha256(source).hexdigest() == frozen_digest, ('cosmetic store source drift', name)
            assert hashlib.sha256(actual).hexdigest() == current_digest, ('unreviewed cosmetic store', name)
        else:
            assert actual == source, ('relocated cosmetic bytes differ', name)
    assert inventory[FACE_STYLE_STORE] == '2a92de89d4c4a9e97139c8b413ac150743025f1413ca1d42d1487a12afe63411', (
        'unreviewed shared face-style shop')
    assert inventory[SHOP_PAYMENTS_SOURCE] == '2ab6fa3875af756025c4bee4305e191684ea653d979c1b62a8d15ff1ccea8890', (
        'unreviewed cosmetic shop payments')
    import_rewrites = {
        'afdian_service.py': ((b'from title_styles import parse_title_style',
                               b'from gtn.content.title_styles import parse_title_style'),),
        'mod_unlocks.py': (
            (b'    import rank_system as _rank', b'    from gtn.rules import rank_system as _rank'),
            (b'import pvp_economy', b'from gtn.application import pvp_economy'),
        ),
        'account_integrity.py': ((b'    from pvp_economy import profile_conn as newcomer_profile_conn',
                                  b'    from .pvp_economy import profile_conn as newcomer_profile_conn'),),
        'pvp_economy.py': (
            (b'import account_integrity as integrity', b'from . import account_integrity as integrity'),
            (b'    import rank_system as _rank', b'    from gtn.rules import rank_system as _rank'),
            (b'                import leisure_ticket as _lt',
             b'                from gtn.minigames import leisure_ticket as _lt'),
        ),
        'font_subsets.py': ((b'PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))',
                             b'PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))'),),
        'leisure_sessions.py': tuple(
            (b'                import ' + service + b' as svc',
             b'                from gtn.minigames import ' + service + b' as svc')
            for service in (b'minigame_suika_service', b'minigame_2048_service')
        ),
        'feedback_attachments.py': ((b'    from public_feedback import PublicFeedbackError',
                                     b'    from .public_feedback import PublicFeedbackError'),),
        'public_feedback.py': (
            (b'    import feedback_attachments as _fa', b'    from . import feedback_attachments as _fa'),
            (b'import account_integrity', b'from gtn.application import account_integrity'),
        ),
        'story_history.py': ((b'from story_score import compute_score_breakdown, ensure_story_clear_animation_schema',
                              b'from gtn.application.story.story_score import compute_score_breakdown, ensure_story_clear_animation_schema'),),
        'story_admin.py': (
            STORY_CONTENT_IMPORT_REWRITE, STORY_MODE_IMPORT_REWRITE,
            (b'from story_engine import (', b'from gtn.rules.story_engine import ('),
            (b'from story_engine import _normalize_legacy_story_state',
             b'from gtn.rules.story_engine import _normalize_legacy_story_state'),
            (b'from story_progress import (', b'from gtn.rules.story_progress import ('),
            (b'from story_coop_live import validate_coop_live_state',
             b'from gtn.rules.story_coop_live import validate_coop_live_state'),
        ),
        'story_discovery.py': (STORY_CONTENT_IMPORT_REWRITE,),
        'story_coop_content.py': (STORY_CONTENT_IMPORT_REWRITE, STORY_MODEL_IMPORT_REWRITE),
        'story_coop_live.py': (
            STORY_CONTENT_IMPORT_REWRITE, STORY_MODE_IMPORT_REWRITE,
            (b'from story_coop_content import (', b'from gtn.content.story_coop_content import ('),
            (b'from story_coop import (', b'from gtn.rules.story_coop import ('),
            (b'from story_coop_combat import (', b'from gtn.rules.story_coop_combat import ('),
        ),
        'r2_mods.py': (
            (b'from mod_validator_v2 import validate_mod_v2',
             b'from gtn.content.mod_validation import validate_mod_v2'),
            (b'from font_subsets import community_font_report_for_data',
             b'from gtn.content.font_subsets import community_font_report_for_data'),
        ),
        'story_coop.py': (STORY_MODE_IMPORT_REWRITE,),
        'story_coop_engine.py': tuple(
            (b'\n' + indent + b'from story_engine import ' + tail,
             b'\n' + indent + b'from gtn.rules.story_engine import ' + tail)
            for indent, tail in ((b'', b'('), (b'    ', b'('),
                                 (b'            ', b'_gain_deck_card, _new_card'),
                                 (b'                ', b'_make_shop'))
        ),
        'story_coop_combat.py': (
            STORY_CONTENT_IMPORT_REWRITE,
            (b'from story_coop import story_seat_for_user',
             b'from gtn.rules.story_coop import story_seat_for_user'),
        ),
    }
    host_leaves = (LEISURE_LEAVES | FEEDBACK_LEAVES | FONT_LEAVES | HOST_SERVICE_LEAVES
                   | RANK_STORY_LEAVES | STORY_LEAVES | COOP_LEAVES | COOP_RULE_LEAVES
                   | REPLAY_STORAGE_LEAVES | R2_MOD_LEAVES | ECONOMY_LEAVES | SECURITY_LEAVES)
    for name, module in sorted(host_leaves.items()):
        source = (ORACLE / name).read_bytes()
        for old, new in import_rewrites.get(name, ()):
            assert source.count(old) == 1, ('frozen import anchor changed', name, old)
            source = source.replace(old, new)
        if name == 'pvp_economy.py':
            old_pass = b'import battle_pass as _bp'
            assert source.count(old_pass) == 3, ('frozen lazy pass anchors changed', name)
            source = source.replace(old_pass, b'from . import battle_pass as _bp')
        migrated = tree.joinpath(*module.split('.')).with_suffix('.py')
        if name == 'public_feedback.py':
            assert hashlib.sha256(migrated.read_bytes()).hexdigest() == BATCH36_FEEDBACK_LEAF_SHA256, (
                'batch36 feedback leaf digest changed', name)
        elif name == 'pvp_economy.py':
            current = migrated.read_bytes()
            start, stop = b'def _counts(', b'def _settlement_input('
            first, last = source.index(start), source.index(stop)
            updated_first, updated_last = current.index(start), current.index(stop)
            assert hashlib.sha256(source[first:last]).hexdigest() == (
                '5edab77aa916ced305328a97bd05abc23e0e7f5e76296fe72345a6f24a61d261'
            ), 'frozen PvP repeat-count bytes differ'
            updated = current[updated_first:updated_last]
            assert hashlib.sha256(updated).hexdigest() == (
                '64d213f8450b8dca742cbbc04deee00f2cbdb4ffd26fa7505271f7b2d1b7f54b'
            ), 'unreviewed PvP repeat-count bytes'
            assert current == source[:first] + updated + source[last:], 'relocated PvP economy bytes differ'
        elif name == 'r2_mods.py':
            current = migrated.read_bytes()
            for function in (b'_read_zip_member_limited', b'_asset_data_url'):
                marker = b'def ' + function + b'('
                assert current.split(marker, 1)[1].split(b'\n\n\ndef ', 1)[0] == (
                    source.split(marker, 1)[1].split(b'\n\n\ndef ', 1)[0]
                ), ('unreviewed ZIP read change', function)
            prefix = b'from gtn.content.mod_archive import (\n'
            before_imports, imports = current.split(prefix, 1)
            _, after_imports = imports.split(b'\n)\n', 1)
            current = before_imports + after_imports
            suffix = b'def _public_url_for_key('
            expected_prefix = source.split(b'def _safe_zip_member(', 1)[0]
            assert current.split(b'def _validate_gtnmod_archive(', 1)[0] == expected_prefix
            expected_suffix = source.split(suffix, 1)[1].replace(
                b'_validate_gtnmod_archive(zf)\n                main_file = _find_gtnmod_main_file(zf)',
                b'members = _validate_gtnmod_archive(zf)\n                main_file = find_mod_document(members)',
                1,
            ).replace(
                b'data = _attach_gtnmod_data_urls(data, zf)',
                b'_attach_gtnmod_data_urls(data, zf, members)',
                1,
            )
            assert current.split(suffix, 1)[1] == expected_suffix, 'unreviewed R2 storage bytes'
        elif name == 'replay_core.py':
            labels = source.index(b'_REPLAY_SETUP_ACTION_TYPES =')
            after_labels = source.index(b'\n\n\ndef _json_bytes', labels) + 1
            projection = source.index(b'def _safe_int(', after_labels)
            cache = source.index(b'def _timeline_cache_store(', projection)
            expected = source[:labels] + source[after_labels:projection] + source[cache:]
            db_import = b'from db import DB_PATH, get_db_connection, utc_now\n'
            timeline_import = (
                b'from gtn.storage.replay_timeline import (\n'
                b'    PrefixCursor,\n'
                b'    build_index as _build_timeline_index,\n'
                b'    build_timeline as _build_timeline_from_replay,\n'
                b'    materialize_slice as _materialize_timeline_slice,\n'
                b'    merge_frame_state as _merge_replay_frame_state,\n'
                b'    safe_int as _safe_int,\n'
                b')\n'
            )
            assert expected.count(db_import) == 1
            expected = expected.replace(db_import, db_import + timeline_import)
            expected = expected.replace(
                b'from datetime import datetime, timedelta, timezone\n',
                b'from contextlib import closing, contextmanager\n'
                b'from datetime import datetime, timedelta, timezone\n'
                b'from functools import partial\n',
                1,
            )
            reader = b'def _timeline_cache_get('
            core, separator, page_reader = migrated.read_bytes().partition(reader)
            candidate_changes = (
                (timeline_import, b'REPLAY_VERSION = 2\n',
                 'b03b7dfb7d7c98b3934f4f6708afc62872e4720d6216fcd7b4c35fbde1e49cfa'),
                (b'REPLAY_ITEM_FIELDS = (\n', b'_TIMELINE_CACHE = OrderedDict()',
                 'c3033e4d74db269b163ea2208e08188dd16cd6a51ee2458c087cbf65bd80d37f'),
                (b'        if safe_user_id > 0:\n', b'    if mod_source:\n',
                 'ac81d48ff7178ae5ec92af6d96f7479b11730a8b0fee88fb278fd348b02b6494'),
                (b'def _encode_replay_for_storage(', b'def _sha256_bytes(',
                 '6cadcb70ab0abe0c05805f3e067c80cc4e8c2c43b63922729cd9b5cfb9d6cfd5'),
                (b'def format_replay_id(', b'def _card_defs_snapshot(',
                 'd2c5646cb0d6fd647fef9df02ab538745ec47f0f35c7439695453c94dc74a6a9'),
                (b'def _store_community_mod_blobs(', b'def save_replay_snapshot(',
                 '8fac69e0b9f621d9077b16ee7ddab6d5189009076bb7d206cc3e8d60632ad73b'),
                (b'def save_replay_snapshot(', b'def _db_file_size(path):',
                 'fed1bab678793568d7e84a20e5509e69e591d19f4336031bcc3a93ac8b403340'),
                (b'def _decode_replay_blob(', b'_CARD_PLAY_COUNTER_FIELDS = {\n',
                 '18b0057ac44de046a51b1849bf9e2014488c2caad4c4e6ae9fd559e1719f5f32'),
                (b'_CARD_PLAY_COUNTER_MISSING = object()\n', b'def _project_card_play_counter_frame(',
                 '82a25ffcef33a714e214e8f17507859f10d0675ba8b1d2528ad1859d19469da7'),
                (b'def _row_get(row, key, default=None):\n', b'def get_replay(',
                 'cc2f2bd74cbfe536976830070214cf4231e3e404642cd254c6b2972b60611597'),
                (b'def build_replay_download_package(', b'    blob = load_replay_blob(row)\n',
                 '5185e6797677f85676d25c90490f61548c8b24e0c1d7758faf01dfe9a8c47e99'),
                (b'def get_replay_admin_detail(', b'def export_replay_json_file(',
                 'c52dd1fbdd3fc753343ec3fa4b6e0a43d9b856770bcb160fe1a5d4babad0e869'),
            )
            for start, end, digest in candidate_changes:
                assert core.count(start) == expected.count(start) == 1
                actual_start = core.index(start) + len(start)
                actual = core[actual_start:core.index(end, actual_start)]
                assert hashlib.sha256(actual).hexdigest() == digest, 'unreviewed replay storage change'
                expected_start = expected.index(start) + len(start)
                expected = expected[:expected_start] + actual + expected[expected.index(end, expected_start):]
            stats_start, stats_end = b'def _db_file_size(path):', b'def cleanup_old_replays('
            assert core.count(stats_start) == expected.count(stats_start) == 1
            begin, frozen = core.index(stats_start), expected.index(stats_start)
            stats = core[begin:core.index(stats_end, begin)]
            assert hashlib.sha256(stats).hexdigest() == (
                'c57c14fc102c655974424530adf62e8650a136bb1bf988b793a16a6623ccb112'
            ), 'unreviewed replay orphan queries'
            expected = expected[:frozen] + stats + expected[expected.index(stats_end, frozen):]
            lookup_start = core.index(b'def recent_replay_prefixes(')
            lookup_end = core.index(b'def replay_ids_visible_to_user(', lookup_start)
            assert hashlib.sha256(core[lookup_start:lookup_end]).hexdigest() == (
                '4836320a7f2165744b64319810ed2ea1f594b89a86f4d688ccb3e4d193f68b42'
            ), 'unreviewed chat replay lookup query'
            core = core[:lookup_start] + core[lookup_end:]
            visibility_end = b'def replay_hold_info('
            old_visibility = expected[expected.index(b'def replay_visible_to_user('):expected.index(visibility_end)]
            visibility = core[core.index(b'def _replay_row_visible_to_user('):core.index(visibility_end)]
            assert hashlib.sha256(visibility).hexdigest() == (
                '75f68b21fa39fccc09ecb038384446823c2c41f718b7e7b3c3865dc1b19dbd6c'
            ), 'unreviewed replay visibility query'
            expected = expected.replace(old_visibility, b'', 1)
            core = core.replace(visibility, b'', 1)
            assert separator and core == expected.split(reader, 1)[0], 'unreviewed replay storage bytes'
            assert hashlib.sha256(page_reader).hexdigest() == (
                '4de3755beab96ee744a929beef81e5b9a34215b8aa3c524b6831a66b26e810cd'
            ), 'unreviewed replay page reader'
            timeline = tree / 'gtn/storage/replay_timeline.py'
            assert hashlib.sha256(timeline.read_bytes()).hexdigest() == (
                'e2dd797c9998daaccf98099013acc341e62f143345bcaebea526c612451fcaad'
            ), 'unreviewed replay timeline projection'
        elif name == 'account_integrity.py':
            actual = migrated.read_bytes()
            start = b'def recover_reputation_daily('
            helper = b'class _ReputationRecovery:'
            end = b'def _match('
            assert actual.count(helper) == actual.count(start) == source.count(start) == 1
            begin, frozen = actual.index(helper), source.index(start)
            stop = actual.index(end, begin)
            assert hashlib.sha256(actual[begin:stop]).hexdigest() == (
                '8b95cc2da8355cefcbe09970acec1c3c49687e29e5e6e4be4c2b1e2e4bb54ebe'
            ), 'unreviewed daily reputation recovery'
            assert actual[:begin] + source[frozen:source.index(end, frozen)] + actual[stop:] == source
        elif name in {'story_coop_live.py', 'story_coop_combat.py', 'story_coop.py'}:
            declarations = (ast.FunctionDef, ast.ClassDef, ast.Assign)
            historical = {
                ast.dump(node) for node in ast.parse(source).body if isinstance(node, declarations)
            }
            current = ast.parse(migrated.read_bytes()).body
            retained = {ast.dump(node) for node in current if isinstance(node, declarations)}
            names = {node.name for node in current if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
            required, removed = {
                'story_coop_live.py': (
                    {'validate_coop_live_state', '_validate_coop_live_state_legacy',
                     '_validate_coop_live_state_current', 'prepare_coop_stage1_setup'},
                    {'apply_coop_journey_command', 'resolve_intro_coop_action', 'project_coop_state_for_viewer'},
                ),
                'story_coop_combat.py': (
                    {'CoopCombatError', 'validate_coop_combat_state'},
                    {'apply_coop_combat_command', 'initialize_coop_combat'},
                ),
                'story_coop.py': (
                    {'CoopStoryStateError', 'validate_story_state_v10', 'build_initial_coop_story_state'},
                    {'upgrade_v9_solo_story_state', 'story_seat_for_user'},
                ),
            }[name]
            assert retained < historical, 'unreviewed retired co-op validation changes'
            assert required <= names, 'historical cooperative validation is missing'
            assert names.isdisjoint(removed), 'retired cooperative execution code remains'
        elif name == 'story_history.py':
            assert hashlib.sha256(source).hexdigest() == BATCH39_HISTORY_PREIMAGE
            projected = migrated.read_bytes()
            old_xp_lookup = b"SELECT multiplier FROM battle_pass_xp_ledger WHERE source = 'story' AND source_key = ?"
            indexed_xp_lookup = old_xp_lookup + b' ORDER BY id LIMIT 1'
            assert projected.count(indexed_xp_lookup) == 1, 'unreviewed story XP lookup'
            projected = projected.replace(indexed_xp_lookup, old_xp_lookup, 1)
            old_labels = (
                b"        maps.append({\n"
                b"            'stage': int(archived.get('stage') or 1),\n"
                b"            'biome': str(archived.get('biome') or ''),\n"
                b"            'map': archived['map'],\n"
            )
            fixed_labels = (
                b"        archived_map = archived['map']\n"
                b"        map_stage = archived_map.get('stage')\n"
                b"        map_biome = archived_map.get('biome')\n"
                b"        # Older writers stamped the next stage on the envelope, but kept the map itself intact.\n"
                b"        if type(map_stage) is not int or map_stage < 1:\n"
                b"            map_stage = int(archived.get('stage') or 1)\n"
                b"        if not isinstance(map_biome, str) or not map_biome:\n"
                b"            map_biome = str(archived.get('biome') or '')\n"
                b"        maps.append({\n"
                b"            'stage': map_stage,\n"
                b"            'biome': map_biome,\n"
                b"            'map': archived_map,\n"
            )
            assert projected.count(fixed_labels) == 1, ('unreviewed story archive labels', name)
            assert hashlib.sha256(projected.replace(fixed_labels, old_labels)).hexdigest() == BATCH39_HISTORY_PROJECTED, (
                'unreviewed story history projection', name)
        else:
            assert migrated.read_bytes() == source, ('relocated host leaf bytes differ', name)
    return oid


def cosmetic_http_contract(svc, db, host) -> dict:
    expected = {}
    for kind in ('player-skins', 'eye-styles', 'mouth-styles', 'backgrounds'):
        root = f'/api/{kind}'
        prefix = 'api_' + kind.replace('-', '_')
        expected[root] = (prefix if kind == 'backgrounds' else prefix + '_inventory', 'GET')
        for action in ('refresh', 'purchase', 'equip'):
            expected[f'{root}/{action}'] = (f'{prefix}_{action}', 'POST')
    roots = tuple(path for path, (_endpoint, method) in expected.items() if method == 'GET')
    rules = [rule for rule in svc.app.url_map.iter_rules()
             if any(rule.rule == root or rule.rule.startswith(root + '/') for root in roots)]
    assert len(rules) == 16 and {rule.rule for rule in rules} == expected.keys()
    client = svc.app.test_client()
    surface = {}
    # The public catalogue includes the shop day and countdown, even for guests.
    with patch.object(db, '_title_shop_now', return_value=datetime.fromisoformat('2026-10-14T12:00:00+08:00')):
        for rule in rules:
            endpoint, method = expected[rule.rule]
            assert rule.endpoint == endpoint and rule.methods == (
                {'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
            assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.cosmetics_http'
            response = client.open(rule.rule, method=method, base_url=host.URL)
            if rule.rule == '/api/backgrounds':
                assert response.status_code == 200 and response.json['success'] is True
                assert response.json['preferences'] == {'theme': 'classic', 'battle': 'classic'}
                assert all(shop['offers'] == [] for shop in response.json['shops'].values())
            else:
                assert response.status_code == 401 and response.json == {'success': False, 'error': '请先登录账号'}
            surface[rule.rule] = host.normalized_response(response)
    return surface


def leisure_ticket_http_contract(svc, host) -> dict:
    root = '/api/leisure/ticket'
    expected = [(root + suffix, 'api_leisure_ticket_' + action, method) for suffix, action, method in (
        ('', 'status', 'GET'), ('/enter', 'enter', 'POST'), ('/leave', 'leave', 'POST'),
        ('/session', 'session', 'GET'), ('/result', 'result', 'POST'),
    )]
    all_rules = list(svc.app.url_map.iter_rules())
    rules = [rule for rule in all_rules if rule.rule == root or rule.rule.startswith(root + '/')]
    assert [(rule.rule, rule.endpoint) for rule in rules] == [(path, endpoint) for path, endpoint, _ in expected]
    order = [rule.endpoint for rule in all_rules]
    section = ['minigame_2048_service_worker', *(endpoint for _, endpoint, _ in expected), 'api_minigame_2048_state']
    indexes = [order.index(endpoint) for endpoint in section]
    assert indexes == sorted(indexes), section
    client = svc.app.test_client()
    surface = {}
    for rule, (_path, endpoint, method) in zip(rules, expected, strict=True):
        assert rule.strict_slashes and rule.methods == (
            {'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.leisure_ticket_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(rule.rule, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.json == {'success': False, 'error': '请先登录账号'}
        surface[rule.rule] = host.normalized_response(response)
    return surface


def public_feedback_http_contract(svc, host) -> dict:
    root = '/api/public-feedback'
    issue = '/issues/<int:issue_id>'
    admin_issue = '/admin' + issue
    expected = [
        ('/summary', 'summary', {'GET'}),
        ('/notifications', 'notifications', {'GET'}),
        ('/issues', 'issues', {'GET'}),
        (issue, 'issue_detail', {'GET'}),
        ('/issues', 'issue_create', {'POST'}),
        (issue + '/comments', 'comment_create', {'POST'}),
        ('/comments/<int:comment_id>', 'comment_mutate', {'PATCH', 'DELETE'}),
        (issue + '/vote', 'vote', {'POST'}),
        (issue + '/watch', 'watch', {'POST'}),
        (issue + '/not-fixed', 'not_fixed', {'POST'}),
        (issue + '/private', 'private_list', {'GET'}),
        (issue + '/private', 'private_send', {'POST'}),
        (issue + '/read', 'read', {'POST'}),
        (admin_issue + '/status', 'admin_status', {'POST'}),
        (admin_issue + '/priority', 'admin_priority', {'POST'}),
        (admin_issue + '/tags', 'admin_tags', {'POST'}),
        (admin_issue + '/links', 'admin_links', {'POST'}),
        ('/admin/links/<int:link_id>', 'admin_unlink', {'DELETE'}),
        (admin_issue + '/fix-version', 'admin_fix_version', {'POST'}),
        ('/admin/reopen-requests/<int:request_id>', 'admin_reopen_review', {'POST'}),
        (admin_issue + '/hide', 'admin_hide_issue', {'POST'}),
        ('/admin/comments/<int:comment_id>/hide', 'admin_hide_comment', {'POST'}),
        (admin_issue + '/notes', 'admin_notes', {'GET', 'POST'}),
        (admin_issue + '/votes/<int:target_user_id>', 'admin_vote_mutate', {'POST'}),
    ]
    all_rules = list(svc.app.url_map.iter_rules())
    rules = [rule for rule in all_rules if rule.rule.startswith(root + '/')]
    assert [(rule.rule, rule.endpoint) for rule in rules] == [
        (root + suffix, 'api_public_feedback_' + name) for suffix, name, _ in expected]
    order = [rule.endpoint for rule in all_rules]
    assert order.index('api_feedback_status') + 1 == order.index(rules[0].endpoint)
    assert order.index(rules[-1].endpoint) + 1 == order.index('api_social_dm_threads')
    for rule, (_, _, methods) in zip(rules, expected, strict=True):
        assert rule.strict_slashes and rule.methods == methods | ({'HEAD'} if 'GET' in methods else set()) | {'OPTIONS'}
        assert svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.public_feedback_http'
        assert not hasattr(svc, rule.endpoint), rule.endpoint

    # Normal guest actions against the disposable, empty feedback store.
    client = svc.app.test_client()
    surface = {}
    for method, suffix, status in (
        ('GET', '/summary', 200), ('GET', '/issues', 200),
        ('GET', '/notifications', 401), ('POST', '/issues', 401),
        ('PATCH', '/comments/1', 401), ('GET', '/admin/issues/1/notes', 401),
        ('POST', '/admin/issues/1/status', 401),
    ):
        response = client.open(root + suffix, method=method, base_url=host.URL)
        assert response.status_code == status, (method, suffix, response.status_code)
        body = response.get_json()
        if status == 401:
            assert body == {'success': False, 'error': '请先登录账号'}, (method, suffix, body)
        else:
            assert body['success'] is True, (suffix, body)
            if suffix == '/summary':
                assert not body['authenticated'] and not body['is_staff'] and not body['has_internal_issues']
        surface[f'{method} {root}{suffix}'] = host.normalized_response(response)
    return {'rules': len(rules), 'guest': surface}


def feedback_pages_http_contract(svc, host) -> dict:
    first = (
        ('/api/feedback/attachments', 'api_feedback_attachment_upload', 'POST'),
        ('/feedback-attachments/<token>', 'feedback_attachment_serve', 'GET'),
        ('/handling', 'feedback_handling_page', 'GET'),
        ('/feedback/handling-pane', 'feedback_handling_pane', 'GET'),
        ('/feedback-center', 'feedback_center_redirect', 'GET'),
        ('/feedback-center/internal', 'feedback_center_browse', 'GET'),
        ('/feedback-center/suggestion', 'feedback_center_browse', 'GET'),
        ('/feedback-center/bug', 'feedback_center_browse', 'GET'),
        ('/feedback-center/appeal', 'feedback_center_appeal', 'GET'),
        ('/feedback-center/messages', 'feedback_center_messages', 'GET'),
    )
    last = ('/feedback-center/issues/<path:issue_key>', 'feedback_center_issue_page', 'GET')
    expected = (*first, last)
    all_rules = list(svc.app.url_map.iter_rules())
    paths = {path for path, _, _ in expected}
    rules = [rule for rule in all_rules if rule.rule in paths]
    assert [(rule.rule, rule.endpoint) for rule in rules] == [(path, endpoint) for path, endpoint, _ in expected]
    order = [rule.endpoint for rule in all_rules]
    start = order.index('title_editor_page') + 1
    assert order[start:start + len(first) + 1] == [*(endpoint for _, endpoint, _ in first), 'afdian_page']
    start = order.index('api_afdian_webhook')
    assert order[start:start + 3] == ['api_afdian_webhook', last[1], 'community_ops_page']
    for rule, (_, _, method) in zip(rules, expected, strict=True):
        methods = {'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'}
        assert rule.strict_slashes and rule.methods == methods
        assert svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.feedback_pages_http'
        assert not hasattr(svc, rule.endpoint), rule.endpoint

    guest = svc.app.test_client()
    guest_cases = {}
    for method, path, status, body in (
        ('POST', '/api/feedback/attachments', 401, {'success': False, 'error': '请先登录账号'}),
        ('GET', '/feedback-attachments/FixtureAbsentToken0000', 404, {'success': False, 'error': 'not found'}),
        ('GET', '/handling', 403, 'Forbidden'),
        ('GET', '/feedback/handling-pane', 403, 'Forbidden'),
        ('GET', '/feedback-center', 302, '/feedback-center/bug'),
        ('GET', '/feedback-center/internal', 302, '/feedback-center/bug'),
        ('GET', '/feedback-center/issues/GI-1', 302, '/feedback-center/bug'),
        ('GET', '/feedback-center/issues/unknown', 302, '/feedback-center/bug'),
    ):
        response = guest.open(path, method=method, base_url=host.URL)
        assert response.status_code == status, (method, path, response.status_code)
        if isinstance(body, dict):
            assert response.get_json() == body
        elif status == 302:
            assert response.location == body
        else:
            assert response.get_data(as_text=True) == body
        guest_cases[f'{method} {path}'] = host.normalized_response(response)

    # Receive one legal upload with a synthetic principal, then read its real
    # temporary object anonymously. The generated locator is not receipted.
    payload = bytes.fromhex(
        '89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02'
        '0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082'
    )
    with patch.object(svc, '_current_account_user', return_value={'id': 1}):
        upload = svc.app.test_client().post('/api/feedback/attachments', base_url=host.URL,
                                            data={'file': (io.BytesIO(payload), 'fixture.png')})
    assert upload.status_code == 200, upload.status_code
    attachment = upload.get_json()
    assert attachment['success'] is True and attachment['id'] > 0
    assert attachment['url'].startswith('/feedback-attachments/')
    response = guest.get(attachment['url'], base_url=host.URL)
    assert response.status_code == 200 and response.mimetype == 'image/png'
    assert response.get_data() == payload
    assert response.headers['Content-Disposition'] == 'inline'
    assert response.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    return {'rules': len(rules), 'handlers': len({rule.endpoint for rule in rules}), 'guest': guest_cases,
            'attachment': {'upload': upload.status_code, 'read': host.normalized_response(response)}}


def sponsor_http_contract(svc, host) -> dict:
    expected = (
        ('/afdian', 'afdian_page', 'GET'),
        ('/api/afdian/status', 'api_afdian_status', 'GET'),
        ('/api/afdian/bind/reset', 'api_afdian_bind_reset', 'POST'),
        ('/api/afdian/requery', 'api_afdian_requery', 'POST'),
        ('/api/afdian/webhook/<secret>', 'api_afdian_webhook', 'POST'),
    )
    all_rules = list(svc.app.url_map.iter_rules())
    rules = [r for r in all_rules if r.rule == '/afdian' or r.rule.startswith('/api/afdian/')]
    assert [(r.rule, r.endpoint) for r in rules] == [(path, endpoint) for path, endpoint, _ in expected]
    order = [r.endpoint for r in all_rules]
    start = order.index('afdian_page')
    assert order[start:start + 6] == ['afdian_page', 'api_version', *(ep for _, ep, _ in expected[1:])]
    client = svc.app.test_client()
    guest = {}
    for rule, (path, endpoint, method) in zip(rules, expected, strict=True):
        assert rule.strict_slashes
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.afdian_http'
        assert not hasattr(svc, endpoint), endpoint
        if endpoint != 'api_afdian_webhook':  # the existing synthetic order test covers this one
            response = client.open(path, method=method, base_url=host.URL)
            assert response.status_code == (200 if endpoint == 'afdian_page' else 401), (path, response.status_code)
            guest[path] = response.status_code
    return {'rules': len(rules), 'guest': guest}


def legacy_feedback_http_contract(svc, db, host) -> dict:
    base = '/api/feedback/'
    methods = {'summary': 'GET', 'threads': 'GET', 'messages': 'GET',
               'messages/read': 'POST', 'send': 'POST', 'status': 'POST'}
    all_rules = list(svc.app.url_map.iter_rules())
    rules = [rule for rule in all_rules if rule.rule.startswith(base) and rule.rule[len(base):] in methods]
    assert [rule.rule[len(base):] for rule in rules] == list(methods)
    first = all_rules.index(rules[0])
    assert all_rules[first:first + len(rules)] == rules
    assert all_rules[first + len(rules)].endpoint == 'api_public_feedback_summary'
    client = svc.app.test_client()
    guest = {}
    for rule in rules:
        item = rule.rule[len(base):]
        endpoint = 'api_feedback_' + item.replace('/', '_')
        assert rule.endpoint == endpoint and rule.methods == (
            {'GET', 'HEAD', 'OPTIONS'} if methods[item] == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.legacy_feedback_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(rule.rule, method=methods[item], base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[item] = response.status_code

    def login(name):
        password = 'Fixture-Password9!'
        account, error = db.create_user(name, password)
        assert account and not error, error
        member = svc.app.test_client()
        auth = member.post('/api/auth/login', base_url=host.URL, headers={'Origin': host.URL},
                           json={'username': name, 'password': password})
        assert auth.status_code == 200 and auth.get_json()['success'] is True, auth.status_code
        return member, account['id']

    owner, owner_id = login('B12Owner')
    peer, _ = login('B12Peer')
    summary = owner.get(base + 'summary', base_url=host.URL)
    assert summary.status_code == 200 and summary.get_json() == {
        'success': True, 'is_staff': False, 'unread_count': 0}
    text = 'Synthetic account support note'
    sent = owner.post(base + 'send', base_url=host.URL, headers={'Origin': host.URL},
                      json={'category': 'account', 'title': 'Synthetic support ticket', 'text': text})
    assert sent.status_code == 200 and sent.get_json()['success'] is True, (sent.status_code, sent.get_json())
    thread_id = sent.get_json()['thread']['id']
    listed = owner.get(base + 'threads', base_url=host.URL)
    assert listed.status_code == 200 and [item['id'] for item in listed.get_json()['items']] == [thread_id]
    # Mark a synthetic unread checkpoint so GET and POST are observable even
    # within the same second on SQLite's legacy UTC clock.
    checkpoint = '2000-01-01T00:00:00+00:00'
    with closing(db.get_db_connection()) as conn, conn:
        conn.execute('UPDATE feedback_threads SET user_read_at = ? WHERE id = ?', (checkpoint, thread_id))

    def read_time():
        with closing(db.get_db_connection()) as conn:
            return conn.execute('SELECT user_read_at FROM feedback_threads WHERE id = ?', (thread_id,)).fetchone()[0]

    query = {'thread_id': thread_id, 'mark_read': '1'}
    before = owner.get(base + 'messages', base_url=host.URL, query_string=query)
    assert before.status_code == 200 and read_time() == checkpoint
    messages = before.get_json()['messages']
    assert [(m['sender_user_id'], m['message']) for m in messages] == [(owner_id, text)]
    read = owner.post(base + 'messages/read', base_url=host.URL, headers={'Origin': host.URL},
                      json={'thread_id': thread_id})
    assert read.status_code == 200 and read.get_json()['messages'] == messages and read_time() not in (None, checkpoint)
    denied = peer.get(base + 'messages', base_url=host.URL, query_string=query)
    status = owner.post(base + 'status', base_url=host.URL, headers={'Origin': host.URL},
                        json={'thread_id': thread_id, 'status': 'closed'})
    for response in (denied, status):
        assert response.status_code == 400 and response.get_json() == {'success': False, 'error': '权限不足'}
    with closing(db.get_db_connection()) as conn:
        assert conn.execute('SELECT status FROM feedback_threads WHERE id = ?', (thread_id,)).fetchone()[0] == 'open'
    return {'rules': len(rules), 'guest': guest, 'member': {
        'summary': summary.status_code, 'send': sent.status_code, 'threads': listed.status_code,
        'get': before.status_code, 'read': read.status_code, 'foreign_thread': denied.status_code,
        'status_as_member': status.status_code,
    }}


def social_http_contract(svc, db, host) -> dict:
    base = '/api/social/'
    groups = (
        (('friends', 'api_social_friends', 'GET'), ('unread', 'api_social_unread', 'GET'),
         ('friends/add', 'api_social_friend_add', 'POST'), ('friends/respond', 'api_social_friend_respond', 'POST'),
         ('friends/remove', 'api_social_friend_remove', 'POST'), ('settings', 'api_social_settings_update', 'POST')),
        (('dm/threads', 'api_social_dm_threads', 'GET'), ('dm/messages', 'api_social_dm_messages', 'GET'),
         ('dm/messages/read', 'api_social_dm_messages_read', 'POST'), ('dm/send', 'api_social_dm_send', 'POST')),
    )
    all_rules = list(svc.app.url_map.iter_rules())
    rules = [rule for rule in all_rules if rule.rule.startswith(base)]
    expected = [row for group in groups for row in group]
    assert [rule.rule[len(base):] for rule in rules] == [row[0] for row in expected]
    split = len(groups[0])
    first, second = all_rules.index(rules[0]), all_rules.index(rules[split])
    assert all_rules[first:first + split] == rules[:split]
    assert all_rules[first + split].endpoint == 'api_account_keybindings'
    assert all_rules[second - 1].endpoint == 'api_public_feedback_admin_vote_mutate'
    assert all_rules[second:second + len(groups[1])] == rules[split:]
    assert all_rules[second + len(groups[1])].endpoint == 'api_cards'
    guest, client = {}, svc.app.test_client()
    for rule, (suffix, endpoint, method) in zip(rules, expected, strict=True):
        assert rule.endpoint == endpoint and rule.methods == (
            {'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.social_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(rule.rule, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[suffix] = response.status_code

    origin = {'Origin': host.URL}

    def member(name):
        password = 'Fixture-Password9!'
        user, error = db.create_user(name, password)
        assert user and not error, error
        session = svc.app.test_client()
        auth = session.post('/api/auth/login', base_url=host.URL, headers=origin,
                            json={'username': name, 'password': password})
        assert auth.status_code == 200 and auth.get_json()['success'] is True
        return session, user['id']

    sender, sender_id = member('B13Sender')
    reader, reader_id = member('B13Reader')
    text = 'Synthetic social hello'
    sent = sender.post(base + 'dm/send', base_url=host.URL, headers=origin,
                       json={'target_user_id': reader_id, 'text': text})
    assert sent.status_code == 200 and sent.get_json()['success'] is True, (sent.status_code, sent.get_json())
    thread_id = sent.get_json()['thread_id']

    def read_at():
        with closing(db.get_db_connection()) as conn:
            row = conn.execute('SELECT read_at FROM dm_messages WHERE thread_id = ? AND recipient_user_id = ?',
                               (thread_id, reader_id)).fetchone()
            assert row is not None
            return row[0]

    listing = reader.get(base + 'dm/threads', base_url=host.URL)
    assert listing.status_code == 200 and listing.get_json()['unread_count'] == 1
    assert [row['thread_id'] for row in listing.get_json()['threads']] == [thread_id]
    query = {'thread_id': thread_id, 'mark_read': '1'}
    messages = reader.get(base + 'dm/messages', base_url=host.URL, query_string=query)
    assert messages.status_code == 200 and messages.get_json()['unread_count'] == 1 and read_at() is None
    assert [(m['sender_user_id'], m['message']) for m in messages.get_json()['messages']] == [(sender_id, text)]
    read = reader.post(base + 'dm/messages/read', base_url=host.URL, headers=origin, json={'thread_id': thread_id})
    assert read.status_code == 200 and read.get_json()['unread_count'] == 0 and read_at() is not None
    return {'rules': len(rules), 'guest': guest, 'member': {
        'send': sent.status_code, 'threads': listing.status_code,
        'get_without_marking': messages.status_code, 'mark_read': read.status_code,
    }}


def replay_http_contract(svc, host) -> dict:
    expected = (
        ('/api/replays', 'api_replays'),
        ('/api/replays/<replay_ref>', 'api_replay_detail'),
        ('/api/replays/<replay_ref>/download', 'api_replay_download'),
        ('/api/replays/<replay_ref>/timeline', 'api_replay_timeline'),
    )
    rules = list(svc.app.url_map.iter_rules())
    base = '/api/replays'
    group = [rule for rule in rules if rule.rule == base or rule.rule.startswith(base + '/')]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == expected
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'admin_community_mod_cleanup_uploads'
    assert rules[first + len(group)].endpoint == 'admin_command'
    client = svc.app.test_client()
    guest = {}
    for rule in group:
        assert rule.methods == {'GET', 'HEAD', 'OPTIONS'}
        assert svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.replay_http'
        path = rule.rule.replace('<replay_ref>', 'P-1')
        response = client.get(path, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': 'unauthorized'}
        guest[path] = response.status_code
    return {'rules': len(group), 'guest': guest}


def admin_console_http_contract(svc, host) -> dict:
    expected = (
        ('/api/admin/command', 'admin_command', 'POST'),
        ('/api/admin/complete', 'admin_complete', 'GET'),
        ('/api/adminconsole/command', 'admin_console_command', 'POST'),
        ('/api/adminconsole/jobs/<job_id>', 'admin_console_job_status', 'GET'),
        ('/api/adminconsole/jobs/<job_id>/cancel', 'admin_console_job_cancel', 'POST'),
        ('/api/adminconsole/complete', 'admin_console_complete', 'GET'),
    )
    rules = list(svc.app.url_map.iter_rules())
    endpoints = {name for _, name, _ in expected}
    group = [rule for rule in rules if rule.endpoint in endpoints]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((path, name) for path, name, _ in expected)
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_replay_timeline'
    assert rules[first + len(group)].endpoint == 'api_auth_register'
    client = svc.app.test_client()
    guest = {}
    for rule, (pattern, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.admin_console_http'
        path = pattern.replace('<job_id>', 'fixture-job')
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': 'unauthorized'}
        guest[path] = response.status_code
    return {'rules': len(group), 'guest': guest}


def rank_http_contract(svc, host) -> dict:
    expected = (
        ('/api/rank/season-settlement', 'api_rank_season_settlement', 'GET'),
        ('/api/rank/season-settlement/seen', 'api_rank_season_settlement_seen', 'POST'),
        ('/api/rank/cards', 'api_rank_cards_status', 'GET'),
        ('/api/rank/cards/purchase', 'api_rank_cards_purchase', 'POST'),
        ('/api/rank/cards/use', 'api_rank_cards_use', 'POST'),
        ('/api/rank/cards/disarm', 'api_rank_cards_disarm', 'POST'),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule.startswith('/api/rank/')]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((p, e) for p, e, _ in expected)
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_auth_logout'
    assert rules[first + len(group)].endpoint == 'api_auth_me'
    client = svc.app.test_client()
    guest = {}
    for rule, (path, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.rank_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[path] = response.status_code
    return {'rules': len(group), 'guest': guest}


def leaderboard_keybindings_http_contract(svc, host) -> dict:
    rules = list(svc.app.url_map.iter_rules())
    leaderboard, = [rule for rule in rules if rule.rule == '/api/leaderboard']
    bindings, = [rule for rule in rules if rule.rule == '/api/account/keybindings']
    board_pos, key_pos = rules.index(leaderboard), rules.index(bindings)
    assert leaderboard.endpoint == 'api_leaderboard' and leaderboard.methods == {'GET', 'HEAD', 'OPTIONS'}
    assert [rules[board_pos + step].endpoint for step in (-1, 1)] == [
        'api_backgrounds_equip', 'api_social_friends']
    assert bindings.endpoint == 'api_account_keybindings' and bindings.methods == {'GET', 'HEAD', 'POST', 'OPTIONS'}
    assert [rules[key_pos + step].endpoint for step in (-1, 1)] == [
        'api_social_settings_update', 'api_feedback_summary']
    for rule, owner in ((leaderboard, 'leaderboard_http'), (bindings, 'keybindings_http')):
        assert svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.' + owner
        assert not hasattr(svc, rule.endpoint), rule.endpoint
    assert any((rule.rule, rule.endpoint) == ('/coop-demo', 'coop_demo_page') for rule in rules)
    client = svc.app.test_client()
    board = client.get(leaderboard.rule, base_url=host.URL, query_string={'scope': 'season'})
    payload = board.get_json()
    assert board.status_code == 200 and payload['success'] is True
    assert payload['scope'] == 'total' and payload['min_games'] == 20 and payload['self_rank'] is None
    assert payload['refresh_interval_seconds'] == 300 and isinstance(payload['items'], list)
    guest = {}
    for method in ('GET', 'POST'):
        response = client.open(bindings.rule, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[method] = response.status_code
    return {'rules': 2, 'leaderboard': board.status_code, 'keybindings_guest': guest, 'web_demo_kept': True}


def thorn_dew_http_contract(svc, host) -> dict:
    expected = (
        ('/api/thorn-dew', 'api_thorn_dew', 'GET'),
        ('/api/thorn-dew/convert', 'api_thorn_dew_convert', 'POST'),
        ('/api/thorn-dew/checkin', 'api_thorn_dew_checkin', 'POST'),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule == '/api/thorn-dew' or rule.rule.startswith('/api/thorn-dew/')]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((p, e) for p, e, _ in expected)
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_rewards_status'
    assert rules[first + len(group)].endpoint == 'api_battle_pass_state'
    client = svc.app.test_client()
    guest = {}
    for rule, (path, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.thorn_dew_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[path] = response.status_code
    return {'rules': len(group), 'guest': guest}


def story_boundary_http_contract(svc, host) -> dict:
    live = (
        ('/api/story/discoveries', 'api_story_discoveries_get', 'GET'),
        ('/api/story/discoveries/read', 'api_story_discoveries_read', 'POST'),
        ('/api/story/run', 'api_story_run_get', 'GET'),
        ('/api/story/run/local/start', 'api_story_local_start', 'POST'),
        ('/api/story/run/local/checkpoint', 'api_story_local_checkpoint', 'POST'),
        ('/api/story/run/local/resume', 'api_story_local_resume', 'POST'),
        ('/api/story/run/local/finish', 'api_story_local_finish', 'POST'),
        ('/api/story/run/local/metrics', 'api_story_local_metrics', 'GET'),
    )
    history = (
        ('/api/story/runs/history', 'api_story_runs_history', 'GET'),
        ('/api/story/runs/history/<run_id>', 'api_story_runs_history_detail', 'GET'),
        ('/api/story/runs/clear-settlement/seen', 'api_story_clear_settlement_seen', 'POST'),
        ('/api/story/run/saves', 'api_story_run_saves', 'GET'),
        ('/api/story/run/save', 'api_story_run_save', 'POST'),
        ('/api/story/run/save/delete', 'api_story_run_save_delete', 'POST'),
        ('/api/story/run/load', 'api_story_run_load', 'POST'),
    )
    solo_writes = (
        ((('/api/story/run', 'api_story_run_create', 'POST'),),
         'api_story_local_metrics', 'api_story_content_get'),
        ((('/api/story/run/action', 'api_story_run_action', 'POST'),
          ('/api/story/run/abandon', 'api_story_run_abandon', 'POST')),
         'api_story_content_get', 'api_story_runs_history'),
        ((('/api/story/run/reset-map', 'api_story_run_reset_map', 'POST'),),
         'api_story_run_load', 'card_exporter_page'),
    )
    rules = list(svc.app.url_map.iter_rules())
    client = svc.app.test_client()
    guest = {}
    for expected, before, after in (
        (live, 'api_story_afk_check', 'api_story_run_create'),
        (history, 'api_story_run_abandon', 'api_story_run_reset_map'),
        *solo_writes,
    ):
        endpoints = tuple(endpoint for _path, endpoint, _method in expected)
        group = [rule for rule in rules if rule.endpoint in endpoints]
        assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((p, e) for p, e, _m in expected)
        # GET and POST /api/story/run have separate endpoints but compare equal as Rule objects.
        offset = next(i for i, rule in enumerate(rules) if rule is group[0])
        assert tuple(rule.endpoint for rule in rules[offset:offset + len(group)]) == endpoints
        adjacent = (rules[offset - 1].endpoint, rules[offset + len(group)].endpoint)
        assert adjacent == (before, after), (endpoints, adjacent, (before, after))
        for rule, (path, endpoint, method) in zip(group, expected, strict=True):
            assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
            assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.story_http'
            assert not hasattr(svc, endpoint), endpoint
            response = client.open(path.replace('<run_id>', 'synthetic'), method=method, base_url=host.URL)
            if endpoint == 'api_story_local_metrics':
                assert response.status_code == 403 and response.get_json() == {'error': 'permission_denied'}
            else:
                assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}, (
                    endpoint, response.status_code, response.get_json())
            guest[endpoint] = response.status_code
    retired = {svc.app.view_functions[endpoint] for _path, endpoint, _method in history[-4:]}
    assert len(retired) == 1, 'retired save endpoints must share one handler'
    for name in ('list_story_manual_saves', 'create_story_manual_save', 'delete_story_manual_save', 'load_story_manual_save'):
        assert not hasattr(svc, name), ('retired host-only alias remains', name)
    return {'rules': len(guest), 'guest': guest, 'retired_handlers': len(retired)}


def retired_story_coop_http_contract(svc, db, host) -> dict:
    expected = (
        ('/api/story/coop/bootstrap', 'api_story_coop_bootstrap', 'GET'),
        ('/api/story/coop/party', 'api_story_coop_party_get', 'GET'),
        ('/api/story/coop/party', 'api_story_coop_party_create', 'POST'),
        ('/api/story/coop/party/join', 'api_story_coop_party_join', 'POST'),
        ('/api/story/coop/party/leave', 'api_story_coop_party_leave', 'POST'),
        ('/api/story/coop/party/invite', 'api_story_coop_party_invite_rotate', 'POST'),
        ('/api/story/coop/party/abandon', 'api_story_coop_party_abandon', 'POST'),
        ('/api/story/coop/party/start', 'api_story_coop_party_start', 'POST'),
        ('/api/story/coop/run/<run_id>', 'api_story_coop_run_get', 'GET'),
        ('/api/story/coop/run/<run_id>/action', 'api_story_coop_run_action', 'POST'),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule.startswith('/api/story/coop/')]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((p, e) for p, e, _ in expected)
    offset = rules.index(group[0])
    assert rules[offset:offset + len(group)] == group
    assert rules[offset - 1].endpoint == 'story_page'
    assert rules[offset + len(group)].endpoint == 'api_story_presence'
    handlers = {svc.app.view_functions[rule.endpoint] for rule in group}
    assert len(handlers) == 1 and next(iter(handlers)).__module__ == 'gtn.transport.story_http'
    guest, member = svc.app.test_client(), svc.app.test_client()
    password = 'Fixture-Password9!'
    user, error = db.create_user('B26Member', password)
    assert user and not error, error
    origin = {'Origin': host.URL}
    auth = member.post('/api/auth/login', base_url=host.URL, headers=origin,
                       json={'username': 'B26Member', 'password': password})
    assert auth.status_code == 200 and auth.get_json()['success'] is True
    retired_json = {'success': False, 'error': '协作故事实验已移除', 'code': 'COOP_STORY_REMOVED'}
    guest_json = {'success': False, 'error': '请先登录账号'}
    statuses = {}
    for rule, (path, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert not hasattr(svc, endpoint), endpoint
        statuses[endpoint] = []
        for client, status, body in ((guest, 401, guest_json), (member, 410, retired_json)):
            response = client.open(path.replace('<run_id>', 'synthetic'), method=method,
                                   base_url=host.URL, headers=origin)
            assert response.status_code == status and response.get_json() == body, (endpoint, response.status_code)
            assert response.headers['Cache-Control'] == 'private, no-store', endpoint
            statuses[endpoint].append(response.status_code)
    return {'rules': len(group), 'handler_count': len(handlers), 'guest_member_status': statuses,
            'cache_control': 'private, no-store'}


def battle_pass_http_contract(svc, host) -> dict:
    expected = (
        ('/api/battle-pass', 'api_battle_pass_state', 'GET'),
        ('/api/battle-pass/purchase', 'api_battle_pass_purchase', 'POST'),
        ('/api/battle-pass/buy-xp', 'api_battle_pass_buy_xp', 'POST'),
        ('/api/battle-pass/claim', 'api_battle_pass_claim', 'POST'),
        ('/api/battle-pass/claim-all', 'api_battle_pass_claim_all', 'POST'),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule == '/api/battle-pass' or rule.rule.startswith('/api/battle-pass/')]
    assert tuple((rule.rule, rule.endpoint) for rule in group) == tuple((p, e) for p, e, _ in expected)
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_thorn_dew_checkin'
    assert rules[first + len(group)].endpoint == 'api_achievements'
    client = svc.app.test_client()
    guest = {}
    for rule, (path, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'POST', 'OPTIONS'})
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.battle_pass_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': '请先登录账号'}
        guest[path] = response.status_code
    return {'rules': len(group), 'guest': guest}


def account_progression_http_contract(svc, host) -> dict:
    login = '请先登录账号'
    expected = (
        ('/api/client-settings', 'api_client_settings_get', 'GET'),
        ('/api/client-settings', 'api_client_settings_put', 'PUT'),
        ('/api/rewards/status', 'api_rewards_status', 'GET'),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule in {'/api/client-settings', '/api/rewards/status'}]
    assert [(rule.rule, rule.endpoint) for rule in group] == [(path, endpoint) for path, endpoint, _ in expected]
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_auth_me'
    assert rules[first + len(group)].endpoint == 'api_thorn_dew'
    achievements = [rule for rule in rules if rule.rule == '/api/achievements']
    assert [(rule.rule, rule.endpoint) for rule in achievements] == [('/api/achievements', 'api_achievements')]
    achievement_first = rules.index(achievements[0])
    assert rules[achievement_first - 1].endpoint == 'api_battle_pass_claim_all'
    assert rules[achievement_first + 1].endpoint == 'api_titles_equip'
    client = svc.app.test_client()
    guest = {}
    for rule, (path, endpoint, method) in zip(group, expected, strict=True):
        assert rule.methods == ({'GET', 'HEAD', 'OPTIONS'} if method == 'GET' else {'PUT', 'OPTIONS'}), (path, rule.methods)
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.account_progression_http'
        assert not hasattr(svc, endpoint), endpoint
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == {'success': False, 'error': login}, (
            path, response.status_code, response.get_json())
        guest[method + ' ' + path] = 401
    response = client.get('/api/achievements', base_url=host.URL)
    assert response.status_code == 401 and response.get_json() == {'success': False, 'error': login}
    guest['GET /api/achievements'] = 401
    return {'rules': len(group), 'achievement_rules': len(achievements), 'guest': guest}


def account_integrity_http_contract(svc, host) -> dict:
    login = {'success': False, 'error': '请先登录账号'}
    expected = (
        ('/api/account-integrity', 'api_account_integrity', ('GET',)),
        ('/api/account-integrity/team-reports', 'api_integrity_report_create', ('POST',)),
        ('/api/account-integrity/team-reports/<int:report_id>/<action>', 'api_integrity_report_action', ('POST',)),
        ('/api/account-integrity/appeal', 'api_integrity_appeal', ('POST',)),
        ('/api/account-integrity/staff', 'api_integrity_staff', ('GET',)),
        ('/api/account-integrity/staff/<action>', 'api_integrity_staff_action', ('POST',)),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules
             if svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.account_integrity_http']
    assert [(rule.rule, rule.endpoint) for rule in group] == [(path, endpoint) for path, endpoint, _ in expected]
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    client, guest = svc.app.test_client(), {}
    for rule, (path, endpoint, methods) in zip(group, expected, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path, rule.methods)
        url = path.replace('<int:report_id>', '1').replace('<action>', 'revoke')
        for method in methods:
            response = client.open(url, method=method, json={} if method == 'POST' else None, base_url=host.URL)
            assert response.status_code == 401 and response.get_json() == login, (
                method, path, response.status_code, response.get_json())
            guest[method + ' ' + path] = 401
    assert sys.modules['gtn.transport.account_integrity_http'].AccountIntegrityHttpPorts
    return {'rules': len(group), 'guest': guest}


def card_skins_http_contract(svc, host) -> dict:
    login = {'success': False, 'error': '请先登录账号'}
    expected = (
        ('/api/card-skins/shop', 'api_card_skin_shop', ('GET',)),
        ('/api/card-skins/shop/refresh', 'api_card_skin_shop_refresh', ('POST',)),
        ('/api/card-skins/shop/purchase', 'api_card_skin_shop_purchase', ('POST',)),
        ('/api/card-skins', 'api_card_skins_inventory', ('GET',)),
        ('/api/card-skins/equip', 'api_card_skins_equip', ('POST',)),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.rule.startswith('/api/card-skins')
             and svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.cosmetics_http']
    assert [(rule.rule, rule.endpoint) for rule in group] == [(path, endpoint) for path, endpoint, _ in expected]
    first = rules.index(group[0])
    assert rules[first:first + len(group)] == group
    assert rules[first - 1].endpoint == 'api_title_shop_purchase'
    client, guest = svc.app.test_client(), {}
    for rule, (path, endpoint, methods) in zip(group, expected, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path, rule.methods)
        for method in methods:
            response = client.open(path, method=method, json={} if method == 'POST' else None, base_url=host.URL)
            assert response.status_code == 401 and response.get_json() == login, (
                method, path, response.status_code, response.get_json())
            guest[method + ' ' + path] = 401
    return {'rules': len(group), 'guest': guest}


def auth_http_contract(svc, host) -> dict:
    login = {'success': False, 'error': '请先登录账号'}
    malformed = {'success': False, 'error': '请求格式无效，请更换浏览器重试'}
    expected = (
        ('/api/auth/register', 'api_auth_register', ('POST',)),
        ('/api/auth/login', 'api_auth_login', ('POST',)),
        ('/api/auth/change-password', 'api_auth_change_password', ('POST',)),
        ('/api/auth/change-username', 'api_auth_change_username', ('POST',)),
        ('/api/auth/delete-account', 'api_auth_delete_account', ('POST',)),
        ('/api/auth/skin', 'api_auth_skin', ('POST',)),
        ('/api/auth/logout', 'api_auth_logout', ('POST',)),
        ('/api/auth/me', 'api_auth_me', ('GET',)),
    )
    module_name = 'gtn.transport.auth_http'
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if svc.app.view_functions[rule.endpoint].__module__ == module_name]
    assert [(rule.rule, rule.endpoint) for rule in group] == [(path, endpoint) for path, endpoint, _ in expected]
    index = {id(rule): position for position, rule in enumerate(rules)}
    rank = [rule for rule in rules
            if svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.rank_http']
    assert rank, 'rank HTTP rules must remain installed'
    assert index[id(group[6])] + 1 == index[id(rank[0])], 'logout must sit immediately before rank HTTP'
    assert index[id(rank[-1])] + 1 == index[id(group[7])], '/api/auth/me must follow rank HTTP'
    client, guest = svc.app.test_client(), {}
    for rule, (path, endpoint, methods) in zip(group, expected, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path, rule.methods)
        if endpoint == 'api_auth_logout':
            response = client.post(path, base_url=host.URL)
            assert response.status_code == 200 and response.get_json() == {'success': True}, (
                path, response.status_code, response.get_json())
            guest['POST ' + path] = 200
            continue
        if endpoint == 'api_auth_me':
            response = client.get(path, base_url=host.URL)
            assert response.status_code == 200 and response.get_json() == {
                'authenticated': False, 'db_available': True}, (path, response.status_code, response.get_json())
            guest['GET ' + path] = 200
            continue
        for method in methods:
            response = client.open(path, method=method, data='not-json', content_type='text/plain',
                                   base_url=host.URL)
            expected_status, expected_payload = ((400, malformed) if path in (
                '/api/auth/register', '/api/auth/login') else (401, login))
            assert response.status_code == expected_status and response.get_json() == expected_payload, (
                method, path, response.status_code, response.get_json())
            guest[method + ' ' + path] = expected_status
    auth = sys.modules[module_name]
    for name in ('install_auth_api', 'install_auth_session_api'):
        assert callable(getattr(auth, name)), name
    assert auth.AuthHttpPorts and auth.AuthSessionHttpPorts
    return {'rules': len(group), 'guest': guest}


def site_shell_http_contract(svc, host) -> dict:
    expected = (
        ('/api/maintenance/notice', 'api_maintenance_notice', ('GET',)),
        ('/', 'index', ('GET',)),
        ('/story', 'story_page', ('GET',)),
        ('/card-exporter', 'card_exporter_page', ('GET',)),
        ('/api/card-exporter/me', 'api_card_exporter_me', ('GET',)),
        ('/api/card-exporter/login', 'api_card_exporter_login', ('POST',)),
        ('/api/card-exporter/logout', 'api_card_exporter_logout', ('POST',)),
        ('/api/card-exporter/cards', 'api_card_exporter_cards', ('GET',)),
        ('/api/beta/login', 'beta_login', ('POST',)),
        ('/api/beta/logout', 'beta_logout', ('POST',)),
        ('/api/hidden-features/unlock', 'hidden_features_unlock', ('POST',)),
        ('/api/hidden-features/status', 'hidden_features_status', ('GET',)),
        ('/api/ai-1v1/status', 'ai_1v1_public_status', ('GET',)),
        ('/favicon.ico', 'favicon', ('GET',)),
        ('/fonts/<path:filename>', 'serve_font', ('GET',)),
        ('/api/mod-assets/<asset_id>', 'api_mod_asset', ('GET',)),
        ('/admin', 'admin_fake_login', ('GET', 'POST')),
        ('/adminpage', 'admin_page', ('GET',)),
        ('/admin-stats', 'admin_stats_page', ('GET',)),
        ('/adminconsole', 'admin_console_page', ('GET',)),
        ('/titleeditor', 'title_editor_page', ('GET',)),
        ('/api/version', 'api_version', ('GET',)),
        ('/api/admin/me', 'admin_me', ('GET',)),
        ('/api/admin/login', 'admin_login', ('POST',)),
        ('/api/admin/logout', 'admin_logout', ('POST',)),
        ('/api/adminconsole/me', 'admin_console_me', ('GET',)),
        ('/api/adminconsole/login', 'admin_console_login', ('POST',)),
        ('/api/adminconsole/logout', 'admin_console_logout', ('POST',)),
    )
    site_module, admin_module = 'gtn.transport.site_shell_http', 'gtn.transport.admin_auth_http'
    endpoints = {endpoint for _, endpoint, _ in expected}
    rules = list(svc.app.url_map.iter_rules())
    group = [rule for rule in rules if rule.endpoint in endpoints]
    assert len(group) == len(expected), len(group)
    assert [(rule.rule, rule.endpoint) for rule in group] == [
        (path, endpoint) for path, endpoint, _ in expected]
    for rule, (path, endpoint, methods) in zip(group, expected, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path, rule.methods)
        module = admin_module if endpoint in {
            'admin_me', 'admin_login', 'admin_logout', 'admin_console_me',
            'admin_console_login', 'admin_console_logout'} else site_module
        assert svc.app.view_functions[endpoint].__module__ == module, (endpoint, module)
        assert not hasattr(svc, endpoint), endpoint
    client, guest = svc.app.test_client(), {}
    response = client.get('/api/maintenance/notice', base_url=host.URL)
    assert response.status_code == 200 and response.headers.get('Cache-Control') == 'no-store', (
        response.status_code, response.headers.get('Cache-Control'))
    guest['GET /api/maintenance/notice'] = 200
    response = client.get('/story', base_url=host.URL)
    assert response.status_code == 302 and '/?story=login_required' in response.headers['Location'], (
        response.status_code, response.headers.get('Location'))
    guest['GET /story'] = 302
    response = client.get('/api/card-exporter/me', base_url=host.URL)
    assert response.status_code == 200 and response.get_json() == {'authenticated': False}, (
        response.status_code, response.get_json())
    guest['GET /api/card-exporter/me'] = 200
    response = client.get('/api/card-exporter/cards', base_url=host.URL)
    assert response.status_code == 401 and response.get_json() == {
        'success': False, 'error': '需要密码'}, (response.status_code, response.get_json())
    guest['GET /api/card-exporter/cards'] = 401
    response = client.get('/titleeditor', base_url=host.URL)
    assert response.status_code == 403 and response.get_data(as_text=True) == 'Forbidden', (
        response.status_code, response.get_data(as_text=True)[:40])
    guest['GET /titleeditor'] = 403
    response = client.get('/api/version', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('success') is True and payload.get('version'), (
        response.status_code, payload)
    guest['GET /api/version'] = 200
    response = client.get('/api/admin/me', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('authenticated') is False and payload.get('csrf_token') == '', (
        response.status_code, payload)
    guest['GET /api/admin/me'] = 200
    response = client.get('/api/adminconsole/me', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('authenticated') is False and payload.get('admin') is False, (
        response.status_code, payload)
    guest['GET /api/adminconsole/me'] = 200
    site = sys.modules[site_module]
    for name in ('install_maintenance_notice_api', 'install_site_shell_pages_api', 'install_card_exporter_api',
                 'install_beta_access_api', 'install_shell_assets_api', 'install_legacy_admin_pages_api',
                 'install_version_api'):
        assert callable(getattr(site, name)), name
    assert site.MaintenanceNoticeHttpPorts and site.SiteShellPagesHttpPorts and site.CardExporterHttpPorts
    assert site.BetaAccessHttpPorts and site.ShellAssetsHttpPorts and site.LegacyAdminPagesHttpPorts
    admin = sys.modules[admin_module]
    assert callable(admin.install_admin_auth_api) and admin.AdminAuthHttpPorts
    return {'rules': len(group), 'guest': guest}


def _loopback_client(svc, remote_addr: str):
    client = svc.app.test_client()
    open_request = client.open

    def open_with_address(*args, **kwargs):
        kwargs.setdefault('environ_base', {'REMOTE_ADDR': remote_addr})
        return open_request(*args, **kwargs)

    client.open = open_with_address
    return client


def content_admin_http_contract(svc, host, db) -> dict:
    unauthorized = {'success': False, 'error': 'unauthorized'}
    login = {'success': False, 'error': '请先登录账号'}
    admin_status = (
        ('/api/admin/status', 'admin_status', ('GET',)),
        ('/api/admin/drain', 'admin_drain', ('GET', 'POST')),
        ('/api/admin/security/suspicious', 'admin_security_suspicious', ('GET',)),
        ('/api/healthz', 'healthz', ('GET',)),
        ('/api/health/full', 'health_full', ('GET',)),
    )
    content = (
        ('/api/cards', 'api_cards', ('GET',)),
        ('/api/opening-events', 'api_opening_events', ('GET',)),
        ('/api/mods', 'api_mods', ('GET',)),
        ('/api/community-mods', 'api_community_mods', ('GET',)),
        ('/api/community-mods/upload-url', 'api_community_mod_upload_url', ('POST',)),
        ('/api/community-mods/register', 'api_community_mod_register', ('POST',)),
        ('/api/community-mods/<sha256>', 'api_community_mod_delete', ('DELETE',)),
        ('/api/community-mods/validate-url', 'api_community_mod_validate_url', ('POST',)),
        ('/api/font-subsets/community', 'api_community_font_subset', ('POST',)),
        ('/api/mod-studio/schema', 'api_mod_studio_schema', ('GET',)),
        ('/api/mod-studio/validate', 'api_mod_studio_validate', ('POST',)),
        ('/api/mods/save', 'api_mods_save', ('POST',)),
    )
    admin_roster = (
        ('/api/admin/ls', 'admin_ls', ('GET',)),
        ('/api/admin/kick', 'admin_kick', ('POST',)),
        ('/api/admin/broadcast', 'admin_broadcast', ('POST',)),
        ('/api/admin/game-chat', 'admin_game_chat', ('GET',)),
        ('/api/admin/game-chat/send', 'admin_game_chat_send', ('POST',)),
        ('/api/admin/room/<int:room_id>/skip', 'admin_skip', ('POST',)),
        ('/api/admin/room/<int:room_id>/endgame', 'admin_endgame', ('POST',)),
        ('/api/admin/room/<int:room_id>/draftfill', 'admin_draftfill', ('POST',)),
        ('/api/admin/room/<int:room_id>/set', 'admin_set_attr', ('POST',)),
    )
    content_module, admin_module = 'gtn.transport.content_http', 'gtn.transport.admin_ops_http'
    rules = list(svc.app.url_map.iter_rules())
    index = {id(rule): position for position, rule in enumerate(rules)}
    groups = {}
    for name, expected, module_name in (
            ('admin_status', admin_status, admin_module), ('content', content, content_module),
            ('admin_roster', admin_roster, admin_module)):
        endpoints = {endpoint for _, endpoint, _ in expected}
        group = [rule for rule in rules if rule.endpoint in endpoints]
        assert len(group) == len(expected), (name, len(group))
        assert [(rule.rule, rule.endpoint) for rule in group] == [
            (path, endpoint) for path, endpoint, _ in expected], (name, [rule.endpoint for rule in group])
        for rule, (path, endpoint, methods) in zip(group, expected, strict=True):
            wanted_methods = set(methods) | {'OPTIONS'}
            if 'GET' in wanted_methods:
                wanted_methods.add('HEAD')
            assert rule.methods == wanted_methods, (path, rule.methods)
            assert svc.app.view_functions[endpoint].__module__ == module_name, (endpoint, module_name)
            assert not hasattr(svc, endpoint), endpoint
        groups[name] = group
    handling_mute = next(rule for rule in rules if rule.endpoint == 'handling_update_mute')
    changelog = next(rule for rule in rules if rule.endpoint == 'api_changelog')
    social_send = next(rule for rule in rules if rule.endpoint == 'api_social_dm_send')
    fancy_list = next(rule for rule in rules if rule.endpoint == 'api_fancy_decks_list')
    assert index[id(handling_mute)] + 1 == index[id(groups['admin_status'][0])]
    assert index[id(groups['admin_status'][-1])] + 1 == index[id(changelog)]
    assert index[id(social_send)] + 1 == index[id(groups['content'][0])]
    assert index[id(groups['content'][-1])] + 1 == index[id(groups['admin_roster'][0])]
    assert index[id(groups['admin_roster'][-1])] + 1 == index[id(fancy_list)]
    client, guest = _loopback_client(svc, '127.0.0.2'), {}
    response = client.get('/api/cards', base_url=host.URL)
    assert response.status_code == 200 and isinstance(response.get_json(), dict) and response.get_json(), (
        response.status_code, type(response.get_json()).__name__)
    guest['GET /api/cards'] = 200
    response = client.get('/api/opening-events', base_url=host.URL)
    assert response.status_code == 200 and isinstance(response.get_json(), dict), (
        response.status_code, type(response.get_json()).__name__)
    guest['GET /api/opening-events'] = 200
    response = client.get('/api/mods', base_url=host.URL)
    assert response.status_code == 200 and isinstance(response.get_json(), list) and response.get_json(), (
        response.status_code, type(response.get_json()).__name__)
    guest['GET /api/mods'] = 200
    response = client.get('/api/community-mods', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('mods') == [] and payload.get('success') is False, (
        response.status_code, payload)
    guest['GET /api/community-mods'] = 200
    response = client.get('/api/mod-studio/schema', base_url=host.URL)
    assert response.status_code == 200 and isinstance(response.get_json().get('coreOps'), list), (
        response.status_code)
    guest['GET /api/mod-studio/schema'] = 200
    response = client.post('/api/mod-studio/validate', json={}, base_url=host.URL)
    assert response.status_code == 200 and isinstance(response.get_json().get('errors'), list), (
        response.status_code, response.get_json())
    guest['POST /api/mod-studio/validate'] = 200
    for method, path in (
            ('POST', '/api/community-mods/upload-url'), ('POST', '/api/community-mods/register'),
            ('DELETE', '/api/community-mods/deadbeef'), ('POST', '/api/community-mods/validate-url'),
            ('POST', '/api/font-subsets/community'), ('POST', '/api/mods/save')):
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == login, (
            method, path, response.status_code, response.get_json())
        guest[method + ' ' + path] = 401
    for method, path in (
            ('GET', '/api/admin/status'), ('GET', '/api/admin/drain'), ('POST', '/api/admin/drain'),
            ('GET', '/api/admin/security/suspicious'), ('GET', '/api/admin/ls'), ('POST', '/api/admin/kick'),
            ('POST', '/api/admin/broadcast'), ('GET', '/api/admin/game-chat'),
            ('POST', '/api/admin/game-chat/send'), ('POST', '/api/admin/room/1/skip'),
            ('POST', '/api/admin/room/1/endgame'), ('POST', '/api/admin/room/1/draftfill'),
            ('POST', '/api/admin/room/1/set')):
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == unauthorized, (
            method, path, response.status_code, response.get_json())
        guest[method + ' ' + path] = 401
    response = _loopback_client(svc, '127.0.0.1').get('/api/healthz', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('success') is True and 'players' in payload, (
        response.status_code, payload)
    guest['GET /api/healthz'] = 200
    response = _loopback_client(svc, '127.0.0.1').get('/api/health/full', base_url=host.URL)
    payload = response.get_json()
    assert response.status_code == 200 and payload.get('db_ok') is True, (response.status_code, payload)
    guest['GET /api/health/full'] = 200
    content_http = sys.modules[content_module]
    assert callable(content_http.install_content_api) and content_http.ContentHttpPorts
    admin_ops = sys.modules[admin_module]
    for name in ('install_admin_status_health_api', 'install_admin_health_full_api', 'install_admin_roster_api',
                 'install_admin_room_actions_api', 'install_admin_room_set_api'):
        assert callable(getattr(admin_ops, name)), name
    assert admin_ops.AdminOpsHttpPorts
    rank_gr = sys.modules['gtn.storage.rank_gr']
    assert db._rank_gr_storage is rank_gr
    return {'rules': len(groups['admin_status']) + len(groups['content']) + len(groups['admin_roster']),
            'content_rules': len(groups['content']), 'admin_rules': len(groups['admin_status']) + len(groups['admin_roster']),
            'guest': guest}


def decks_story_coop_http_contract(svc, host) -> dict:
    login = {'success': False, 'error': '请先登录账号'}
    staff = {'success': False, 'error': '仅工作人员可见的引擎演示'}
    story = (
        ('/api/story/presence', 'api_story_presence', ('POST',)),
        ('/api/story/afk-check', 'api_story_afk_check', ('POST',)),
    )
    story_content = ('/api/story/content', 'api_story_content_get', ('GET',))
    decks = (
        ('/api/fancy-decks', 'api_fancy_decks_list', ('GET',)),
        ('/api/fancy-decks', 'api_fancy_decks_save', ('POST',)),
        ('/api/fancy-decks/delete', 'api_fancy_decks_delete', ('POST',)),
        ('/api/fancy-decks/code', 'api_fancy_decks_code', ('POST',)),
        ('/api/ordered-decks', 'api_ordered_decks_list', ('GET',)),
        ('/api/ordered-decks', 'api_ordered_decks_save', ('POST',)),
        ('/api/ordered-decks/delete', 'api_ordered_decks_delete', ('POST',)),
        ('/api/ordered-decks/code', 'api_ordered_decks_code', ('POST',)),
    )
    coop = (
        ('/api/coop-demo/run', 'coop_demo_run_get', ('GET',)),
        ('/api/coop-demo/action', 'coop_demo_story_action', ('POST',)),
        ('/coop-demo', 'coop_demo_page', ('GET',)),
        ('/api/coop-demo/host', 'coop_demo_host', ('POST',)),
        ('/api/coop-demo/join', 'coop_demo_join', ('POST',)),
        ('/api/coop-demo/leave', 'coop_demo_leave', ('POST',)),
        ('/api/coop-demo/start', 'coop_demo_start', ('POST',)),
        ('/api/coop-demo/action', 'coop_demo_action', ('POST',)),
    )
    modules = {'story': 'gtn.transport.story_http',
               'decks': 'gtn.transport.deck_http', 'coop': 'gtn.transport.coop_demo_http'}
    rules = list(svc.app.url_map.iter_rules())
    index = {id(rule): position for position, rule in enumerate(rules)}
    expected_all = story + (story_content,) + decks + coop
    group = [rule for rule in rules if rule.endpoint in {endpoint for _, endpoint, _ in expected_all}]
    assert len(group) == len(expected_all), len(group)
    assert [(rule.rule, rule.endpoint) for rule in group] == [
        (path, endpoint) for path, endpoint, _ in expected_all], [rule.endpoint for rule in group]
    for rule, (path, endpoint, methods) in zip(group, expected_all, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path, rule.methods)
        assert not hasattr(svc, endpoint), endpoint
    expected_story = story + (story_content,)
    for path, endpoint, _ in expected_story:
        assert svc.app.view_functions[endpoint].__module__ == modules['story'], endpoint
    for group_expected, module_name in ((decks, modules['decks']), (coop, modules['coop'])):
        for path, endpoint, _ in group_expected:
            assert svc.app.view_functions[endpoint].__module__ == module_name, endpoint
    by_endpoint = {rule.endpoint: rule for rule in rules}
    prev_story = by_endpoint['api_story_coop_run_action']
    next_story = by_endpoint['api_story_discoveries_get']
    run_create = by_endpoint['api_story_run_create']
    run_action = by_endpoint['api_story_run_action']
    coop_run = by_endpoint['coop_demo_run_get']
    ordered_code = by_endpoint['api_ordered_decks_code']
    minigame_page = by_endpoint['minigame_hub_page']
    assert index[id(prev_story)] + 1 == index[id(by_endpoint['api_story_presence'])]
    assert index[id(by_endpoint['api_story_afk_check'])] + 1 == index[id(next_story)]
    assert index[id(run_create)] + 1 == index[id(by_endpoint['api_story_content_get'])]
    assert index[id(by_endpoint['api_story_content_get'])] + 1 == index[id(run_action)]
    assert index[id(by_endpoint['api_ordered_decks_code'])] + 1 == index[id(coop_run)]
    assert index[id(by_endpoint['coop_demo_action'])] + 1 == index[id(minigame_page)]
    client, guest = _loopback_client(svc, '127.0.0.3'), {}
    for method, path, expected_status, expected_payload in (
            ('POST', '/api/story/presence', 401, login), ('POST', '/api/story/afk-check', 401, login),
            ('GET', '/api/story/content', 401, login)):
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == expected_status and response.get_json() == expected_payload, (
            method, path, response.status_code, response.get_json())
        guest[method + ' ' + path] = expected_status
    registered_paths = {rule.rule for rule in rules}
    for method, path in RETIRED_SOLO_ENDPOINTS:
        assert path not in registered_paths, path
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 404, (method, path, response.status_code)
        guest[method + ' ' + path] = 404
    for method, path in (
            ('GET', '/api/fancy-decks'), ('POST', '/api/fancy-decks'), ('POST', '/api/fancy-decks/delete'),
            ('POST', '/api/fancy-decks/code'), ('GET', '/api/ordered-decks'), ('POST', '/api/ordered-decks'),
            ('POST', '/api/ordered-decks/delete'), ('POST', '/api/ordered-decks/code')):
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 401 and response.get_json() == login, (
            method, path, response.status_code, response.get_json())
        guest[method + ' ' + path] = 401
    for method, path, expected_payload in (
            ('GET', '/api/coop-demo/run', staff), ('POST', '/api/coop-demo/action', staff),
            ('GET', '/coop-demo', staff), ('POST', '/api/coop-demo/host', staff),
            ('POST', '/api/coop-demo/join', staff),
            ('POST', '/api/coop-demo/leave', {'success': False, 'error': '未登录'}),
            ('POST', '/api/coop-demo/start', staff)):
        response = client.open(path, method=method, base_url=host.URL)
        assert response.status_code == 403 and response.get_json() == expected_payload, (
            method, path, response.status_code, response.get_json())
        guest[method + ' ' + path] = 403
    deck_module = sys.modules[modules['decks']]
    assert callable(deck_module.install_deck_api) and deck_module.DeckHttpPorts
    coop_module = sys.modules[modules['coop']]
    assert callable(coop_module.install_coop_demo_api) and coop_module.CoopDemoHttpPorts
    return {'rules': len(expected_all), 'story_rules': len(story) + 1,
            'deck_rules': len(decks), 'coop_rules': len(coop), 'guest': guest}


def batch34_slices_contract(svc, db, host) -> dict:
    app_source = Path(svc.__file__).read_text(encoding='utf-8')
    event_functions = {
        'story_chat_join': 'on_story_chat_join',
        'chat_check_replay_refs': 'on_chat_check_replay_refs',
        'coop_chat_join': 'on_coop_chat_join',
        'coop_chat_send': 'on_coop_chat_send',
        'story_chat_send': 'on_story_chat_send',
        'admin_chat_recall': 'on_admin_chat_recall',
        'chat': 'on_chat',
    }
    chat_module = sys.modules['gtn.transport.chat_socket']
    assert callable(chat_module.install_chat_socket) and chat_module.ChatSocketPorts
    registration = inspect.getsource(chat_module.install_chat_socket)
    registered = re.findall(r"socketio\.on\('([^']+)'\)\(", registration)
    assert registered == list(event_functions), registered
    for event, function_name in event_functions.items():
        assert f'def {function_name}(' not in app_source, function_name
        handler = getattr(chat_module, function_name)
        assert handler.__module__ == 'gtn.transport.chat_socket', (event, handler.__module__)
        assert handler.__name__ == function_name, (event, handler.__name__)
        assert function_name in registration, (event, function_name)
    for name in ('admin_completions', '_rank_console_command'):
        assert f'def {name}(' not in app_source, name
        function = getattr(sys.modules['gtn.application.admin_console_aux'], name)
        assert function.__module__ == 'gtn.application.admin_console_aux', name
    aux_module = sys.modules['gtn.application.admin_console_aux']
    assert aux_module.AdminConsoleAuxPorts
    accounts_module = sys.modules['gtn.storage.admin_accounts']
    assert db._admin_accounts_storage is accounts_module
    accounts_functions = ('list_admin_users', 'get_admin_user_detail', 'search_handling_matches',
                          '_assess_match_risk', '_handling_match_to_dict')
    for name in accounts_functions:
        assert callable(getattr(accounts_module, name)), name
        assert callable(getattr(db, name)), name
    root_leaves = {}
    for root, module_name in ROOT_LEAF_MOVES.items():
        assert Path(root).stem not in sys.modules, root
        module = importlib.import_module(module_name)
        assert module is sys.modules[module_name]
        root_leaves[root] = module_name
    return {'chat_events': sorted(event_functions), 'chat_handlers': event_functions,
            'admin_aux': ['admin_completions', '_rank_console_command'],
            'admin_accounts': list(accounts_functions), 'root_leaves': root_leaves}


def batch35_runtime_contract(svc, db, host) -> dict:
    app_source = Path(svc.__file__).read_text(encoding='utf-8')
    admin_module = sys.modules['gtn.application.admin_command_runtime']
    assert admin_module is importlib.import_module('gtn.application.admin_command_runtime')
    assert admin_module.AdminCommandRuntimePorts
    assert callable(admin_module.install_admin_command_runtime)
    engine = admin_module.execute_admin_command
    assert callable(engine)
    assert isinstance(admin_module._PORTS, admin_module.AdminCommandRuntimePorts)
    wrapper = svc.execute_admin_command
    assert callable(wrapper) and wrapper is not engine and wrapper.__module__ == 'app'
    expected_params = ('line', '_internal', 'actor')
    defaults = (inspect.Parameter.empty, False, 'adminconsole')
    for function in (engine, wrapper):
        parameters = tuple(inspect.signature(function).parameters.values())
        assert tuple(parameter.name for parameter in parameters) == expected_params, parameters
        assert tuple(parameter.default for parameter in parameters) == defaults, parameters
    assert app_source.count('def execute_admin_command(') == 1
    schema_module = sys.modules['gtn.storage.schema']
    assert schema_module is importlib.import_module('gtn.storage.schema')
    assert callable(schema_module.init_db_schema)
    assert db._schema_storage is schema_module
    assert callable(db.init_db)
    parameters = tuple(inspect.signature(db.init_db).parameters.values())
    assert tuple(parameter.name for parameter in parameters) == (
        'story_content_version', 'coop_story_content_version', 'story_rules_version'), parameters
    assert all(parameter.default is None for parameter in parameters), parameters
    with closing(db.get_db_connection()) as conn:
        rows = conn.execute(
            "SELECT type, name, tbl_name, COALESCE(sql, '') FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
    tables = [row[1] for row in rows if row[0] == 'table']
    indexes = [row[1] for row in rows if row[0] == 'index']
    assert len(tables) >= 40 and len(indexes) >= 40, (len(tables), len(indexes))
    schema_digest = hashlib.sha256(''.join(
        json.dumps(list(row), ensure_ascii=False) + '\n' for row in rows).encode()).hexdigest()
    return {'admin_command_engine': {
                'module': 'gtn.application.admin_command_runtime',
                'signature': list(expected_params), 'app_wrapper': True},
            'db_schema': {'module': 'gtn.storage.schema', 'tables': len(tables),
                          'indexes': len(indexes), 'digest': schema_digest}}


def batch36_runtime_contract(svc, db, host) -> dict:
    app_source = Path(svc.__file__).read_text(encoding='utf-8')
    socket_module = sys.modules['gtn.transport.app_session_socket']
    assert socket_module is importlib.import_module('gtn.transport.app_session_socket')
    assert socket_module.AppSessionSocketPorts
    assert callable(socket_module.install_app_session_socket)
    assert isinstance(socket_module._PORTS, socket_module.AppSessionSocketPorts)
    events = ('login', 'update_mod_settings', 'disconnect', 'reconnect_accept',
              'reconnect_decline', 'invite', 'accept_invite', 'decline_invite', 'return_lobby')
    assert tuple(socket_module._EVENT_HANDLERS) == events, tuple(socket_module._EVENT_HANDLERS)
    for event in events:
        handler = socket_module._EVENT_HANDLERS[event]
        assert handler is getattr(socket_module, 'on_' + event), event
        assert handler.__module__ == 'gtn.transport.app_session_socket', (event, handler.__module__)
        assert f'def on_{event}(' not in app_source, event
    assert app_source.count('_install_app_session_socket(') == 4
    handlers = svc.socketio.server.handlers['/']
    assert len(handlers) == 75, len(handlers)
    for event in events:
        handler = handlers[event]
        assert handler.__name__ == 'on_' + event, (event, handler.__name__)
        unwrapped = inspect.unwrap(handler)
        assert unwrapped.__module__ == 'gtn.transport.app_session_socket', (event, unwrapped.__module__)
    state_module = sys.modules['gtn.rules.game_engine_state']
    assert state_module is importlib.import_module('gtn.rules.game_engine_state')
    engine_module = sys.modules['game_engine']
    for name in ('PlayerState', 'EquipmentInstance', 'ModLoopBreak', 'ModLoopContinue',
                 'reset_card_after_play', 'clear_spikeball_play_flags', 'apply_card_power_value',
                 'apply_card_fission_level', 'card_flag_active', 'fresh_card_copy_from_dict',
                 'reset_card_for_discard', 'qualifies_backwater_achievement'):
        assert getattr(engine_module, name) is getattr(state_module, name), name
    achievement_module = sys.modules['gtn.storage.achievement_backfill']
    economy_module = sys.modules['gtn.storage.economy_ops']
    assert db._achievement_backfill is achievement_module
    assert db._economy_ops is economy_module
    achievement_functions = ('_summary_cards_played_by_player', '_apply_cards_played_backfill_match',
                             'backfill_cards_played_achievements_from_matches',
                             'backfill_achievements_from_matches')
    economy_functions = (
        '_thorn_dew_payload', '_earned_dew_amount_conn', '_reputation_allows_achievement_conn',
        'get_user_thorn_dew', 'adjust_user_thorn_dew', 'convert_user_dew', 'spend_user_thorn_dew',
        'award_match_thorn_dew', '_estimate_match_thorn_dew_awards_for_conn',
        '_prepare_match_thorn_dew_summary', 'backfill_match_thorn_dew_from_matches',
        '_legacy_match_compensation_skip_reason', 'compensate_legacy_match_thorn_dew',
        '_soft_reset_gr', '_gr_season_period', '_gr_season_valid_match_counts_for_conn',
        '_gr_season_activity_random', '_calculate_gr_season_activity_reward',
        '_award_gr_season_activity_reward_for_conn', 'ensure_current_gr_season_for_conn',
    )
    for module, names in ((achievement_module, achievement_functions),
                          (economy_module, economy_functions)):
        for name in names:
            assert callable(getattr(module, name)), name
            assert callable(getattr(db, name)), name
    feedback_module = sys.modules['gtn.application.feedback.public_feedback']
    feedback_helpers = ('_page_voter_ids_conn', '_page_tags_conn', '_page_comment_counts_conn',
                        '_page_watcher_counts_conn', '_page_attachments_conn', '_page_own_votes_conn',
                        '_page_watching_conn', '_page_author_payloads_conn',
                        '_effective_vote_count_from_ids_conn')
    for name in feedback_helpers:
        assert callable(getattr(feedback_module, name)), name
    return {'session_events': list(events), 'socket_handlers': len(handlers),
            'engine_state': ['gtn.rules.game_engine_state'],
            'achievement_functions': list(achievement_functions),
            'economy_functions': list(economy_functions),
            'feedback_batches': list(feedback_helpers)}



WIRE_REPLACED_ROOM_TIMING = frozenset({
    'ensure_pending_interaction_watchdog_started', 'ensure_room_timer_worker_started',
})


def batch37_runtime_contract(svc, db, host) -> dict:
    app_source = Path(svc.__file__).read_text(encoding='utf-8')
    timing_module = sys.modules['gtn.application.room_timing']
    assert timing_module is importlib.import_module('gtn.application.room_timing')
    assert callable(timing_module.install_room_timing)
    ports_type = timing_module.RoomTimingPorts
    fields = tuple(ports_type.__dataclass_fields__)
    assert len(fields) == 55, len(fields)
    assert isinstance(timing_module._PORTS, ports_type)
    for field in fields:
        assert callable(getattr(timing_module._PORTS, field)), field
    functions = (
        '_pending_created_at', '_room_is_terminal', '_pending_interaction_watchdog_worker',
        'ensure_pending_interaction_watchdog_started', '_room_current_action_player_disconnected',
        '_pending_player_id', '_room_action_timer_paused', '_clear_room_action_timer',
        '_recover_started_room_action_phase', '_sync_room_action_timer_after_state_change',
        '_ensure_room_action_timer_locked', '_tick_room_action_timer_locked',
        '_add_room_action_timer_bonus', '_room_timer_payload', 'emit_turn_timer_update',
        '_selected_opening_event_names', '_reset_pregame_deadline', '_pause_pregame_deadlines_locked',
        '_clear_pregame_deadline_pause', '_pause_mulligan_deadline_locked',
        '_clear_mulligan_deadline_pause', '_mulligan_force_due_locked', '_draft_timer_total_for_player',
        '_event_sub_choice_timeout_for_player', '_pregame_timeout_for_status', '_add_draft_pick_time_bonus',
        '_pregame_timer_payload', '_watched_pregame_timer_payload', 'emit_pregame_timer_update',
        '_default_event_sub_choice', '_auto_complete_draft_locked', '_auto_select_opening_event_locked',
        '_auto_confirm_opening_reveal_locked', '_event_sub_choice_sequence_issue',
        '_pregame_security_details', '_auto_submit_event_sub_choice_locked',
        '_auto_complete_timed_out_pregame_player_locked', '_room_timer_worker',
        'ensure_room_timer_worker_started',
    )
    for name in functions:
        assert callable(getattr(timing_module, name)), name
        assert getattr(svc, name) is getattr(timing_module, name) or name in WIRE_REPLACED_ROOM_TIMING, name
        assert f'def {name}(' not in app_source, name
    module_source = Path(timing_module.__file__).read_text(encoding='utf-8')
    assert re.search(r'^\s*(?:from|import)\s+(?:app|db)\b', module_source, re.M) is None
    assert re.search(r'^\s*(?:from|import)\s+gtn\.', module_source, re.M) is None
    assert app_source.count('from gtn.application.room_timing import') == 1
    assert app_source.count('_ROOM_TIMING_PORTS = RoomTimingPorts(') == 1
    assert app_source.count('_install_room_timing(_ROOM_TIMING_PORTS)') == 1
    assert callable(svc._b37_set_pending_interaction_watchdog_started)
    assert callable(svc._b37_set_room_timer_worker_started)
    return {'module': 'gtn.application.room_timing', 'functions': len(functions),
            'ports': len(fields), 'app_wrapper': True}


def batch38_runtime_contract(svc, db, tree: Path) -> dict:
    socket_module = sys.modules['gtn.transport.game_action_socket']
    ports = svc._GAME_ACTION_SOCKET_PORTS
    assert isinstance(ports, socket_module.GameActionSocketPorts) and socket_module._PORTS is ports
    assert ports.__dataclass_params__.frozen and len(ports.__dataclass_fields__) == 60
    assert ports._is_ordinary_solo_training() is svc._is_ordinary_solo_training
    assert ports._run_training_prediction() is svc._run_training_prediction
    assert ports.copy_prediction_engine is svc.copy_prediction_engine
    assert ports._solo_action_lock_for_sid() is svc._solo_action_lock_for_sid
    assert ports._solo_action_work_budget() == svc.SOLO_ACTION_WORK_BUDGET
    assert ports._solo_view_perspective() is svc._solo_view_perspective
    events = ('predict_hand', 'play_card', 'response', 'ally_consent_response', 'resolve_choice',
              'v2_ui_response', 'use_trigger',
              'end_turn', 'surrender', 'surrender_consent_response')
    assert tuple(socket_module._EVENT_HANDLERS) == events
    assert socket_module._MEASURED_EVENTS == events[1:]
    handlers = svc.socketio.server.handlers['/']
    assert len(handlers) == 75
    names = tuple(handlers)
    start = names.index(events[0])
    assert names[start:start + len(events)] == events
    for event in events:
        name = 'on_' + event
        handler = getattr(socket_module, name)
        assert socket_module._EVENT_HANDLERS[event] is handler
        assert handlers[event].__name__ == name and inspect.unwrap(handlers[event]) is handler, event
        assert not hasattr(svc, name), name

    account = sys.modules['gtn.storage.user_accounts']
    assert db._user_accounts_storage is account
    deps = db._user_account_dependencies()
    assert isinstance(deps, account.UserAccountDependencies)
    assert deps.__dataclass_params__.frozen and len(deps.__dataclass_fields__) == 27
    functions = (
        'create_user', 'verify_user', 'mark_user_last_seen', 'begin_user_online_session',
        'change_user_password', 'change_username', 'soft_delete_user', 'update_user_skin',
        'find_user_for_admin', 'admin_change_username', 'admin_change_user_password',
        'admin_set_user_ban', 'admin_restore_deleted_user', 'update_active_user_ban',
        'get_user_by_id', 'get_user_by_id_for_session', 'get_user_by_username',
        '_remember_token_hash', '_split_remember_cookie', 'create_remember_token',
        'verify_remember_token', 'revoke_remember_token',
    )
    for name in functions:
        facade, implementation = getattr(db, name), getattr(account, name)
        assert facade.__module__ == 'db' and implementation.__module__ == account.__name__, name
        signature = inspect.signature(implementation)
        first, *remaining = signature.parameters.values()
        assert first.name == 'deps', name
        assert signature.replace(parameters=remaining) == inspect.signature(facade), name

    formal = importlib.import_module('gtn.rules.formal_logic')
    runtime = importlib.import_module('gtn.rules.formal_logic_runtime')
    assert runtime.parse_formula is formal.parse_formula
    for module in (formal, runtime):
        root_name = module.__name__.rsplit('.', 1)[-1]
        assert root_name not in sys.modules and not (tree / (root_name + '.py')).exists(), root_name
        assert Path(module.__file__).resolve().relative_to(tree).as_posix() == module.__name__.replace('.', '/') + '.py'
    return {'game_action_events': list(events), 'measured_events': len(socket_module._MEASURED_EVENTS),
            'socket_ports': len(ports.__dataclass_fields__), 'socket_handlers': len(handlers),
            'account_functions': list(functions), 'account_ports': len(deps.__dataclass_fields__),
            'formal_modules': [formal.__name__, runtime.__name__]}


def batch39_story_contract(tree: Path) -> dict:
    engine = importlib.import_module('gtn.rules.story_engine')
    journal = importlib.import_module('gtn.rules.story_journal')
    errors = importlib.import_module('gtn.rules.story_errors')
    for leaf in (journal, errors):
        assert Path(leaf.__file__).resolve() == tree / (leaf.__name__.replace('.', '/') + '.py')
        assert leaf.__name__.rsplit('.', 1)[-1] not in sys.modules
    assert engine.StoryActionError is errors.StoryActionError
    shared = ('_checkpoint_snapshot', '_extract_deck_log', '_finalize_story_events', '_route_log_entered')
    for name in shared:
        assert getattr(engine, name) is getattr(journal, name), name
    return {'server_leaves': sorted(STORY_JOURNAL_SOURCES), 'journal_bindings': list(shared),
            'same_error_class': True, 'frozen_worker_sources': len(STORY_SOURCE_NAMES),
            'history_deck_projection': BATCH39_HISTORY_PROJECTED}


def batch41_runtime_contract(svc, tree: Path) -> dict:
    locales = importlib.import_module('gtn.content.mod_i18n')
    loader = importlib.import_module('mod_loader')
    validator = importlib.import_module('gtn.content.mod_validation')
    assert Path(locales.__file__).resolve() == tree / BATCH41_LOCALE_SOURCE
    assert Path(validator.__file__).resolve() == tree / 'gtn/content/mod_validation.py'
    assert not (tree / 'mod_i18n.py').exists() and 'mod_i18n' not in sys.modules
    loader_names = ('SUPPORTED_LANGUAGES', 'apply_mod_locales', 'normalize_locale_code')
    validator_names = ('locale_validation_warnings', 'normalize_locales', 'placeholder_mismatches')
    for consumer, names in ((loader, loader_names), (validator, validator_names)):
        for name in names:
            assert getattr(consumer, name) is getattr(locales, name), (consumer.__name__, name)
    assert hashlib.sha256((tree / BATCH41_LOCALE_SOURCE).read_bytes()).hexdigest() == MOD_LOCALE_SHA256
    chat = importlib.import_module('gtn.application.chat_history_runtime')
    assert Path(chat.__file__).resolve() == tree / BATCH41_CHAT_SOURCE
    composition = svc._chat_history
    assert type(composition) is chat.ChatHistoryRuntime
    ports = composition._ports
    assert type(ports) is chat.ChatHistoryPorts and chat.ChatHistoryPorts.__dataclass_params__.frozen
    fields = tuple(chat.ChatHistoryPorts.__dataclass_fields__)
    assert fields == ('lobby_cache', 'lobby_sequence', 'admin_cache', 'admin_sequence',
                      'set_admin_sequence', 'players', 'mention_candidates', 'refresh_legacy_identity',
                      'cache_limit', 'idle_separator_seconds', 'now')
    assert all(callable(getattr(ports, name)) for name in fields)
    pure = ('_chat_entry_signature', '_lobby_chat_scope_key', '_story_lobby_chat_room',
            '_lobby_chat_time_label', '_room_chat_next_id_locked', '_room_chat_visible_player_ids',
            'update_room_chat_message_id_locked', 'room_chat_history_for_sid')
    bound = ('_lobby_chat_cache_locked', '_lobby_chat_next_id_locked', '_lobby_chat_recent_locked',
             '_lobby_chat_history_payload_locked', '_chat_item_ts', 'restore_lobby_chat_item_locked',
             'lobby_chat_would_fold_locked', 'append_lobby_chat_locked', 'update_lobby_chat_message_id_locked',
             'lobby_chat_history_payloads_locked', 'append_admin_game_chat_locked',
             'admin_game_chat_recent_locked', 'append_room_chat_locked')
    for name in pure:
        assert getattr(svc, name) is getattr(chat, name), name
    for name in bound:
        method = getattr(svc, name)
        assert method.__self__ is composition and method.__func__ is getattr(chat.ChatHistoryRuntime, name), name
    assert (svc.CHAT_CACHE_LIMIT, svc.LOBBY_CHAT_VISIBLE_LIMIT, svc.ADMIN_GAME_CHAT_VISIBLE_LIMIT) == (1000, 300, 500)
    assert all(getattr(svc, name).__module__ == svc.__name__ for name in
               ('load_persisted_lobby_chat_cache', 'emit_lobby_chat_history_payloads'))
    return {'locale_source': BATCH41_LOCALE_SOURCE, 'locale_bindings': len(loader_names) + len(validator_names),
            'chat_source': BATCH41_CHAT_SOURCE, 'chat_ports': len(fields),
            'chat_bound_methods': len(bound), 'chat_direct_functions': len(pure),
            'pass_layout_gb611': BATCH41_PASS_FIXED}


def batch42_runtime_contract(svc, tree: Path) -> dict:
    card_locale = importlib.import_module('gtn.content.card_i18n')
    assert Path(card_locale.__file__).resolve() == tree / BATCH42_CARD_LOCALE_SOURCE
    assert not (tree / 'card_i18n.py').exists() and 'card_i18n' not in sys.modules
    bindings = ('apply_card_i18n_defaults', 'card_text', 'event_text')
    for name in bindings:
        assert getattr(svc, name) is getattr(card_locale, name), name
    mod_loadout = importlib.import_module('gtn.application.mod_loadout_runtime')
    assert Path(mod_loadout.__file__).resolve() == tree / BATCH42_MOD_LOADOUT_SOURCE
    runtime = svc._mod_loadout_runtime
    ports = runtime._ports
    assert type(runtime) is mod_loadout.ModLoadoutRuntime and type(ports) is mod_loadout.ModLoadoutPorts
    assert mod_loadout.ModLoadoutPorts.__dataclass_params__.frozen
    fields = tuple(mod_loadout.ModLoadoutPorts.__dataclass_fields__)
    assert len(fields) == 44 and all(callable(getattr(ports, name)) for name in fields)
    assert ports.card_defs() is svc.CARD_DEFS
    assert ports.community_card_sources() is svc.COMMUNITY_CARD_SOURCES
    assert ports.content_disable_cache() is svc._CONTENT_DISABLE_CACHE
    assert ports.content_disable_lock() is svc._CONTENT_DISABLE_CACHE_LOCK
    direct = ('_community_source_hash', '_community_source_uploaded_at', '_community_source_upload_order',
              '_v2_int', '_v2_card_type', '_v2_card_name_from_id', 'has_mod_loadout_payload')
    for name in direct:
        assert getattr(svc, name) is getattr(mod_loadout, name), name
    methods = (
        '_community_request_fields', '_community_upload_order', 'merge_community_mod_to_card_defs',
        'resolve_community_loadout', 'invalidate_content_disable_cache', 'active_content_disables',
        'runtime_disabled_content', 'runtime_disabled_mod_card_ids', 'apply_runtime_content_filter',
        'runtime_card_pool_issue', 'get_enabled_mod_card_type_counts', 'has_required_mod_card_types',
        'ensure_valid_disabled_mods', 'get_allowed_card_ids', 'get_card_mod_sources',
        'entertainment_mod_filenames', 'disabled_entertainment_mod_filenames',
        'hidden_disabled_entertainment_card_ids', 'get_all_mod_shared_card_memberships',
        'register_v2_loadout_cards', 'build_mod_loadout', 'apply_mod_loadout_to_player',
        'resolve_mod_loadout_payload', 'player_mod_preference_payload',
    )
    for name in methods:
        method = getattr(svc, name)
        assert method.__self__ is runtime and method.__func__ is getattr(mod_loadout.ModLoadoutRuntime, name), name
    assert svc.resolve_disabled_mods_payload.__module__ == svc.__name__
    assert svc.validated_match_allowed_card_ids.__module__ == svc.__name__
    return {'card_locale_source': BATCH42_CARD_LOCALE_SOURCE, 'card_locale_bindings': len(bindings) + 1,
            'mod_loadout_source': BATCH42_MOD_LOADOUT_SOURCE, 'mod_loadout_ports': len(fields),
            'mod_loadout_direct_functions': len(direct), 'mod_loadout_bound_methods': len(methods),
            'battle_pass_view': BATCH42_BATTLE_PASS_VIEW_SHA256, 'story_wrapped_hit_style': BATCH42_WRAP_FIXED}


def batch43_runtime_contract(svc, tree: Path) -> dict:
    statuses = importlib.import_module('gtn.rules.official_statuses')
    assert Path(statuses.__file__).resolve() == tree / BATCH43_STATUS_SOURCE
    assert not (tree / 'official_statuses.py').exists() and 'official_statuses' not in sys.modules
    for module_name in ('game_engine', 'gtn.content.mod_validation'):
        assert importlib.import_module(module_name).official_statuses is statuses, module_name
    leaf = importlib.import_module('gtn.application.pending_response_projection')
    projection = svc._pending_response_projection
    assert Path(leaf.__file__).resolve() == tree / BATCH43_PROJECTION_SOURCE
    assert type(projection) is leaf.PendingResponseProjection
    assert leaf.PendingResponseProjection.__dataclass_params__.frozen
    fields = tuple(leaf.PendingResponseProjection.__dataclass_fields__)
    assert fields == ('report_event', 'pending_responder_ids', 'choice_request_payload')
    assert all(callable(getattr(projection, name)) for name in fields)
    direct = ('_response_destroy_target_equipments', '_response_trigger_types_for_card')
    for name in direct:
        assert getattr(svc, name) is getattr(leaf, name), name
    bound = ('build_response_request_payload', 'build_replay_pending_response_requests',
             'enrich_replay_interaction_payload')
    for name in bound:
        method = getattr(svc, name)
        assert method.__self__ is projection and method.__func__ is getattr(type(projection), name), name
    assert svc.emit_pending_response_requests.__module__ == svc.__name__
    return {'official_statuses': BATCH43_STATUS_SOURCE, 'official_status_consumers': 2,
            'pending_projection': BATCH43_PROJECTION_SOURCE, 'projection_ports': len(fields),
            'projection_functions': len(direct), 'projection_methods': len(bound)}


def batch44_runtime_contract(svc, db, tree: Path) -> dict:
    loadout = importlib.import_module('gtn.application.room_match_loadout')
    text = importlib.import_module('gtn.content.text_moderation')
    assert Path(loadout.__file__).resolve() == tree / BATCH44_LOADOUT_SOURCE
    assert Path(text.__file__).resolve() == tree / BATCH44_MODERATION_SOURCE
    assert not (tree / 'moderation.py').exists() and 'moderation' not in sys.modules
    runtime = svc._room_match_loadout_runtime
    assert type(runtime) is loadout.RoomMatchLoadoutRuntime
    assert type(runtime._ports) is loadout.RoomMatchLoadoutPorts
    assert loadout.RoomMatchLoadoutPorts.__dataclass_params__.frozen
    fields = tuple(loadout.RoomMatchLoadoutPorts.__dataclass_fields__)
    assert fields == (
        'player_mod_unlock_state', 'entertainment_mod_filenames', 'casual_shared_mod_profile',
        'players', 'casual_shared_mod_signature', 'normalize_pvp_match_mode', 'mod_draw_match_modes',
        'same_casual_shared_mod_preference', 'player_loadout_hash', 'player_match_mode',
        'pvp_match_mode_parts', 'normalize_disabled_mods', 'official_mod_filenames', 'load_all_mods',
        'resolve_community_loadout', 'build_mod_loadout', 'build_casual_mode_loadout',
        'apply_mod_loadout_to_player', 'deepcopy', 'validated_match_allowed_card_ids',
        'capture_room_match_loadout', 'apply_runtime_content_filter', 'room_match_mode',
        'vanilla_mod_filename', 'runtime_card_pool_issue', 'apply_v2_loadout_to_engine',
    )
    aliased_bindings = {
        'mod_draw_match_modes': svc.MOD_DRAW_MATCH_MODES,
        'official_mod_filenames': svc.mod_unlocks.official_mod_filenames,
        'deepcopy': svc.copy.deepcopy,
        'vanilla_mod_filename': svc.VANILLA_MOD_FILENAME,
    }
    for name in fields:
        getter = getattr(runtime._ports, name)
        binding = aliased_bindings[name] if name in aliased_bindings else getattr(svc, name)
        assert callable(getter) and getter() is binding, name
    methods = ('casual_shared_mod_profile', 'casual_shared_mod_signature', 'same_casual_shared_mod_preference',
               'same_match_mod_preference', 'build_casual_mode_loadout', 'apply_casual_mode_loadout_to_player',
               'player_mod_match_payload', 'capture_room_match_loadout', 'resolve_room_rematch_loadout',
               'casual_room_shared_profile_for_room', '_apply_casual_room_loadout_locked')
    for name in methods:
        method = getattr(svc, name)
        assert method.__self__ is runtime and method.__func__ is getattr(type(runtime), name), name
    for name in ('validated_match_allowed_card_ids', 'player_loadout_hash'):
        assert getattr(svc, name).__module__ == svc.__name__, name
    bindings = ('REPORT_CATEGORIES', 'VALID_MODERATION_ACTIONS', 'VALID_REPORT_ACTIONS',
                'VALID_REPORT_OBJECT_TYPES', 'check_message_risk', 'check_nickname_risk',
                'normalize_message', 'report_category_allowed')
    for name in bindings:
        assert getattr(svc, name) is getattr(text, name), name
    assert db.check_nickname_risk is text.check_nickname_risk
    assets = ('moderation_rules.json', 'moderation_manual.json', 'moderation_t2s.json')
    for attr, asset in zip(('DEFAULT_RULES_PATH', 'DEFAULT_MANUAL_PATH', 'DEFAULT_T2S_PATH'), assets, strict=True):
        assert Path(getattr(text, attr)).resolve() == tree / 'static' / 'data' / asset, attr
    return {'room_loadout': BATCH44_LOADOUT_SOURCE, 'ports': len(fields), 'bound_methods': len(methods),
            'text_moderation': BATCH44_MODERATION_SOURCE, 'moderation_bindings': len(bindings) + 1,
            'moderation_assets': list(assets)}


def batch45_runtime_contract(svc, db, tree: Path) -> dict:
    roles = importlib.import_module('gtn.storage.user_roles')
    assert Path(roles.__file__).resolve() == tree / BATCH45_USER_ROLE_SOURCE
    assert db._user_roles_storage is roles
    deps = db._user_role_dependencies()
    assert type(deps) is roles.UserRoleDependencies and roles.UserRoleDependencies.__dataclass_params__.frozen
    fields = tuple(roles.UserRoleDependencies.__dataclass_fields__)
    assert fields == (
        'get_db_connection', 'find_user_row_by_username_key', 'ensure_builtin_role_for_row',
        'seed_builtin_user_roles', 'title_identity_fields_conn', 'role_row_to_profile',
        'name_style_fallback_color', 'role_defaults', 'normalize_role_color', 'normalize_role_type',
        'sanitize_username', 'normalize_username_key', 'find_user_for_admin', 'utc_now',
        'row_to_user', 'admin_set_user_role',
    )
    assert all(callable(getattr(deps, name)) for name in fields)
    facades = {
        '_role_row_to_profile': '(user_row, role_row, equipped_titles=None, name_style=None)',
        'get_user_role_profile': '(identifier)', 'user_role_can_direct_friend': '(user_row_or_id)',
        'list_user_roles': "(query='', limit=100)", 'admin_set_user_role': '(identifier, role_type)',
        'admin_clear_user_role': '(identifier)',
    }
    for name, legacy in facades.items():
        facade, impl = getattr(db, name), getattr(roles, name)
        assert facade.__module__ == db.__name__ and impl.__module__ == roles.__name__, name
        facade_sig, impl_sig = inspect.signature(facade), inspect.signature(impl)
        assert str(facade_sig) == legacy and next(iter(impl_sig.parameters)) == 'deps', name
        assert tuple(facade_sig.parameters.values()) == tuple(
            param.replace(annotation=inspect.Parameter.empty) for param in tuple(impl_sig.parameters.values())[1:]
        ), name
    loadout = sys.modules['mod_loadout_v2']
    assert Path(loadout.__file__).resolve() == tree / 'mod_loadout_v2.py'
    assert svc.build_v2_loadout is loadout.build_v2_loadout
    assert loadout.LoadoutResult.__module__ == 'mod_loadout_v2'
    return {'user_roles': BATCH45_USER_ROLE_SOURCE, 'ports': len(fields), 'facades': len(facades),
            'retained_loadout': 'mod_loadout_v2.py'}


def batch46_runtime_contract(svc, db, tree: Path) -> dict:
    recall = importlib.import_module('gtn.application.chat_recall_runtime')
    assert Path(recall.__file__).resolve() == tree / BATCH46_CHAT_RECALL_SOURCE
    composition = svc._chat_recall
    assert type(composition) is recall.ChatRecallRuntime
    ports = composition._ports
    assert type(ports) is recall.ChatRecallPorts and recall.ChatRecallPorts.__dataclass_params__.frozen
    fields = tuple(recall.ChatRecallPorts.__dataclass_fields__)
    assert fields == (
        'players', 'rooms', 'current_account_user', 'role_for_account', 'special_account_profile',
        'now', 'recall_window_seconds', 'lock', 'lobby_cache_locked', 'emit', 'story_lobby_room',
        'admin_event', 'message_info', 'recall_message',
    )
    assert all(callable(getattr(ports, name)) for name in fields)
    bound = {
        '_chat_recall_actor': '(sid)', '_chat_recall_message_allowed': '(actor, info)',
        '_room_from_chat_scope': '(room_id)',
        '_mark_room_chat_history_recalled': "(room, message_ids, actor_name='')",
        '_mark_lobby_chat_history_recalled_locked': "(beta_mode, message_ids, actor_name='')",
        '_normalize_chat_recall_actor': '(actor)', 'broadcast_chat_recall': '(actor, groups)',
        'recall_chat_messages_for_actor': '(actor, message_ids)',
    }
    for name, signature in bound.items():
        method = getattr(svc, name)
        assert method.__self__ is composition and method.__func__ is getattr(recall.ChatRecallRuntime, name), name
        bound_sig = inspect.signature(method)
        assert str(bound_sig.replace(parameters=[param.replace(annotation=inspect.Parameter.empty)
                                                for param in bound_sig.parameters.values()],
                                     return_annotation=inspect.Signature.empty)) == signature, name
    identity = importlib.import_module('gtn.storage.social_identity')
    assert Path(identity.__file__).resolve() == tree / BATCH46_SOCIAL_IDENTITY_SOURCE
    assert db._social_identity_storage is identity
    assert 'chat_recall_runtime' not in sys.modules and 'social_identity' not in sys.modules
    facades = {
        '_identity_from_title_map': ('(user_id, titles_by_user)', ()),
        '_public_social_user': ('(row, conn=None, titles_by_user=None, role_by_user=None)', (
            'row_to_admin_user', 'identity_from_title_map', 'title_identity_fields_conn',
            'title_name_style_conn', 'name_style_fallback_color', 'role_row_to_profile', 'get_user_role_profile',
        )),
        '_basic_social_user': ('(row, conn=None, titles_by_user=None)', (
            'row_to_user', 'identity_from_title_map', 'title_identity_fields_conn',
            'title_name_style_conn', 'name_style_fallback_color', 'get_user_role_profile',
        )),
        '_user_row_is_deleted': ('(row) -> bool', ()),
        '_message_sender_profiles_conn': ('(conn, user_ids)', (
            'equipped_titles_by_user_conn', 'title_name_style_conn', 'name_style_fallback_color', 'is_known_role',
        )),
    }
    for name, (legacy, expected_ports) in facades.items():
        facade, impl = getattr(db, name), getattr(identity, name[1:])
        assert facade.__module__ == db.__name__ and impl.__module__ == identity.__name__, name
        facade_sig, impl_sig = inspect.signature(facade), inspect.signature(impl)
        assert str(facade_sig) == legacy, name
        params = tuple(impl_sig.parameters.values())
        arg_count = len(facade_sig.parameters)
        assert tuple(facade_sig.parameters.values()) == tuple(
            param.replace(annotation=inspect.Parameter.empty) for param in params[:arg_count]
        ), name
        assert tuple(param.name for param in params[arg_count:]) == expected_ports, name
        assert all(param.kind is inspect.Parameter.KEYWORD_ONLY and param.annotation is not inspect.Parameter.empty
                   and param.default is inspect.Parameter.empty for param in params[arg_count:]), name
    return {'chat_recall': BATCH46_CHAT_RECALL_SOURCE, 'chat_ports': len(fields), 'chat_methods': len(bound),
            'social_identity': BATCH46_SOCIAL_IDENTITY_SOURCE, 'social_facades': len(facades),
            'social_ports': len({port for _, ports in facades.values() for port in ports})}


def batch47_runtime_contract(svc, tree: Path) -> dict:
    chat = importlib.import_module('gtn.application.chat_input_runtime')
    assert Path(chat.__file__).resolve() == tree / BATCH47_CHAT_INPUT_SOURCE
    assert 'chat_input_runtime' not in sys.modules
    composition = svc._chat_input
    assert type(composition) is chat.ChatInputRuntime
    ports = composition._ports
    assert type(ports) is chat.ChatInputPorts and chat.ChatInputPorts.__dataclass_params__.frozen
    fields = tuple(chat.ChatInputPorts.__dataclass_fields__)
    assert fields == (
        'display_width', 'trim_display_width', 'display_width_limit', 'exempt_names',
        'is_limit_exempt', 'rate_key', 'rate_buckets', 'new_rate_bucket', 'rate_window_seconds',
        'rate_limit', 'db_available', 'get_user_role_profile', 'validate_str', 'normalize_chat_text',
        'check_message_risk', 'normalize_message', 'now', 'violation_lock', 'violation_events',
        'violation_window_seconds', 'violation_max_keys', 'violation_mute_limit',
        'violation_mute_seconds', 'violation_warn_limit', 'set_user_mute', 'admin_event',
    )
    assert all(callable(getattr(ports, name)) for name in fields)
    signatures = {
        'normalize_chat_text': '(raw, exempt=False)', 'is_chat_limit_exempt': '(player)',
        'chat_rate_key': '(sid, player)', 'check_chat_rate_locked': '(sid, player, now)',
        'chat_mute_key': '(sid, player)', '_chat_exempt_from_user_id': '(user_id)',
        '_validate_chat_text_for_sender': '(raw_text, *, exempt=False)',
        'record_chat_violation': "(actor_key, risk_level, *, user_id=None, username='', source='chat')",
    }
    for name, legacy in signatures.items():
        method = getattr(svc, name)
        assert method.__self__ is composition and method.__func__ is getattr(chat.ChatInputRuntime, name), name
        signature = inspect.signature(method)
        assert str(signature.replace(parameters=[param.replace(annotation=inspect.Parameter.empty)
                                                  for param in signature.parameters.values()],
                                       return_annotation=inspect.Signature.empty)) == legacy, name
    return {'chat_input': BATCH47_CHAT_INPUT_SOURCE, 'ports': len(fields), 'bound_methods': len(signatures)}


def batch48_runtime_contract(svc, db, tree: Path) -> dict:
    spectator = importlib.import_module('gtn.application.spectator_projection')
    settings = importlib.import_module('gtn.storage.client_settings')
    assert Path(spectator.__file__).resolve() == tree / BATCH48_SPECTATOR_SOURCE
    assert Path(settings.__file__).resolve() == tree / BATCH48_SETTINGS_SOURCE
    assert 'spectator_projection' not in sys.modules and 'client_settings' not in sys.modules
    assert svc.project_spectator_state is spectator.project_spectator_state
    assert svc.build_spectator_frame is spectator.build_spectator_frame
    assert isinstance(svc._SPECTATOR_FRAME_PORTS, spectator.SpectatorFramePorts)
    assert db._client_settings_storage is settings

    projector = inspect.signature(spectator.project_spectator_state)
    assert str(projector.replace(parameters=[p.replace(annotation=inspect.Parameter.empty)
                                             for p in projector.parameters.values()],
                                 return_annotation=inspect.Signature.empty)) == (
        '(frame, full_players, perspective, *, mode, special_fields, get_teammate=None, get_all_enemies=None)'
    )
    host_signatures = {
        '_build_spectate_frame': '(room)',
        '_project_spectate_frame': '(room, frame, perspective)',
        'build_spectate_state': '(room, perspective=0)',
        'broadcast_spectate_state': '(room, *, action_lock_held=False)',
        'send_spectate_state_to': '(room, sid, *, action_lock_held=False, force_full_log=False, prebuilt_base=None)',
    }
    for name, signature in host_signatures.items():
        host = getattr(svc, name)
        assert host.__module__ == svc.__name__ and str(inspect.signature(host)) == signature, name

    read_ports = ('get_db_connection', 'resolve_closing', 'resolve_json')
    facades = {
        'get_client_settings': ('(user_id)', read_ports),
        'save_client_settings': ('(user_id, settings)', (*read_ports, 'utc_now_dt', 'resolve_utc_iso')),
    }
    for name, (signature, expected_ports) in facades.items():
        facade, impl = getattr(db, name), getattr(settings, name)
        facade_sig, impl_sig = inspect.signature(facade), inspect.signature(impl)
        assert facade.__module__ == db.__name__ and impl.__module__ == settings.__name__, name
        assert str(facade_sig) == signature, name
        public, ports = tuple(impl_sig.parameters.values())[:len(facade_sig.parameters)], tuple(
            impl_sig.parameters.values())[len(facade_sig.parameters):]
        assert tuple(facade_sig.parameters.values()) == tuple(
            param.replace(annotation=inspect.Parameter.empty) for param in public
        ), name
        assert tuple(p.name for p in ports) == expected_ports, name
        assert all(p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty
                   and p.annotation is not inspect.Parameter.empty for p in ports), name
    return {'spectator_projection': BATCH48_SPECTATOR_SOURCE, 'spectator_host_functions': len(host_signatures),
            'client_settings': BATCH48_SETTINGS_SOURCE, 'settings_facades': len(facades), 'settings_ports': 5}


def batch49_runtime_contract(svc, db, tree: Path) -> dict:
    reconnect = importlib.import_module('gtn.application.reconnect_candidates')
    rebuild = importlib.import_module('gtn.storage.match_account_rebuild')
    assert Path(reconnect.__file__).resolve() == tree / BATCH49_RECONNECT_SOURCE
    assert Path(rebuild.__file__).resolve() == tree / BATCH49_REBUILD_SOURCE
    assert 'reconnect_candidates' not in sys.modules and 'match_account_rebuild' not in sys.modules
    assert db._match_account_rebuild_storage is rebuild
    assert db._economy_ops.recorded_match_activity_rejection is rebuild.recorded_match_activity_rejection
    assert db._rank_gr_storage.recorded_match_activity_rejection is rebuild.recorded_match_activity_rejection

    composition = svc._reconnect_candidates
    assert type(composition) is reconnect.ReconnectCandidates
    ports = composition._ports
    assert type(ports) is reconnect.ReconnectCandidatePorts and type(ports).__dataclass_params__.frozen
    fields = tuple(type(ports).__dataclass_fields__)
    assert fields == (
        'rooms', 'players', 'normalize_username_key', 'room_match_key', 'room_can_offer_reconnect',
        'profile_slot_is_reconnectable', 'room_sort_ts', 'find_reconnect_candidate_locked',
    )
    assert all(callable(getattr(ports, name)) for name in fields)
    assert ports.rooms() is svc.rooms and ports.players() is svc.players
    assert ports.find_reconnect_candidate_locked() is svc.find_reconnect_candidate_locked
    search = ("(nickname='', user_id=None, account_player_id='', beta_mode=False, "
              "desired_room_id=None, desired_match_key='')")
    bound = {
        'has_reconnect_candidate_locked': search, 'find_reconnect_candidate_locked': search,
        '_room_can_offer_reconnect': '(room, beta_mode=False)',
        '_profile_slot_is_reconnectable': '(room, profile_sid, profile)', '_room_sort_ts': '(room)',
    }
    for name, signature in bound.items():
        method = getattr(svc, name)
        assert method.__self__ is composition and method.__func__ is getattr(type(composition), name), name
        actual = inspect.signature(method)
        assert str(actual.replace(parameters=[p.replace(annotation=inspect.Parameter.empty)
                                              for p in actual.parameters.values()],
                                  return_annotation=inspect.Signature.empty)) == signature, name

    facades = {
        '_match_side_action_counts_for_stats': ("(summary, mode='')", ()),
        '_match_has_action_counts_for_stats': ('(summary)', ()),
        '_match_winner_user_ids_for_stats': ('(row, summary, player_ids)', ()),
        '_match_player_ids_for_stats': ('(conn, row, user_ids, username_key_to_id=None)', (
            'load_json', 'sanitize_username', 'normalize_username_key', 'find_user_row_by_username_key',
        )),
        'rebuild_user_stats_from_matches': ('()', (
            'connect', 'load_json', 'normalize_username_key', 'get_min_duration_seconds',
            'get_min_actions_per_side', 'has_action_counts', 'side_action_counts', 'resolve_player_ids', 'winner_user_ids',
        )),
        'rebuild_user_play_seconds_from_matches': ('()', ('connect', 'normalize_username_key', 'resolve_player_ids')),
    }
    for name, (legacy, expected_ports) in facades.items():
        facade, impl = getattr(db, name), getattr(rebuild, name)
        assert facade.__module__ == db.__name__ and impl.__module__ == rebuild.__name__, name
        facade_sig = inspect.signature(facade)
        assert str(facade_sig) == legacy, name
        params = tuple(inspect.signature(impl).parameters.values())
        arity = len(facade_sig.parameters)
        assert tuple(facade_sig.parameters.values()) == tuple(
            p.replace(annotation=inspect.Parameter.empty) for p in params[:arity]
        ), name
        assert tuple(p.name for p in params[arity:]) == expected_ports, name
        assert all(p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty
                   and p.annotation is not inspect.Parameter.empty for p in params[arity:]), name
    assert svc.rebuild_user_stats_from_matches is db.rebuild_user_stats_from_matches
    assert svc.rebuild_user_play_seconds_from_matches is db.rebuild_user_play_seconds_from_matches
    return {'reconnect_candidates': BATCH49_RECONNECT_SOURCE, 'reconnect_methods': len(bound),
            'reconnect_ports': len(fields), 'match_account_rebuild': BATCH49_REBUILD_SOURCE,
            'rebuild_facades': len(facades), 'rebuild_ports': len({p for _, names in facades.values() for p in names})}


def batch40_runtime_contract(svc, tree: Path) -> dict:
    engine = importlib.import_module('gtn.rules.story_engine')
    cards = importlib.import_module('gtn.rules.story_cards')
    disconnect = importlib.import_module('gtn.application.room_disconnect')
    for leaf in (cards, disconnect):
        assert Path(leaf.__file__).resolve() == tree / (leaf.__name__.replace('.', '/') + '.py')
        assert leaf.__name__.rsplit('.', 1)[-1] not in sys.modules

    def own_functions(leaf):
        return tuple(name for name, value in vars(leaf).items()
                     if inspect.isfunction(value) and value.__module__ == leaf.__name__)

    card_functions = own_functions(cards)
    assert len(card_functions) == 14 and {'_card_values', '_card_is_upgradable'} <= set(card_functions)
    for name in (*card_functions, '_STORY_SHIELD_EFFECT_TYPES'):
        assert getattr(engine, name) is getattr(cards, name), name
    room_functions = own_functions(disconnect)
    assert len(room_functions) == 14
    for name in room_functions:
        assert getattr(svc, name) is getattr(disconnect, name), name
    responses = importlib.import_module('gtn.application.pending_response_projection')
    assert svc._counter_card_responder_id is disconnect._counter_card_responder_id
    assert disconnect._counter_card_responder_id is responses._counter_card_responder_id
    composition = svc._room_disconnect
    assert type(composition) is disconnect.RoomDisconnect
    assert disconnect.RoomDisconnect.__dataclass_params__.frozen
    ports = tuple(disconnect.RoomDisconnect.__dataclass_fields__)
    assert ports == (
        'wall_now', 'get_player_nickname', 'default_timeout_seconds', 'get_online_player_indices',
        'get_pending_response_responders', 'get_admin_event', 'get_clear_mulligan_pause',
        'get_record_replay_keyframe',
    )
    assert all(callable(getattr(composition, name)) for name in ports)
    bound_names = (
        '_resolve_pending_response_for_disconnect', '_resolve_pending_ally_request_for_disconnect',
        '_resolve_disconnect_blockers', '_apply_pregame_disconnect_timeout_deaths',
        '_force_2v2_disconnect_death',
        '_disconnect_info_timeout', '_room_timed_out_disconnected_teams', '_room_disconnect_state_payload',
    )
    for name in bound_names:
        method = getattr(svc, name)
        assert method.__self__ is composition and method.__func__ is getattr(type(composition), name), name
    return {'story_card_functions': len(card_functions), 'room_functions': len(room_functions),
            'room_bound_methods': len(bound_names), 'room_ports': len(ports),
            'story_client': STORY_CLIENT_SHA256}


def feedback_admin_http_contract(svc, host, db) -> dict:
    forbidden, unauthorized = '权限不足', 'unauthorized'
    feedback = (
        ('/api/feedback/handling/reports', 'handling_reports', ('GET',)),
        ('/api/feedback/handling/reports/<int:report_id>', 'handling_report_detail', ('GET',)),
        ('/api/feedback/handling/reports/<int:report_id>/resolve', 'handling_report_resolve', ('POST',)),
        ('/api/feedback/handling/users', 'handling_users', ('GET',)),
        ('/api/feedback/handling/users/<int:user_id>/ban', 'handling_user_ban', ('POST', 'PATCH')),
        ('/api/feedback/handling/users/<int:user_id>', 'handling_user_detail', ('GET',)),
        ('/api/feedback/handling/currency-risks', 'handling_currency_risks', ('GET',)),
        ('/api/feedback/handling/story-checkpoints', 'handling_story_checkpoints', ('GET',)),
        ('/api/feedback/handling/matches', 'handling_matches', ('GET',)),
        ('/api/feedback/handling/moderation', 'handling_moderation_records', ('GET',)),
        ('/api/feedback/handling/warnings/<int:warning_id>', 'handling_update_warning', ('PATCH', 'DELETE')),
        ('/api/feedback/handling/ip-bans', 'handling_ip_bans', ('GET',)),
        ('/api/feedback/handling/ip-bans', 'handling_set_ip_ban', ('POST',)),
        ('/api/feedback/handling/ip-bans/<path:ip>', 'handling_unban_ip', ('PATCH', 'DELETE')),
        ('/api/feedback/handling/users/<int:user_id>/reputation', 'handling_user_reputation', ('GET',)),
        ('/api/feedback/handling/mutes/<int:user_id>', 'handling_update_mute', ('PATCH', 'DELETE')),
    )
    admin = (
        ('/api/admin/reports', 'admin_reports', ('GET',)),
        ('/api/admin/reputation', 'admin_reputation_get', ('GET',)),
        ('/api/admin/reputation/adjust', 'admin_reputation_adjust', ('POST',)),
        ('/api/admin/reports/<int:report_id>', 'admin_report_detail', ('GET',)),
        ('/api/admin/reports/<int:report_id>/resolve', 'admin_report_resolve', ('POST',)),
        ('/api/admin/users', 'admin_users', ('GET',)),
        ('/api/admin/users/<int:user_id>', 'admin_user_detail', ('GET',)),
        ('/api/admin/draft-stats', 'admin_draft_stats', ('GET',)),
        ('/api/admin/opening-event-stats', 'admin_opening_event_stats', ('GET',)),
        ('/api/admin/average-round-stats', 'admin_average_round_stats', ('GET',)),
        ('/api/admin/draft-stats/rebuild-wins', 'admin_rebuild_draft_win_stats', ('POST',)),
        ('/api/admin/storage/summary', 'admin_storage_summary', ('GET',)),
        ('/api/admin/storage/cleanup-old', 'admin_storage_cleanup_old', ('POST',)),
        ('/api/admin/storage/cleanup-orphans', 'admin_storage_cleanup_orphans', ('POST',)),
        ('/api/admin/storage/vacuum', 'admin_storage_vacuum', ('POST',)),
        ('/api/admin/community-mods/storage', 'admin_community_mod_storage', ('GET',)),
        ('/api/admin/community-mods/storage/delete', 'admin_community_mod_storage_delete', ('POST',)),
        ('/api/admin/community-mods/storage/cleanup-uploads', 'admin_community_mod_cleanup_uploads', ('POST',)),
    )
    rules = list(svc.app.url_map.iter_rules())
    client = svc.app.test_client()
    result = {}
    for key, expected, module_name, status, error in (
            ('feedback', feedback, 'gtn.transport.feedback_handling_http', 403, forbidden),
            ('admin', admin, 'gtn.transport.admin_stats_http', 401, unauthorized)):
        group = [rule for rule in rules if svc.app.view_functions[rule.endpoint].__module__ == module_name]
        assert [(rule.rule, rule.endpoint) for rule in group] == [(path_, endpoint) for path_, endpoint, _ in expected]
        guest = {}
        for rule, (path_, endpoint, methods) in zip(group, expected, strict=True):
            wanted = {'GET': {'GET', 'HEAD', 'OPTIONS'}}.get(methods[0], set(methods) | {'OPTIONS'})
            assert rule.methods == wanted, (path_, rule.methods)
            assert not hasattr(svc, endpoint), endpoint
            for method in methods:
                response = client.open(path_, method=method, base_url=host.URL)
                assert response.status_code == status and response.get_json() == {'success': False, 'error': error}, (
                    method, path_, response.status_code, response.get_json())
                guest[method + ' ' + path_] = status
        result[key + '_rules'] = len(group)
        result[key + '_guest'] = guest
    moderation = sys.modules['gtn.storage.moderation']
    assert db._moderation_storage is moderation
    assert sys.modules['gtn.transport.feedback_handling_http'].FeedbackHandlingHttpPorts
    assert sys.modules['gtn.transport.admin_stats_http'].AdminStatsHttpPorts
    return result


def minigame_api_http_contract(svc, host) -> dict:
    login = {'success': False, 'error': '请先登录'}
    expected = (
        ('/api/minigame/suika/state', 'api_minigame_suika_state', ('GET',), 401, login),
        ('/api/minigame/history', 'api_minigame_history', ('GET',), 401, login),
        ('/api/minigame/heartbeat', 'api_minigame_heartbeat', ('POST',), 200,
         {'success': True, 'active': False, 'remaining_seconds': None}),
        ('/api/minigame/exit', 'api_minigame_exit', ('POST',), 200, {'success': True, 'settled': False}),
        ('/api/minigame/suika/sync', 'api_minigame_suika_sync', ('POST',), 401, login),
        ('/api/minigame/suika/restart', 'api_minigame_suika_restart', ('POST',), 401, login),
        ('/api/minigame/suika/leaderboard', 'api_minigame_suika_leaderboard', ('GET',), 401, login),
        ('/api/minigame/2048/state', 'api_minigame_2048_state', ('GET',), 401, login),
        ('/api/minigame/2048/sync', 'api_minigame_2048_sync', ('POST',), 401, login),
        ('/api/minigame/2048/restart', 'api_minigame_2048_restart', ('POST',), 401, login),
        ('/api/minigame/prefs', 'api_minigame_prefs', ('GET', 'POST'), 401, login),
        ('/api/minigame/2048/prefs', 'api_minigame_2048_prefs', ('GET', 'POST'), 401, login),
        ('/api/minigame/2048/leaderboard', 'api_minigame_2048_leaderboard', ('GET',), 401, login),
    )
    rules = [rule for rule in svc.app.url_map.iter_rules()
             if svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.minigame_http'
             and rule.rule.startswith('/api/minigame/')]
    assert [(rule.rule, rule.endpoint) for rule in rules] == [(path_, endpoint) for path_, endpoint, *_ in expected]
    client, guest = svc.app.test_client(), {}
    for rule, (path_, endpoint, methods, status, payload) in zip(rules, expected, strict=True):
        wanted = set(methods) | {'OPTIONS'}
        if 'GET' in wanted:
            wanted.add('HEAD')
        assert rule.methods == wanted, (path_, rule.methods)
        assert not hasattr(svc, endpoint), endpoint
        for method in methods:
            response = client.open(path_, method=method, json={} if method == 'POST' else None,
                                   base_url=host.URL)
            assert response.status_code == status and response.get_json() == payload, (
                method, path_, response.status_code, response.get_json())
            guest[method + ' ' + path_] = status
    return {'rules': len(rules), 'guest': guest}


def title_http_contract(svc, host) -> dict:
    login, forbidden = '请先登录账号', '权限不足'
    expected = (
        ('/api/titles/equip', 'api_titles_equip', ('POST',), 401, login),
        ('/api/titles/name-style', 'api_titles_name_style', ('POST',), 401, login),
        ('/api/title-editor/workspace', 'api_title_editor_workspace', ('GET',), 403, forbidden),
        ('/api/title-editor/preview', 'api_title_editor_preview', ('POST',), 403, forbidden),
        ('/api/title-editor/draft', 'api_title_editor_draft', ('POST', 'DELETE'), 403, forbidden),
        ('/api/title-editor/publish', 'api_title_editor_publish', ('POST',), 403, '仅管理员可以发布'),
        ('/api/title-editor/rollback', 'api_title_editor_rollback', ('POST',), 403, '仅管理员可以回退'),
        ('/api/title-shop', 'api_title_shop', ('GET',), 401, login),
        ('/api/title-shop/refresh', 'api_title_shop_refresh', ('POST',), 401, login),
        ('/api/title-shop/lock', 'api_title_shop_lock', ('POST',), 401, login),
        ('/api/title-shop/purchase', 'api_title_shop_purchase', ('POST',), 401, login),
    )
    rules = list(svc.app.url_map.iter_rules())
    group = [r for r in rules if r.rule == '/api/title-shop'
             or r.rule.startswith(('/api/titles/', '/api/title-editor/', '/api/title-shop/'))]
    assert [(r.rule, r.endpoint) for r in group] == [(p, e) for p, e, *_ in expected]
    first, shop = rules.index(group[0]), rules.index(group[7])
    assert rules[first:first + 7] == group[:7] and rules[shop:shop + 4] == group[7:]
    assert [r.endpoint for r in (rules[first - 1], rules[first + 7], rules[shop - 1], rules[shop + 4])] == [
        'api_achievements', 'api_community_feed', 'api_community_ops_changelog_draft_action', 'api_card_skin_shop',
    ]
    guest = {}
    client = svc.app.test_client()
    for rule, (path, endpoint, methods, status, error) in zip(group, expected, strict=True):
        assert rule.methods == set(methods) | ({'HEAD'} if 'GET' in methods else set()) | {'OPTIONS'}
        assert svc.app.view_functions[endpoint].__module__ == 'gtn.transport.title_http'
        assert not hasattr(svc, endpoint), endpoint
        for method in methods:
            response = client.open(path, method=method, base_url=host.URL)
            assert response.status_code == status and response.get_json() == {'success': False, 'error': error}, (
                path, method, response.status_code, response.get_json())
            guest[method + ' ' + path] = status
    return {'rules': len(group), 'guest': guest}


def worker(tree: Path, enabled: bool) -> None:
    # This subprocess cannot access network, persistent DBs, app-spawned child
    # processes or writes outside its temp directory; its tree is read-only.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree / 'tests/compat/host'))
    import compare as host
    base = Path.cwd().resolve()
    host.configure(base, enabled)
    host.install_audit(base)
    if enabled:
        os.environ['GTN_CASUAL_1V1_LOG_ADAPTER'] = '1'
    sys.path.insert(0, str(tree))
    with redirect_stdout(sys.stderr):
        import app as svc
        import db

        assert Path(svc.__file__).resolve() == tree / 'app.py'
        assert svc.DB_AVAILABLE and Path(db.DB_PATH).resolve().is_relative_to(base)
        coop_engine_name = COOP_RULE_LEAVES['story_coop_engine.py']
        assert coop_engine_name not in sys.modules, 'cooperative orchestration ceased to be lazy'
        importlib.import_module(coop_engine_name)  # provenance only; runtime call remains lazy
        assert bool(svc._CASUAL_1V1_LOG_SLICE) == enabled
        achievement_flags = importlib.import_module('gtn.application.achievement_flags')
        assert svc._build_live_achievement_flags is achievement_flags.build_live_achievement_flags
        assert svc._build_match_achievement_flags is achievement_flags.build_match_achievement_flags
        assert svc._achievement_duel_double_resources is achievement_flags.achievement_duel_double_resources
        assert svc.LIVE_ACHIEVEMENT_FLAGS is achievement_flags.LIVE_ACHIEVEMENT_FLAGS
        from gtn.transport.log_delivery import slice_state_log_for_recipient
        assert svc._slice_state_log_for_recipient is slice_state_log_for_recipient
        if enabled:
            assert svc._CASUAL_1V1_LOG_SLICE is slice_state_log_for_recipient
        http, _ = host.http_routes(svc, enabled)
        wire, _ = host.wire(svc)
        importlib.import_module(LEISURE_LEAVES['leisure_sessions.py'])  # storage helper remains lazy in the host
        charset = importlib.import_module(FONT_LEAVES['common_zh_chars.py'])  # offline font CLI only
        risk_name = HOST_SERVICE_LEAVES['currency_risk.py']
        assert risk_name not in sys.modules, 'read-only staff risk helper was eagerly loaded'
        importlib.import_module(risk_name)  # manual provenance check; startup stays lazy
        history = importlib.import_module(RANK_STORY_LEAVES['story_history.py'])
        for name in ('gtn.storage.rank_cards', 'gtn.storage.rank_settlement',
                     THORN_DEW_STORY_LEAVES['story_score.py']):
            importlib.import_module(name)  # verify provenance even if entrypoint loads lazily
        for name in (*ROOT_LEAF_MOVES.values(), *BATCH34_SLICE_MODULES):
            importlib.import_module(name)  # batch34 module provenance
        receipt = {}
        for name in ('gtn', 'mod_spec_v2', 'gtn.application.community_ops', 'gtn.application.maintenance_notice',
                     'gtn.application.draft_projection',
                     'gtn.application.match_launch', 'gtn.application.match_mode', 'gtn.application.rematch',
                     'gtn.application.replay_capture', 'gtn.application.room', 'gtn.application.seat_refill',
                     'gtn.application.team_profiles',
                     'gtn.rules.atomic_catalog', 'gtn.rules.attack_damage', 'gtn.rules.battle_log',
                     'gtn.rules.counter_resolution', 'gtn.rules.damage_log',
                     'gtn.rules.draft_options',
                     'gtn.rules.card_declarations', 'gtn.rules.declared_card_effects',
                     'gtn.rules.pending_card_effects', 'gtn.rules.runtime_inputs', 'gtn.rules.status_projection',
                     'gtn.rules.player_projection', 'gtn.rules.turn_end', 'gtn.rules.turn_start',
                     'gtn.storage.keybindings', *MATCH_LEAVES.values(),
                     *COSMETIC_LEAVES.values(), 'gtn.storage.cosmetics.face_styles', 'gtn.storage.shop_payments',
                     'gtn.transport.cosmetics_http',
                     *LEISURE_LEAVES.values(), *FEEDBACK_LEAVES.values(),
                     'gtn.application.feedback', 'gtn.transport.leisure_ticket_http',
                     *FONT_LEAVES.values(), 'gtn.transport.public_feedback_http',
                     *HOST_SERVICE_LEAVES.values(), 'gtn.transport.feedback_pages_http',
                     *RANK_STORY_LEAVES.values(), 'gtn.storage.chat_messages', 'gtn.transport.afdian_http',
                     *STORY_LEAVES.values(), 'gtn.application.story', 'gtn.storage.direct_messages',
                     'gtn.transport.legacy_feedback_http', *COOP_LEAVES.values(),
                     'gtn.storage.legacy_feedback', 'gtn.transport.social_http',
                     *COOP_RULE_LEAVES.values(), 'gtn.storage.match_projection', 'gtn.transport.replay_http',
                     *REPLAY_STORAGE_LEAVES.values(), 'gtn.storage.replay_timeline',
                     'gtn.storage.story_coop', 'gtn.transport.admin_console_http', 'gtn.application.admin_status',
                     *R2_MOD_LEAVES.values(), 'gtn.application.admin_commands',
                     *ECONOMY_LEAVES.values(), 'gtn.storage.rank_cards', 'gtn.storage.rank_settlement',
                     'gtn.transport.rank_http', *SECURITY_LEAVES.values(), 'gtn.storage.leaderboard',
                     'gtn.transport.leaderboard_http', 'gtn.transport.keybindings_http',
                     'gtn.application.admin_jobs', 'gtn.application.battle_pass',
                     *AI_HOST_LEAVES.values(), 'gtn.transport.battle_pass_http', 'gtn.storage.title_shop',
                     STORY_LOCAL_MODULE, 'gtn.transport.title_http', 'gtn.storage.title_editor',
                     'gtn.application.admin_community', 'gtn.storage.story_checkpoints',
                     'gtn.application.admin_replay', 'gtn.storage.friendships',
                     *THORN_DEW_STORY_LEAVES.values(), 'gtn.transport.thorn_dew_http', 'gtn.storage.thorn_dew_checkin',
                     'gtn.content.story', *STORY_CONTENT_MODULES, 'gtn.transport.story_http', 'gtn.storage.story_progress',
                     *STORY_RULE_MODULES, 'gtn.storage.story_runs', SOLO_STORY_APPLICATION,
                     *ACCOUNT_PROGRESSION_MODULES, *FEEDBACK_ADMIN_MODULES, *ACCOUNT_INTEGRITY_MODULES,
                      *AUTH_MODULES, *SITE_SHELL_MODULES, *CONTENT_ADMIN_MODULES, *DECKS_STORY_COOP_MODULES,
                      *BATCH34_SLICE_MODULES, *ROOT_LEAF_MOVES.values(),
                     'gtn.transport.community_http', 'gtn.transport.latency_pong', 'gtn.transport.minigame_http',
                     'gtn.transport.http_timing', 'gtn.transport.log_delivery', 'gtn.transport.socket_packet',
                     *('gtn.minigames.' + Path(root).stem for root in sorted(MINIGAME_ROOT))):
            module_path = tree.joinpath(*name.split('.'))
            path = (module_path / '__init__.py' if name in {'gtn', 'gtn.application.feedback', 'gtn.application.story', 'gtn.content.story'}
                    else module_path.with_suffix('.py'))
            assert path.is_file(), name
            assert (name in sys.modules) == (enabled or name != 'gtn.transport.http_timing')
            if name in sys.modules:
                assert Path(sys.modules[name].__file__).resolve() == path, name
            receipt[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        client = svc.app.test_client()
        community = [rule for rule in svc.app.url_map.iter_rules()
                     if rule.rule in ('/community-ops', '/api/changelog') or rule.rule.startswith('/api/community/')]
        assert len(community) == 14 and all(svc.app.view_functions[rule.endpoint].__module__ ==
                                            'gtn.transport.community_http' for rule in community)
        leaf = sys.modules['gtn.application.community_ops']
        community_http = sys.modules['gtn.transport.community_http']
        assert svc.CommunityOpsError is community_http.CommunityOpsError is leaf.CommunityOpsError
        assert leaf.db is db
        assert svc.GameRoom is sys.modules['gtn.application.room'].GameRoom
        admin_catalog = sys.modules['gtn.application.admin_commands']
        for attr in ('ADMIN_COMMAND_TREE', 'render_admin_help', '_translate_structured_admin_command',
                     'redact_admin_command_line', 'admin_console_command_runs_in_background'):
            assert getattr(svc, attr) is getattr(admin_catalog, attr), attr
        r2_mods = sys.modules[R2_MOD_LEAVES['r2_mods.py']]
        assert 'r2_mods' not in sys.modules
        for attr in ('R2ConfigError', 'get_community_index', 'load_community_mod', 'create_presigned_mod_upload'):
            assert getattr(svc, attr) is getattr(r2_mods, attr), attr
        assert svc.GameEngine2v2.__module__ == 'game_engine_2v2'
        assert Path(sys.modules['game_engine_2v2'].__file__).resolve() == tree / 'game_engine_2v2.py'
        for root, name in MATCH_LEAVES.items():
            assert getattr(svc, Path(root).stem) is sys.modules[name], name
        for name in COSMETIC_LEAVES.values():
            if name.startswith('gtn.storage.cosmetics.'):
                assert getattr(svc, name.rsplit('.', 1)[1]) is sys.modules[name] and sys.modules[name].db is db
        assert svc.parse_title_style is db.parse_title_style is sys.modules['gtn.content.title_styles'].parse_title_style
        assert db.TITLE_SHOP_CATALOG is sys.modules['gtn.content.title_shop_catalog'].TITLE_SHOP_CATALOG
        cosmetics = cosmetic_http_contract(svc, db, host)
        for name in (*LEISURE_LEAVES.values(), *FEEDBACK_LEAVES.values()):
            leaf_name = name.rsplit('.', 1)[1]
            if leaf_name != 'leisure_sessions':
                assert getattr(svc, leaf_name) is sys.modules[name], name
        leisure_ticket = leisure_ticket_http_contract(svc, host)
        public_feedback = public_feedback_http_contract(svc, host)
        feedback_pages = feedback_pages_http_contract(svc, host)
        sponsor = sponsor_http_contract(svc, host)
        legacy_feedback = legacy_feedback_http_contract(svc, db, host)
        social = social_http_contract(svc, db, host)
        replay_http = replay_http_contract(svc, host)
        admin_console_http = admin_console_http_contract(svc, host)
        rank_http = rank_http_contract(svc, host)
        leaderboard_keybindings = leaderboard_keybindings_http_contract(svc, host)
        thorn_dew_http = thorn_dew_http_contract(svc, host)
        battle_pass_http = battle_pass_http_contract(svc, host)
        account_progression_http = account_progression_http_contract(svc, host)
        account_integrity_http = account_integrity_http_contract(svc, host)
        card_skins_http = card_skins_http_contract(svc, host)
        auth_http = auth_http_contract(svc, host)
        site_shell_http = site_shell_http_contract(svc, host)
        assert db._card_shop_storage is sys.modules['gtn.storage.card_shop']
        assert db._titles_storage is sys.modules['gtn.storage.titles']
        content_admin_http = content_admin_http_contract(svc, host, db)
        decks_story_coop_http = decks_story_coop_http_contract(svc, host)
        batch34_slices = batch34_slices_contract(svc, db, host)
        batch35_runtime = batch35_runtime_contract(svc, db, host)
        batch36_runtime = batch36_runtime_contract(svc, db, host)
        batch37_runtime = batch37_runtime_contract(svc, db, host)
        batch38_runtime = batch38_runtime_contract(svc, db, tree)
        batch39_story = batch39_story_contract(tree)
        batch40_runtime = batch40_runtime_contract(svc, tree)
        batch41_runtime = batch41_runtime_contract(svc, tree)
        batch42_runtime = batch42_runtime_contract(svc, tree)
        batch43_runtime = batch43_runtime_contract(svc, tree)
        batch44_runtime = batch44_runtime_contract(svc, db, tree)
        batch45_runtime = batch45_runtime_contract(svc, db, tree)
        batch46_runtime = batch46_runtime_contract(svc, db, tree)
        batch47_runtime = batch47_runtime_contract(svc, tree)
        batch48_runtime = batch48_runtime_contract(svc, db, tree)
        batch49_runtime = batch49_runtime_contract(svc, db, tree)
        feedback_admin_http = feedback_admin_http_contract(svc, host, db)
        minigame_api_http = minigame_api_http_contract(svc, host)
        title_http = title_http_contract(svc, host)
        assert 'story_local' not in sys.modules and svc.story_local is sys.modules[STORY_LOCAL_MODULE]
        assert svc.story_local.story_verify is sys.modules[THORN_DEW_STORY_LEAVES['story_verify.py']]
        assert Path(svc.story_local._mode_file_path()) == base / 'data' / 'story-mode'
        story_boundary = story_boundary_http_contract(svc, host)
        retired_coop = retired_story_coop_http_contract(svc, db, host)
        story_content = sys.modules['gtn.content.story.story_content']
        model = sys.modules['gtn.content.story.story_content_model']
        assert svc.story_content_payload is story_content.story_content_payload
        assert svc.STORY_CHARACTERS is story_content.STORY_CHARACTERS
        story_engine, story_mode = (sys.modules[name] for name in STORY_RULE_MODULES)
        assert all(Path(name).stem not in sys.modules for name in STORY_RULE_ROOTS)
        assert svc.StoryActionError is story_engine.StoryActionError
        assert svc.apply_story_action is story_engine.apply_story_action
        assert svc.story_local.story_mode is story_mode
        assert story_mode.STORY_CONTENT_FINGERPRINT == model.STORY_CONTENT_FINGERPRINT
        bridge = sys.modules[AI_HOST_LEAVES['ai_local_bridge.py']]
        capture = sys.modules[AI_HOST_LEAVES['ai_training_capture.py']]
        assert svc.get_local_ai_worker is bridge.get_local_ai_worker and svc.LocalAiBridgeError is bridge.LocalAiBridgeError
        assert svc.room_capture_summary is capture.room_capture_summary
        assert db._title_shop_storage is sys.modules['gtn.storage.title_shop']
        admin_community = sys.modules['gtn.application.admin_community']
        assert svc.execute_admin_community_command is admin_community.execute_admin_community_command
        assert db._story_checkpoints is sys.modules['gtn.storage.story_checkpoints']
        assert db.STORY_LOCAL_RUN_COLUMNS is db._story_checkpoints.STORY_LOCAL_RUN_COLUMNS
        admin_replay = sys.modules['gtn.application.admin_replay']
        assert svc.execute_admin_replay_command is admin_replay.execute_admin_replay_command
        assert db._friendships is sys.modules['gtn.storage.friendships']
        assert db._thorn_dew_checkin is sys.modules['gtn.storage.thorn_dew_checkin']
        assert db._story_progress_storage is sys.modules['gtn.storage.story_progress']
        assert db._story_runs_storage is sys.modules['gtn.storage.story_runs']
        assert SUBSET_FONT_CLI.removesuffix('.py').replace('/', '.') not in sys.modules
        guard = sys.modules[SECURITY_LEAVES['security.py']]
        assert svc.rate_limiter is guard.rate_limiter and svc.validate_str is guard.validate_str
        assert db._leaderboard_storage is sys.modules['gtn.storage.leaderboard']
        assert 'battle_pass' not in sys.modules
        assert svc.battle_pass is sys.modules['gtn.application.battle_pass']
        integrity = sys.modules[ECONOMY_LEAVES['account_integrity.py']]
        economy = sys.modules[ECONOMY_LEAVES['pvp_economy.py']]
        assert svc.account_integrity is economy.integrity is integrity
        assert integrity.db is economy.db is db
        assert sys.modules[HOST_SERVICE_LEAVES['mod_unlocks.py']].pvp_economy is economy
        assert sys.modules[FEEDBACK_LEAVES['public_feedback.py']].account_integrity is integrity
        replay_store = host.load_replay_module(tree)
        assert replay_store is sys.modules[REPLAY_STORAGE_LEAVES['replay_core.py']]
        assert replay_store.db_module is db and svc.list_replays is replay_store.list_replays
        replay_timeline = sys.modules['gtn.storage.replay_timeline']
        assert replay_store._build_timeline_index is replay_timeline.build_index
        assert replay_store._merge_replay_frame_state is replay_timeline.merge_frame_state
        assert db.StoryCoopDataError.__module__ == 'db'
        coop_schema = sys.modules[COOP_RULE_LEAVES['story_coop.py']]
        coop_combat = sys.modules[COOP_RULE_LEAVES['story_coop_combat.py']]
        assert not hasattr(svc, 'apply_coop_combat_command')
        assert coop_combat.validate_story_state_v10 is coop_schema.validate_story_state_v10
        assert all(Path(root_name).stem not in sys.modules for root_name in COOP_RULE_LEAVES)
        assert db._match_projection is sys.modules['gtn.storage.match_projection']
        assert db._match_records is sys.modules['gtn.storage.match_records']
        match_outcome = importlib.import_module('gtn.application.match_outcome')
        assert Path(match_outcome.__file__).resolve() == tree / 'gtn/application/match_outcome.py'
        assert svc.collect_match_participants is match_outcome.collect_match_participants
        assert svc.resolve_match_outcome is match_outcome.resolve_match_outcome
        match_eligibility = importlib.import_module('gtn.application.match_eligibility')
        assert Path(match_eligibility.__file__).resolve() == tree / 'gtn/application/match_eligibility.py'
        assert svc._match_eligibility is match_eligibility
        assert svc.room_valid_actions_by_side is match_eligibility.room_valid_actions_by_side
        match_results = importlib.import_module('gtn.application.match_results')
        assert Path(match_results.__file__).resolve() == tree / 'gtn/application/match_results.py'
        assert svc.persist_match_settlement is match_results.persist_match_settlement
        match_summary = importlib.import_module('gtn.application.match_summary')
        assert Path(match_summary.__file__).resolve() == tree / 'gtn/application/match_summary.py'
        assert svc.build_match_record is match_summary.build_match_record
        assert svc.collect_opening_event_ids is match_summary.collect_opening_event_ids
        match_records_path = tree / MATCH_RECORDS_SOURCE
        assert Path(db._match_records.__file__).resolve() == match_records_path
        assert svc.save_match_summary is db.save_match_summary
        assert str(inspect.signature(db.save_match_summary)) == '(summary)'
        assert str(inspect.signature(db._backfill_match_participants_conn)) == '(conn)'
        receipt['gtn.storage.match_records'] = hashlib.sha256(match_records_path.read_bytes()).hexdigest()
        catalog = sys.modules['gtn.content.achievement_catalog']
        catalog_path = tree / ACHIEVEMENT_CATALOG_SOURCE
        assert Path(catalog.__file__).resolve() == catalog_path
        assert db.ACHIEVEMENT_DEFS is catalog.ACHIEVEMENT_DEFS
        assert db.ACHIEVEMENT_DEF_MAP is catalog.ACHIEVEMENT_DEF_MAP
        assert db.ACHIEVEMENT_DEF_MAP['first_win']['name_i18n']['fr']
        receipt['gtn.content.achievement_catalog'] = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
        receipt[ACHIEVEMENT_LOCALES_SOURCE] = hashlib.sha256(
            gzip.decompress((tree / ACHIEVEMENT_LOCALES_SOURCE).read_bytes())
        ).hexdigest()
        coop_content = sys.modules[COOP_LEAVES['story_coop_content.py']]
        coop_live = sys.modules[COOP_LEAVES['story_coop_live.py']]
        assert coop_content.COOP_STORY_CONTENT is coop_live.COOP_STORY_CONTENT
        assert coop_content.CoopStoryContentError is coop_live.CoopStoryContentError
        assert coop_live.CoopCombatError is coop_combat.CoopCombatError
        assert not hasattr(svc, 'apply_coop_journey_command')
        assert db._legacy_feedback is sys.modules['gtn.storage.legacy_feedback']
        assert svc.rank_system is db._rank is sys.modules[RANK_STORY_LEAVES['rank_system.py']]
        assert db._chat_messages is sys.modules['gtn.storage.chat_messages']
        assert db._direct_messages is sys.modules['gtn.storage.direct_messages']
        assert db._dm_unread_count_conn is db._direct_messages._dm_unread_count_conn
        assert db._row_to_chat_message is db._chat_messages._row_to_chat_message
        assert sys.modules[RANK_STORY_LEAVES['story_history.py']] is history
        for short in ('afdian_service', 'mod_unlocks'):
            leaf_module = sys.modules[HOST_SERVICE_LEAVES[short + '.py']]
            assert getattr(svc, short) is leaf_module and leaf_module.db is db
        fonts = sys.modules[FONT_LEAVES['font_subsets.py']]
        assert svc.ensure_community_font_subset is fonts.ensure_community_font_subset
        assert Path(fonts.PROJECT_DIR) == tree
        font_dir = tree / 'static/fonts'
        assert Path(fonts.FONTS_DIR) == font_dir and Path(fonts.COMMUNITY_FONT_DIR) == font_dir / 'community'
        assert Path(fonts.BASE_REGULAR_TTF) == font_dir / 'Kreadon-Regular.ttf'
        assert Path(fonts.BASE_REGULAR_SUBSET) == font_dir / 'Kreadon-Regular.subset.woff2'
        assert fonts.COMMUNITY_FONT_URL_PREFIX == '/fonts/community'
        assert len(charset.get_common_zh_chars()) == 3755
        changelog = client.get('/api/changelog', base_url=host.URL)
        assert changelog.status_code == 200
        assert changelog.headers['Cache-Control'] == 'private, no-store, max-age=0'
        assert changelog.headers['Pragma'] == 'no-cache'
        changelog_archive = tree / 'docs/OLD_CHANGELOGS.txt'
        changelog_version = hashlib.sha256(changelog_archive.read_bytes()).hexdigest()[:20]
        changelog_payload = changelog.get_json()
        assert changelog.headers['X-GTN-Changelog-Version'] == changelog_payload['version'] == changelog_version
        assert changelog_payload['items']
        assert not set(Path(root).stem for root in REMOVED_ROOT).intersection(sys.modules)
        assert not any(name.partition('.')[0] in LEGACY_PACKAGE_DIRS for name in sys.modules)
        minigame_routes = {
            '/minigame': 'minigame_hub_page', '/minigame/2048': 'minigame_2048_page',
            '/minigame/suika': 'minigame_suika_page', '/minigame/suika/sw.js': 'minigame_suika_service_worker',
            '/minigame/2048/sw.js': 'minigame_2048_service_worker',
        }
        minigame = [rule for rule in svc.app.url_map.iter_rules() if rule.rule in minigame_routes]
        assert len(minigame) == 5 and {rule.rule: rule.endpoint for rule in minigame} == minigame_routes
        for rule in minigame:
            assert rule.methods == {'GET', 'HEAD', 'OPTIONS'}
            assert svc.app.view_functions[rule.endpoint].__module__ == 'gtn.transport.minigame_http'
            assert not hasattr(svc, rule.endpoint), rule.endpoint
        minigame_scripts = {}
        for kind in ('2048', 'suika'):
            scope = f'/minigame/{kind}'
            script = client.get(scope + '/sw.js', base_url=host.URL)
            assert script.status_code == 200 and script.mimetype == 'application/javascript'
            assert script.headers['Service-Worker-Allowed'] == scope
            assert script.headers['Cache-Control'] == 'no-cache'
            assert script.get_data() == (tree / 'static' / ('minigame-' + kind) / 'sw.js').read_bytes()
            minigame_scripts[scope] = hashlib.sha256(script.get_data()).hexdigest()
        static = client.get('/static/js/maintenance-banner.js', base_url=host.URL)
        assert static.status_code == 200
        assert static.get_data() == (tree / 'static/js/maintenance-banner.js').read_bytes()
        story_style_response = client.get('/' + BATCH42_WRAP_STYLE, base_url=host.URL)
        assert story_style_response.status_code == 200
        assert hashlib.sha256(story_style_response.get_data()).hexdigest() == STORY_STYLE_SHA256
        result = {'http': http, 'wire': wire, 'modules': receipt, 'community_routes': len(community),
                  'cosmetic_routes': cosmetics, 'leisure_ticket_routes': leisure_ticket,
                  'public_feedback': public_feedback, 'feedback_pages': feedback_pages,
                  'sponsor': sponsor, 'legacy_feedback': legacy_feedback, 'social': social, 'replay_http': replay_http,
                  'admin_console_http': admin_console_http, 'rank_http': rank_http,
                  'leaderboard_keybindings': leaderboard_keybindings, 'battle_pass_http': battle_pass_http,
                  'account_progression_http': account_progression_http,
                  'account_integrity_http': account_integrity_http,
                  'card_skins_http': card_skins_http, 'auth_http': auth_http,
                  'site_shell_http': site_shell_http,
                  'content_admin_http': content_admin_http,
                  'decks_story_coop_http': decks_story_coop_http,
                  'batch34_slices': batch34_slices,
                  'batch35_runtime': batch35_runtime,
                  'batch36_runtime': batch36_runtime,
                  'batch37_runtime': batch37_runtime,
                  'batch38_runtime': batch38_runtime,
                  'batch39_story': batch39_story,
                  'batch40_runtime': batch40_runtime,
                  'batch41_runtime': batch41_runtime,
                  'batch42_runtime': batch42_runtime,
                  'batch43_runtime': batch43_runtime,
                  'batch44_runtime': batch44_runtime,
                  'batch45_runtime': batch45_runtime,
                  'batch46_runtime': batch46_runtime,
                  'batch47_runtime': batch47_runtime,
                  'batch48_runtime': batch48_runtime,
                  'batch49_runtime': batch49_runtime,
                  'feedback_admin_http': feedback_admin_http,
                  'minigame_api_http': minigame_api_http,
                  'thorn_dew_http': thorn_dew_http,
                  'title_http': title_http, 'story_boundary': story_boundary, 'retired_story_coop': retired_coop,
                  'story_local_guest': story_boundary['guest']['api_story_local_start'],
                  'minigame_routes': len(minigame), 'minigame_scripts': minigame_scripts,
                  'banner_sha256': hashlib.sha256(static.get_data()).hexdigest()}
    print(json.dumps(result, sort_keys=True), file=sys.__stdout__, flush=True)


def smoke(tree: Path, enabled: bool) -> dict:
    # Run the probe code from the materialized image, not the candidate worktree.
    script = tree / 'tests/compat/release-tree/check.py'
    with tempfile.TemporaryDirectory(prefix='gtn-image-host-') as temp:
        done = subprocess.run((sys.executable, '-B', '-I', '-X', 'utf8', str(script), '--worker', str(int(enabled))),
                              cwd=temp, env=clean_environment(), capture_output=True, timeout=150, check=False)
    if done.returncode:
        diagnostic = done.stderr[-12000:].decode('utf-8', errors='replace')
        raise RuntimeError(f'release image host enabled={enabled}, exit {done.returncode}\n{diagnostic}')
    return json.loads(done.stdout)


def offline_smoke(tree: Path) -> dict[str, int]:
    tests = (('gate-scheduler', 'test_local_gates.py', 10),
             ('blocking-lane', 'blocking-lane/test_blocking_lane.py', 5))
    passed = {}
    for name, script, count in tests:
        with tempfile.TemporaryDirectory(prefix='gtn-image-unit-') as temp:
            done = subprocess.run((sys.executable, '-B', '-s', '-X', 'utf8', str(tree / 'tests/compat' / script)),
                                  cwd=temp, env=clean_environment(), stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                                  timeout=30, check=False)
        result = done.stdout or ''
        if (done.returncode or not any(line.startswith(f'Ran {count} tests in ') for line in result.splitlines())
                or result.strip().splitlines()[-1:] != ['OK']):
            raise RuntimeError(f'release image unit {name}, exit {done.returncode}\n{result[-8000:]}')
        passed[name] = count
    return passed


def compare_contract(off, on, key='contract') -> None:
    if type(off) is type(on) and isinstance(off, dict):
        assert off.keys() == on.keys(), (key, sorted(off), sorted(on))
        for part in sorted(off):
            compare_contract(off[part], on[part], f'{key}/{part}')
    elif off != on:
        raise AssertionError(f'{key} differs: default={off!r}; opt_in={on!r}')


def main() -> None:
    state = check_git()
    assert state[0] == PIN, 'update reviewed exercise scope before testing a new base'
    tracked, new, removed = checked_names()
    with tempfile.TemporaryDirectory(prefix='gtn-release-compat-') as temp:
        tree = (Path(temp) / 'image').resolve()
        oid = assemble(tree, tracked, new, removed)
        units = offline_smoke(tree)
        off, on = (smoke(tree, enabled) for enabled in (False, True))
        compare_contract(off, on)
    assert check_git() == state and checked_names() == (tracked, new, removed), 'real worktree or index changed'
    print(json.dumps({'base': PIN, 'temporary_git_tree': oid, 'modified': len(tracked), 'added': len(new),
                      'removed_root_files': sorted(removed & REMOVED_ROOT),
                      'removed_tool_copies': sorted(removed & RETIRED_ATOM_TOOLS),
                      'removed_solo_assets': sorted(removed & RETIRED_SOLO_ASSETS),
                      'http_cases': len(off['http']), 'wire_cases': sorted(off['wire']),
                      'required_sources': off['modules'], 'banner_sha256': off['banner_sha256'],
                      'community_routes': off['community_routes'], 'minigame_routes': off['minigame_routes'],
                      'minigame_api_routes': off['minigame_api_http']['rules'],
                      'minigame_api_guest': off['minigame_api_http']['guest'],
                      'cosmetic_routes': len(off['cosmetic_routes']),
                      'cosmetic_public': {path: row['status'] for path, row in off['cosmetic_routes'].items()},
                      'leisure_ticket_routes': len(off['leisure_ticket_routes']),
                      'leisure_ticket_guest': {path: row['status'] for path, row in off['leisure_ticket_routes'].items()},
                      'public_feedback_routes': off['public_feedback']['rules'],
                      'public_feedback_guest': {path: row['status'] for path, row in off['public_feedback']['guest'].items()},
                      'feedback_page_rules': off['feedback_pages']['rules'],
                      'feedback_page_handlers': off['feedback_pages']['handlers'],
                      'feedback_page_guest': {path: row['status'] for path, row in off['feedback_pages']['guest'].items()},
                      'feedback_attachment_http': off['feedback_pages']['attachment'],
                      'sponsor_routes': off['sponsor']['rules'], 'sponsor_guest': off['sponsor']['guest'],
                      'legacy_feedback_routes': off['legacy_feedback']['rules'],
                      'legacy_feedback_guest': off['legacy_feedback']['guest'],
                      'legacy_feedback_member': off['legacy_feedback']['member'],
                      'social_routes': off['social']['rules'], 'social_guest': off['social']['guest'],
                      'social_member': off['social']['member'],
                      'replay_http_routes': off['replay_http']['rules'], 'replay_http_guest': off['replay_http']['guest'],
                      'admin_console_http_routes': off['admin_console_http']['rules'],
                      'admin_console_http_guest': off['admin_console_http']['guest'],
                      'rank_http_routes': off['rank_http']['rules'], 'rank_http_guest': off['rank_http']['guest'],
                      'leaderboard_keybindings_http': off['leaderboard_keybindings'],
                       'thorn_dew_http_routes': off['thorn_dew_http']['rules'],
                       'thorn_dew_http_guest': off['thorn_dew_http']['guest'],
                      'battle_pass_http_routes': off['battle_pass_http']['rules'],
                      'battle_pass_http_guest': off['battle_pass_http']['guest'],
                      'account_progression_http_routes': off['account_progression_http']['rules'],
                      'account_progression_http_guest': off['account_progression_http']['guest'],
                      'account_progression_achievements': off['account_progression_http']['achievement_rules'],
                      'account_integrity_http_routes': off['account_integrity_http']['rules'],
                      'account_integrity_http_guest': off['account_integrity_http']['guest'],
                      'card_skins_http_routes': off['card_skins_http']['rules'],
                      'card_skins_http_guest': off['card_skins_http']['guest'],
                      'auth_http_routes': off['auth_http']['rules'],
                      'auth_http_guest': off['auth_http']['guest'],
                      'site_shell_http_routes': off['site_shell_http']['rules'],
                      'site_shell_http_guest': off['site_shell_http']['guest'],
                      'content_admin_http_rules': off['content_admin_http']['rules'],
                  'decks_story_coop_http_rules': off['decks_story_coop_http']['rules'],
                  'decks_story_coop_http_guest': off['decks_story_coop_http']['guest'],
                  'decks_story_coop_http_story_rules': off['decks_story_coop_http']['story_rules'],
                  'decks_story_coop_http_deck_rules': off['decks_story_coop_http']['deck_rules'],
                  'decks_story_coop_http_coop_rules': off['decks_story_coop_http']['coop_rules'],
                  'batch34_slices': off['batch34_slices'],
                  'batch35_runtime': off['batch35_runtime'],
                  'batch36_runtime': off['batch36_runtime'],
                  'batch37_runtime': off['batch37_runtime'],
                  'batch38_runtime': off['batch38_runtime'],
                  'batch39_story': off['batch39_story'],
                  'batch40_runtime': off['batch40_runtime'],
                  'batch41_runtime': off['batch41_runtime'],
                   'batch42_runtime': off['batch42_runtime'],
                   'batch43_runtime': off['batch43_runtime'],
                   'batch44_runtime': off['batch44_runtime'],
                   'batch45_runtime': off['batch45_runtime'],
                   'batch46_runtime': off['batch46_runtime'],
                   'batch47_runtime': off['batch47_runtime'],
                   'batch48_runtime': off['batch48_runtime'],
                   'batch49_runtime': off['batch49_runtime'],
                  'content_admin_http_guest': off['content_admin_http']['guest'],
                  'content_admin_http_content_rules': off['content_admin_http']['content_rules'],
                  'content_admin_http_admin_rules': off['content_admin_http']['admin_rules'],
                  'feedback_admin_http_rules': off['feedback_admin_http']['feedback_rules'],
                      'feedback_admin_http_guest': off['feedback_admin_http']['feedback_guest'],
                      'admin_stats_http_rules': off['feedback_admin_http']['admin_rules'],
                      'admin_stats_http_guest': off['feedback_admin_http']['admin_guest'],
                       'title_http_routes': off['title_http']['rules'],
                       'title_http_guest': off['title_http']['guest'],
                       'story_local_guest': off['story_local_guest'],
                        'story_boundary_http': off['story_boundary'],
                        'retired_story_coop_http': off['retired_story_coop'],
                      'retired_diagnostics': sorted(RETIRED_DIAGNOSTICS), 'retired_demos': sorted(RETIRED_DEMOS),
                      'minigame_script_sha256': off['minigame_scripts'],
                      'offline_unit_tests': units,
                      'real_index_staged_paths': 0}, sort_keys=True, indent=2))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker' and sys.argv[2] in ('0', '1'):
        worker(ROOT, sys.argv[2] == '1')
    elif len(sys.argv) == 1:
        main()
    else:
        raise SystemExit('Expected no arguments')
