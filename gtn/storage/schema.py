"""Schema creation, migrations and backfills for the GTN SQLite database.

This module is the batch35 extraction target for the former inline body of
db.init_db.  It owns the ordered DDL sequence, the idempotent ALTER/CREATE
migrations and the seed/backfill passes that used to live in the db module.

It deliberately has no import-time dependency on the host application: the
database path, the connection factory, every migration/backfill callback and
the tuning constants are injected as keyword-only parameters by the thin
db.init_db facade.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, tzinfo
from typing import Callable, ContextManager

__all__ = ('STORY_XP_HISTORY_INDEX_SQL', 'init_db_schema')

STORY_XP_HISTORY_INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS idx_battle_pass_story_source_key '
    "ON battle_pass_xp_ledger(source_key) WHERE source = 'story'"
)


def init_db_schema(
    *,
    story_content_version: str | None = None,
    coop_story_content_version: str | None = None,
    story_rules_version: int | None = None,
    db_path: str,
    get_connection: Callable[[], ContextManager[sqlite3.Connection]],
    ensure_minigame_schema: Callable[[sqlite3.Connection], None],
    utc_now: Callable[[], str],
    current_gr_season: Callable[[], dict[str, str]],
    assign_missing_player_ids: Callable[[sqlite3.Connection], None],
    backfill_match_participants_conn: Callable[[sqlite3.Connection], None],
    backfill_ranks_from_season_gr: Callable[[sqlite3.Connection], None],
    ensure_title_catalog_revision_state_conn: Callable[[sqlite3.Connection], None],
    migrate_paid_thorn_dew_to_golden_conn: Callable[[sqlite3.Connection], None],
    migrate_story_data_for_contract_if_needed_conn: Callable[
        [sqlite3.Connection, object, object, object], None
    ],
    remove_legacy_role_titles_conn: Callable[[sqlite3.Connection], None],
    seed_builtin_user_roles: Callable[[sqlite3.Connection], None],
    seed_title_shop_catalog_conn: Callable[[sqlite3.Connection], None],
    gr_initial: int,
    reputation_initial: int,
    reputation_max: int,
    reputation_timezone: tzinfo,
) -> None:
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with get_connection() as conn:
        conn.execute('PRAGMA journal_mode=WAL;')
        # 休闲花园小游戏（2048）的表：只做增量建表，幂等；失败不影响主库初始化。
        ensure_minigame_schema(conn)
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                username_lower TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_login_at TEXT,
                games_played INTEGER DEFAULT 0,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0,
                draws INTEGER DEFAULT 0
            )
            '''
        )
        existing_columns = {row['name'] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        if 'banned' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN banned INTEGER DEFAULT 0')
        if 'ban_reason' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN ban_reason TEXT')
        if 'banned_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN banned_at TEXT')
        if 'ban_until' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN ban_until TEXT')
        if 'player_id' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN player_id TEXT')
        if 'accept_friend_requests' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN accept_friend_requests INTEGER DEFAULT 1')
        if 'accept_game_invites' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN accept_game_invites INTEGER DEFAULT 1')
        if 'searchable_by_nickname' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN searchable_by_nickname INTEGER DEFAULT 1')
        if 'searchable_by_player_id' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN searchable_by_player_id INTEGER DEFAULT 1')
        if 'allow_guest_spectators' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN allow_guest_spectators INTEGER DEFAULT 0')
        if 'false_report_count' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN false_report_count INTEGER DEFAULT 0')
        if 'skin_json' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN skin_json TEXT')
        if 'last_username_change_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN last_username_change_at TEXT')
        if 'deleted_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN deleted_at TEXT')
        if 'online_seconds' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN online_seconds INTEGER DEFAULT 0')
        if 'online_session_started_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN online_session_started_at TEXT')
        if 'play_seconds' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN play_seconds INTEGER DEFAULT 0')
        if 'thorn_dew_free' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN thorn_dew_free INTEGER DEFAULT 0')
        if 'thorn_dew_paid' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN thorn_dew_paid INTEGER DEFAULT 0')
        if 'golden_dew' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN golden_dew INTEGER NOT NULL DEFAULT 0')
        if 'afdian_bind_code' not in existing_columns:
            # 爱发电赞助兑换：玩家把绑定码填进订单留言，webhook 据此入账（可重置）
            conn.execute("ALTER TABLE users ADD COLUMN afdian_bind_code TEXT")
            conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_afdian_bind_code '
                         'ON users(afdian_bind_code) WHERE afdian_bind_code IS NOT NULL')
        if 'password_changed_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN password_changed_at TEXT')
        if 'total_gr' not in existing_columns:
            conn.execute(f'ALTER TABLE users ADD COLUMN total_gr REAL DEFAULT {gr_initial}')
        if 'season_gr' not in existing_columns:
            conn.execute(f'ALTER TABLE users ADD COLUMN season_gr REAL DEFAULT {gr_initial}')
        if 'highest_gr' not in existing_columns:
            conn.execute(f'ALTER TABLE users ADD COLUMN highest_gr REAL DEFAULT {gr_initial}')
        if 'total_ranked_games' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN total_ranked_games INTEGER DEFAULT 0')
        if 'season_ranked_games' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN season_ranked_games INTEGER DEFAULT 0')
        if 'gr_season_id' not in existing_columns:
            conn.execute("ALTER TABLE users ADD COLUMN gr_season_id TEXT DEFAULT 'S1'")
        # 段位系统（设计 2026-10-02）：花阶分（GR）转入后台只算不显，玩家侧
        # 展示段位。列一次性成组添加；首次添加后按当前赛季花阶分回填段位。
        rank_columns_added = False
        if 'rank_tier' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN rank_tier INTEGER NOT NULL DEFAULT 1')
            conn.execute('ALTER TABLE users ADD COLUMN rank_points INTEGER NOT NULL DEFAULT 0')
            conn.execute('ALTER TABLE users ADD COLUMN rank_streak INTEGER NOT NULL DEFAULT 0')
            conn.execute('ALTER TABLE users ADD COLUMN rank_special REAL NOT NULL DEFAULT 0')
            conn.execute("ALTER TABLE users ADD COLUMN rank_daily_key TEXT NOT NULL DEFAULT ''")
            conn.execute('ALTER TABLE users ADD COLUMN rank_daily_count INTEGER NOT NULL DEFAULT 0')
            conn.execute("ALTER TABLE users ADD COLUMN rank_settled_month TEXT NOT NULL DEFAULT ''")
            rank_columns_added = True
        # 段位扩展（设计 2026-10-02 第二批）：新人判定/消耗卡库存与激活/阶梯定价
        for col_sql in (
            'ALTER TABLE users ADD COLUMN rank_highest_tier INTEGER NOT NULL DEFAULT 1',
            'ALTER TABLE users ADD COLUMN rank_newbie_games INTEGER NOT NULL DEFAULT 0',
            'ALTER TABLE users ADD COLUMN rank_shield_cards INTEGER NOT NULL DEFAULT 0',
            'ALTER TABLE users ADD COLUMN rank_double_cards INTEGER NOT NULL DEFAULT 0',
            'ALTER TABLE users ADD COLUMN rank_shield_armed INTEGER NOT NULL DEFAULT 0',
            'ALTER TABLE users ADD COLUMN rank_double_armed INTEGER NOT NULL DEFAULT 0',
            'ALTER TABLE users ADD COLUMN rank_card_buys INTEGER NOT NULL DEFAULT 0',
            "ALTER TABLE users ADD COLUMN rank_card_day TEXT NOT NULL DEFAULT ''",
        ):
            col_name = col_sql.split('ADD COLUMN ')[1].split(' ')[0]
            if col_name not in existing_columns:
                conn.execute(col_sql)
        conn.execute('''
            CREATE TABLE IF NOT EXISTS rank_global_settings (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                special_correction REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
        ''')
        conn.execute('''
            CREATE TABLE IF NOT EXISTS rank_monthly_settlements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                month_key TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL,
                dew_granted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                animation_seen_at TEXT NOT NULL DEFAULT '',
                UNIQUE (month_key, user_id)
            )
        ''')
        rank_settlement_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(rank_monthly_settlements)').fetchall()
        }
        if 'animation_seen_at' not in rank_settlement_columns:
            conn.execute(
                "ALTER TABLE rank_monthly_settlements "
                "ADD COLUMN animation_seen_at TEXT NOT NULL DEFAULT ''"
            )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_rank ON users(rank_tier, rank_points)')
        if rank_columns_added:
            backfill_ranks_from_season_gr(conn)
        if 'keybindings_json' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN keybindings_json TEXT')
        if 'keybindings_revision' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN keybindings_revision INTEGER DEFAULT 0')
        if 'reputation' not in existing_columns:
            conn.execute(f'ALTER TABLE users ADD COLUMN reputation INTEGER DEFAULT {reputation_initial}')
        if 'reputation_initialized_at' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN reputation_initialized_at TEXT')
        if 'reputation_last_recovery_date' not in existing_columns:
            conn.execute('ALTER TABLE users ADD COLUMN reputation_last_recovery_date TEXT')
        assign_missing_player_ids(conn)
        season = current_gr_season()
        conn.execute(
            '''
            UPDATE users
            SET total_gr = COALESCE(total_gr, ?),
                season_gr = COALESCE(season_gr, ?),
                highest_gr = MAX(COALESCE(highest_gr, ?), COALESCE(total_gr, ?), COALESCE(season_gr, ?)),
                total_ranked_games = COALESCE(total_ranked_games, 0),
                season_ranked_games = COALESCE(season_ranked_games, 0),
                gr_season_id = COALESCE(gr_season_id, 'S1')
            ''',
            (gr_initial, gr_initial, gr_initial, gr_initial, gr_initial),
        )
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_player_id ON users(player_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_last_login ON users(last_login_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_created_at ON users(created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_stats ON users(games_played, wins, losses, draws)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_season_gr ON users(gr_season_id, season_gr, season_ranked_games)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_total_gr ON users(total_gr, total_ranked_games)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_users_active_ban ON users(banned, ban_until)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_ip_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                ip TEXT NOT NULL,
                source TEXT,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_ip_events_user ON user_ip_events(user_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_ip_events_ip ON user_ip_events(ip, created_at)')
        conn.execute(
            '''
            CREATE INDEX IF NOT EXISTS idx_user_ip_events_dedupe
            ON user_ip_events(user_id, ip, source, created_at)
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_roles (
                user_id INTEGER PRIMARY KEY,
                role_type TEXT NOT NULL,
                role_key TEXT,
                title TEXT,
                color TEXT,
                sort_order INTEGER DEFAULT 99,
                can_direct_friend INTEGER DEFAULT 0,
                chat_exempt INTEGER DEFAULT 0,
                visible INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_roles_type_sort ON user_roles(role_type, sort_order)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_catalog (
                title_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                color TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'admin',
                source_ref TEXT,
                price_free INTEGER,
                price_paid INTEGER,
                purchasable INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_catalog_source ON title_catalog(source_type, source_ref)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_catalog_shop ON title_catalog(active, purchasable)')
        title_catalog_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(title_catalog)').fetchall()
        }
        if 'style_json' not in title_catalog_columns:
            conn.execute("ALTER TABLE title_catalog ADD COLUMN style_json TEXT DEFAULT ''")
        if 'style_markup' not in title_catalog_columns:
            conn.execute("ALTER TABLE title_catalog ADD COLUMN style_markup TEXT DEFAULT ''")
        if 'shop_weight' not in title_catalog_columns:
            conn.execute('ALTER TABLE title_catalog ADD COLUMN shop_weight INTEGER NOT NULL DEFAULT 0')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_titles (
                user_id INTEGER NOT NULL,
                title_id TEXT NOT NULL,
                acquired_source TEXT NOT NULL DEFAULT 'admin',
                acquired_ref TEXT,
                acquired_at TEXT NOT NULL,
                equipped_slot INTEGER,
                PRIMARY KEY(user_id, title_id),
                UNIQUE(user_id, equipped_slot),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(title_id) REFERENCES title_catalog(title_id) ON DELETE CASCADE,
                CHECK(equipped_slot IS NULL OR equipped_slot BETWEEN 1 AND 3)
            )
            '''
        )
        user_title_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(user_titles)').fetchall()
        }
        if 'quantity' not in user_title_columns:
            conn.execute('ALTER TABLE user_titles ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_title_equipment (
                user_id INTEGER NOT NULL,
                equipped_slot INTEGER NOT NULL,
                title_id TEXT NOT NULL,
                PRIMARY KEY(user_id, equipped_slot),
                FOREIGN KEY(user_id, title_id) REFERENCES user_titles(user_id, title_id) ON DELETE CASCADE,
                CHECK(equipped_slot BETWEEN 1 AND 3)
            )
            '''
        )
        conn.execute(
            '''
            INSERT OR IGNORE INTO user_title_equipment (user_id, equipped_slot, title_id)
            SELECT user_id, equipped_slot, title_id
            FROM user_titles
            WHERE equipped_slot IS NOT NULL
            '''
        )
        conn.execute('UPDATE user_titles SET equipped_slot = NULL WHERE equipped_slot IS NOT NULL')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_title_preferences (
                user_id INTEGER PRIMARY KEY,
                name_title_id TEXT,
                name_segment_id TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(name_title_id) REFERENCES title_catalog(title_id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_shop_sets (
                set_id TEXT PRIMARY KEY,
                shop_date TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_shop_sets_date ON title_shop_sets(shop_date, scope_key)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_shop_offers (
                set_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                title_id TEXT NOT NULL,
                price INTEGER NOT NULL,
                PRIMARY KEY(set_id, slot),
                FOREIGN KEY(set_id) REFERENCES title_shop_sets(set_id) ON DELETE CASCADE,
                FOREIGN KEY(title_id) REFERENCES title_catalog(title_id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_shop_user_state (
                user_id INTEGER PRIMARY KEY,
                active_set_id TEXT,
                locked INTEGER NOT NULL DEFAULT 0,
                refresh_date TEXT,
                refresh_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(active_set_id) REFERENCES title_shop_sets(set_id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_shop_purchases (
                user_id INTEGER NOT NULL,
                set_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                title_id TEXT NOT NULL,
                purchased_at TEXT NOT NULL,
                PRIMARY KEY(user_id, set_id, slot),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(set_id, slot) REFERENCES title_shop_offers(set_id, slot) ON DELETE CASCADE,
                FOREIGN KEY(title_id) REFERENCES title_catalog(title_id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_card_skins (
                user_id INTEGER NOT NULL,
                skin_id TEXT NOT NULL,
                acquired_source TEXT NOT NULL DEFAULT 'shop',
                acquired_ref TEXT,
                acquired_at TEXT NOT NULL,
                PRIMARY KEY(user_id, skin_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_skin_shop_sets (
                set_id TEXT PRIMARY KEY,
                shop_date TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_skin_shop_offers (
                set_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                skin_id TEXT NOT NULL,
                price INTEGER NOT NULL,
                PRIMARY KEY(set_id, slot)
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_skin_shop_purchases (
                user_id INTEGER NOT NULL,
                set_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                acquired_at TEXT NOT NULL,
                PRIMARY KEY(user_id, set_id, slot)
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_skin_shop_user_state (
                user_id INTEGER PRIMARY KEY,
                active_set_id TEXT NOT NULL,
                locked INTEGER NOT NULL DEFAULT 0,
                refresh_date TEXT NOT NULL,
                refresh_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_catalog_revisions (
                revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_revision_id INTEGER,
                revision_kind TEXT NOT NULL DEFAULT 'publish',
                actor_user_id INTEGER,
                actor_username TEXT NOT NULL DEFAULT '',
                actor_ip TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '',
                snapshot_json TEXT NOT NULL,
                snapshot_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_catalog_state (
                singleton_id INTEGER PRIMARY KEY CHECK(singleton_id = 1),
                current_revision_id INTEGER,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(current_revision_id) REFERENCES title_catalog_revisions(revision_id)
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_catalog_drafts (
                user_id INTEGER PRIMARY KEY,
                base_revision_id INTEGER NOT NULL,
                draft_json TEXT NOT NULL,
                draft_sha256 TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(base_revision_id) REFERENCES title_catalog_revisions(revision_id)
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS title_catalog_audit (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_user_id INTEGER,
                actor_username TEXT NOT NULL DEFAULT '',
                actor_ip TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                revision_id INTEGER,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(revision_id) REFERENCES title_catalog_revisions(revision_id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_catalog_revisions_created ON title_catalog_revisions(created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_catalog_audit_created ON title_catalog_audit(created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_titles_equipped ON user_titles(user_id, equipped_slot)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_titles_title ON user_titles(title_id, user_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_title_equipment_title ON user_title_equipment(title_id, user_id)')
        seed_title_shop_catalog_conn(conn)
        ensure_title_catalog_revision_state_conn(conn)
        seed_builtin_user_roles(conn)
        remove_legacy_role_titles_conn(conn)
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_currency_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                currency TEXT NOT NULL,
                free_delta INTEGER NOT NULL DEFAULT 0,
                paid_delta INTEGER NOT NULL DEFAULT 0,
                reason TEXT,
                source_type TEXT,
                source_id TEXT,
                balance_free_after INTEGER NOT NULL DEFAULT 0,
                balance_paid_after INTEGER NOT NULL DEFAULT 0,
                admin_username TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_currency_tx_user ON user_currency_transactions(user_id, id DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_currency_tx_created ON user_currency_transactions(created_at)')
        # The implicit rowid supports both the reward cursor and newest-first history.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_currency_tx_golden_user "
            "ON user_currency_transactions(user_id) WHERE currency = 'golden_dew'"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_currency_tx_achievement_awards "
            "ON user_currency_transactions(user_id, source_id, free_delta, paid_delta) "
            "WHERE currency = 'thorn_dew' AND source_type = 'achievement'"
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_daily_checkins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                checkin_date TEXT NOT NULL,
                streak_day INTEGER NOT NULL DEFAULT 1,
                reward INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, checkin_date),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_daily_checkins_user_date ON user_daily_checkins(user_id, checkin_date DESC)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS user_achievements (
                user_id INTEGER NOT NULL,
                achievement_id TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                unlocked INTEGER NOT NULL DEFAULT 0,
                unlocked_at TEXT,
                reward_claimed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(user_id, achievement_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_user_achievements_unlocked ON user_achievements(user_id, unlocked, unlocked_at DESC)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS achievement_match_events (
                match_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                achievement_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(match_id, user_id, achievement_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_achievement_match_events_user ON achievement_match_events(user_id, achievement_id)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS remember_tokens (
                selector TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_used_at TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_remember_tokens_user ON remember_tokens(user_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_remember_tokens_expires ON remember_tokens(expires_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS friendships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                requester_id INTEGER NOT NULL,
                addressee_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                addressee_read_at TEXT,
                requester_read_at TEXT,
                notice_type TEXT DEFAULT 'request',
                UNIQUE(requester_id, addressee_id),
                FOREIGN KEY(requester_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(addressee_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        friendship_columns = {row['name'] for row in conn.execute('PRAGMA table_info(friendships)').fetchall()}
        if 'expires_at' not in friendship_columns:
            conn.execute('ALTER TABLE friendships ADD COLUMN expires_at TEXT')
        if 'addressee_read_at' not in friendship_columns:
            conn.execute('ALTER TABLE friendships ADD COLUMN addressee_read_at TEXT')
        if 'requester_read_at' not in friendship_columns:
            conn.execute('ALTER TABLE friendships ADD COLUMN requester_read_at TEXT')
            conn.execute(
                '''
                UPDATE friendships
                SET requester_read_at = COALESCE(updated_at, created_at)
                WHERE status = 'accepted'
                '''
            )
        if 'notice_type' not in friendship_columns:
            conn.execute("ALTER TABLE friendships ADD COLUMN notice_type TEXT DEFAULT 'request'")
        conn.execute('CREATE INDEX IF NOT EXISTS idx_friendships_requester ON friendships(requester_id, status)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_friendships_addressee ON friendships(addressee_id, status)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_friendships_unread ON friendships(addressee_id, status, addressee_read_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_friendships_requester_unread ON friendships(requester_id, status, requester_read_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_friendships_updated ON friendships(updated_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mode TEXT,
                started_at TEXT,
                ended_at TEXT,
                duration_seconds INTEGER,
                player_names_json TEXT,
                player_ids_json TEXT,
                winner_name TEXT,
                winner_index INTEGER,
                rounds INTEGER,
                mod_source TEXT,
                mod_hash TEXT,
                result TEXT,
                summary_json TEXT
            )
            '''
        )
        # 对局↔玩家 的反查索引（社交面板"最近对局"、战绩查询等共用）。
        # 没有它时，按玩家找对局只能全表扫描 player_ids_json / player_names_json，
        # 52 个好友的列表要 2.8 秒（生产实测，最慢 42 秒），把单进程 eventlet
        # 服务器整个卡住。写入点见 save_match_summary()。
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS match_participants (
                match_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (match_id, user_id)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_match_participants_user '
            'ON match_participants(user_id, match_id DESC)'
        )
        backfill_match_participants_conn(conn)
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS match_replays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id INTEGER,
                created_at TEXT NOT NULL,
                mode TEXT,
                player_names_json TEXT,
                winner_name TEXT,
                winner_index INTEGER,
                round_num INTEGER,
                duration_ms INTEGER,
                replay_version INTEGER NOT NULL,
                replay_sha256 TEXT NOT NULL,
                replay_size INTEGER NOT NULL,
                replay_blob BLOB NOT NULL,
                replay_blob_path TEXT,
                mod_source TEXT,
                mod_hash TEXT,
                community_mod_name TEXT
            )
            '''
        )
        replay_columns = {row['name'] for row in conn.execute('PRAGMA table_info(match_replays)').fetchall()}
        if 'mod_source' not in replay_columns:
            conn.execute('ALTER TABLE match_replays ADD COLUMN mod_source TEXT')
        if 'mod_hash' not in replay_columns:
            conn.execute('ALTER TABLE match_replays ADD COLUMN mod_hash TEXT')
        if 'community_mod_name' not in replay_columns:
            conn.execute('ALTER TABLE match_replays ADD COLUMN community_mod_name TEXT')
        if 'replay_blob_path' not in replay_columns:
            conn.execute('ALTER TABLE match_replays ADD COLUMN replay_blob_path TEXT')
        if 'replay_prefix' not in replay_columns:
            conn.execute("ALTER TABLE match_replays ADD COLUMN replay_prefix TEXT DEFAULT 'R'")
        conn.execute(
            "UPDATE match_replays SET replay_prefix = 'R' WHERE replay_prefix IS NULL OR TRIM(replay_prefix) = ''"
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS replay_mod_blobs (
                sha256 TEXT PRIMARY KEY,
                source TEXT,
                public_url TEXT,
                name TEXT,
                author TEXT,
                version TEXT,
                created_at TEXT NOT NULL,
                json_size INTEGER NOT NULL,
                json_blob BLOB NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS replay_card_def_snapshots (
                sha256 TEXT PRIMARY KEY,
                game_version TEXT,
                git_sha TEXT,
                created_at TEXT NOT NULL,
                json_size INTEGER NOT NULL,
                json_blob BLOB NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS replay_dependencies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                replay_id INTEGER NOT NULL,
                dep_type TEXT NOT NULL,
                dep_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_match_replays_created_at ON match_replays(created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_match_replays_match_id ON match_replays(match_id, id DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_match_replays_mode ON match_replays(mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_replay_dependencies_replay_id ON replay_dependencies(replay_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_replay_dependencies_hash ON replay_dependencies(dep_type, dep_hash)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS replay_holds (
                replay_id INTEGER PRIMARY KEY,
                reason TEXT,
                created_by TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT,
                FOREIGN KEY(replay_id) REFERENCES match_replays(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_replay_holds_expires ON replay_holds(expires_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_draft_stats (
                mode TEXT NOT NULL,
                rank_tier INTEGER NOT NULL DEFAULT 0,
                card_id TEXT NOT NULL,
                shown_count INTEGER NOT NULL DEFAULT 0,
                picked_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mode, rank_tier, card_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_stats_mode ON card_draft_stats(mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_stats_rate ON card_draft_stats(picked_count, shown_count)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_draft_win_stats (
                mode TEXT NOT NULL,
                rank_tier INTEGER NOT NULL DEFAULT 0,
                card_id TEXT NOT NULL,
                picked_games INTEGER NOT NULL DEFAULT 0,
                win_games INTEGER NOT NULL DEFAULT 0,
                draw_games INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mode, rank_tier, card_id)
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS gr_match_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id INTEGER,
                season_id TEXT NOT NULL,
                mode TEXT,
                played_at TEXT NOT NULL,
                participant_ids_json TEXT NOT NULL,
                team_a_ids_json TEXT NOT NULL,
                team_b_ids_json TEXT NOT NULL,
                winner_side INTEGER,
                is_draw INTEGER DEFAULT 0,
                repeat_count INTEGER DEFAULT 0,
                repeat_factor REAL DEFAULT 1.0,
                total_deltas_json TEXT NOT NULL,
                season_deltas_json TEXT NOT NULL,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_gr_match_results_played ON gr_match_results(played_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_gr_match_results_season ON gr_match_results(season_id, played_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_gr_match_results_match ON gr_match_results(match_id)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS gr_match_settlements (
                match_id INTEGER PRIMARY KEY,
                request_fingerprint TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS gr_daily_snapshots (
                snapshot_date TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                season_id TEXT NOT NULL,
                season_gr REAL NOT NULL,
                total_gr REAL NOT NULL,
                season_ranked_games INTEGER NOT NULL DEFAULT 0,
                total_ranked_games INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                PRIMARY KEY (snapshot_date, user_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_gr_daily_snapshots_user ON gr_daily_snapshots(user_id, snapshot_date)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS gr_rating_archives (
                user_id INTEGER NOT NULL,
                era_id TEXT NOT NULL,
                season_id TEXT NOT NULL,
                season_gr REAL NOT NULL,
                total_gr REAL NOT NULL,
                highest_gr REAL NOT NULL,
                season_ranked_games INTEGER NOT NULL DEFAULT 0,
                total_ranked_games INTEGER NOT NULL DEFAULT 0,
                archived_at TEXT NOT NULL,
                PRIMARY KEY (user_id, era_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_gr_rating_archives_era ON gr_rating_archives(era_id, archived_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS gr_season_activity_rewards (
                user_id INTEGER NOT NULL,
                season_id TEXT NOT NULL,
                next_season_id TEXT NOT NULL,
                season_gr REAL NOT NULL,
                valid_matches INTEGER NOT NULL,
                random_value REAL NOT NULL,
                reward_dew INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, season_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_gr_season_activity_rewards_season '
            'ON gr_season_activity_rewards(season_id, created_at)'
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_win_stats_mode ON card_draft_win_stats(mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_win_stats_rate ON card_draft_win_stats(win_games, picked_games)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_draft_stats_weekly (
                week_start TEXT NOT NULL,
                mode TEXT NOT NULL,
                rank_tier INTEGER NOT NULL DEFAULT 0,
                card_id TEXT NOT NULL,
                shown_count INTEGER NOT NULL DEFAULT 0,
                picked_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (week_start, mode, rank_tier, card_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_stats_weekly_week_mode ON card_draft_stats_weekly(week_start, mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_stats_weekly_rate ON card_draft_stats_weekly(week_start, picked_count, shown_count)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS card_draft_win_stats_weekly (
                week_start TEXT NOT NULL,
                mode TEXT NOT NULL,
                rank_tier INTEGER NOT NULL DEFAULT 0,
                card_id TEXT NOT NULL,
                picked_games INTEGER NOT NULL DEFAULT 0,
                win_games INTEGER NOT NULL DEFAULT 0,
                draw_games INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (week_start, mode, rank_tier, card_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_win_stats_weekly_week_mode ON card_draft_win_stats_weekly(week_start, mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_card_draft_win_stats_weekly_rate ON card_draft_win_stats_weekly(week_start, win_games, picked_games)')
        # 段位维度迁移（2026-10-11）：四张卡牌统计表把 rank_tier 纳入主键，
        # 旧库缺列时重建（历史数据以 rank_tier=0「未知段位」保留）。
        for _stats_table, _value_cols in (
            ('card_draft_stats', 'shown_count, picked_count'),
            ('card_draft_win_stats', 'picked_games, win_games, draw_games'),
            ('card_draft_stats_weekly', 'shown_count, picked_count'),
            ('card_draft_win_stats_weekly', 'picked_games, win_games, draw_games'),
        ):
            _cols = {row['name'] for row in conn.execute(f'PRAGMA table_info({_stats_table})').fetchall()}
            if not _cols or 'rank_tier' in _cols:
                continue
            _week_prefix = 'week_start, ' if 'week_start' in _cols else ''
            conn.execute(f'ALTER TABLE {_stats_table} RENAME TO {_stats_table}__legacy_rank')
            conn.execute(
                f'''
                CREATE TABLE {_stats_table} (
                    {_week_prefix}mode TEXT NOT NULL,
                    rank_tier INTEGER NOT NULL DEFAULT 0,
                    card_id TEXT NOT NULL,
                    {_value_cols.replace('shown_count', 'shown_count INTEGER NOT NULL DEFAULT 0').replace('picked_count', 'picked_count INTEGER NOT NULL DEFAULT 0').replace('picked_games', 'picked_games INTEGER NOT NULL DEFAULT 0').replace('win_games', 'win_games INTEGER NOT NULL DEFAULT 0').replace('draw_games', 'draw_games INTEGER NOT NULL DEFAULT 0')},
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY ({_week_prefix}mode, rank_tier, card_id)
                )
                '''
            )
            conn.execute(
                f'INSERT INTO {_stats_table} ({_week_prefix}mode, rank_tier, card_id, {_value_cols}, updated_at) '
                f'SELECT {_week_prefix}mode, 0, card_id, {_value_cols}, updated_at FROM {_stats_table}__legacy_rank'
            )
            conn.execute(f'DROP TABLE {_stats_table}__legacy_rank')
            print(f'[startup] 卡牌统计表已迁移：{_stats_table} 增加 rank_tier 维度（历史数据归入未知段位）', flush=True)
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS opening_event_pick_stats (
                mode TEXT NOT NULL,
                event_id TEXT NOT NULL,
                shown_count INTEGER NOT NULL DEFAULT 0,
                picked_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mode, event_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_pick_stats_mode ON opening_event_pick_stats(mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_pick_stats_rate ON opening_event_pick_stats(picked_count, shown_count)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS opening_event_win_stats (
                mode TEXT NOT NULL,
                event_id TEXT NOT NULL,
                picked_games INTEGER NOT NULL DEFAULT 0,
                win_games INTEGER NOT NULL DEFAULT 0,
                draw_games INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mode, event_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_win_stats_mode ON opening_event_win_stats(mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_win_stats_rate ON opening_event_win_stats(win_games, picked_games)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS opening_event_pick_stats_weekly (
                week_start TEXT NOT NULL,
                mode TEXT NOT NULL,
                event_id TEXT NOT NULL,
                shown_count INTEGER NOT NULL DEFAULT 0,
                picked_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (week_start, mode, event_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_pick_stats_weekly_week_mode ON opening_event_pick_stats_weekly(week_start, mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_pick_stats_weekly_rate ON opening_event_pick_stats_weekly(week_start, picked_count, shown_count)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS opening_event_win_stats_weekly (
                week_start TEXT NOT NULL,
                mode TEXT NOT NULL,
                event_id TEXT NOT NULL,
                picked_games INTEGER NOT NULL DEFAULT 0,
                win_games INTEGER NOT NULL DEFAULT 0,
                draw_games INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (week_start, mode, event_id)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_win_stats_weekly_week_mode ON opening_event_win_stats_weekly(week_start, mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_opening_event_win_stats_weekly_rate ON opening_event_win_stats_weekly(week_start, win_games, picked_games)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reporter_user_id INTEGER NOT NULL,
                reporter_username TEXT NOT NULL,
                target_user_id INTEGER,
                target_username TEXT,
                object_type TEXT NOT NULL,
                object_id TEXT NOT NULL,
                category TEXT NOT NULL,
                reason_text TEXT,
                status TEXT DEFAULT 'pending',
                risk_level INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_by TEXT,
                resolution_note TEXT,
                FOREIGN KEY(reporter_user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reports_status_created ON reports(status, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reports_reporter_created ON reports(reporter_user_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reports_object ON reports(object_type, object_id, category, created_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS report_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_id INTEGER NOT NULL,
                evidence_type TEXT NOT NULL,
                data_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(report_id) REFERENCES reports(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_report_evidence_report ON report_evidence(report_id)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS moderation_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_username TEXT,
                target_user_id INTEGER,
                target_username TEXT,
                action_type TEXT NOT NULL,
                reason TEXT,
                duration_seconds INTEGER,
                created_at TEXT NOT NULL,
                expires_at TEXT,
                related_report_id INTEGER,
                FOREIGN KEY(target_user_id) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(related_report_id) REFERENCES reports(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_moderation_actions_target ON moderation_actions(target_user_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_moderation_actions_active ON moderation_actions(action_type, expires_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS reputation_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                business_id TEXT NOT NULL UNIQUE,
                user_id INTEGER,
                link_group_id INTEGER,
                delta INTEGER NOT NULL,
                value_before INTEGER NOT NULL,
                value_after INTEGER NOT NULL,
                reason_code TEXT NOT NULL,
                match_id INTEGER,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                reputation_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                CHECK((user_id IS NOT NULL) != (link_group_id IS NOT NULL)),
                CHECK(value_before BETWEEN 0 AND 100),
                CHECK(value_after BETWEEN 0 AND 100),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reputation_ledger_user ON reputation_ledger(user_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reputation_ledger_group ON reputation_ledger(link_group_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reputation_ledger_date ON reputation_ledger(reputation_date, reason_code)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS team_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id INTEGER NOT NULL,
                generic_report_id INTEGER,
                reporter_user_id INTEGER NOT NULL,
                target_user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending_confirmation'
                    CHECK(status IN ('pending_confirmation', 'confirmed', 'withdrawn', 'expired', 'revoked')),
                reason_text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                confirmation_expires_at TEXT NOT NULL,
                confirmed_by_user_id INTEGER,
                confirmed_at TEXT,
                resolved_at TEXT,
                resolution_note TEXT NOT NULL DEFAULT '',
                UNIQUE(match_id, reporter_user_id, target_user_id),
                FOREIGN KEY(match_id) REFERENCES matches(id) ON DELETE CASCADE,
                FOREIGN KEY(generic_report_id) REFERENCES reports(id) ON DELETE SET NULL,
                FOREIGN KEY(reporter_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(target_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(confirmed_by_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_team_reports_status_expiry ON team_reports(status, confirmation_expires_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_team_reports_participants ON team_reports(reporter_user_id, target_user_id, created_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS team_report_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_report_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                actor_user_id INTEGER,
                actor_name TEXT NOT NULL DEFAULT '',
                old_status TEXT,
                new_status TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(team_report_id) REFERENCES team_reports(id) ON DELETE CASCADE,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_team_report_audit_report ON team_report_audit(team_report_id, id)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_identity_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                device_hash TEXT NOT NULL DEFAULT '',
                network_hash TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL,
                event_day TEXT NOT NULL,
                is_registration INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, device_hash, network_hash, source, event_day),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_identity_device ON account_identity_events(device_hash, event_day, user_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_identity_network ON account_identity_events(network_hash, event_day, user_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_identity_user_created ON account_identity_events(user_id, created_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_login_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                device_hash TEXT NOT NULL DEFAULT '',
                network_hash TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL,
                overlap_user_ids_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_login_events_user_created ON account_login_events(user_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_login_events_device_created ON account_login_events(device_hash, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_login_events_network_created ON account_login_events(network_hash, created_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK(status IN ('confirmed', 'appealed', 'dismissed')),
                reputation INTEGER NOT NULL DEFAULT 85 CHECK(reputation BETWEEN 0 AND 100),
                highest_total_gr REAL NOT NULL DEFAULT 0,
                risk_score INTEGER NOT NULL DEFAULT 0,
                rule_version TEXT NOT NULL,
                last_recovery_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                closed_at TEXT
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_members (
                group_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'removed')),
                joined_at TEXT NOT NULL,
                removed_at TEXT,
                PRIMARY KEY(group_id, user_id),
                FOREIGN KEY(group_id) REFERENCES account_link_groups(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_account_link_member_one_active ON account_link_members(user_id) WHERE status = 'active'")
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_link_members_group ON account_link_members(group_id, status, user_id)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_decisions (
                user_id_low INTEGER NOT NULL,
                user_id_high INTEGER NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('none', 'suspected', 'probable', 'confirmed', 'dismissed', 'appealed')),
                risk_score INTEGER NOT NULL,
                categories_json TEXT NOT NULL,
                reasons_json TEXT NOT NULL,
                input_fingerprint TEXT NOT NULL,
                recompute_id TEXT NOT NULL,
                rule_version TEXT NOT NULL,
                group_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(user_id_low, user_id_high),
                FOREIGN KEY(user_id_low) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id_high) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(group_id) REFERENCES account_link_groups(id) ON DELETE SET NULL,
                CHECK(user_id_low < user_id_high)
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_link_decisions_state ON account_link_decisions(state, risk_score DESC, updated_at DESC)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_decision_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recompute_id TEXT NOT NULL UNIQUE,
                user_id_low INTEGER NOT NULL,
                user_id_high INTEGER NOT NULL,
                old_state TEXT,
                new_state TEXT NOT NULL,
                risk_score INTEGER NOT NULL,
                categories_json TEXT NOT NULL,
                reasons_json TEXT NOT NULL,
                input_fingerprint TEXT NOT NULL,
                rule_version TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_appeals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL,
                appellant_user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'accepted', 'rejected')),
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_by TEXT,
                resolution_note TEXT,
                FOREIGN KEY(group_id) REFERENCES account_link_groups(id) ON DELETE CASCADE,
                FOREIGN KEY(appellant_user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_link_appeals_status ON account_link_appeals(status, created_at DESC)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS account_link_admin_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER,
                action TEXT NOT NULL,
                actor_user_id INTEGER,
                actor_username TEXT NOT NULL,
                reason TEXT NOT NULL,
                old_value_json TEXT NOT NULL DEFAULT '{}',
                new_value_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(group_id) REFERENCES account_link_groups(id) ON DELETE SET NULL,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_account_link_admin_audit_group ON account_link_admin_audit(group_id, created_at DESC)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS ip_bans (
                ip TEXT PRIMARY KEY,
                reason TEXT,
                created_at TEXT NOT NULL,
                banned_by TEXT,
                expires_at TEXT,
                active INTEGER DEFAULT 1
            )
            '''
        )
        match_columns = {row['name'] for row in conn.execute('PRAGMA table_info(matches)').fetchall()}
        if 'player_ids_json' not in match_columns:
            conn.execute('ALTER TABLE matches ADD COLUMN player_ids_json TEXT')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_matches_id_desc ON matches(id DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_matches_started_at ON matches(started_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_matches_ended_at ON matches(ended_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_ip_bans_active ON ip_bans(active, expires_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT,
                channel TEXT,
                sender_user_id INTEGER,
                sender_name TEXT,
                message TEXT NOT NULL,
                normalized_message TEXT,
                risk_level INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                hidden INTEGER DEFAULT 0
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_chat_messages_created ON chat_messages(created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_chat_messages_room ON chat_messages(room_id, created_at)')
        # 「按房间取最近 N 条」（大厅聊天缓存恢复等）是 WHERE room_id=? ORDER BY id DESC，
        # 旧索引按 created_at 排序，SQLite 只能把整个房间的消息读出来再排序
        # （lobby:release 当时 86,858 条 → 启动恢复实测 10.3 秒）。
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_chat_messages_room_id '
            'ON chat_messages(room_id, id DESC)'
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_chat_messages_sender ON chat_messages(sender_user_id, created_at)')
        chat_message_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(chat_messages)').fetchall()
        }
        if 'recalled_at' not in chat_message_columns:
            conn.execute('ALTER TABLE chat_messages ADD COLUMN recalled_at TEXT')
        if 'recalled_by' not in chat_message_columns:
            conn.execute('ALTER TABLE chat_messages ADD COLUMN recalled_by TEXT')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS muted_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                muted_until TEXT,
                reason TEXT,
                created_at TEXT NOT NULL,
                muted_by TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_muted_users_until ON muted_users(muted_until)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS dm_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_low_id INTEGER NOT NULL,
                user_high_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(user_low_id, user_high_id),
                FOREIGN KEY(user_low_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(user_high_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dm_threads_low ON dm_threads(user_low_id, updated_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dm_threads_high ON dm_threads(user_high_id, updated_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS dm_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL,
                sender_user_id INTEGER NOT NULL,
                recipient_user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                normalized_message TEXT,
                risk_level INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                read_at TEXT,
                hidden INTEGER DEFAULT 0,
                FOREIGN KEY(thread_id) REFERENCES dm_threads(id) ON DELETE CASCADE,
                FOREIGN KEY(sender_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(recipient_user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dm_messages_thread ON dm_messages(thread_id, created_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_dm_messages_recipient ON dm_messages(recipient_user_id, read_at, created_at)')
        # GB-391：客户端设置账号侧备份——部分国产浏览器的隐私模式会随机清
        # localStorage，设置“莫名变更”。gtn_* 设置键镜像到账号，登录时恢复。
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS client_settings (
                user_id INTEGER PRIMARY KEY,
                settings_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS feedback_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                replay_id INTEGER,
                category TEXT,
                title TEXT,
                status TEXT DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                user_read_at TEXT,
                staff_read_at TEXT,
                closed_at TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        feedback_thread_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(feedback_threads)').fetchall()
        }
        if 'replay_id' not in feedback_thread_columns:
            conn.execute('ALTER TABLE feedback_threads ADD COLUMN replay_id INTEGER')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_feedback_threads_user ON feedback_threads(user_id, updated_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_feedback_threads_status ON feedback_threads(status, updated_at)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_feedback_threads_replay ON feedback_threads(replay_id, updated_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS feedback_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL,
                sender_user_id INTEGER NOT NULL,
                sender_name TEXT NOT NULL,
                sender_role TEXT,
                message TEXT NOT NULL,
                normalized_message TEXT,
                risk_level INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                hidden INTEGER DEFAULT 0,
                FOREIGN KEY(thread_id) REFERENCES feedback_threads(id) ON DELETE CASCADE,
                FOREIGN KEY(sender_user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_feedback_messages_thread ON feedback_messages(thread_id, created_at)')
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                status TEXT NOT NULL,
                author_user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                normalized_body TEXT,
                risk_level INTEGER DEFAULT 0,
                replay_id TEXT,
                game_version TEXT,
                fix_version TEXT,
                priority INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                sort_order REAL NOT NULL DEFAULT 0,
                visible INTEGER NOT NULL DEFAULT 1,
                author_read_at TEXT,
                staff_read_at TEXT,
                author_private_read_at TEXT,
                staff_private_read_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                status_changed_at TEXT,
                closed_at TEXT,
                FOREIGN KEY(author_user_id) REFERENCES users(id)
            )
            '''
        )
        public_issue_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(public_issues)').fetchall()
        }
        if 'author_read_at' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN author_read_at TEXT')
        if 'staff_read_at' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN staff_read_at TEXT')
        if 'author_private_read_at' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN author_private_read_at TEXT')
        if 'staff_private_read_at' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN staff_private_read_at TEXT')
        if 'game_version' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN game_version TEXT')
        if 'fix_version' not in public_issue_columns:
            conn.execute('ALTER TABLE public_issues ADD COLUMN fix_version TEXT')
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issues_kind_status '
            'ON public_issues(kind, status, updated_at)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issues_author '
            'ON public_issues(author_user_id, created_at)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issues_staff_queue '
            'ON public_issues(kind, visible, pinned, priority, sort_order, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                author_user_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                normalized_body TEXT,
                risk_level INTEGER DEFAULT 0,
                hidden INTEGER DEFAULT 0,
                hidden_by_user_id INTEGER,
                hidden_at TEXT,
                created_at TEXT NOT NULL,
                edited_at TEXT,
                parent_comment_id INTEGER,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        # 反馈 #329：回复评论——已存在的表补列
        try:
            conn.execute('ALTER TABLE public_issue_comments ADD COLUMN parent_comment_id INTEGER')
        except Exception:
            pass
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_comments_issue '
            'ON public_issue_comments(issue_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_votes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                invalidated_by INTEGER,
                invalidated_at TEXT,
                UNIQUE(issue_id, user_id),
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_votes_issue '
            'ON public_issue_votes(issue_id, active)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_votes_user '
            'ON public_issue_votes(user_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_vote_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                reason_code TEXT,
                actor_user_id INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_vote_events_user '
            'ON public_issue_vote_events(user_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_private_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                sender_user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                normalized_message TEXT,
                risk_level INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_private_issue '
            'ON public_issue_private_messages(issue_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_staff_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                staff_user_id INTEGER NOT NULL,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_staff_notes_issue '
            'ON public_issue_staff_notes(issue_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                actor_user_id INTEGER NOT NULL,
                from_status TEXT,
                to_status TEXT NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_status_history_issue '
            'ON public_issue_status_history(issue_id, id)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_tags (
                issue_id INTEGER NOT NULL,
                tag TEXT NOT NULL,
                PRIMARY KEY(issue_id, tag),
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_tags_tag '
            'ON public_issue_tags(tag, issue_id)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_issue_id INTEGER NOT NULL,
                to_issue_id INTEGER NOT NULL,
                relation TEXT NOT NULL
                    CHECK(relation IN ('related', 'duplicates', 'fix_caused')),
                note TEXT,
                created_by_user_id INTEGER,
                created_at TEXT NOT NULL,
                UNIQUE(from_issue_id, to_issue_id, relation),
                FOREIGN KEY(from_issue_id) REFERENCES public_issues(id) ON DELETE CASCADE,
                FOREIGN KEY(to_issue_id) REFERENCES public_issues(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_links_from '
            'ON public_issue_links(from_issue_id, created_at)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_links_to '
            'ON public_issue_links(to_issue_id, created_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_watchers (
                issue_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT,
                PRIMARY KEY(issue_id, user_id),
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_watchers_user '
            'ON public_issue_watchers(user_id, last_seen_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_issue_reopen_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                issue_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                replay_id TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'accepted', 'rejected')),
                created_at TEXT NOT NULL,
                reviewed_by_user_id INTEGER,
                reviewed_at TEXT,
                staff_viewed_at TEXT,
                review_note TEXT,
                FOREIGN KEY(issue_id) REFERENCES public_issues(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_reopen_requests_issue '
            'ON public_issue_reopen_requests(issue_id, status, created_at)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_public_issue_reopen_requests_status '
            'ON public_issue_reopen_requests(status, created_at)'
        )
        reopen_request_columns = {
            row['name']
            for row in conn.execute(
                'PRAGMA table_info(public_issue_reopen_requests)'
            ).fetchall()
        }
        if 'staff_viewed_at' not in reopen_request_columns:
            conn.execute(
                'ALTER TABLE public_issue_reopen_requests '
                'ADD COLUMN staff_viewed_at TEXT'
            )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS public_release_states (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                last_version TEXT,
                last_git_sha TEXT,
                last_finalized_at TEXT
            )
            '''
        )
        release_state_columns = {
            row['name']
            for row in conn.execute(
                'PRAGMA table_info(public_release_states)'
            ).fetchall()
        }
        if 'last_git_sha' not in release_state_columns:
            conn.execute(
                'ALTER TABLE public_release_states '
                'ADD COLUMN last_git_sha TEXT'
            )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS content_disables (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content_type TEXT NOT NULL,
                content_id TEXT NOT NULL,
                scope_mode TEXT NOT NULL DEFAULT 'all',
                reason TEXT NOT NULL DEFAULT '',
                disabled_by TEXT NOT NULL DEFAULT 'adminconsole',
                disabled_at TEXT NOT NULL,
                expires_at TEXT,
                updated_at TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                UNIQUE(content_type, content_id, scope_mode)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_content_disables_active '
            'ON content_disables(active, content_type, scope_mode, expires_at)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_runs (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                seed TEXT NOT NULL,
                content_version TEXT NOT NULL,
                state_version INTEGER NOT NULL DEFAULT 1,
                manual_save_count INTEGER NOT NULL DEFAULT 0,
                manual_load_count INTEGER NOT NULL DEFAULT 0,
                state_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_runs_user_updated '
            'ON story_runs(user_id, updated_at DESC)'
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_story_runs_one_active "
            "ON story_runs(user_id) WHERE status = 'active'"
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_run_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                action_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES story_runs(id) ON DELETE CASCADE,
                UNIQUE(run_id, action_id),
                UNIQUE(run_id, sequence)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_run_actions_run '
            'ON story_run_actions(run_id, sequence)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_coop_parties (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'forming'
                    CHECK(status IN ('forming', 'active', 'completed', 'abandoned')),
                max_players INTEGER NOT NULL DEFAULT 2
                    CHECK(max_players BETWEEN 2 AND 4),
                invite_code_hash TEXT NOT NULL UNIQUE
                    CHECK(length(invite_code_hash) = 64),
                revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                closed_at TEXT,
                CHECK(
                    (status IN ('forming', 'active') AND closed_at IS NULL)
                    OR
                    (status IN ('completed', 'abandoned') AND closed_at IS NOT NULL)
                )
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_coop_parties_updated '
            'ON story_coop_parties(status, updated_at DESC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_coop_party_members (
                party_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                seat INTEGER NOT NULL CHECK(seat BETWEEN 0 AND 3),
                party_role TEXT NOT NULL CHECK(party_role IN ('leader', 'member')),
                membership_status TEXT NOT NULL DEFAULT 'active'
                    CHECK(membership_status IN ('active', 'left')),
                joined_at TEXT NOT NULL,
                left_at TEXT,
                PRIMARY KEY(party_id, user_id, seat),
                UNIQUE(party_id, user_id),
                UNIQUE(party_id, seat),
                FOREIGN KEY(party_id) REFERENCES story_coop_parties(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE RESTRICT,
                CHECK(
                    (seat = 0 AND party_role = 'leader')
                    OR
                    (seat > 0 AND party_role = 'member')
                ),
                CHECK(
                    (membership_status = 'active' AND left_at IS NULL)
                    OR
                    (membership_status = 'left' AND left_at IS NOT NULL)
                )
            )
            '''
        )
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_story_coop_members_one_active '
            'ON story_coop_party_members(user_id) WHERE membership_status = \'active\''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_coop_members_party '
            'ON story_coop_party_members(party_id, membership_status, seat)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_coop_runs (
                id TEXT PRIMARY KEY,
                party_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'completed', 'abandoned')),
                schema_version INTEGER NOT NULL CHECK(schema_version = 10),
                seed TEXT NOT NULL,
                content_version TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
                state_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(id, party_id),
                FOREIGN KEY(party_id) REFERENCES story_coop_parties(id) ON DELETE CASCADE,
                CHECK(
                    (status = 'active' AND completed_at IS NULL)
                    OR
                    (status IN ('completed', 'abandoned') AND completed_at IS NOT NULL)
                )
            )
            '''
        )
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_story_coop_runs_one_active '
            'ON story_coop_runs(party_id) WHERE status = \'active\''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_coop_runs_party_updated '
            'ON story_coop_runs(party_id, updated_at DESC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_coop_run_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                party_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                sequence INTEGER NOT NULL CHECK(sequence > 0),
                action_id TEXT NOT NULL,
                actor_user_id INTEGER NOT NULL,
                actor_seat INTEGER NOT NULL CHECK(actor_seat BETWEEN 0 AND 3),
                action_type TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
                payload_json TEXT NOT NULL,
                receipt_json TEXT NOT NULL,
                resulting_revision INTEGER NOT NULL CHECK(resulting_revision > 1),
                created_at TEXT NOT NULL,
                UNIQUE(party_id, actor_user_id, action_id),
                UNIQUE(run_id, sequence),
                UNIQUE(run_id, resulting_revision),
                FOREIGN KEY(run_id, party_id)
                    REFERENCES story_coop_runs(id, party_id) ON DELETE CASCADE,
                FOREIGN KEY(party_id, actor_user_id, actor_seat)
                    REFERENCES story_coop_party_members(party_id, user_id, seat)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_coop_actions_run '
            'ON story_coop_run_actions(run_id, sequence)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_manual_saves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                slot_index INTEGER NOT NULL,
                source_state_version INTEGER NOT NULL,
                state_json TEXT NOT NULL,
                stage INTEGER NOT NULL DEFAULT 1,
                floor INTEGER NOT NULL DEFAULT 1,
                node_id TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES story_runs(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                UNIQUE(run_id, slot_index)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_manual_saves_run '
            'ON story_manual_saves(run_id, slot_index)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_bank_accounts (
                user_id INTEGER PRIMARY KEY,
                deposit INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_discoveries (
                user_id INTEGER NOT NULL,
                content_type TEXT NOT NULL,
                content_id TEXT NOT NULL,
                variant TEXT NOT NULL DEFAULT 'base',
                first_run_id TEXT,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                seen_count INTEGER NOT NULL DEFAULT 1,
                viewed_at TEXT,
                PRIMARY KEY(user_id, content_type, content_id, variant),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_discoveries_user_seen '
            'ON story_discoveries(user_id, first_seen_at DESC)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_discoveries_unread '
            'ON story_discoveries(user_id, viewed_at, first_seen_at DESC)'
        )
        story_run_columns = {
            row['name'] for row in conn.execute('PRAGMA table_info(story_runs)').fetchall()
        }
        if 'manual_save_count' not in story_run_columns:
            conn.execute(
                'ALTER TABLE story_runs ADD COLUMN manual_save_count INTEGER NOT NULL DEFAULT 0'
            )
        if 'manual_load_count' not in story_run_columns:
            conn.execute(
                'ALTER TABLE story_runs ADD COLUMN manual_load_count INTEGER NOT NULL DEFAULT 0'
            )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_progress (
                user_id INTEGER NOT NULL,
                character_id TEXT NOT NULL,
                difficulty TEXT NOT NULL,
                standard_clears INTEGER NOT NULL DEFAULT 0 CHECK(standard_clears >= 0),
                boss_rush_clears INTEGER NOT NULL DEFAULT 0 CHECK(boss_rush_clears >= 0),
                first_cleared_at TEXT,
                last_cleared_at TEXT,
                PRIMARY KEY(user_id, character_id, difficulty),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_character_plays (
                user_id INTEGER NOT NULL,
                character_id TEXT NOT NULL,
                plays INTEGER NOT NULL DEFAULT 0 CHECK(plays >= 0),
                first_played_at TEXT,
                last_played_at TEXT,
                PRIMARY KEY(user_id, character_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_progress_completions (
                source_kind TEXT NOT NULL CHECK(source_kind IN ('solo', 'coop')),
                source_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                character_id TEXT NOT NULL,
                difficulty TEXT NOT NULL,
                journey_mode TEXT NOT NULL CHECK(journey_mode IN ('standard', 'boss_rush')),
                completed_at TEXT NOT NULL,
                PRIMARY KEY(source_kind, source_id, user_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_progress_user '
            'ON story_progress(user_id, character_id, difficulty)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_admin_mutations (
                operation_id TEXT PRIMARY KEY,
                actor TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                target_kind TEXT NOT NULL,
                target_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                command_json TEXT NOT NULL,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL,
                before_revision INTEGER,
                after_revision INTEGER,
                created_at TEXT NOT NULL,
                undone_at TEXT,
                undone_by TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_admin_mutations_user_created '
            'ON story_admin_mutations(user_id, created_at DESC)'
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_story_admin_mutations_target '
            'ON story_admin_mutations(target_kind, target_id, created_at DESC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS story_data_contract_state (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                story_content_version TEXT NOT NULL,
                coop_story_content_version TEXT NOT NULL,
                story_rules_version INTEGER,
                reset_at TEXT NOT NULL
            )
            '''
        )
        contract_columns = {
            row['name']
            for row in conn.execute(
                'PRAGMA table_info(story_data_contract_state)'
            ).fetchall()
        }
        if 'story_rules_version' not in contract_columns:
            conn.execute(
                'ALTER TABLE story_data_contract_state '
                'ADD COLUMN story_rules_version INTEGER'
            )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 120),
                body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 4000),
                state TEXT NOT NULL DEFAULT 'draft'
                    CHECK(state IN ('draft', 'published', 'retracted')),
                pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1)),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                created_by INTEGER,
                updated_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                published_at TEXT,
                retracted_at TEXT,
                FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(updated_by) REFERENCES users(id) ON DELETE SET NULL,
                CHECK(ends_at IS NULL OR ends_at > starts_at)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_announcements_feed '
            'ON community_announcements(state, pinned DESC, starts_at DESC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_polls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL CHECK(length(question) BETWEEN 1 AND 240),
                state TEXT NOT NULL DEFAULT 'draft'
                    CHECK(state IN ('draft', 'published', 'closed', 'retracted')),
                feed_visibility TEXT NOT NULL DEFAULT 'auto'
                    CHECK(feed_visibility IN ('auto', 'show', 'hide')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                reminder_hours INTEGER NOT NULL DEFAULT 24
                    CHECK(reminder_hours BETWEEN 1 AND 168),
                created_by INTEGER,
                updated_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                published_at TEXT,
                closed_at TEXT,
                retracted_at TEXT,
                FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(updated_by) REFERENCES users(id) ON DELETE SET NULL,
                CHECK(ends_at > starts_at)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_polls_feed '
            'ON community_polls(state, starts_at DESC, ends_at DESC)'
        )
        poll_columns = {
            row['name']
            for row in conn.execute(
                'PRAGMA table_info(community_polls)'
            ).fetchall()
        }
        if 'pinned' not in poll_columns:
            # 2026-10-22：投票置顶（与公告同款）
            conn.execute(
                'ALTER TABLE community_polls '
                'ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1))'
            )
        if 'feed_visibility' not in poll_columns:
            conn.execute(
                'ALTER TABLE community_polls '
                "ADD COLUMN feed_visibility TEXT NOT NULL DEFAULT 'auto'"
            )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_poll_options (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                poll_id INTEGER NOT NULL,
                position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 7),
                label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 160),
                UNIQUE(poll_id, position),
                UNIQUE(id, poll_id),
                FOREIGN KEY(poll_id) REFERENCES community_polls(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_poll_votes (
                poll_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                option_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(poll_id, user_id),
                FOREIGN KEY(poll_id) REFERENCES community_polls(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(option_id, poll_id)
                    REFERENCES community_poll_options(id, poll_id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_poll_votes_option '
            'ON community_poll_votes(poll_id, option_id)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_reads (
                user_id INTEGER NOT NULL,
                content_type TEXT NOT NULL
                    CHECK(content_type IN ('announcement', 'poll')),
                content_id INTEGER NOT NULL,
                read_at TEXT NOT NULL,
                PRIMARY KEY(user_id, content_type, content_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_changelog_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_id INTEGER NOT NULL UNIQUE,
                title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 120),
                body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 4000),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'applied', 'discarded')),
                created_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(announcement_id)
                    REFERENCES community_announcements(id) ON DELETE CASCADE,
                FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_chains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 120),
                description TEXT NOT NULL
                    CHECK(length(description) BETWEEN 1 AND 4000),
                state TEXT NOT NULL DEFAULT 'draft'
                    CHECK(state IN ('draft', 'published', 'closed', 'retracted')),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                created_by INTEGER,
                updated_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                published_at TEXT,
                closed_at TEXT,
                retracted_at TEXT,
                FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(updated_by) REFERENCES users(id) ON DELETE SET NULL,
                CHECK(ends_at IS NULL OR ends_at > starts_at)
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_chains_feed '
            'ON community_chains(state, starts_at DESC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_chain_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chain_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 500),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(chain_id, user_id),
                FOREIGN KEY(chain_id) REFERENCES community_chains(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_chain_entries_chain '
            'ON community_chain_entries(chain_id, id ASC)'
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_chain_reads (
                user_id INTEGER NOT NULL,
                chain_id INTEGER NOT NULL,
                read_at TEXT NOT NULL,
                PRIMARY KEY(user_id, chain_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(chain_id) REFERENCES community_chains(id) ON DELETE CASCADE
            )
            '''
        )
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS community_ops_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_user_id INTEGER,
                actor_username TEXT NOT NULL CHECK(length(actor_username) BETWEEN 1 AND 80),
                actor_role TEXT NOT NULL CHECK(length(actor_role) BETWEEN 1 AND 32),
                action TEXT NOT NULL CHECK(length(action) BETWEEN 1 AND 64),
                object_type TEXT NOT NULL CHECK(length(object_type) BETWEEN 1 AND 32),
                object_id TEXT NOT NULL CHECK(length(object_id) BETWEEN 1 AND 80),
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            '''
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_community_ops_audit_created '
            'ON community_ops_audit(created_at DESC, id DESC)'
        )
        conn.execute('''CREATE TABLE IF NOT EXISTS pvp_economy_accounts (
            user_id INTEGER PRIMARY KEY REFERENCES users(id),
            valid_games INTEGER NOT NULL DEFAULT 0 CHECK(valid_games>=0),
            win_streak INTEGER NOT NULL DEFAULT 0 CHECK(win_streak>=0),
            initialized_at TEXT NOT NULL)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS user_mod_unlock_choices (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            mod_filename TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(user_id, mod_filename))''')
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_user_mod_unlock_choices_user '
            'ON user_mod_unlock_choices(user_id, created_at, mod_filename)'
        )
        conn.execute('''CREATE TABLE IF NOT EXISTS pvp_reward_settlements (
            settlement_key TEXT PRIMARY KEY, match_id INTEGER NOT NULL REFERENCES matches(id),
            request_fingerprint TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS pvp_reward_participants (
            settlement_key TEXT NOT NULL REFERENCES pvp_reward_settlements(settlement_key),
            user_id INTEGER NOT NULL REFERENCES users(id), opponent_ids_json TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount>=0), outcome TEXT NOT NULL, played_at TEXT NOT NULL,
            PRIMARY KEY(settlement_key,user_id))''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_pvp_rewards_user_date ON pvp_reward_participants(user_id,played_at)')
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_pvp_rewards_match ON pvp_reward_settlements(match_id)')
        conn.execute('''INSERT OR IGNORE INTO pvp_economy_accounts(user_id,valid_games,win_streak,initialized_at)
            SELECT id,MAX(0,COALESCE(games_played,0)),0,? FROM users''', (utc_now(),))
        reputation_today = datetime.now(reputation_timezone).date().isoformat()
        reputation_now = utc_now()
        conn.execute(
            '''
            UPDATE users
            SET reputation = MIN(?, MAX(0, COALESCE(reputation, ?))),
                reputation_initialized_at = COALESCE(reputation_initialized_at, ?),
                reputation_last_recovery_date = COALESCE(reputation_last_recovery_date, ?)
            ''',
            (reputation_max, reputation_initial, reputation_now, reputation_today),
        )
        conn.execute(
            '''
            INSERT OR IGNORE INTO reputation_ledger (
                business_id, user_id, link_group_id, delta, value_before, value_after,
                reason_code, metadata_json, reputation_date, created_at
            )
            SELECT 'reputation:init:user:' || id, id, NULL, 0, reputation, reputation,
                   'initialization', '{}', ?, ?
            FROM users
            ''',
            (reputation_today, reputation_now),
        )
        migrate_story_data_for_contract_if_needed_conn(
            conn,
            story_content_version,
            coop_story_content_version,
            story_rules_version,
        )
        migrate_paid_thorn_dew_to_golden_conn(conn)
        # Battle Pass still creates its ledger lazily on new databases.
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'battle_pass_xp_ledger'"
        ).fetchone() is not None:
            conn.execute(STORY_XP_HISTORY_INDEX_SQL)
        conn.commit()
