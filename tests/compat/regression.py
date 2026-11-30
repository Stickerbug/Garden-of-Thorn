"""Run selected regression tests under the local host guard."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / 'host'))
from compare import configure, install_audit
sys.path.pop(0)

FILES = (
    'test_damage_pipeline_2026_09_29.py', 'test_damage_reduction_order.py',
    'test_damage_shield_parity.py', 'test_self_damage_shield.py',
    'test_2v2_ally_counter.py', 'test_2v2_draft_overpick.py',
    'test_2v2_power_first_hit_390.py', 'test_magic_nazar_2v2.py',
    'test_urf_honey_stun.py', 'test_urf_rebound_response.py',
    'test_urf_unique_draw.py', 'test_urf_untargetable_decay.py',
    'test_counter_window_timing.py', 'test_solo_isolation.py',
    'test_story_mode_engine.py', 'test_story_content_versioning.py',
    'test_story_local_schema.py', 'test_story_local_rollout.py',
    'test_story_coop_access.py', 'test_story_progress.py',
    'test_replay_card_play_recovery.py', 'test_replay_external_storage.py',
)


# The two Node-spawning tests are outside this no-subprocess app worker.
MINIGAMES = (
    'test_leisure_ticket.py', 'test_minigame_2048_access.py', 'test_minigame_2048_lobby.py',
    'test_minigame_2048_routes.py', 'test_minigame_2048_rules.py', 'test_minigame_2048_service.py',
    'test_minigame_console.py', 'test_minigame_game_over_dew.py', 'test_minigame_lobby_return.py',
    'test_minigame_mode_split.py', 'test_minigame_suika_core.py::SuikaRouteTests',
    'test_minigame_suika_gate.py', 'test_minigame_suika_service.py',
)


SUITES = {
    'battle-story': FILES,
    'minigames': MINIGAMES,
    'cosmetics': ('test_backgrounds.py', 'test_eye_styles.py', 'test_mouth_styles.py',
                  'test_player_skins_shop.py', 'test_title_shop.py', 'test_title_editor.py',
                  'test_pass_cosmetic_backfill.py', 'test_battle_pass_buy_xp.py',
                  'test_battle_pass.py::BattlePassTests::test_milestone_cosmetics_resolve_to_real_catalogs',
                  'test_battle_pass.py::BattlePassTests::test_pass_titles_share_the_season_name_and_differ_by_paint',
                  'test_battle_pass.py::BattlePassTests::test_claiming_a_skin_milestone_grants_ownership'),
    'leisure-feedback': ('test_leisure_ticket.py', 'test_leisure_ticket_resume_371.py',
                         'test_leisure_sessions.py', 'test_minigame_2048_routes.py',
                         'test_minigame_suika_gate.py', 'test_feedback_attachments.py',
                         'test_public_feedback.py', 'test_public_feedback_api.py',
                         'test_public_feedback_console.py',
                         'test_negative_currency_gain.py::NegativeBalanceGainTests::test_leisure_reward_adds_to_negative_balance'),
    'feedback-assets': ('test_public_feedback_api.py', 'test_community_font_security.py', 'test_card_skins.py',
                        'test_tower_curse_assets.py::TowerCurseAssetTests::test_art_revision_is_scoped_to_the_five_skins',
                        'test_tower_curse_assets.py::TowerCurseAssetTests::test_card_skins_are_registered_but_not_sold',
                        'test_tower_curse_assets.py::TowerCurseAssetTests::test_skins_are_split_into_normal_and_special',
                        'test_tower_curse_assets.py::TowerCurseAssetTests::test_payload_carries_category_and_layout',
                        'test_battle_pass.py::BattlePassTests::test_milestone_cosmetics_resolve_to_real_catalogs'),
    'feedback-services': (
        'test_feedback_attachments.py', 'test_currency_risk.py',
        'test_afdian_service.py::AfdianServiceTests::test_ingest_grants_titles_without_golden_dew_and_is_idempotent',
        'test_afdian_service.py::AfdianServiceTests::test_month_count_does_not_multiply_actual_order_amount',
        'test_afdian_service.py::AfdianServiceTests::test_history_backfill_thresholds_styles_and_idempotence',
        # Exercise the current ranked contract, not the retired self-pick tests.
        'test_mod_unlocks.py::test_ranked_2v2_team_match_starts_mod_draw',
        'test_ranked_mode_contract.py::test_ranked_silently_disables_entertainment_mods_and_restores_casual_preference',
        'test_mod_unlocks.py::test_ranked_room_draw_intersects_unlocks_and_applies_bans',
        'test_mod_unlocks.py::test_guest_ranked_room_skips_to_vanilla',
        'test_mod_cache_perf.py::test_official_mod_filenames_is_cached_by_signature',
    ),
    'chat-story-sponsor': (
        'test_chat_recall.py', 'test_story_history.py', 'test_rank_system.py',
        'test_db_perf_guards.py::ChatHistoryIndexTests::test_recent_room_messages_use_the_room_id_index',
        'test_afdian_service.py::AfdianWebhookRouteTests::test_webhook_secret_and_ingest',
        'test_afdian_service.py::AfdianWebhookRouteTests::test_entry_open_to_all_accounts',
    ),
    'legacy-social-story': (
        'test_social_unread.py', 'test_story_admin_console.py', 'test_story_discovery.py',
        'test_story_progress.py',
        'test_network_security.py::test_message_get_routes_never_mark_read_even_with_legacy_query_flag',
    ),
    'social-coop': (
        'test_social_unread.py', 'test_story_coop_access.py', 'test_story_progress.py',
        'test_network_security.py::test_message_get_routes_never_mark_read_even_with_legacy_query_flag',
        'test_public_feedback.py::test_deprecated_old_feedback_categories_are_hidden_and_rejected',
    ),
    'replay-match': ('test_match_participants_index.py', 'test_coop_deck_ops.py',
                     'test_coop_orchestration.py',
                     'test_story_progress.py::test_coop_unlocks_are_the_intersection_of_every_member'),
    'admin-replay-coop': (
        'test_admin_console.py::AdminSurfaceAuthenticationTests',
        'test_admin_console.py::AdminConsoleRouteTests',
        'test_replay_external_storage.py', 'test_replay_card_play_recovery.py',
        'test_story_coop_storage.py', 'test_story_coop_access.py',
    ),
    'admin-catalog-r2': (
        'test_admin_console.py::AdminConsoleCommandTests::test_every_visible_leaf_has_an_execution_mapping',
        'test_admin_console.py::AdminConsoleCommandTests::test_structured_commands_translate_to_existing_handlers',
        'test_admin_console.py::AdminConsoleCommandTests::test_root_help_lists_the_operator_families',
        'test_admin_console.py::AdminConsoleCommandTests::test_operator_families_have_usage_and_summary',
        'test_admin_console.py::AdminConsoleCommandTests::test_sensitive_commands_are_redacted_and_not_backgrounded',
        'test_community_mod_security.py::test_upload_receipt_binds_user_key_url_and_expiry',
    ),
    'rank-economy': (
        'test_rank_card_pricing.py',
        'test_season_settlement_animation.py::SeasonSettlementDataTests::test_stats_rank_changes_and_both_rewards',
        'test_season_settlement_animation.py::SeasonSettlementDataTests::test_zero_ranked_games_keeps_both_rewards_locked',
        'test_season_settlement_animation.py::SeasonSettlementDataTests::test_api_is_private_and_returns_current_users_settlement',
        'test_season_settlement_animation.py::SeasonSettlementDataTests::test_animation_claim_is_persistent_and_idempotent',
        'test_account_integrity.py::test_initialization_and_immutable_business_id',
        'test_pvp_economy.py::test_preview_does_not_write_and_matches_actual_award',
        'test_pvp_economy.py::test_failed_settlement_rolls_back_money_and_progress',
    ),
    'admin-jobs-pass': (
        'test_admin_console.py::AdminConsoleRouteTests::test_command_requires_csrf',
        'test_admin_console.py::AdminConsoleRouteTests::test_background_job_is_scoped_and_can_be_cancelled_while_queued',
        'test_battle_pass.py::BattlePassTests::test_milestone_cosmetics_resolve_to_real_catalogs',
        'test_battle_pass_buy_xp.py::BuyPassXpTests::test_buy_xp_rejects_a_closed_season',
        'test_pass_cosmetic_backfill.py::PassCosmeticBackfillTests::test_dry_run_writes_nothing',
        'test_pvp_economy.py::test_settlement_awards_battle_pass_xp',
    ),
    'pass-title-ai': (
        'test_battle_pass_buy_xp_contract.py',
        'test_title_shop.py::TitleShopTests::test_daily_offers_are_shared_unique_and_refresh_cost_increases',
        'test_title_shop.py::TitleShopTests::test_lock_survives_daily_rollover_and_unlock_uses_current_daily_set',
        'test_title_shop.py::TitleShopTests::test_offer_can_only_be_bought_once_per_set',
        'test_ai_local_bridge.py::test_local_ai_bridge_command_is_loopback_and_uses_isolated_python',
        'test_ai_training_capture.py::test_capture_embeds_only_builder_output_and_updates_counts',
    ),
    'title-story-local': (
        'test_title_editor.py::TitleEditorTests::test_draft_publish_backup_and_rollback_lifecycle',
        'test_title_editor.py::TitleEditorTests::test_stale_draft_cannot_overwrite_a_newer_revision',
        'test_user_titles.py::UserTitleTests::test_multiple_titles_can_be_equipped_reordered_and_compacted',
        'test_title_shop.py::TitleShopTests::test_offer_can_only_be_bought_once_per_set',
        'test_story_local_api.py::test_checkpoint_accepts_a_matching_digest',
        'test_story_local_api.py::test_foreign_run_is_not_visible',
        'test_story_local_rollout.py::RolloutModeTests::test_file_override_applies_without_a_restart',
    ),
    'admin-community-story-checkpoints': (
        'test_community_api.py::CommunityApiTests::test_admin_console_commands_share_the_persistent_audit_path',
        'test_story_local_schema.py::test_local_schema_is_idempotent',
        'test_story_local_schema.py::test_checkpoint_insert_is_unique_per_sequence',
        'test_story_local_schema.py::test_verified_checkpoint_advances_the_run',
        'test_story_local_schema.py::test_latest_checkpoint_prefers_verified',
        'test_story_local_schema.py::test_run_rewards_are_idempotent',
        'test_story_local_schema.py::test_checkpoint_actions_round_trip',
        'test_story_local_api.py::test_checkpoint_accepts_a_matching_digest',
    ),
    'solo-story-boundary': (
        'test_story_characters.py::test_story_run_api_rejects_unready_and_unknown_characters_before_db_write',
        'test_story_dev_permissions.py::StoryDeveloperPermissionTests::test_dev_mode_start_is_ignored_for_regular_accounts',
        'test_story_content_versioning.py::test_duplicate_old_solo_action_remains_idempotently_readable',
        'test_story_event_bank.py::StoryEventBankRouteTests::test_withdraw_all_persists_zero_bank',
        'test_story_dev_permissions.py::StoryDeveloperPermissionTests::test_abandon_missing_run_and_locked_storage_keep_distinct_responses',
        'test_story_dev_permissions.py::StoryDeveloperPermissionTests::test_staff_reset_abandons_the_run_and_returns_to_character_selection',
        'test_story_manual_saves.py::test_manual_story_saves_roll_three_slots_and_restore_rng',
        'test_story_admin_console.py::test_manual_save_console_commands_create_and_load',
    ),
    'account-progression': (
        'test_client_settings.py::test_api_get_and_put',
        'test_client_settings.py::test_api_rejects_invalid_payload',
        'test_reward_animation.py::RewardStatusApiTests::test_status_returns_new_dew_and_inventory_increments',
        'test_reward_animation.py::RewardStatusApiTests::test_status_baseline_never_replays_old_xp_rewards',
        'test_achievement_ice_fire.py::test_achievement_definition_and_locales',
        'test_achievement_ice_fire.py::test_flag_is_emitted_by_live_and_match_end_builders',
        'test_achievement_flag_projection.py',
    ),
    'content-admin': (
        'test_community_api.py',
        'test_community_mod_security.py',
        'test_community_font_security.py',
        'test_network_security.py::test_public_health_does_not_expose_deployment_or_capacity_details',
        'test_network_security.py::test_global_http_budget_cannot_be_bypassed_by_changing_routes',
        'test_ai_health_override.py',
        'test_gallery_card_mod_attribution.py',
    ),
    'decks-story-coop': (
        'test_story_presence.py',
        'test_ordered_mode.py',
        'test_story_coop_access.py',
    ),
    'batch36-runtime': (
        'test_account_session_takeover.py', 'test_invite_accept_feedback.py',
        'test_mulligan_disconnect_pause.py',
        'test_pvp_economy.py', 'test_dew_conversion.py', 'test_gr_season_activity_reward.py',
        'test_public_feedback.py', 'test_public_feedback_api.py', 'test_db_perf_guards.py',
        'test_mod_settings_state.py',
    ),
    'batch49-runtime': (
        'test_account_session_takeover.py',
        'test_ai_local_session.py::test_active_ai_match_survives_disconnect_and_rejoins_through_normal_reconnect',
        'test_ai_local_session.py::test_ai_disconnect_timeout_yields_to_arrived_reconnect_accept',
        'test_pregame_disconnect_timeout.py::PregameDisconnectTimeoutTests::test_reconnect_timeout_schedules_normal_start_after_auto_draft',
        'test_admin_console.py::AdminConsoleCommandTests::test_structured_commands_translate_to_existing_handlers',
    ),
    'batch52-match-records': (
        'test_match_participants_index.py', 'test_pvp_economy.py', 'test_gr_season_activity_reward.py',
        'test_replay_card_play_recovery.py', 'test_replay_external_storage.py',
        'test_ai_local_session.py::test_ai_match_finalizer_saves_a_private_phelren_replay_without_rank_stats',
        'test_ai_local_session.py::test_replay_api_accepts_phelren_prefixed_references',
    ),
    'solo-server': (
        'test_solo_isolation.py', 'test_first_turn_recovery.py', 'test_counter_window_timing.py',
        'test_ai_local_session.py::test_ai_match_finalizer_saves_a_private_phelren_replay_without_rank_stats',
        'test_ai_local_session.py::test_live_ai_room_can_be_spectated_and_closes_spectators_with_owner',
    ),
    'batch48-runtime': (
        'test_client_settings.py', 'test_spectator_presence.py',
        'test_ai_local_session.py::test_live_ai_room_can_be_spectated_and_closes_spectators_with_owner',
        'test_ai_local_session.py::test_ai_turn_waits_for_the_scheduling_human_action_to_unlock',
        'test_ai_local_session.py::test_ai_game_over_cleanup_retries_until_native_guard_clears',
    ),
    'batch47-runtime': (
        'test_moderation_strengthened.py', 'test_shared_story_chat.py', 'test_chat_recall.py',
        'test_public_feedback_api.py', 'test_social_unread.py',
    ),
    'batch46-runtime': (
        'test_chat_recall.py', 'test_shared_story_chat.py', 'test_chat_replay_refs.py',
        'test_social_unread.py', 'test_invite_accept_feedback.py',
        'test_feedback_comment_replies.py',
    ),
    'batch45-runtime': (
        'test_user_titles.py', 'test_story_coop_storage.py',
        'test_mod_settings_state.py', 'test_account_integrity.py', 'test_public_feedback.py',
    ),
    'batch44-runtime': (
        'test_rematch_mod_snapshot.py', 'test_mod_settings_state.py',
        'test_moderation_strengthened.py', 'test_reserved_nickname_filter.py',
        # The two legacy self-selection tests keep their declared retirement skips.
        'test_mod_unlocks.py::test_surplus_entitlements_auto_unlock_everything_without_choices',
        'test_mod_unlocks.py::test_ranked_room_draw_intersects_unlocks_and_applies_bans',
        'test_mod_unlocks.py::test_casual_room_skips_draw_and_uses_own_selection',
        'test_mod_unlocks.py::test_guest_ranked_room_skips_to_vanilla',
        'test_mod_unlocks.py::test_ban_limits_and_local_mode_gate',
        'test_mod_unlocks.py::test_mod_draw_socket_updates_and_submits',
        'test_mod_unlocks.py::test_ranked_invite_creates_mod_draw_room',
        'test_mod_unlocks.py::test_ranked_2v2_team_match_starts_mod_draw',
        'test_mod_unlocks.py::test_ranked_rematch_redraws_and_blocks_on_pending_choice',
    ),
    'batch43-runtime': (
        'test_pending_response_timeout.py', 'test_replay_external_storage.py',
        'test_declarative_status_fields.py', 'test_bio_new_cards.py',
        'test_blazing_fire_turn_start.py', 'test_custom_status_coloring.py',
        'test_feedback_fixes_batch.py',
    ),
    'batch42-runtime': (
        'test_mod_settings_state.py', 'test_mod_cache_perf.py',
        'test_community_api.py',
        'test_opening_events_and_blood_knife.py::OpeningEventsAndBloodKnifeTests::test_energy_surge_text_matches_the_authoritative_rule',
        'test_opening_events_and_blood_knife.py::OpeningEventsAndBloodKnifeTests::test_equal_suffering_and_leaf_fallback_text_matches_current_rules',
        'test_yggdrasil_balance.py::test_yggdrasil_definitions_and_package_share_the_twenty_five_heal',
        'test_battle_pass.py::BattlePassTests::test_state_payload_lists_both_tracks',
        'test_battle_pass.py::BattlePassTests::test_track_entries_carry_reward_icons',
        'test_battle_pass.py::BattlePassTests::test_track_entries_name_the_reward_type',
        'test_battle_pass.py::BattlePassTests::test_levels_continue_past_one_hundred',
    ),
    'batch41-runtime': (
        'test_chat_recall.py', 'test_shared_story_chat.py', 'test_chat_replay_refs.py',
        'test_mod_cache_perf.py',
    ),
    'batch40-runtime': (
        'test_same_name_penalty_lifecycle.py', 'test_first_turn_recovery.py',
        'test_match_context_isolation.py', 'test_mulligan_disconnect_pause.py',
        'test_story_enchantment_books.py', 'test_story_enchantment_damage_types.py',
        'test_story_perfection_keeps_modifiers.py', 'test_story_performance_hotspots.py',
        'test_story_workbook_v7.py::test_workbook_v7_card_and_relic_balance_values',
        'test_story_redesign.py::test_shop_upgrade_and_remove_share_one_service_slot_and_separate_prices',
        'test_story_ui_contract.py',
    ),
    'batch39-runtime': (
        'test_story_history.py', 'test_story_clear_settlement.py', 'test_story_ui_contract.py',
        'test_story_performance_hotspots.py',
        'test_story_mode_engine.py::test_refresh_checkpoint_restores_the_initial_combat_state',
        'test_story_mode_engine.py::test_event_progress_checkpoint_restores_the_latest_stable_stage',
        'test_story_mode_engine.py::test_shop_progress_checkpoint_does_not_restore_a_removed_card',
    ),
    'batch38-runtime': (
        'test_formal_logic.py', 'test_formal_logic_runtime.py', 'test_unique_card_rule.py',
        'test_match_context_isolation.py', 'test_counter_window_timing.py',
        'test_2v2_ally_counter.py::AllyCounterSocketTests',
        'test_account_session_takeover.py',
        'test_account_integrity.py::test_new_registration_has_initial_ledger',
        'test_network_security.py::test_user_login_lookup_is_indexed_and_missing_users_take_hash_path',
        'test_network_security.py::test_session_identity_lookup_is_read_only',
        'test_network_security.py::test_soft_delete_verifies_current_password_before_mutation',
    ),
    'batch37-runtime': (
        'test_pending_response_timeout.py', 'test_mulligan_disconnect_pause.py',
        'test_fated_draw_timeout.py', 'test_floral_arrangement_timeout.py',
        'test_first_turn_recovery.py', 'test_match_context_isolation.py',
        'test_chat_recall.py', 'test_shared_story_chat.py', 'test_pregame_security.py',
        'test_2v2_draft_overpick.py', 'test_card_draft_mode_filters.py',
    ),
    'batch35-runtime': (
        'test_admin_console.py', 'test_story_admin_console.py', 'test_battle_pass_console.py',
        'test_golden_dew_console.py', 'test_minigame_console.py', 'test_public_feedback_console.py',
        'test_db_perf_guards.py', 'test_public_feedback.py', 'test_public_feedback_api.py',
    ),
    'batch34-slices': (
        'test_chat_recall.py', 'test_chat_replay_refs.py', 'test_shared_story_chat.py',
        'test_admin_console.py', 'test_story_admin_console.py',
        'test_account_leaderboard_entry.py', 'test_gr_season_activity_reward.py',
        'test_leaderboard_single_board.py',
        'test_reality_events.py',
        'test_coconut_damage_tracking.py::CoconutDamageTrackingTests::test_fracture_damage_from_playing_a_card_adds_coconut_layers',
        'test_coconut_damage_tracking.py::CoconutDamageTrackingTests::test_direct_damage_adds_layers_in_2v2',
        'test_coconut_damage_tracking.py::CoconutDamageTrackingTests::test_burn_magic_damage_does_not_add_layers',
        'test_coconut_damage_tracking.py::CoconutDamageTrackingTests::test_fully_absorbed_damage_does_not_add_layers',
        'test_coconut_damage_tracking.py::CoconutDamageTrackingTests::test_direct_physical_non_attack_does_not_offer_magic_salt',
        'test_solo_isolation.py',
    ),
    'auth-regression': (
        'test_network_security.py::test_account_deletion_requires_password_reauthentication',
        'test_network_security.py::test_soft_delete_verifies_current_password_before_mutation',
        'test_network_security.py::test_auth_payload_omits_internal_moderation_history_and_credentials',
        'test_account_session_takeover.py',
        'test_skin_refresh_persistence.py',
        'test_card_skins.py',
        'test_player_skins_shop.py',
    ),
    'site-shell-title': (
        'test_ai_1v1_gate.py',
        'test_card_exporter_colors.py',
        'test_admin_console.py',
        'test_user_titles.py',
        'test_title_editor.py',
        'test_title_shop.py',
        'test_story_title_identity.py',
    ),
    'integrity-cosmetics': (
        'test_account_integrity.py',
        'test_card_skins.py',
    ),
    'story-run-storage': (
        'test_story_content_versioning.py::test_duplicate_old_solo_action_remains_idempotently_readable',
        'test_story_clear_settlement.py::StoryClearSettlementTests::test_settlement_failure_rolls_back_completion',
        'test_story_event_bank.py::StoryEventBankRouteTests::test_withdraw_all_persists_zero_bank',
        'test_story_admin_console.py::test_manual_save_console_commands_create_and_load',
    ),
    'story-boundary-dew': (
        'test_dew_conversion.py::DewConversionTests::test_dew_http_keeps_shared_guard_and_distinct_failure_contracts',
        'test_dew_conversion.py::DewConversionTests::test_convert_api_returns_fresh_balances_and_rejects_bad_input',
        'test_reward_animation.py::CheckinRewardPayloadTests::test_successful_checkin_returns_actual_xp_and_ticket_count',
        'test_story_content_versioning.py::test_manual_save_endpoints_are_removed_without_db_mutation',
        'test_story_discovery.py::test_story_discovery_storage_is_idempotent_and_can_mark_unread',
        'test_story_progress.py::test_story_completion_is_idempotent_and_solo_commit_records_it',
        'test_story_local_api.py::test_resume_and_finish_use_the_last_verified_checkpoint',
    ),
    'dew-story': (
        'test_dew_conversion.py::DewConversionTests::test_convert_api_returns_fresh_balances_and_rejects_bad_input',
        'test_reward_animation.py::CheckinRewardPayloadTests::test_successful_checkin_returns_actual_xp_and_ticket_count',
        'test_story_clear_settlement.py::StoryClearSettlementTests::test_settlement_is_idempotent_for_same_run',
        'test_story_clear_settlement.py::StoryClearSettlementTests::test_settlement_failure_rolls_back_completion',
        'test_story_clear_settlement.py::StoryClearSettlementTests::test_mysterious_person_damage_uses_sl_flag',
        'test_story_local_api.py::test_checkpoint_accepts_a_matching_digest',
    ),
    'feedback-admin-minigame': (
        'test_feedback_handling.py::FeedbackHandlingRouteTests::test_handling_api_uses_staff_account_authorization',
        'test_story_check_monitor.py::StoryCheckMonitorTests::test_handling_api_uses_the_module_alias',
        'test_minigame_2048_routes.py',
    ),
    'admin-replay-friendships': (
        'test_admin_console.py::AdminSurfaceAuthenticationTests::test_replay_reads_keep_admin_guard_and_original_output',
        'test_social_unread.py::SocialUnreadTests::test_friend_request_and_acceptance_have_separate_unread_notices',
        'test_social_unread.py::SocialUnreadTests::test_social_summary_combines_friend_and_dm_unread',
        'test_match_participants_index.py::MatchParticipantsIndexTests::test_recent_matches_are_not_limited_to_the_newest_forty_rows',
        'test_match_participants_index.py::MatchParticipantsIndexTests::test_name_only_legacy_matches_are_backfilled_by_username',
    ),
    'leaderboard-keybindings': (
        'test_leaderboard_single_board.py', 'test_user_keybindings.py',
        'test_network_security.py::test_rate_limiter_does_not_allocate_for_a_read_only_probe',
    ),
    'community': ('test_community_api.py', 'test_community_ops_db.py',
                  'test_community_ui.py', 'test_changelog_state.py'),
    'structure': ('test_rematch_mod_snapshot.py', 'test_ranked_availability.py',
                  'test_fancy_setup.py', 'test_ordered_mode.py', 'test_user_keybindings.py',
                  'test_log_generation_sync.py', 'test_heal_logging.py',
                  'test_2v2_ally_counter.py', 'test_urf_unique_draw.py',
                  'test_infinite_fire_mod_exclusions.py',
                  'test_first_turn_recovery.py::FirstTurnServerRecoveryTests',
                  'test_mod_unlocks.py::test_ranked_room_draw_intersects_unlocks_and_applies_bans',
                  'test_mod_unlocks.py::test_casual_room_skips_draw_and_uses_own_selection',
                  'test_mod_unlocks.py::test_guest_ranked_room_skips_to_vanilla',
                  'test_mod_unlocks.py::test_ranked_2v2_team_match_starts_mod_draw',
                  'test_mod_unlocks.py::test_ranked_rematch_redraws_and_blocks_on_pending_choice'),
}


def worker(*, suite: str) -> int:
    base = Path.cwd().resolve()
    if not base.name.startswith('gtn-local-regression-') or base.parent != Path(tempfile.gettempdir()).resolve():
        raise RuntimeError('Run the parent launcher; worker requires its disposable directory')
    tempfile.tempdir = str(base)
    os.environ.update(TEMP=str(base), TMP=str(base), TMPDIR=str(base))
    configure(base, False)
    os.environ['GTN_TRUSTED_HOSTS'] = '127.0.0.1,localhost'
    install_audit(base)
    # The original rollout file makes an adjacent scratch directory. Test
    # byte-identical source inside scratch instead of allowing checkout writes.
    rollout_name = 'test_story_local_rollout.py'
    rollout = base / rollout_name
    selection = SUITES[suite]
    if any(name.partition('::')[0] == rollout_name for name in selection):
        rollout.write_bytes((ROOT / 'tests' / rollout_name).read_bytes())
    test_paths = []
    for name in selection:
        filename, sep, selector = name.partition('::')
        path = rollout if filename == rollout_name else ROOT / 'tests' / filename
        test_paths.append(str(path) + sep + selector)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    import mod_loader
    from unittest.mock import patch
    # Patch both the pre-import host load and the later fixture reloads.
    with patch.object(mod_loader, 'STATIC_MOD_ASSET_DIR', str(base / 'mod-assets')):
        import app
        import pytest
        assert Path(app.__file__).resolve() == ROOT / 'app.py'
        return int(pytest.main(['-q', '-p', 'no:cacheprovider', '-ra',
                                '-o', 'log_file=' + str(base / 'pytest.log'),
                                '--basetemp=' + str(base / 'pytest-results'),
                                *test_paths]))


def launch(*, suite: str) -> int:
    # Dispose the scratch path after the child has exited and released its WAL keeper.
    allowed = {'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE',
               'COMSPEC', 'TMP', 'TEMP', 'TMPDIR', 'USERPROFILE', 'HOME'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
               PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    with tempfile.TemporaryDirectory(prefix='gtn-local-regression-') as scratch:
        command = (sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()), '--worker')
        if suite != 'battle-story':
            command += ('--' + suite,)
        return subprocess.run(command, cwd=scratch, env=env, timeout=150, check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--minigames', dest='suite', action='store_const', const='minigames')
    selection.add_argument('--community', dest='suite', action='store_const', const='community')
    selection.add_argument('--structure', dest='suite', action='store_const', const='structure')
    selection.add_argument('--cosmetics', dest='suite', action='store_const', const='cosmetics')
    selection.add_argument('--leisure-feedback', dest='suite', action='store_const', const='leisure-feedback')
    selection.add_argument('--feedback-assets', dest='suite', action='store_const', const='feedback-assets')
    selection.add_argument('--feedback-services', dest='suite', action='store_const', const='feedback-services')
    selection.add_argument('--chat-story-sponsor', dest='suite', action='store_const', const='chat-story-sponsor')
    selection.add_argument('--legacy-social-story', dest='suite', action='store_const', const='legacy-social-story')
    selection.add_argument('--social-coop', dest='suite', action='store_const', const='social-coop')
    selection.add_argument('--replay-match', dest='suite', action='store_const', const='replay-match')
    selection.add_argument('--admin-replay-coop', dest='suite', action='store_const', const='admin-replay-coop')
    selection.add_argument('--admin-catalog-r2', dest='suite', action='store_const', const='admin-catalog-r2')
    selection.add_argument('--rank-economy', dest='suite', action='store_const', const='rank-economy')
    selection.add_argument('--leaderboard-keybindings', dest='suite', action='store_const',
                           const='leaderboard-keybindings')
    selection.add_argument('--admin-jobs-pass', dest='suite', action='store_const', const='admin-jobs-pass')
    selection.add_argument('--pass-title-ai', dest='suite', action='store_const', const='pass-title-ai')
    selection.add_argument('--title-story-local', dest='suite', action='store_const', const='title-story-local')
    selection.add_argument('--admin-community-story-checkpoints', dest='suite', action='store_const',
                           const='admin-community-story-checkpoints')
    selection.add_argument('--admin-replay-friendships', dest='suite', action='store_const', const='admin-replay-friendships')
    selection.add_argument('--story-boundary-dew', dest='suite', action='store_const', const='story-boundary-dew')
    selection.add_argument('--story-run-storage', dest='suite', action='store_const', const='story-run-storage')
    selection.add_argument('--solo-story-boundary', dest='suite', action='store_const', const='solo-story-boundary')
    selection.add_argument('--account-progression', dest='suite', action='store_const', const='account-progression')
    selection.add_argument('--content-admin', dest='suite', action='store_const', const='content-admin')
    selection.add_argument('--decks-story-coop', dest='suite', action='store_const', const='decks-story-coop')
    selection.add_argument('--auth-regression', dest='suite', action='store_const', const='auth-regression')
    selection.add_argument('--site-shell-title', dest='suite', action='store_const', const='site-shell-title')
    selection.add_argument('--integrity-cosmetics', dest='suite', action='store_const',
                           const='integrity-cosmetics')
    selection.add_argument('--feedback-admin-minigame', dest='suite', action='store_const',
                           const='feedback-admin-minigame')
    selection.add_argument('--batch34-slices', dest='suite', action='store_const', const='batch34-slices')
    selection.add_argument('--batch36-runtime', dest='suite', action='store_const', const='batch36-runtime')
    selection.add_argument('--batch37-runtime', dest='suite', action='store_const', const='batch37-runtime')
    selection.add_argument('--batch38-runtime', dest='suite', action='store_const', const='batch38-runtime')
    selection.add_argument('--batch39-runtime', dest='suite', action='store_const', const='batch39-runtime')
    selection.add_argument('--batch40-runtime', dest='suite', action='store_const', const='batch40-runtime')
    selection.add_argument('--batch41-runtime', dest='suite', action='store_const', const='batch41-runtime')
    selection.add_argument('--batch42-runtime', dest='suite', action='store_const', const='batch42-runtime')
    selection.add_argument('--batch43-runtime', dest='suite', action='store_const', const='batch43-runtime')
    selection.add_argument('--batch44-runtime', dest='suite', action='store_const', const='batch44-runtime')
    selection.add_argument('--batch45-runtime', dest='suite', action='store_const', const='batch45-runtime')
    selection.add_argument('--batch46-runtime', dest='suite', action='store_const', const='batch46-runtime')
    selection.add_argument('--batch47-runtime', dest='suite', action='store_const', const='batch47-runtime')
    selection.add_argument('--batch48-runtime', dest='suite', action='store_const', const='batch48-runtime')
    selection.add_argument('--batch49-runtime', dest='suite', action='store_const', const='batch49-runtime')
    selection.add_argument('--batch52-match-records', dest='suite', action='store_const', const='batch52-match-records')
    selection.add_argument('--solo-server', dest='suite', action='store_const', const='solo-server')
    selection.add_argument('--batch35-runtime', dest='suite', action='store_const', const='batch35-runtime')
    selection.add_argument('--dew-story', dest='suite', action='store_const', const='dew-story')
    parser.set_defaults(suite='battle-story')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    return (worker if args.worker else launch)(suite=args.suite)


if __name__ == '__main__':
    raise SystemExit(main())
