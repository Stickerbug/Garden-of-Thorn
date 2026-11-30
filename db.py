import json
import hashlib
import gzip
import math
import colorsys
import os
import secrets
import re
import sqlite3
import time
import random

from gtn.rules import rank_system as _rank
from contextlib import closing
from collections import Counter
from datetime import datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash
from gtn.storage import achievements as _achievement_storage
from gtn.storage import moderation as _moderation_storage
from gtn.storage import chat_messages as _chat_messages
from gtn.storage import leaderboard as _leaderboard_storage
from gtn.storage import legacy_feedback as _legacy_feedback
from gtn.storage import match_projection as _match_projection
from gtn.storage import story_coop as _story_coop_storage
from gtn.storage import story_progress as _story_progress_storage
from gtn.storage import story_runs as _story_runs_storage
from gtn.storage import direct_messages as _direct_messages
from gtn.storage import friendships as _friendships
from gtn.storage import rank_cards as _rank_cards
from gtn.storage import rank_settlement as _rank_settlement
from gtn.storage import thorn_dew_checkin as _thorn_dew_checkin
from gtn.storage import card_stats as _card_stats_storage
from gtn.storage import rank_gr as _rank_gr_storage
from gtn.storage import admin_accounts as _admin_accounts_storage
from gtn.storage.direct_messages import _dm_unread_count_conn as _dm_unread_count_conn
from gtn.storage.chat_messages import _row_to_chat_message as _row_to_chat_message
from gtn.storage.keybindings import (
    KEYBINDING_ACTION_IDS as KEYBINDING_ACTION_IDS,
    KEYBINDING_CODE_RE as KEYBINDING_CODE_RE,
    KEYBINDING_FIXED_CODES as KEYBINDING_FIXED_CODES,
    KEYBINDINGS_SCHEMA_VERSION as KEYBINDINGS_SCHEMA_VERSION,
    _keybindings_from_row,
    _normalize_keybinding_code as _normalize_keybinding_code,
    get_user_keybindings as _get_user_keybindings,
    normalize_user_keybindings as normalize_user_keybindings,
    update_user_keybindings as _update_user_keybindings,
)
from gtn.content.text_moderation import check_nickname_risk
from gtn.content.title_shop_catalog import TITLE_SHOP_CATALOG
from gtn.content.title_styles import (
    TITLE_COLOR_TOKENS as TITLE_STYLE_COLOR_TOKENS,
    normalize_title_color as _normalize_title_color_value,
    normalize_title_style,
    parse_title_style,
    solid_title_style,
    title_style_fallback_color,
    title_style_json,
    title_style_plain_text,
    title_style_segment,
)
from gtn.storage import title_editor as _title_editor_storage
from gtn.storage import title_shop as _title_shop_storage
from gtn.storage import titles as _titles_storage
from gtn.storage import schema as _schema_storage
from gtn.storage import achievement_backfill as _achievement_backfill
from gtn.storage import economy_ops as _economy_ops
from gtn.storage import user_accounts as _user_accounts_storage
from gtn.storage import user_roles as _user_roles_storage
from gtn.storage import social_identity as _social_identity_storage
from gtn.storage import client_settings as _client_settings_storage

DEFAULT_DB_PATH = '/var/lib/gtn/gtn.sqlite3'
DB_PATH = os.environ.get('GTN_DB_PATH', DEFAULT_DB_PATH)
try:
    DB_BUSY_TIMEOUT_MS = max(100, min(int(os.environ.get('GTN_DB_BUSY_TIMEOUT_MS', '1500')), 10_000))
except (TypeError, ValueError):
    DB_BUSY_TIMEOUT_MS = 1500
try:
    # 每个连接的 SQLite 页缓存（KB）。默认只有 2MB，对 1.1GB 的库意味着几乎每次
    # 查询都要重新读盘；生产实测冷缓存一次 COUNT 就 2.16s。
    DB_CACHE_SIZE_KB = max(2_000, min(int(os.environ.get('GTN_DB_CACHE_SIZE_KB', '16000')), 262_144))
except (TypeError, ValueError):
    DB_CACHE_SIZE_KB = 16_000
try:
    # 内存映射读取（字节）。0 = 关闭；这里给 256MB，减少 read() 系统调用与拷贝。
    DB_MMAP_SIZE = max(0, min(int(os.environ.get('GTN_DB_MMAP_SIZE', str(256 * 1024 * 1024))), 1_073_741_824))
except (TypeError, ValueError):
    DB_MMAP_SIZE = 256 * 1024 * 1024
try:
    # 慢查询日志阈值（毫秒）。历史上是写死的 500ms，100–400ms 的隐形卡顿看不到；
    # 2026-09-11 起默认降到 250ms，观察一段时间后可再调（环境变量可覆盖）。
    DB_SLOW_THRESHOLD_MS = max(50, min(int(os.environ.get('GTN_DB_SLOW_MS', '250')), 60_000))
except (TypeError, ValueError):
    DB_SLOW_THRESHOLD_MS = 250
TITLE_CATALOG_BACKUP_DIR = os.environ.get(
    'GTN_TITLE_CATALOG_BACKUP_DIR',
    os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), 'title-catalog-backups'),
)
TITLE_CATALOG_REVISION_RETENTION = 500
TITLE_CATALOG_DAILY_BACKUP_DAYS = 180
PLAYER_ID_ALPHABET = '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ'
PLAYER_ID_RE = re.compile(r'^[0-9A-HJ-NP-Z]{6}$')
PLAYER_ID_BLACKLIST_PATH = os.environ.get(
    'GTN_PLAYER_ID_BLACKLIST_PATH',
    os.path.join(os.path.dirname(os.path.abspath(__file__)), 'playerid_blacklist.txt'),
)
_PLAYER_ID_BLACKLIST_CACHE = None
FRIEND_REQUEST_TTL_DAYS = 30
REMEMBER_TOKEN_DAYS = 60
DM_RETENTION_DAYS = 60
DM_THREAD_MAX_BYTES = 100 * 1024
RANKING_MIN_DURATION_SECONDS = int(os.environ.get('GTN_RANKING_MIN_DURATION_SECONDS', '20'))
RANKING_MIN_ACTIONS_PER_SIDE = int(os.environ.get('GTN_RANKING_MIN_ACTIONS_PER_SIDE', '1'))
GR_INITIAL = 1000
GR_SOFT_RESET_RATIO = 0.5
GR_SOFT_RESET_MIN = 850
GR_SOFT_RESET_MAX = 1250
GR_SEASON_ACTIVITY_MIN_VALID_MATCHES = 20
GR_SEASON_ACTIVITY_REWARD_CAP = 100000
GR_SEASON_MIN_GAMES = 8
GR_TOTAL_MIN_GAMES = 20
GR_2V2_FACTOR = 0.85
GR_SEASON_TIMEZONE = timezone(timedelta(hours=8))
GR_RANKED_ERA = 'R1'
REPUTATION_INITIAL = 85
REPUTATION_MAX = 100
REPUTATION_TIMEZONE = timezone(timedelta(hours=8))
ACCOUNT_LINK_RULE_VERSION = '2'
ACCOUNT_LINK_SHARED_NETWORK_USERS = 8
THORN_DEW_TIMEZONE = timezone(timedelta(hours=8))
THORN_DEW_SIGNIN_REWARDS = (40, 45, 50, 55, 60, 70, 100)
THORN_DEW_SIGNIN_REWARDS = (40, 45, 50, 55, 60, 70, 100)

# 每日签到全局修正（2026-10-16 控制台调控）：
# 最终收益 = (基础收益 + 加算修正) × 乘算修正 + 最终加算修正
_SIGNIN_MOD_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS daily_checkin_modifiers (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    additive INTEGER NOT NULL DEFAULT 0,
    multiplicative REAL NOT NULL DEFAULT 1.0,
    final_additive INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
)
"""


def ensure_signin_mod_table(conn):
    conn.execute(_SIGNIN_MOD_TABLE_SQL)
    conn.execute(
        'INSERT OR IGNORE INTO daily_checkin_modifiers (id, additive, multiplicative, final_additive, updated_at) '
        "VALUES (1, 0, 1.0, 0, '1970-01-01T00:00:00Z')"
    )


def get_signin_modifiers():
    """读取签到修正（不存在时为恒等：0/1.0/0）。"""
    with get_db_connection() as conn:
        ensure_signin_mod_table(conn)
        row = conn.execute('SELECT * FROM daily_checkin_modifiers WHERE id = 1').fetchone()
    return {
        'additive': int(row['additive'] or 0),
        'multiplicative': float(row['multiplicative'] or 1.0),
        'final_additive': int(row['final_additive'] or 0),
        'updated_at': str(row['updated_at'] or ''),
    }


def set_signin_modifiers(additive, multiplicative, final_additive):
    """写入签到修正。返回 (modifiers, error)。"""
    try:
        add = int(additive)
        fin = int(final_additive)
        mult = float(multiplicative)
    except (TypeError, ValueError):
        return None, '修正值必须是数字'
    if not -10000 <= add <= 10000:
        return None, '加算修正超出范围（-10000 ~ 10000）'
    if not -10000 <= fin <= 10000:
        return None, '最终加算修正超出范围（-10000 ~ 10000）'
    if not 0.0 <= mult <= 100.0:
        return None, '乘算修正超出范围（0.0 ~ 100.0）'
    now = utc_now()
    with get_db_connection() as conn:
        ensure_signin_mod_table(conn)
        conn.execute(
            'UPDATE daily_checkin_modifiers SET additive = ?, multiplicative = ?, final_additive = ?, updated_at = ? WHERE id = 1',
            (add, mult, fin, now),
        )
        conn.commit()
    return get_signin_modifiers(), None


def _apply_signin_modifiers_conn(conn, base):
    """应用签到修正公式：(基础 + 加算) × 乘算 + 最终加算。下限 0。"""
    ensure_signin_mod_table(conn)
    row = conn.execute('SELECT * FROM daily_checkin_modifiers WHERE id = 1').fetchone()
    if row is None:
        return max(0, int(base))
    add = int(row['additive'] or 0)
    mult = float(row['multiplicative'] or 1.0)
    fin = int(row['final_additive'] or 0)
    return max(0, int((int(base) + add) * mult + fin))


# 荆露获取全局倍率（2026-10-18 控制台调控）：作用于玩家一切游戏内荆露获取
# （对局奖励/签到/成就/赛季活动/故事通关/休闲花园与小游戏结算/段位结算），
# 不影响管理员直发与消费扣减。入账 = round(数量 × 倍率)，下限 0。
_DEW_GAIN_MOD_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS dew_gain_modifiers (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    multiplicative REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL
)
"""


def ensure_dew_gain_mod_table(conn):
    conn.execute(_DEW_GAIN_MOD_TABLE_SQL)
    conn.execute(
        'INSERT OR IGNORE INTO dew_gain_modifiers (id, multiplicative, updated_at) '
        "VALUES (1, 1.0, '1970-01-01T00:00:00Z')"
    )


def get_dew_gain_modifiers():
    """读取荆露获取倍率（不存在时为恒等 1.0）。"""
    with get_db_connection() as conn:
        ensure_dew_gain_mod_table(conn)
        row = conn.execute('SELECT * FROM dew_gain_modifiers WHERE id = 1').fetchone()
    return {
        'multiplicative': float(row['multiplicative'] or 1.0),
        'updated_at': str(row['updated_at'] or ''),
    }


def set_dew_gain_modifiers(multiplicative):
    """写入荆露获取倍率。返回 (modifiers, error)。"""
    try:
        mult = float(multiplicative)
    except (TypeError, ValueError):
        return None, '倍率必须是数字'
    if not 0.0 <= mult <= 100.0:
        return None, '倍率超出范围（0.0 ~ 100.0）'
    now = utc_now()
    with get_db_connection() as conn:
        ensure_dew_gain_mod_table(conn)
        conn.execute(
            'UPDATE dew_gain_modifiers SET multiplicative = ?, updated_at = ? WHERE id = 1',
            (mult, now),
        )
        conn.commit()
    return get_dew_gain_modifiers(), None


def dew_gain_multiplier_conn(conn):
    """当前荆露获取倍率（带 conn 读取，事务内一致）。"""
    try:
        ensure_dew_gain_mod_table(conn)
        row = conn.execute('SELECT multiplicative FROM dew_gain_modifiers WHERE id = 1').fetchone()
        if row is not None:
            return float(row['multiplicative'] or 1.0)
    except Exception:
        pass
    return 1.0


def scale_dew_gain_conn(conn, amount):
    """按全局倍率换算玩家荆露获取（round，下限 0）。倍率 1.0 时原样返回。"""
    try:
        amount = int(amount or 0)
    except (TypeError, ValueError):
        return 0
    if amount <= 0:
        return 0
    mult = dew_gain_multiplier_conn(conn)
    if mult == 1.0:
        return amount
    return max(0, int(round(amount * mult)))

THORN_DEW_MODE_REWARDS = {
    '1v1': 60,
    '2v2': 60,
    'random_deck': 25,
    'urf': 25,
}
THORN_DEW_WIN_BONUS = 40
THORN_DEW_DRAW_BONUS = 0
ACHIEVEMENT_TYPES = {
    'milestone': {'color': '#5aa469'},
    'battle': {'color': '#b94d5a'},
    'mode': {'color': '#5278b8'},
    'social': {'color': '#b08a33'},
    'hidden': {'color': '#7257a8'},
    'easter_egg': {'color': '#d05fa0'},
}
ACHIEVEMENT_DEFS = [
    {'id': 'games_10', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 I', 'name_en': 'Gardener Path I', 'description_cn': '完成10场有效对局。', 'description_en': 'Complete 10 valid matches.', 'target': 10, 'metric': 'games_played', 'reward_dew': 200},
    {'id': 'games_20', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 II', 'name_en': 'Gardener Path II', 'description_cn': '完成20场有效对局。', 'description_en': 'Complete 20 valid matches.', 'target': 20, 'metric': 'games_played', 'reward_dew': 300},
    {'id': 'games_50', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 III', 'name_en': 'Gardener Path III', 'description_cn': '完成50场有效对局。', 'description_en': 'Complete 50 valid matches.', 'target': 50, 'metric': 'games_played', 'reward_dew': 500},
    {'id': 'games_100', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 IV', 'name_en': 'Gardener Path IV', 'description_cn': '完成100场有效对局。', 'description_en': 'Complete 100 valid matches.', 'target': 100, 'metric': 'games_played', 'reward_dew': 800},
    {'id': 'games_200', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 V', 'name_en': 'Gardener Path V', 'description_cn': '完成200场有效对局。', 'description_en': 'Complete 200 valid matches.', 'target': 200, 'metric': 'games_played', 'reward_dew': 1200},
    {'id': 'games_500', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 VI', 'name_en': 'Gardener Path VI', 'description_cn': '完成500场有效对局。', 'description_en': 'Complete 500 valid matches.', 'target': 500, 'metric': 'games_played', 'reward_dew': 2000},
    {'id': 'games_1000', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 VII', 'name_en': 'Gardener Path VII', 'description_cn': '完成1000场有效对局。', 'description_en': 'Complete 1000 valid matches.', 'target': 1000, 'metric': 'games_played', 'reward_dew': 3500},
    {'id': 'cards_played_100', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 I', 'name_en': 'Cards in Motion I', 'description_cn': '累计成功打出100张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 100 cards, regardless of where they go afterward.', 'target': 100, 'metric': 'cards_played_total', 'reward_dew': 200},
    {'id': 'cards_played_500', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 II', 'name_en': 'Cards in Motion II', 'description_cn': '累计成功打出500张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 500 cards, regardless of where they go afterward.', 'target': 500, 'metric': 'cards_played_total', 'reward_dew': 600},
    {'id': 'cards_played_1000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 III', 'name_en': 'Cards in Motion III', 'description_cn': '累计成功打出1000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 1,000 cards, regardless of where they go afterward.', 'target': 1000, 'metric': 'cards_played_total', 'reward_dew': 900},
    {'id': 'cards_played_2000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 IV', 'name_en': 'Cards in Motion IV', 'description_cn': '累计成功打出2000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 2,000 cards, regardless of where they go afterward.', 'target': 2000, 'metric': 'cards_played_total', 'reward_dew': 1500},
    {'id': 'cards_played_5000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 V', 'name_en': 'Cards in Motion V', 'description_cn': '累计成功打出5000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 5,000 cards, regardless of where they go afterward.', 'target': 5000, 'metric': 'cards_played_total', 'reward_dew': 2500},
    {'id': 'cards_played_10000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 VI', 'name_en': 'Cards in Motion VI', 'description_cn': '累计成功打出10000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 10,000 cards, regardless of where they go afterward.', 'target': 10000, 'metric': 'cards_played_total', 'reward_dew': 3500},
    {'id': 'cards_played_20000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 VII', 'name_en': 'Cards in Motion VII', 'description_cn': '累计成功打出20000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 20,000 cards, regardless of where they go afterward.', 'target': 20000, 'metric': 'cards_played_total', 'reward_dew': 5000},
    {'id': 'damage_output_500', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 I', 'name_en': 'Overwhelming Force I', 'description_cn': '累计造成500点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 500 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 500, 'metric': 'damage_output_total', 'reward_dew': 250},
    {'id': 'damage_output_2000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 II', 'name_en': 'Overwhelming Force II', 'description_cn': '累计造成2000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 2,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 2000, 'metric': 'damage_output_total', 'reward_dew': 600},
    {'id': 'damage_output_10000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 III', 'name_en': 'Overwhelming Force III', 'description_cn': '累计造成10000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 10,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 10000, 'metric': 'damage_output_total', 'reward_dew': 1500},
    {'id': 'damage_output_50000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 IV', 'name_en': 'Overwhelming Force IV', 'description_cn': '累计造成50000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 50,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 50000, 'metric': 'damage_output_total', 'reward_dew': 3500},
    {'id': 'dodge_damage_100', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 I', 'name_en': 'Through the Flowers Untouched I', 'description_cn': '累计通过闪避免除100点物理伤害。', 'description_en': 'Prevent 100 physical damage with Dodge.', 'target': 100, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 250},
    {'id': 'dodge_damage_250', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 II', 'name_en': 'Through the Flowers Untouched II', 'description_cn': '累计通过闪避免除250点物理伤害。', 'description_en': 'Prevent 250 physical damage with Dodge.', 'target': 250, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 400},
    {'id': 'dodge_damage_500', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 III', 'name_en': 'Through the Flowers Untouched III', 'description_cn': '累计通过闪避免除500点物理伤害。', 'description_en': 'Prevent 500 physical damage with Dodge.', 'target': 500, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 600},
    {'id': 'dodge_damage_1000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 IV', 'name_en': 'Through the Flowers Untouched IV', 'description_cn': '累计通过闪避免除1000点物理伤害。', 'description_en': 'Prevent 1,000 physical damage with Dodge.', 'target': 1000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 900},
    {'id': 'dodge_damage_2000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 V', 'name_en': 'Through the Flowers Untouched V', 'description_cn': '累计通过闪避免除2000点物理伤害。', 'description_en': 'Prevent 2,000 physical damage with Dodge.', 'target': 2000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 1400},
    {'id': 'dodge_damage_5000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 VI', 'name_en': 'Through the Flowers Untouched VI', 'description_cn': '累计通过闪避免除5000点物理伤害。', 'description_en': 'Prevent 5,000 physical damage with Dodge.', 'target': 5000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 2400},
    {'id': 'dodge_damage_10000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 VII', 'name_en': 'Through the Flowers Untouched VII', 'description_cn': '累计通过闪避免除10000点物理伤害。', 'description_en': 'Prevent 10,000 physical damage with Dodge.', 'target': 10000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 3500},
    {'id': 'wins_10', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 I', 'name_en': 'Blooming Wins I', 'description_cn': '赢得10场有效对局。', 'description_en': 'Win 10 valid matches.', 'target': 10, 'metric': 'wins', 'reward_dew': 250},
    {'id': 'wins_20', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 II', 'name_en': 'Blooming Wins II', 'description_cn': '赢得20场有效对局。', 'description_en': 'Win 20 valid matches.', 'target': 20, 'metric': 'wins', 'reward_dew': 400},
    {'id': 'wins_50', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 III', 'name_en': 'Blooming Wins III', 'description_cn': '赢得50场有效对局。', 'description_en': 'Win 50 valid matches.', 'target': 50, 'metric': 'wins', 'reward_dew': 700},
    {'id': 'wins_100', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 IV', 'name_en': 'Blooming Wins IV', 'description_cn': '赢得100场有效对局。', 'description_en': 'Win 100 valid matches.', 'target': 100, 'metric': 'wins', 'reward_dew': 1100},
    {'id': 'wins_200', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 V', 'name_en': 'Blooming Wins V', 'description_cn': '赢得200场有效对局。', 'description_en': 'Win 200 valid matches.', 'target': 200, 'metric': 'wins', 'reward_dew': 1800},
    {'id': 'wins_500', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 VI', 'name_en': 'Blooming Wins VI', 'description_cn': '赢得500场有效对局。', 'description_en': 'Win 500 valid matches.', 'target': 500, 'metric': 'wins', 'reward_dew': 3000},
    {'id': 'losses_10', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 I', 'name_en': 'Consolation Prize I', 'description_cn': '累计经历10场失败。', 'description_en': 'Accumulate 10 losses.', 'target': 10, 'metric': 'losses', 'reward_dew': 120},
    {'id': 'losses_20', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 II', 'name_en': 'Consolation Prize II', 'description_cn': '累计经历20场失败。', 'description_en': 'Accumulate 20 losses.', 'target': 20, 'metric': 'losses', 'reward_dew': 200},
    {'id': 'losses_50', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 III', 'name_en': 'Consolation Prize III', 'description_cn': '累计经历50场失败。', 'description_en': 'Accumulate 50 losses.', 'target': 50, 'metric': 'losses', 'reward_dew': 350},
    {'id': 'losses_100', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 IV', 'name_en': 'Consolation Prize IV', 'description_cn': '累计经历100场失败。', 'description_en': 'Accumulate 100 losses.', 'target': 100, 'metric': 'losses', 'reward_dew': 550},
    {'id': 'losses_200', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 V', 'name_en': 'Consolation Prize V', 'description_cn': '累计经历200场失败。', 'description_en': 'Accumulate 200 losses.', 'target': 200, 'metric': 'losses', 'reward_dew': 900},
    {'id': 'losses_500', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 VI', 'name_en': 'Consolation Prize VI', 'description_cn': '累计经历500场失败。', 'description_en': 'Accumulate 500 losses.', 'target': 500, 'metric': 'losses', 'reward_dew': 1500},
    {'id': 'draws_1', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 I', 'name_en': 'Evenly Matched I', 'description_cn': '达成1场平局。', 'description_en': 'Finish 1 match in a draw.', 'target': 1, 'metric': 'draws', 'reward_dew': 100},
    {'id': 'draws_2', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 II', 'name_en': 'Evenly Matched II', 'description_cn': '累计达成2场平局。', 'description_en': 'Accumulate 2 draws.', 'target': 2, 'metric': 'draws', 'reward_dew': 250},
    {'id': 'draws_5', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 III', 'name_en': 'Evenly Matched III', 'description_cn': '累计达成5场平局。', 'description_en': 'Accumulate 5 draws.', 'target': 5, 'metric': 'draws', 'reward_dew': 400},
    {'id': 'draws_10', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 IV', 'name_en': 'Evenly Matched IV', 'description_cn': '累计达成10场平局。', 'description_en': 'Accumulate 10 draws.', 'target': 10, 'metric': 'draws', 'reward_dew': 650},
    {'id': 'draws_20', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 V', 'name_en': 'Evenly Matched V', 'description_cn': '累计达成20场平局。', 'description_en': 'Accumulate 20 draws.', 'target': 20, 'metric': 'draws', 'reward_dew': 1100},
    {'id': 'draws_30', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 VI', 'name_en': 'Evenly Matched VI', 'description_cn': '累计达成30场平局。', 'description_en': 'Accumulate 30 draws.', 'target': 30, 'metric': 'draws', 'reward_dew': 1800},
    {'id': 'draws_50', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 VII', 'name_en': 'Evenly Matched VII', 'description_cn': '累计达成50场平局。', 'description_en': 'Accumulate 50 draws.', 'target': 50, 'metric': 'draws', 'reward_dew': 2600},
    {'id': 'first_win', 'type': 'battle', 'name_cn': '第一朵花', 'name_en': 'First Bloom', 'description_cn': '赢得第一场有效对局。', 'description_en': 'Win your first valid match.', 'target': 1, 'metric': 'wins', 'reward_dew': 150},
    {'id': 'first_1v1_win', 'type': 'mode', 'name_cn': '单挑胜者', 'name_en': 'Duel Winner', 'description_cn': '赢得一场1v1对局。', 'description_en': 'Win a 1v1 match.', 'target': 1, 'metric': 'mode_1v1_win', 'reward_dew': 200},
    {'id': 'first_2v2_win', 'type': 'mode', 'name_cn': '共同花园', 'name_en': 'Shared Garden', 'description_cn': '赢得一场2v2对局。', 'description_en': 'Win a 2v2 match.', 'target': 1, 'metric': 'mode_2v2_win', 'reward_dew': 250},
    {'id': 'first_random_deck_win', 'type': 'mode', 'name_cn': '随机也赢', 'name_en': 'Random Winner', 'description_cn': '赢得一场随机卡组对局。', 'description_en': 'Win a Random Deck match.', 'target': 1, 'metric': 'mode_random_deck_win', 'reward_dew': 200},
    {'id': 'first_urf_win', 'type': 'mode', 'name_cn': '火力压制', 'name_en': 'Firepower Victory', 'description_cn': '赢得一场无限火力对局。', 'description_en': 'Win an Infinite Fire match.', 'target': 1, 'metric': 'mode_urf_win', 'reward_dew': 200},
    {'id': 'backwater_win', 'type': 'battle', 'name_cn': '背水一战', 'name_en': 'Last Stand', 'description_cn': '1v1中，在无敌时击败对手。', 'description_en': 'In 1v1, defeat your opponent while invincible.', 'target': 1, 'metric': 'flag_backwater_win', 'reward_dew': 700},
    {'id': 'revive_leaf_win', 'type': 'battle', 'name_cn': '复苏之叶', 'name_en': 'Leaf of Revival', 'description_cn': '用世界树之叶复活玩家，并最终获胜。', 'description_en': 'Revive a player with Yggdrasil and win.', 'target': 1, 'metric': 'flag_revive_leaf_win', 'reward_dew': 700},
    {'id': 'no_thorn_win', 'type': 'battle', 'name_cn': '不靠攻击', 'name_en': 'No Thorns Needed', 'description_cn': '赢得一局，自己全局没有打出Thorn牌，且对方没有投降。', 'description_en': 'Win a match without playing Thorn cards and without the opponent surrendering.', 'target': 1, 'metric': 'flag_no_thorn_win', 'reward_dew': 500},
    {'id': 'one_hp_win', 'type': 'battle', 'name_cn': '起死回生', 'name_en': 'Back from the Brink', 'description_cn': '本局中曾经H降到5或以下，且没有触发过无敌，最后赢得对局。', 'description_en': 'Drop to 5 H or lower during a match without triggering invincibility, then win.', 'target': 1, 'metric': 'flag_one_hp_win', 'reward_dew': 600},
    {'id': 'last_one_win', 'type': 'battle', 'name_cn': '最后一人', 'name_en': 'Last One Standing', 'description_cn': '2v2中，队友前6回合阵亡后最终获胜。', 'description_en': 'In 2v2, win after your teammate is defeated within the first 6 rounds.', 'target': 1, 'metric': 'flag_last_one_win', 'reward_dew': 700},
    {'id': 'fire_30', 'type': 'battle', 'name_cn': '烧开水', 'name_en': 'Boiling Point', 'description_cn': '使一名敌方玩家拥有30或更多层灼烧。', 'description_en': 'Make an enemy have 30 or more Fire.', 'target': 1, 'metric': 'flag_fire_30', 'reward_dew': 400},
    {'id': 'poison_30', 'type': 'battle', 'name_cn': '绝命毒师', 'name_en': 'Poison Master', 'description_cn': '使一名敌方玩家拥有30或更多层中毒。', 'description_en': 'Make an enemy have 30 or more Poison.', 'target': 1, 'metric': 'flag_poison_30', 'reward_dew': 400},
    {'id': 'one_hit_60', 'type': 'battle', 'name_cn': '一击必杀', 'name_en': 'One-Hit Strike', 'description_cn': '一击造成60点或更多实际伤害。', 'description_en': 'Deal 60 or more actual damage in one hit.', 'target': 1, 'metric': 'flag_one_hit_60', 'reward_dew': 500},
    {'id': 'self_caused_death', 'type': 'battle', 'name_cn': '自刎归天', 'name_en': 'Self-Made End', 'description_cn': '因自己出牌导致的反伤或效果伤害死亡。', 'description_en': 'Die from reflected or effect damage caused by your own play.', 'target': 1, 'metric': 'flag_self_caused_death', 'reward_dew': 300},
    {'id': 'blitz_win', 'type': 'battle', 'name_cn': '闪电战', 'name_en': 'Blitz', 'description_cn': '在4回合内结束战斗并获胜。', 'description_en': 'Win within 4 rounds.', 'target': 1, 'metric': 'flag_blitz_win', 'reward_dew': 500},
    {'id': 'a_plus_win', 'type': 'battle', 'name_cn': 'A+', 'name_en': 'A+', 'description_cn': '获胜时H大于等于开局时H。', 'description_en': 'Win with H at least equal to your starting H.', 'target': 1, 'metric': 'flag_a_plus_win', 'reward_dew': 400},
    {'id': 'first_five_rounds_clean', 'type': 'battle', 'name_cn': '完美而潇洒的花花', 'name_en': 'Graceful Flower', 'description_cn': '对局前5回合H没有降低，并最终获胜。', 'description_en': 'Win after keeping your H from dropping during the first 5 rounds.', 'target': 1, 'metric': 'flag_first_five_rounds_clean', 'reward_dew': 450},
    {'id': 'fifteen_cards_turn', 'type': 'battle', 'name_cn': '无限？', 'name_en': 'Infinite?', 'description_cn': '一回合内打出15张或更多牌。', 'description_en': 'Play 15 or more cards in one turn.', 'target': 1, 'metric': 'flag_15_cards_turn', 'reward_dew': 600},
    {'id': 'fifteen_e_turn', 'type': 'battle', 'name_cn': '永恒', 'name_en': 'Eternity', 'description_cn': '一回合内回复15点或更多E。', 'description_en': 'Gain 15 or more E in one turn.', 'target': 1, 'metric': 'flag_15e_turn', 'reward_dew': 350},
    {'id': 'same_card_10', 'type': 'battle', 'name_cn': '钟爱', 'name_en': 'Favorite', 'description_cn': '在一局游戏中，使同一张卡牌进入弃牌堆7次或更多。', 'description_en': 'Make the same card instance enter the discard pile 7 or more times in one match.', 'target': 1, 'metric': 'flag_same_card_10', 'reward_dew': 700},
    {'id': 'heal_100', 'type': 'battle', 'name_cn': '重生', 'name_en': 'Rebirth', 'description_cn': '在一局中累计回复100点或更多H。', 'description_en': 'Heal 100 or more H in one match.', 'target': 1, 'metric': 'flag_heal_100', 'reward_dew': 400},
    {'id': 'same_name_streak_5', 'type': 'battle', 'name_cn': '重影', 'name_en': 'Afterimage', 'description_cn': '连续打出5张除轻以外的同名卡牌。', 'description_en': 'Play 5 cards with the same name in a row, excluding Light.', 'target': 1, 'metric': 'flag_same_name_streak_5', 'reward_dew': 500},
    {'id': 'perfect_zero_win_5', 'series': 'perfect_zero', 'type': 'battle', 'name_cn': '完美击杀', 'name_en': 'Perfect Kill', 'description_cn': '1v1中，使敌方H正好等于0获胜5次。', 'description_en': 'In 1v1, win with the enemy H exactly 0 five times.', 'target': 5, 'metric': 'flag_perfect_zero_win', 'reward_dew': 800},
    {'id': 'scrap_destroyer', 'type': 'battle', 'name_cn': '破铜烂铁', 'name_en': 'Scrap Breaker', 'description_cn': '1局内摧毁7个或更多装备。', 'description_en': 'Destroy 7 or more equipment in one match.', 'target': 1, 'metric': 'flag_equipment_destroy_7', 'reward_dew': 550},
    {'id': 'early_prevention', 'type': 'battle', 'name_cn': '防微杜渐', 'name_en': 'Early Prevention', 'description_cn': '一局内反制6次或更多。', 'description_en': 'Counter 6 or more times in one match.', 'target': 1, 'metric': 'flag_counter_6', 'reward_dew': 800},
    {'id': 'poison_fire_dual', 'type': 'battle', 'name_cn': '毒火双修', 'name_en': 'Poison and Fire', 'description_cn': '使一名敌方玩家同时拥有至少15层中毒和15层灼烧。', 'description_en': 'Make an enemy have at least 15 Poison and 15 Fire at the same time.', 'target': 1, 'metric': 'flag_poison_fire_dual_15', 'reward_dew': 750},
    {'id': 'fire_frost_dual', 'type': 'battle', 'name_cn': '冰火两重天', 'name_en': 'Two Heavens of Ice and Fire', 'description_cn': '使一名敌方玩家同时拥有至少10层灼烧和30层霜冻。', 'description_en': 'Make an enemy have at least 10 Fire and 30 Frost at the same time.', 'target': 1, 'metric': 'flag_fire_frost_dual', 'reward_dew': 800},
    {'id': 'barren_field', 'type': 'battle', 'name_cn': '寸草不生', 'name_en': 'Barren Field', 'description_cn': '使一名敌方玩家的手牌、抽牌堆、弃牌堆合计为10张或更少。', 'description_en': 'Make an enemy have 10 or fewer cards total in hand, deck, and discard.', 'target': 1, 'metric': 'flag_enemy_cards_10', 'reward_dew': 650},
    {'id': 'team_double_resources', 'type': 'battle', 'name_cn': '彼竭我盈', 'name_en': 'Their Exhaustion, Our Fullness', 'description_cn': '非2v2双人对局中，自己的H、E、M曾同时达到对手的2倍或更多。', 'description_en': 'In a non-2v2 two-player match, have your H, E, and M simultaneously reach at least twice your opponent’s values at any moment.', 'target': 1, 'metric': 'flag_team_double_resources', 'reward_dew': 600},
    {'id': 'enemy_attack_blocked_5', 'type': 'battle', 'name_cn': '转攻为守', 'name_en': 'Turn Attack to Defense', 'description_cn': '单局累计使一名敌方玩家获得过5或更多层禁攻。', 'description_en': 'In one match, make an enemy gain 5 or more total Attack Blocked layers.', 'target': 1, 'metric': 'flag_enemy_attack_blocked_5', 'reward_dew': 500},
    {'id': 'untargetable_3', 'type': 'battle', 'name_cn': '遁迹匿影', 'name_en': 'Vanish into Shadow', 'description_cn': '单局累计获得过3或更多层不可选中。', 'description_en': 'In one match, gain 3 or more total Untargetable layers.', 'target': 1, 'metric': 'flag_untargetable_3', 'reward_dew': 450},
    {'id': 'over_defense', 'type': 'battle', 'name_cn': '过度防御', 'name_en': 'Over Defense', 'description_cn': '对局中，自己曾经拥有20或更多层护甲。', 'description_en': 'Have 20 or more Armor at any point in a match.', 'target': 1, 'metric': 'flag_armor_20', 'reward_dew': 450},
    {'id': 'deep_roots', 'type': 'hidden', 'hidden': True, 'name_cn': '根系发达', 'name_en': 'Deep Roots', 'description_cn': '同时装备4个或更多装备。', 'description_en': 'Have 4 or more equipment at the same time.', 'target': 1, 'metric': 'flag_max_equipment_5', 'reward_dew': 500},
    {'id': 'calculated_finish', 'type': 'hidden', 'hidden': True, 'name_cn': '精打细算', 'name_en': 'Calculated Finish', 'description_cn': '1v1中，对手死亡时自己的E和M均为0。', 'description_en': 'In 1v1, win while your E and M are both 0 when the opponent dies.', 'target': 1, 'metric': 'flag_1v1_zero_resources_win', 'reward_dew': 750},
    {'id': 'enemy_6_statuses', 'type': 'hidden', 'hidden': True, 'name_cn': '狂乱的鸡尾酒', 'name_en': 'Mad Cocktail', 'description_cn': '使一名敌方玩家同时拥有6个或更多不同状态。', 'description_en': 'Make an enemy have 6 or more different statuses at once.', 'target': 1, 'metric': 'flag_enemy_6_statuses', 'reward_dew': 700},
    {'id': 'solo_status_25', 'type': 'hidden', 'hidden': True, 'name_cn': '为什么会变成这样呢？', 'name_en': 'How Did It Come to This?', 'description_cn': '在单人训练场，使双方玩家状态总数为30或更多。', 'description_en': 'In Solo Training, make both players have 30 or more total status types.', 'target': 1, 'metric': 'flag_solo_status_25', 'reward_dew': 600},
    {'id': 'creative_mode_mana_pool', 'type': 'easter_egg', 'hidden': True, 'invisible_until_unlocked': True, 'name_cn': '永恒魔力池', 'name_en': 'The Everlasting Guilty Pool', 'description_cn': '选择魔力加速配装后，在对局中使用拟态复制一张带有共生的拟态。', 'description_en': 'After choosing Magic Acceleration, use Mimic to copy a Mimic with Symbiosis.', 'target': 1, 'metric': 'flag_creative_mode_mana_pool', 'reward_dew': 800},
]


def _load_achievement_i18n():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'achievement_i18n.json')
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return
    entries = payload.get('achievements') if isinstance(payload, dict) else {}
    if not isinstance(entries, dict):
        return
    for item in ACHIEVEMENT_DEFS:
        localized = entries.get(str(item.get('id') or ''))
        if not isinstance(localized, dict):
            continue
        names = localized.get('name') if isinstance(localized.get('name'), dict) else {}
        descriptions = localized.get('description') if isinstance(localized.get('description'), dict) else {}
        item['name_i18n'] = {
            lang: str(names.get(lang) or names.get('en') or names.get('zh') or item.get('name_en') or item.get('name_cn') or item.get('id') or '')
            for lang in ('zh', 'en', 'fr', 'ja')
        }
        item['description_i18n'] = {
            lang: str(descriptions.get(lang) or descriptions.get('en') or descriptions.get('zh') or item.get('description_en') or item.get('description_cn') or '')
            for lang in ('zh', 'en', 'fr', 'ja')
        }


_load_achievement_i18n()
ACHIEVEMENT_DEF_MAP = {item['id']: item for item in ACHIEVEMENT_DEFS}
_DM_MARK_READ_LAST_AT = {}
AUTO_FRIEND_REQUESTER_NAMES = {'stickerbug', 'netherdog', 'eric'}
ROLE_TYPES = {'admin', 'staff', 'tester', 'contributor', 'sponsor', 'none'}
ROLE_COLOR_TOKENS = {'admin', 'bloom', 'guard', 'thorn', 'root', 'neutral'}
ADMIN_ROLE_USERNAME_KEYS = frozenset({'stickerbug', 'eric', 'netherdog', 'champion'})
TITLE_COLOR_TOKENS = TITLE_STYLE_COLOR_TOKENS
TITLE_MAX_EQUIPPED = 3
TITLE_SHOP_OFFER_COUNT = 8
TITLE_SHOP_REFRESH_BASE_COST = 700
TITLE_SHOP_REFRESH_COST_STEP = 300
TITLE_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_.:-]{0,63}$')
DEFAULT_SKIN_CONFIG = {
    'primary_color': '#FFE763',
    'eye_shape': 'oval',
    'mouth_shape': 'original',
    'skin_id': 'classic',
}
SKIN_EYE_SHAPES = {'oval', 'rectangle', 'diamond', 'hexagon', 'angry', 'coin', 'dizzy'}
SKIN_MOUTH_SHAPES = {'original', 'cat', 'smirk', 'open', 'angry'}
SKIN_IDS = {
    'classic', 'faceless', 'ghost', 'brain_damage', 'corrupted', 'mark', 'nazar',
    'right_angle', 'centipede_head', 'desert_centipede_head', 'evil_centipede_head',
    'tower_curse_ironclad', 'tower_curse_silent', 'tower_curse_defect',
    'tower_curse_necrobinder', 'tower_curse_regent',
}
ROLE_DEFAULTS = {
    'admin': {
        'role_key': 'admin',
        'title': '',
        'color': 'admin',
        'sort_order': 0,
        'can_direct_friend': True,
        'chat_exempt': True,
    },
    'staff': {
        'role_key': 'staff',
        'title': '',
        'color': 'bloom',
        'sort_order': 1,
        'can_direct_friend': True,
        'chat_exempt': True,
    },
    'tester': {
        'role_key': 'tester',
        'title': '测试人员',
        'color': 'thorn',
        'sort_order': 2,
        'can_direct_friend': False,
        'chat_exempt': False,
    },
    'contributor': {
        'role_key': 'contributor',
        'title': '',
        'color': 'guard',
        'sort_order': 3,
        'can_direct_friend': False,
        'chat_exempt': False,
    },
    'sponsor': {
        'role_key': 'sponsor',
        'title': '',
        'color': 'bloom',
        'sort_order': 4,
        'can_direct_friend': False,
        'chat_exempt': False,
    },
    'none': {
        'role_key': 'none',
        'title': '',
        'color': 'neutral',
        'sort_order': 99,
        'can_direct_friend': False,
        'chat_exempt': False,
    },
}
BUILTIN_USER_ROLES = {
    'stickerbug': {
        **ROLE_DEFAULTS['admin'],
        'role_type': 'admin',
        'role_key': 'admin',
    },
    'netherdog': {
        **ROLE_DEFAULTS['staff'],
        'role_type': 'staff',
        'role_key': 'staff',
    },
    'eric': {
        **ROLE_DEFAULTS['staff'],
        'role_type': 'staff',
        'role_key': 'staff',
    },
    'winniepooh': {
        **ROLE_DEFAULTS['contributor'],
        'role_type': 'contributor',
        'role_key': 'contributor',
    },
}


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def utc_now_dt():
    return datetime.now(timezone.utc).replace(microsecond=0)


def utc_iso(value):
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _parse_utc_datetime(value):
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value or '').strip()
        if not text:
            return datetime.now(timezone.utc).replace(microsecond=0)
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        try:
            dt = datetime.fromisoformat(text)
        except Exception:
            return datetime.now(timezone.utc).replace(microsecond=0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def current_week_start():
    today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=today.weekday())).isoformat()


def current_gr_season(now=None):
    dt = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(GR_SEASON_TIMEZONE)
    year = local_dt.year
    month = local_dt.month
    season_id = f'{GR_RANKED_ERA}-S{year}{month:02d}'
    start = datetime(year, month, 1, tzinfo=GR_SEASON_TIMEZONE)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=GR_SEASON_TIMEZONE)
    else:
        end = datetime(year, month + 1, 1, tzinfo=GR_SEASON_TIMEZONE)
    return {
        'id': season_id,
        'name': f'{GR_RANKED_ERA} · {year}-{month:02d}',
        'starts_at': utc_iso(start),
        'ends_at': utc_iso(end - timedelta(seconds=1)),
        'next_starts_at': utc_iso(end),
    }


def week_start_for_iso(value):
    try:
        text = str(value or '').strip()
        if not text:
            return current_week_start()
        dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return (dt.astimezone(timezone.utc).date() - timedelta(days=dt.astimezone(timezone.utc).weekday())).isoformat()
    except Exception:
        return current_week_start()


def format_duration_zh(seconds):
    try:
        value = max(0, int(seconds))
    except (TypeError, ValueError):
        value = 0
    days, rem = divmod(value, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f'{days}天{hours}小时'
    if hours:
        return f'{hours}小时{minutes}分钟'
    if minutes:
        return f'{minutes}分钟{secs}秒'
    return f'{secs}秒'


_FRIEND_CLEANUP_LAST_TS = 0.0
_FRIEND_CLEANUP_INTERVAL_SECONDS = 600

_WAL_KEEPER_CONN = None
_WAL_KEEPER_PATH = ''


def hold_wal_open():
    """Keep one idle connection open so per-request closes stop checkpointing.

    单进程 eventlet 里每个请求都自己开一个连接；SQLite 在“最后一个连接关闭”时会
    做 WAL checkpoint 并删掉 -wal/-shm。生产库副本实测：story 动作提交
    19.2ms（无 keeper）→ 9.9ms（有 keeper）。keeper 只负责占住最后一条连接，
    不参与业务查询。
    """
    global _WAL_KEEPER_CONN, _WAL_KEEPER_PATH
    path = str(DB_PATH or '')
    if _WAL_KEEPER_CONN is not None and _WAL_KEEPER_PATH == path:
        return _WAL_KEEPER_CONN
    release_wal_keeper()
    conn = get_db_connection()
    try:
        conn.execute('SELECT 1').fetchone()
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise
    _WAL_KEEPER_CONN = conn
    _WAL_KEEPER_PATH = path
    return conn


def release_wal_keeper():
    """Close the idle keeper connection (tests / DB path switches)."""
    global _WAL_KEEPER_CONN, _WAL_KEEPER_PATH
    conn = _WAL_KEEPER_CONN
    _WAL_KEEPER_CONN = None
    _WAL_KEEPER_PATH = ''
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def get_db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=DB_BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON;')
    # WAL mode is persistent and is enabled once by init_db(). Reissuing the
    # journal-mode transition for every request connection adds lock work to
    # the hottest read paths and makes request floods more expensive.
    conn.execute(f'PRAGMA busy_timeout={DB_BUSY_TIMEOUT_MS};')
    conn.execute('PRAGMA synchronous=NORMAL;')
    conn.execute('PRAGMA temp_store=MEMORY;')
    conn.execute(f'PRAGMA cache_size=-{DB_CACHE_SIZE_KB};')
    if DB_MMAP_SIZE:
        conn.execute(f'PRAGMA mmap_size={DB_MMAP_SIZE};')
    return conn


def db_slow_log(endpoint='', elapsed_ms=0, sql_tag=''):
    try:
        elapsed = float(elapsed_ms or 0)
    except (TypeError, ValueError):
        elapsed = 0
    if elapsed < DB_SLOW_THRESHOLD_MS:
        return
    print(f'[db_slow] endpoint={endpoint or "-"} elapsed_ms={elapsed:.1f} sql_tag={sql_tag or "-"}', flush=True)


def _load_player_id_blacklist():
    global _PLAYER_ID_BLACKLIST_CACHE
    if _PLAYER_ID_BLACKLIST_CACHE is not None:
        return _PLAYER_ID_BLACKLIST_CACHE
    items = set()
    try:
        with open(PLAYER_ID_BLACKLIST_PATH, 'r', encoding='utf-8', errors='ignore') as handle:
            for line in handle:
                token = str(line or '').strip().upper()
                if token and len(token) <= 6:
                    items.add(token)
    except OSError:
        items = set()
    _PLAYER_ID_BLACKLIST_CACHE = tuple(sorted(items, key=lambda value: (-len(value), value)))
    return _PLAYER_ID_BLACKLIST_CACHE


def validate_player_id(player_id):
    text = str(player_id or '').strip().upper()
    if not PLAYER_ID_RE.fullmatch(text):
        return False
    for idx in range(len(text) - 1):
        if text[idx] == text[idx + 1]:
            return False

    digit_run = 0
    letter_run = 0
    for ch in text:
        if ch.isdigit():
            digit_run += 1
            letter_run = 0
        else:
            letter_run += 1
            digit_run = 0
        if digit_run > 3 or letter_run > 2:
            return False

    for idx in range(len(text) - 2):
        segment = text[idx:idx + 3]
        if not segment.isdigit():
            continue
        numbers = [int(ch) for ch in segment]
        if numbers[1] - numbers[0] == 1 and numbers[2] - numbers[1] == 1:
            return False
        if numbers[1] - numbers[0] == -1 and numbers[2] - numbers[1] == -1:
            return False

    for bad in _load_player_id_blacklist():
        if bad in text:
            return False
    return True


def _make_player_id_candidate():
    return ''.join(secrets.choice(PLAYER_ID_ALPHABET) for _ in range(6))


def generate_player_id(existing=None):
    used = {str(item or '').upper() for item in (existing or []) if item}
    for _ in range(20000):
        candidate = _make_player_id_candidate()
        if candidate not in used and validate_player_id(candidate):
            return candidate
    raise RuntimeError('unable to generate player id')


def _assign_missing_player_ids(conn):
    rows = conn.execute('SELECT id, player_id FROM users').fetchall()
    counts = {}
    for row in rows:
        current = str(row['player_id'] or '').strip().upper()
        if current:
            counts[current] = counts.get(current, 0) + 1
    existing = set(counts)
    for row in rows:
        current = str(row['player_id'] or '').strip().upper()
        if current and validate_player_id(current) and counts.get(current, 0) == 1:
            continue
        player_id = generate_player_id(existing)
        existing.add(player_id)
        conn.execute('UPDATE users SET player_id = ? WHERE id = ?', (player_id, row['id']))


def _role_defaults(role_type):
    normalized = str(role_type or '').strip().lower()
    return dict(ROLE_DEFAULTS.get(normalized) or ROLE_DEFAULTS['contributor'])


def _normalize_role_color(value, fallback='neutral'):
    text = str(value or '').strip().lower()
    if text in ROLE_COLOR_TOKENS:
        return text
    if re.fullmatch(r'#[0-9a-fA-F]{6}', text):
        return text.upper()
    return fallback


def normalize_title_color(value, fallback=None):
    return _titles_storage.normalize_title_color(
        value,
        fallback,
        _normalize_title_color_value=_normalize_title_color_value,
    )


def _normalize_title_id(value):
    return _titles_storage._normalize_title_id(value, title_id_re=TITLE_ID_RE)


def _generated_title_id(name, color):
    return _titles_storage._generated_title_id(name, color)


def _normalize_role_type(value):
    text = str(value or '').strip().lower()
    return text if text in ROLE_TYPES else ''


def _builtin_role_for_username(username):
    return BUILTIN_USER_ROLES.get(normalize_username_key(username))


def _ensure_builtin_role_for_row(conn, row):
    if row is None:
        return
    builtin = _builtin_role_for_username(row['username'])
    if not builtin:
        return
    existing = conn.execute('SELECT user_id FROM user_roles WHERE user_id = ?', (row['id'],)).fetchone()
    if existing is not None:
        return
    now = utc_now()
    conn.execute(
        '''
        INSERT INTO user_roles (
            user_id, role_type, role_key, title, color, sort_order,
            can_direct_friend, chat_exempt, visible, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        ''',
        (
            row['id'],
            builtin.get('role_type'),
            builtin.get('role_key'),
            builtin.get('title'),
            builtin.get('color'),
            int(builtin.get('sort_order', 99)),
            1 if builtin.get('can_direct_friend') else 0,
            1 if builtin.get('chat_exempt') else 0,
            now,
            now,
        ),
    )


def _seed_builtin_user_roles(conn):
    rows = conn.execute('SELECT * FROM users').fetchall()
    for row in rows:
        _ensure_builtin_role_for_row(conn, row)


_STORY_RULES_ERA_PREFIX = 'story-redesign-10-'


def _relabel_story_content_conn(conn, solo_version, coop_version, rules_version):
    """Relabel runs whose content differs only in the presentation layer.

    Rule-compatible runs keep their map, deck and action history and simply
    receive the new content/display version so the player can continue.
    """

    relabeled = 0
    rows = conn.execute(
        'SELECT id, content_version, state_json FROM story_runs'
    ).fetchall()
    for row in rows:
        old_version = str(row['content_version'] or '')
        if not old_version.startswith(_STORY_RULES_ERA_PREFIX):
            continue
        state = _parse_json_obj(row['state_json'])
        if state is None:
            continue
        state['content_version'] = solo_version
        state['rules_version'] = int(rules_version)
        conn.execute(
            '''UPDATE story_runs
               SET content_version = ?, state_json = ?
               WHERE id = ?''',
            (solo_version, json.dumps(state, ensure_ascii=False), row['id']),
        )
        relabeled += 1

    save_rows = conn.execute(
        'SELECT id, state_json FROM story_manual_saves'
    ).fetchall()
    for row in save_rows:
        state = _parse_json_obj(row['state_json'])
        if state is None:
            continue
        old_version = str(state.get('content_version') or '')
        if not old_version.startswith(_STORY_RULES_ERA_PREFIX):
            continue
        state['content_version'] = solo_version
        state['rules_version'] = int(rules_version)
        conn.execute(
            'UPDATE story_manual_saves SET state_json = ? WHERE id = ?',
            (json.dumps(state, ensure_ascii=False), row['id']),
        )

    coop_rows = conn.execute(
        'SELECT id, content_version, state_json FROM story_coop_runs'
    ).fetchall()
    for row in coop_rows:
        old_version = str(row['content_version'] or '')
        if not old_version.startswith(_STORY_RULES_ERA_PREFIX):
            continue
        state = _parse_json_obj(row['state_json'])
        if state is not None:
            state['content_version'] = coop_version
            state['rules_version'] = int(rules_version)
            state_json = json.dumps(state, ensure_ascii=False)
        else:
            state_json = row['state_json']
        conn.execute(
            '''UPDATE story_coop_runs
               SET content_version = ?, state_json = ?
               WHERE id = ?''',
            (coop_version, state_json, row['id']),
        )
        relabeled += 1
    return relabeled


def _parse_json_obj(raw):
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _migrate_story_data_for_contract_if_needed_conn(
    conn,
    story_content_version,
    coop_story_content_version,
    story_rules_version=None,
):
    """Migrate story data instead of deleting it when content changes.

    - Presentation/display changes relabel compatible runs and keep every row.
    - Rules-contract changes preserve progress, runs, saves and the compendium;
      runs that are no longer valid remain untouched and fail closed through the
      existing old-version replacement flow instead of being wiped.
    """

    solo_version = str(story_content_version or '').strip()
    coop_version = str(coop_story_content_version or '').strip()
    if not solo_version or not coop_version:
        return {'relabeled': 0, 'preserved_old_runs': 0}
    rules_version = (
        int(story_rules_version)
        if story_rules_version not in (None, '')
        else None
    )
    now = utc_now()
    current = conn.execute(
        '''SELECT story_content_version, coop_story_content_version,
                  story_rules_version
           FROM story_data_contract_state WHERE id = 1'''
    ).fetchone()
    if current is None:
        conn.execute(
            '''INSERT INTO story_data_contract_state
               (id, story_content_version, coop_story_content_version,
                story_rules_version, reset_at)
               VALUES (1, ?, ?, ?, ?)''',
            (solo_version, coop_version, rules_version, now),
        )
        return {'relabeled': 0, 'preserved_old_runs': 0}

    old_solo = str(current['story_content_version'] or '')
    old_coop = str(current['coop_story_content_version'] or '')
    old_rules = current['story_rules_version']
    rules_before = int(old_rules) if old_rules not in (None, '') else None
    display_changed = old_solo != solo_version or old_coop != coop_version
    # First run after adding the rules column: treat existing redesign-era runs
    # as display-compatible so the deployment does not strand current players.
    if rules_before is None:
        rules_before = rules_version
    rules_changed = (
        rules_before is not None
        and rules_version is not None
        and rules_before != rules_version
    )
    relabeled = 0
    if display_changed and not rules_changed:
        relabeled = _relabel_story_content_conn(
            conn,
            solo_version,
            coop_version,
            rules_version if rules_version is not None else rules_before,
        )
    preserved_old_runs = 0
    if rules_changed:
        preserved_old_runs = int(
            conn.execute(
                '''SELECT COUNT(*) FROM story_runs
                   WHERE status = ?''',
                ('active',),
            ).fetchone()[0]
        ) + int(
            conn.execute(
                '''SELECT COUNT(*) FROM story_coop_runs
                   WHERE status = ?''',
                ('active',),
            ).fetchone()[0]
        )
    conn.execute(
        '''INSERT INTO story_data_contract_state
           (id, story_content_version, coop_story_content_version,
            story_rules_version, reset_at)
           VALUES (1, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               story_content_version = excluded.story_content_version,
               coop_story_content_version = excluded.coop_story_content_version,
               story_rules_version = excluded.story_rules_version,
               reset_at = excluded.reset_at''',
        (solo_version, coop_version, rules_version, now),
    )
    return {
        'relabeled': relabeled,
        'preserved_old_runs': preserved_old_runs,
    }


def _backfill_match_participants_conn(conn):
    """Fill ``match_participants`` for matches recorded before it existed.

    Idempotent and incremental: only rows newer than the highest ``match_id``
    already indexed are scanned, so the first startup pays one pass over the
    existing matches table and later startups scan nothing.
    """

    row = conn.execute(
        'SELECT MAX(match_id) AS last_match FROM match_participants'
    ).fetchone()
    try:
        last_match = int(row['last_match'] or 0)
    except (TypeError, ValueError):
        last_match = 0
    rows = conn.execute(
        '''
        SELECT id, player_ids_json, player_names_json FROM matches
        WHERE id > ?
        ORDER BY id
        ''',
        (last_match,),
    ).fetchall()
    entries = []
    resolved_names = {}
    for match_row in rows:
        match_id = int(match_row['id'])
        user_ids = []
        for raw_user_id in _safe_json_loads(match_row['player_ids_json'], []):
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                continue
            if user_id > 0:
                user_ids.append(user_id)
        if not user_ids:
            # 更老的对局只存了名字（player_ids_json 为空），按 username_lower
            # 解析一次；这些行以后不会再被扫到（回填游标是 MAX(match_id)）。
            for raw_name in _safe_json_loads(match_row['player_names_json'], []):
                key = str(raw_name or '').strip().lower()
                if not key:
                    continue
                if key not in resolved_names:
                    found = conn.execute(
                        'SELECT id FROM users WHERE username_lower = ?',
                        (key,),
                    ).fetchone()
                    resolved_names[key] = int(found['id']) if found is not None else None
                user_id = resolved_names[key]
                if user_id:
                    user_ids.append(int(user_id))
        for user_id in dict.fromkeys(user_ids):
            entries.append((match_id, user_id))
    if entries:
        conn.executemany(
            'INSERT OR IGNORE INTO match_participants(match_id, user_id) VALUES (?, ?)',
            entries,
        )
        conn.commit()
    return len(entries)


def init_db(
    story_content_version=None,
    coop_story_content_version=None,
    story_rules_version=None,
):
    _schema_storage.init_db_schema(
        story_content_version=story_content_version,
        coop_story_content_version=coop_story_content_version,
        story_rules_version=story_rules_version,
        db_path=DB_PATH,
        get_connection=get_db_connection,
        ensure_minigame_schema=_ensure_minigame_2048_schema,
        utc_now=utc_now,
        current_gr_season=current_gr_season,
        assign_missing_player_ids=_assign_missing_player_ids,
        backfill_match_participants_conn=_backfill_match_participants_conn,
        backfill_ranks_from_season_gr=_backfill_ranks_from_season_gr,
        ensure_title_catalog_revision_state_conn=_ensure_title_catalog_revision_state_conn,
        migrate_paid_thorn_dew_to_golden_conn=_migrate_paid_thorn_dew_to_golden_conn,
        migrate_story_data_for_contract_if_needed_conn=_migrate_story_data_for_contract_if_needed_conn,
        remove_legacy_role_titles_conn=_remove_legacy_role_titles_conn,
        seed_builtin_user_roles=_seed_builtin_user_roles,
        seed_title_shop_catalog_conn=_seed_title_shop_catalog_conn,
        gr_initial=GR_INITIAL,
        reputation_initial=REPUTATION_INITIAL,
        reputation_max=REPUTATION_MAX,
        reputation_timezone=REPUTATION_TIMEZONE,
    )


def _ensure_minigame_2048_schema(conn):
    from gtn.minigames import minigame_2048_service
    minigame_2048_service.ensure_schema(conn)


def _story_run_payload(row):
    if row is None:
        return None
    payload = dict(row)
    try:
        payload['state'] = json.loads(payload.pop('state_json') or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        payload['state'] = {}
        payload.pop('state_json', None)
    return payload


STORY_COOP_INVITE_RE = _story_coop_storage.STORY_COOP_INVITE_RE
STORY_COOP_ACTION_ID_RE = _story_coop_storage.STORY_COOP_ACTION_ID_RE
STORY_COOP_COMBAT_ID_RE = _story_coop_storage.STORY_COOP_COMBAT_ID_RE


class StoryCoopDataError(ValueError):
    """Fail-closed cooperative-story persistence error."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def _story_coop_profile_conn(conn, user_id):
    from gtn.application import account_integrity

    return account_integrity.profile_conn(conn, user_id)


def _story_coop_dependencies():
    # Resolve the connection and clocks only at their point of use.
    return _story_coop_storage.StoryCoopDependencies(
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
        utc_now_dt=lambda: utc_now_dt(),
        user_row_is_deleted=_user_row_is_deleted,
        role_type_for_user_conn=_role_type_for_user_conn,
        profile_conn=_story_coop_profile_conn,
        error_type=StoryCoopDataError,
    )


def get_active_story_coop_party(user_id):
    return _story_coop_storage.get_active_story_coop_party(_story_coop_dependencies(), user_id)


def create_story_coop_party(user_id, *, max_players=2):
    """Create an MVP party and return its invite token exactly once."""

    return _story_coop_storage.create_story_coop_party(
        _story_coop_dependencies(), user_id, max_players=max_players,
    )


def join_story_coop_party(user_id, invite_code):
    return _story_coop_storage.join_story_coop_party(
        _story_coop_dependencies(), user_id, invite_code,
    )


def leave_story_coop_party(user_id, party_id, expected_revision):
    return _story_coop_storage.leave_story_coop_party(
        _story_coop_dependencies(), user_id, party_id, expected_revision,
    )


def rotate_story_coop_invite(user_id, party_id, expected_revision):
    """Replace a forming party's one-time invite token as its leader."""

    return _story_coop_storage.rotate_story_coop_invite(
        _story_coop_dependencies(), user_id, party_id, expected_revision,
    )


def abandon_story_coop_run(user_id, party_id, expected_revision):
    """Atomically close an active experimental run and release every member."""

    return _story_coop_storage.abandon_story_coop_run(
        _story_coop_dependencies(), user_id, party_id, expected_revision,
    )


def create_story_coop_run(
    leader_user_id,
    party_id,
    expected_revision,
    seed,
    content_version,
    state,
):
    return _story_coop_storage.create_story_coop_run(
        _story_coop_dependencies(), leader_user_id, party_id, expected_revision,
        seed, content_version, state,
    )


def get_active_story_coop_run(user_id, party_id=None):
    return _story_coop_storage.get_active_story_coop_run(
        _story_coop_dependencies(), user_id, party_id,
    )


def get_story_coop_run_for_member(user_id, run_id, party_id=None):
    """Read an active or terminal run for one current or historical member."""

    return _story_coop_storage.get_story_coop_run_for_member(
        _story_coop_dependencies(), user_id, run_id, party_id,
    )


def story_coop_action_fingerprint(actor_seat, action_type, action_payload, request_context=None):
    """Return the canonical action identity shared by API and persistence.

    Keeping the preflight duplicate path on this exact serializer prevents
    Python equality quirks (notably ``True == 1``) from accepting a different
    request before the transaction-level fingerprint check can run.
    """

    return _story_coop_storage.story_coop_action_fingerprint(
        StoryCoopDataError, actor_seat, action_type, action_payload, request_context,
    )


def get_story_coop_action_receipt(user_id, party_id, action_id):
    return _story_coop_storage.get_story_coop_action_receipt(
        _story_coop_dependencies(), user_id, party_id, action_id,
    )


def commit_story_coop_run_action(
    user_id,
    party_id,
    run_id,
    expected_revision,
    action_id,
    action_type,
    action_payload,
    receipt,
    next_state,
    *,
    request_context=None,
):
    """Persist one actor-aware action exactly once with revision CAS."""

    return _story_coop_storage.commit_story_coop_run_action(
        _story_coop_dependencies(),
        user_id,
        party_id,
        run_id,
        expected_revision,
        action_id,
        action_type,
        action_payload,
        receipt,
        next_state,
        record_completion_conn=_record_story_completion_conn,
        request_context=request_context,
    )


def get_active_story_run(user_id):
    return _story_runs_storage.get_active_story_run(
        user_id,
        open_connection=lambda: closing(get_db_connection()),
        payload_from_row=lambda row: _story_run_payload(row),
    )


def _record_story_completion_conn(
    conn,
    *,
    source_kind,
    source_id,
    user_id,
    character_id,
    difficulty,
    journey_mode,
    completed_at,
):
    return _story_progress_storage._record_story_completion_conn(
        conn,
        source_kind=source_kind,
        source_id=source_id,
        user_id=user_id,
        character_id=character_id,
        difficulty=difficulty,
        journey_mode=journey_mode,
        completed_at=completed_at,
    )


def record_story_completion(
    source_kind,
    source_id,
    user_id,
    character_id,
    difficulty,
    journey_mode='standard',
):
    """Record one full-journey clear exactly once."""

    return _story_progress_storage.record_story_completion(
        source_kind,
        source_id,
        user_id,
        character_id,
        difficulty,
        journey_mode,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        record_completion_conn=lambda conn, **completion: _record_story_completion_conn(
            conn, **completion,
        ),
    )


def get_story_progress(user_id):
    return _story_progress_storage.get_story_progress(
        user_id,
        open_connection=lambda: closing(get_db_connection()),
    )


def record_story_play(user_id, character_id):
    """故事角色「玩过」计数（平衡 2026-10-07）：创建对局即计 1 次，
    开局直接放弃也算——用于下一名角色的解锁条件。"""
    return _story_progress_storage.record_story_play(
        user_id,
        character_id,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )


def get_story_progress_for_users(user_ids):
    return _story_progress_storage.get_story_progress_for_users(
        user_ids,
        get_progress=lambda user_id: get_story_progress(user_id),
    )


def list_story_discoveries(user_id):
    return _story_progress_storage.list_story_discoveries(
        user_id,
        open_connection=lambda: closing(get_db_connection()),
    )


def record_story_discoveries(user_id, discoveries, run_id=None):
    """Insert newly visible story content in one short write transaction."""
    return _story_progress_storage.record_story_discoveries(
        user_id,
        discoveries,
        run_id,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )


def mark_story_discoveries_viewed(user_id):
    return _story_progress_storage.mark_story_discoveries_viewed(
        user_id,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )


def get_story_run_action(user_id, run_id, action_id):
    return _story_runs_storage.get_story_run_action(
        user_id, run_id, action_id,
        open_connection=lambda: closing(get_db_connection()),
    )


# Keep the legacy DB bindings for callers, including the admin console.
_STORY_MANUAL_SAVE_STABLE_PHASES = _story_runs_storage._STORY_MANUAL_SAVE_STABLE_PHASES


def _story_manual_save_state_is_stable(state):
    """Return whether a persisted solo state is a complete UI checkpoint.

    Story actions are committed as one SQLite transaction. Every recognized
    phase in an active run is therefore authoritative between requests; client
    animations and partially built action results never enter ``state_json``.
    """
    return _story_runs_storage._story_manual_save_state_is_stable(
        state, stable_phases=lambda: _STORY_MANUAL_SAVE_STABLE_PHASES,
    )


def _story_manual_save_snapshot(state):
    return _story_runs_storage._story_manual_save_snapshot(
        state, json_module=lambda: json,
    )


def _story_manual_save_payload(row):
    return _story_runs_storage._story_manual_save_payload(
        row, json_module=lambda: json,
    )


def list_story_manual_saves(user_id, run_id):
    return _story_runs_storage.list_story_manual_saves(
        user_id, run_id,
        open_connection=lambda: closing(get_db_connection()),
        payload_from_row=lambda row: _story_manual_save_payload(row),
    )


def create_story_manual_save(user_id, run_id, expected_state_version):
    """Store one committed UI state, retaining the newest three snapshots."""
    return _story_runs_storage.create_story_manual_save(
        user_id, run_id, expected_state_version,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        json_module=lambda: json,
        payload_from_row=lambda row: _story_run_payload(row),
        state_is_stable=lambda state: _story_manual_save_state_is_stable(state),
        snapshot_state=lambda state: _story_manual_save_snapshot(state),
        list_saves=lambda user_id, run_id: list_story_manual_saves(user_id, run_id),
    )


def delete_story_manual_save(user_id, run_id, save_id):
    """Delete one manual story save and compact the remaining save slots."""
    return _story_runs_storage.delete_story_manual_save(
        user_id, run_id, save_id,
        open_connection=lambda: closing(get_db_connection()),
        list_saves=lambda user_id, run_id: list_story_manual_saves(user_id, run_id),
    )


def load_story_manual_save(
    user_id,
    run_id,
    save_id,
    expected_state_version,
):
    """Restore a committed UI snapshot without touching account currencies."""
    return _story_runs_storage.load_story_manual_save(
        user_id, run_id, save_id, expected_state_version,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        json_module=lambda: json,
        payload_from_row=lambda row: _story_run_payload(row),
        state_is_stable=lambda state: _story_manual_save_state_is_stable(state),
        snapshot_state=lambda state: _story_manual_save_snapshot(state),
    )


def commit_story_run_action(
    user_id,
    run_id,
    expected_state_version,
    action_id,
    action_type,
    action_payload,
    next_state,
):
    """Persist one story action exactly once with optimistic concurrency."""
    return _story_runs_storage.commit_story_run_action(
        user_id, run_id, expected_state_version, action_id, action_type,
        action_payload, next_state,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        payload_from_row=lambda row: _story_run_payload(row),
        record_completion=lambda conn, **fields: _record_story_completion_conn(conn, **fields),
    )


def get_story_bank(user_id):
    return _story_runs_storage.get_story_bank(
        user_id,
        get_db_connection=lambda: get_db_connection(),
    )


def set_story_bank(user_id, deposit):
    return _story_runs_storage.set_story_bank(
        user_id, deposit,
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
    )


def create_story_run(user_id, seed, content_version, state):
    return _story_runs_storage.create_story_run(
        user_id, seed, content_version, state,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        token_hex=lambda size: secrets.token_hex(size),
        payload_from_row=lambda row: _story_run_payload(row),
    )


def abandon_story_run(user_id, run_id=None):
    return _story_runs_storage.abandon_story_run(
        user_id, run_id=run_id,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )


def reset_story_run_map(user_id, seed, content_version, state, run_id=None):
    return _story_runs_storage.reset_story_run_map(
        user_id, seed, content_version, state, run_id=run_id,
        open_connection=lambda: closing(get_db_connection()),
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        payload_from_row=lambda row: _story_run_payload(row),
    )


def _content_disable_row(row):
    return dict(row) if row is not None else None


def list_content_disables(content_type='', include_inactive=False):
    kind = str(content_type or '').strip().lower()
    if kind and kind not in ('card', 'mod'):
        raise ValueError('content_type must be card or mod')
    clauses = []
    params = []
    if kind:
        clauses.append('content_type = ?')
        params.append(kind)
    if not include_inactive:
        clauses.append('active = 1')
        clauses.append('(expires_at IS NULL OR expires_at > ?)')
        params.append(utc_iso(utc_now_dt()))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
    started = time.perf_counter()
    with get_db_connection() as conn:
        rows = conn.execute(
            f'''SELECT * FROM content_disables {where}
                ORDER BY active DESC, content_type, content_id, scope_mode''',
            params,
        ).fetchall()
    db_slow_log('content', (time.perf_counter() - started) * 1000, 'content_disable_list')
    return [_content_disable_row(row) for row in rows]


def get_content_disable(content_type, content_id, scope_mode='all'):
    with get_db_connection() as conn:
        row = conn.execute(
            '''SELECT * FROM content_disables
               WHERE content_type = ? AND content_id = ? AND scope_mode = ?''',
            (str(content_type).lower(), str(content_id), str(scope_mode).lower()),
        ).fetchone()
    return _content_disable_row(row)


def upsert_content_disable(content_type, content_id, scope_mode='all', reason='', disabled_by='adminconsole', duration_seconds=None):
    kind = str(content_type or '').strip().lower()
    scope = str(scope_mode or 'all').strip().lower()
    if kind not in ('card', 'mod'):
        raise ValueError('content_type must be card or mod')
    if not str(content_id or '').strip():
        raise ValueError('content_id is required')
    now = utc_iso(utc_now_dt())
    expires_at = None
    if duration_seconds is not None:
        seconds = int(duration_seconds)
        if seconds > 0:
            expires_at = utc_iso(utc_now_dt() + timedelta(seconds=seconds))
    with get_db_connection() as conn:
        conn.execute(
            '''
            INSERT INTO content_disables
                (content_type, content_id, scope_mode, reason, disabled_by,
                 disabled_at, expires_at, updated_at, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(content_type, content_id, scope_mode) DO UPDATE SET
                reason = excluded.reason,
                disabled_by = excluded.disabled_by,
                disabled_at = excluded.disabled_at,
                expires_at = excluded.expires_at,
                updated_at = excluded.updated_at,
                active = 1
            ''',
            (kind, str(content_id), scope, str(reason or ''), str(disabled_by or 'adminconsole'),
             now, expires_at, now),
        )
        conn.commit()
    return get_content_disable(kind, str(content_id), scope)


def deactivate_content_disable(content_type, content_id, scope_mode=None):
    kind = str(content_type or '').strip().lower()
    now = utc_iso(utc_now_dt())
    clauses = ['content_type = ?', 'content_id = ?', 'active = 1']
    params = [kind, str(content_id)]
    if scope_mode and str(scope_mode).lower() != 'all-scopes':
        clauses.append('scope_mode = ?')
        params.append(str(scope_mode).lower())
    with get_db_connection() as conn:
        cursor = conn.execute(
            f"UPDATE content_disables SET active = 0, updated_at = ? WHERE {' AND '.join(clauses)}",
            [now, *params],
        )
        conn.commit()
        return int(cursor.rowcount or 0)


def cleanup_expired_content_disables_once():
    now = utc_iso(utc_now_dt())
    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                '''UPDATE content_disables SET active = 0, updated_at = ?
                   WHERE active = 1 AND expires_at IS NOT NULL AND expires_at <= ?''',
                (now, now),
            )
            conn.commit()
            return int(cursor.rowcount or 0), None
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc).lower():
            print(f'[db] skip expired content disable cleanup: {exc}', flush=True)
            return 0, str(exc)
        raise


def _display_width(s):
    width = 0
    for ch in str(s or ''):
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3040 <= code <= 0x30FF
            or 0xAC00 <= code <= 0xD7AF
            or 0xFF00 <= code <= 0xFFEF
            or 0x2000 <= code <= 0x206F
        ):
            width += 2
        else:
            width += 1
    return width


def sanitize_username(raw):
    name = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', str(raw or ''))
    name = re.sub(r'[\u3000\s]+', '', name)
    name = re.sub(r'[^\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\-]', '', name)
    return name.strip()


def normalize_username_key(raw):
    name = sanitize_username(raw)
    return re.sub(r'[-_]+', '', name).casefold()


def _find_user_row_by_username_key(conn, username, searchable_by_nickname=None):
    key = normalize_username_key(username)
    if not key:
        return None
    if searchable_by_nickname is None:
        return conn.execute(
            'SELECT * FROM users WHERE username_lower = ? LIMIT 1',
            (key,),
        ).fetchone()
    return conn.execute(
        '''
        SELECT * FROM users
        WHERE username_lower = ? AND searchable_by_nickname = ?
        LIMIT 1
        ''',
        (key, 1 if searchable_by_nickname else 0),
    ).fetchone()


def validate_username(username):
    name = sanitize_username(username)
    if not name:
        return False, '用户名不能为空'
    width = _display_width(name)
    if width < 3:
        return False, '用户名可见宽度至少为3'
    if _display_width(name) > 16:
        return False, '用户名可见宽度最多为16'
    if re.match(r'^[\d]+$', name):
        return False, '用户名不能全为数字'
    if not re.search(r'[\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]', name):
        return False, '用户名不能全为符号'
    if re.match(r'^[\-_]+$', name):
        return False, '用户名不能全为符号'
    if re.search(r'[\-_]{2,}', name):
        return False, '- 和 _ 不能连续出现'
    if check_nickname_risk(name, guest=False).get('blocked'):
        return False, '昵称中包含违禁词'
    return True, ''


def validate_password(password):
    text = str(password or '')
    if len(text) < 8:
        return False, '密码长度应至少为8个字符'
    if len(text) > 32:
        return False, '密码长度应最多为32个字符'
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in text):
        return False, '密码只能使用可见 ASCII 字符，且不能包含空格'
    classes = 0
    classes += 1 if re.search(r'[0-9]', text) else 0
    classes += 1 if re.search(r'[A-Z]', text) else 0
    classes += 1 if re.search(r'[a-z]', text) else 0
    classes += 1 if re.search(r'[^0-9A-Za-z]', text) else 0
    if classes < 2:
        return False, '密码需包含数字、大写字母、小写字母、特殊符号中的任意两类'
    return True, ''


def normalize_skin_config(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            value = {}
    if not isinstance(value, dict):
        value = {}
    skin = dict(DEFAULT_SKIN_CONFIG)
    primary = str(value.get('primary_color') or value.get('primaryColor') or '').strip()
    if re.fullmatch(r'#[0-9A-Fa-f]{6}', primary):
        skin['primary_color'] = primary.upper()
    eye_shape = str(value.get('eye_shape') or value.get('eyeShape') or '').strip().lower()
    if eye_shape in SKIN_EYE_SHAPES:
        skin['eye_shape'] = eye_shape
    mouth_shape = str(value.get('mouth_shape') or value.get('mouthShape') or '').strip().lower()
    if mouth_shape in SKIN_MOUTH_SHAPES:
        skin['mouth_shape'] = mouth_shape
    skin_id = str(value.get('skin_id') or value.get('skinId') or '').strip().lower()
    if skin_id in SKIN_IDS:
        skin['skin_id'] = skin_id
    return skin


def row_to_user(row):
    if row is None:
        return None
    skin_raw = row['skin_json'] if 'skin_json' in row.keys() else None
    data = {
        'id': row['id'],
        'username': row['username'],
        'player_id': row['player_id'] if 'player_id' in row.keys() else None,
        'created_at': row['created_at'],
        'last_login_at': row['last_login_at'],
        'games_played': row['games_played'],
        'wins': row['wins'],
        'losses': row['losses'],
        'draws': row['draws'],
        'accept_friend_requests': bool(row['accept_friend_requests']) if 'accept_friend_requests' in row.keys() else True,
        'accept_game_invites': bool(row['accept_game_invites']) if 'accept_game_invites' in row.keys() else True,
        'searchable_by_nickname': bool(row['searchable_by_nickname']) if 'searchable_by_nickname' in row.keys() else True,
        'searchable_by_player_id': bool(row['searchable_by_player_id']) if 'searchable_by_player_id' in row.keys() else True,
        'allow_guest_spectators': bool(row['allow_guest_spectators']) if 'allow_guest_spectators' in row.keys() else False,
        'false_report_count': int(row['false_report_count'] or 0) if 'false_report_count' in row.keys() else 0,
        'reputation': int(row['reputation'] if row['reputation'] is not None else REPUTATION_INITIAL) if 'reputation' in row.keys() else REPUTATION_INITIAL,
        'banned': bool(row['banned']) if 'banned' in row.keys() else False,
        'ban_reason': row['ban_reason'] if 'ban_reason' in row.keys() else None,
        'banned_at': row['banned_at'] if 'banned_at' in row.keys() else None,
        'ban_until': row['ban_until'] if 'ban_until' in row.keys() else None,
        'last_username_change_at': row['last_username_change_at'] if 'last_username_change_at' in row.keys() else None,
        'deleted_at': row['deleted_at'] if 'deleted_at' in row.keys() else None,
        'deleted': bool(row['deleted_at']) if 'deleted_at' in row.keys() else False,
        'online_seconds': int(row['online_seconds'] or 0) if 'online_seconds' in row.keys() else 0,
        'online_session_started_at': row['online_session_started_at'] if 'online_session_started_at' in row.keys() else None,
        'play_seconds': int(row['play_seconds'] or 0) if 'play_seconds' in row.keys() else 0,
        'thorn_dew_free': int(row['thorn_dew_free'] or 0) if 'thorn_dew_free' in row.keys() else 0,
        'thorn_dew_paid': int(row['thorn_dew_paid'] or 0) if 'thorn_dew_paid' in row.keys() else 0,
        'golden_dew': int(row['golden_dew'] or 0) if 'golden_dew' in row.keys() else 0,
        'password_changed_at': row['password_changed_at'] if 'password_changed_at' in row.keys() else None,
        'skin': normalize_skin_config(skin_raw),
        # 卡牌皮肤装备值必须随账号下发——客户端 myEquippedCardSkin 靠它渲染（图鉴/训练场全依赖）。
        'card_skin': str(row['card_skin'] or '') if 'card_skin' in row.keys() else '',
        'total_gr': round(float(row['total_gr'] or GR_INITIAL), 1) if 'total_gr' in row.keys() else float(GR_INITIAL),
        'season_gr': round(float(row['season_gr'] or GR_INITIAL), 1) if 'season_gr' in row.keys() else float(GR_INITIAL),
        'highest_gr': round(float(row['highest_gr'] or GR_INITIAL), 1) if 'highest_gr' in row.keys() else float(GR_INITIAL),
        'total_ranked_games': int(row['total_ranked_games'] or 0) if 'total_ranked_games' in row.keys() else 0,
        'season_ranked_games': int(row['season_ranked_games'] or 0) if 'season_ranked_games' in row.keys() else 0,
        'gr_season_id': row['gr_season_id'] if 'gr_season_id' in row.keys() else current_gr_season()['id'],
        # 2026-10-02：段位对玩家展示（rank 字段）；花阶分仅供服务端内部继续计算。
        'rank': _rank.rank_payload(
            int(row['rank_tier'] or 1) if 'rank_tier' in row.keys() else 1,
            int(row['rank_points'] or 0) if 'rank_points' in row.keys() else 0,
            streak=int(row['rank_streak'] or 0) if 'rank_streak' in row.keys() else 0,
        ),
        'rank_cards': {
            'shield': {
                'owned': int(row['rank_shield_cards'] or 0) if 'rank_shield_cards' in row.keys() else 0,
                'armed': bool(int(row['rank_shield_armed'] or 0)) if 'rank_shield_armed' in row.keys() else False,
            },
            'double': {
                'owned': int(row['rank_double_cards'] or 0) if 'rank_double_cards' in row.keys() else 0,
                'armed': bool(int(row['rank_double_armed'] or 0)) if 'rank_double_armed' in row.keys() else False,
            },
            # 价格字段必须随账号下发：客户端多处渲染（商店/大厅条）依赖它，
            # 否则会显示成“无价格”，玩家误以为免费。
            **_rank_card_price_fields_from_row(row),
        },
        'keybindings': _keybindings_from_row(row),
    }
    data['thorn_dew_total'] = data['thorn_dew_free'] + data['thorn_dew_paid']
    return data


def _rank_card_price_fields_from_row(row):
    """从 users 行内联计算段位卡当日价格字段（row_to_user 用，免额外查库）。

    与 rank_cards_payload 保持同一口径：当日 buys 阶梯定价，跨日归零。"""
    from gtn.rules import rank_system as _rank
    today = _rank.beijing_day_key(datetime.now(timezone.utc))
    buys = 0
    if 'rank_card_buys' in row.keys() and 'rank_card_day' in row.keys() \
            and str(row['rank_card_day'] or '') == today:
        try:
            buys = max(0, int(row['rank_card_buys'] or 0))
        except (TypeError, ValueError):
            buys = 0
    price, currency = rank_card_price(buys)
    return {
        'price_today': price,
        'price_today_currency': currency,
        'price_next': rank_card_price(buys + 1)[0],
        'price_next_currency': rank_card_price(buys + 1)[1],
        'buys_today': buys,
        'day_key': today,
    }


def row_to_admin_user(row):
    user = row_to_user(row)
    if user is None:
        return None
    games = int(user.get('games_played') or 0)
    wins = int(user.get('wins') or 0)
    user['win_rate'] = round(wins / games * 100, 1) if games else 0.0
    return user


IP_NEWBIE_PLAY_SECONDS_LIMIT = 5 * 3600   # 「低游玩时长」阈值：5 小时
IP_NEWBIE_ACCOUNT_LIMIT = 3               # 同一 IP 下此类账号最多 3 个
IP_DELETED_GRACE_HOURS = 48               # 删除账号 48 小时后才从计数中移除


def count_ip_newbie_accounts(ip):
    """同一 IP 下的「低游玩时长」账号数（平衡 2026-10-02 注册限制）。

    口径：该 IP 注册/登录过的账号里，play_seconds < 5 小时且未删除的算
    「低时长」；已删除账号在删除后 48 小时内仍占用名额（防删号刷新绕过）。
    返回 (count, blocking_usernames)。
    """
    token = str(ip or '').strip()[:80]
    if not token:
        return 0, []
    cutoff = utc_iso(utc_now_dt() - timedelta(hours=IP_DELETED_GRACE_HOURS))
    try:
        with closing(get_db_connection()) as conn:
            rows = conn.execute(
                """
                SELECT u.id, u.username, u.play_seconds, u.deleted_at
                FROM users u
                WHERE u.id IN (
                    SELECT user_id FROM user_ip_events WHERE ip = ?
                )
                """,
                (token,),
            ).fetchall()
    except Exception:
        return 0, []
    counted = []
    for row in rows:
        deleted_at = (row['deleted_at'] or '').strip() if 'deleted_at' in row.keys() else ''
        if deleted_at:
            # 已删除：48 小时内仍计数，超过则释放名额
            if deleted_at >= cutoff:
                counted.append((row['id'], row['username']))
            continue
        try:
            play_seconds = int(row['play_seconds'] or 0)
        except (TypeError, ValueError):
            play_seconds = 0
        if play_seconds < IP_NEWBIE_PLAY_SECONDS_LIMIT:
            counted.append((row['id'], row['username']))
    return len(counted), [name for _uid, name in counted]


def record_user_ip_event(user_id, username='', ip='', source='auth', dedupe_seconds=0):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    token = str(ip or '').strip()[:80]
    if not token:
        return False
    source_token = str(source or 'auth')[:40]
    try:
        dedupe_window = max(0, min(int(dedupe_seconds or 0), 3600))
    except (TypeError, ValueError):
        dedupe_window = 0
    now = utc_now()
    try:
        with closing(get_db_connection()) as conn:
            row = conn.execute('SELECT username FROM users WHERE id = ?', (uid,)).fetchone()
            if row is None:
                return False
            if dedupe_window:
                cutoff = utc_iso(utc_now_dt() - timedelta(seconds=dedupe_window))
                duplicate = conn.execute(
                    '''
                    SELECT 1
                    FROM user_ip_events
                    WHERE user_id = ? AND ip = ? AND source = ? AND created_at >= ?
                    LIMIT 1
                    ''',
                    (uid, token, source_token, cutoff),
                ).fetchone()
                if duplicate is not None:
                    return True
            conn.execute(
                '''
                INSERT INTO user_ip_events (user_id, username, ip, source, created_at)
                VALUES (?, ?, ?, ?, ?)
                ''',
                (uid, str(username or row['username'] or '')[:80], token, source_token, now),
            )
            conn.commit()
            return True
    except sqlite3.OperationalError:
        return False


def list_user_recent_ips(user_id, limit=5):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []
    safe_limit = max(1, min(int(limit or 5), 10))
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT ip, MAX(created_at) AS last_seen_at, COUNT(*) AS count
            FROM user_ip_events
            WHERE user_id = ?
            GROUP BY ip
            ORDER BY last_seen_at DESC
            LIMIT ?
            ''',
            (uid, safe_limit),
        ).fetchall()
        items = []
        for row in rows:
            related = conn.execute(
                '''
                SELECT u.id, u.username, MAX(e.created_at) AS last_seen_at
                FROM user_ip_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.ip = ? AND e.user_id != ?
                GROUP BY u.id
                ORDER BY last_seen_at DESC
                LIMIT 5
                ''',
                (row['ip'], uid),
            ).fetchall()
            items.append({
                'ip': row['ip'],
                'last_seen_at': row['last_seen_at'],
                'count': int(row['count'] or 0),
                'related_users': [
                    {'id': r['id'], 'username': r['username'], 'last_seen_at': r['last_seen_at']}
                    for r in related
                ],
            })
        return items


GOLDEN_DEW_MIGRATION_SOURCE_ID = 'paid_thorn_dew_v1'


def _migrate_paid_thorn_dew_to_golden_conn(conn):
    conn.execute(
        '''
        CREATE TABLE IF NOT EXISTS golden_dew_migration (
            user_id INTEGER PRIMARY KEY,
            paid_earned INTEGER NOT NULL,
            golden_granted INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        '''
    )
    rows = conn.execute(
        '''
        SELECT user_id, COALESCE(SUM(paid_delta), 0) AS paid_earned
        FROM user_currency_transactions
        WHERE paid_delta > 0
        GROUP BY user_id
        '''
    ).fetchall()
    now = utc_now()
    for row in rows:
        uid = int(row['user_id'])
        paid_earned = max(0, int(row['paid_earned'] or 0))
        already = conn.execute(
            'SELECT 1 FROM golden_dew_migration WHERE user_id = ?', (uid,),
        ).fetchone()
        if already:
            continue
        golden_delta = paid_earned // 100
        current = conn.execute(
            'SELECT golden_dew FROM users WHERE id = ?', (uid,),
        ).fetchone()
        if current is None:
            continue
        golden_after = int(current['golden_dew'] or 0) + golden_delta
        conn.execute(
            'UPDATE users SET golden_dew = ?, thorn_dew_paid = 0 WHERE id = ?',
            (golden_after, uid),
        )
        if golden_delta > 0:
            conn.execute(
                '''
                INSERT INTO user_currency_transactions (
                    user_id, currency, free_delta, paid_delta, reason,
                    source_type, source_id, balance_free_after,
                    balance_paid_after, admin_username, created_at
                ) VALUES (?, 'golden_dew', ?, 0, ?, ?, ?, ?, 0, '', ?)
                ''',
                (
                    uid, golden_delta,
                    '',
                    'golden_dew_migration', GOLDEN_DEW_MIGRATION_SOURCE_ID,
                    golden_after, now,
                ),
            )
        conn.execute(
            'INSERT INTO golden_dew_migration (user_id, paid_earned, golden_granted, created_at) '
            'VALUES (?, ?, ?, ?)',
            (uid, paid_earned, golden_delta, now),
        )
    conn.execute('UPDATE users SET thorn_dew_paid = 0')


def get_user_golden_dew(user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    with get_db_connection() as conn:
        row = conn.execute('SELECT golden_dew FROM users WHERE id = ?', (uid,)).fetchone()
        return int(row['golden_dew'] or 0) if row is not None else 0


def adjust_user_golden_dew(user_id, delta, reason='', source_type='afdian', source_id='', admin_username='', allow_negative=False):
    try:
        uid = int(user_id)
        delta = int(delta or 0)
    except (TypeError, ValueError):
        return None, '参数无效'
    if delta == 0:
        return None, '调整数量不能为0'
    now = utc_now()
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return None, '账号不存在'
        before = int(row['golden_dew'] or 0)
        after = before + delta
        # 正向获取直接加到（可能为负的）余额上，不能用 max(0, 余额) 抹平欠债；
        # 只有扣减才要求扣完不为负。
        if delta < 0 and after < 0 and not allow_negative:
            return None, '金露不足'
        conn.execute('UPDATE users SET golden_dew = ? WHERE id = ?', (after, uid))
        conn.execute(
            '''
            INSERT INTO user_currency_transactions (
                user_id, currency, free_delta, paid_delta, reason,
                source_type, source_id, balance_free_after,
                balance_paid_after, admin_username, created_at
            ) VALUES (?, 'golden_dew', ?, 0, ?, ?, ?, ?, 0, ?, ?)
            ''',
            (
                uid, delta, str(reason or '')[:300], str(source_type or '')[:80],
                str(source_id or '')[:120], after, str(admin_username or '')[:80], now,
            ),
        )
        conn.commit()
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        return row_to_user(row), None


def _thorn_dew_payload(row_or_user):
    return _economy_ops._thorn_dew_payload(
        row_or_user,
    )


def _earned_dew_amount_conn(conn, user_id, amount):
    from gtn.application.account_integrity import reward_amount_conn
    return _economy_ops._earned_dew_amount_conn(
        conn,
        user_id,
        amount,
        reward_amount_conn=reward_amount_conn,
    )


def _reputation_allows_achievement_conn(conn, user_id):
    from gtn.application.account_integrity import profile_conn
    return _economy_ops._reputation_allows_achievement_conn(
        conn,
        user_id,
        profile_conn=profile_conn,
    )


def get_user_thorn_dew(user_id):
    return _economy_ops.get_user_thorn_dew(
        user_id,
        get_db_connection=get_db_connection,
    )


def adjust_user_thorn_dew(user_id, free_delta=0, paid_delta=0, reason='', source_type='admin', source_id='', admin_username='', allow_negative=False):
    return _economy_ops.adjust_user_thorn_dew(
        user_id,
        free_delta,
        paid_delta,
        reason,
        source_type,
        source_id,
        admin_username,
        allow_negative,
        adjust_user_golden_dew=adjust_user_golden_dew,
        get_db_connection=get_db_connection,
        row_to_user=row_to_user,
        scale_dew_gain_conn=scale_dew_gain_conn,
        utc_now=utc_now,
    )


def convert_user_dew(user_id, direction, amount):
    return _economy_ops.convert_user_dew(
        user_id,
        direction,
        amount,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def spend_user_thorn_dew(user_id, amount, reason='', source_type='spend', source_id='', admin_username='', allow_negative=False):
    return _economy_ops.spend_user_thorn_dew(
        user_id,
        amount,
        reason,
        source_type,
        source_id,
        admin_username,
        allow_negative,
        adjust_user_thorn_dew=adjust_user_thorn_dew,
        get_user_thorn_dew=get_user_thorn_dew,
    )


def list_user_thorn_dew_transactions(user_id, limit=30, currency='thorn_dew'):
    try:
        uid = int(user_id)
        safe_limit = max(1, min(int(limit or 30), 100))
        currency = str(currency or 'thorn_dew')
    except (TypeError, ValueError):
        return []
    with get_db_connection() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM user_currency_transactions
            WHERE user_id = ? AND currency = ?
            ORDER BY id DESC
            LIMIT ?
            ''',
            (uid, currency, safe_limit),
        ).fetchall()
        return [
            {
                'id': row['id'],
                'free_delta': row['free_delta'],
                'paid_delta': row['paid_delta'],
                'reason': row['reason'],
                'source_type': row['source_type'],
                'source_id': row['source_id'],
                'balance_free_after': row['balance_free_after'],
                'balance_paid_after': row['balance_paid_after'],
                'balance_total_after': int(row['balance_free_after'] or 0) + int(row['balance_paid_after'] or 0),
                'admin_username': row['admin_username'],
                'created_at': row['created_at'],
            }
            for row in rows
        ]


def get_thorn_dew_reward_updates(user_id, after_id=None, limit=100, currency='thorn_dew'):
    """返回指定货币最新正向流水游标及增量，供统一奖励动画去重。"""
    try:
        uid = int(user_id)
        safe_limit = max(1, min(int(limit or 100), 100))
        cursor_after = None if after_id is None else max(0, int(after_id))
        currency = str(currency or 'thorn_dew')
    except (TypeError, ValueError):
        return {'cursor': 0, 'items': []}
    with get_db_connection() as conn:
        cursor = int(conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM user_currency_transactions "
            "WHERE user_id = ? AND currency = ? "
            "AND (free_delta > 0 OR paid_delta > 0)",
            (uid, currency),
        ).fetchone()[0] or 0)
        if cursor_after is None:
            return {'cursor': cursor, 'items': []}
        rows = conn.execute(
            '''
            SELECT id, free_delta, paid_delta, reason, source_type, created_at
            FROM user_currency_transactions
            WHERE user_id = ? AND currency = ? AND id > ?
              AND (free_delta > 0 OR paid_delta > 0)
            ORDER BY id ASC
            LIMIT ?
            ''',
            (uid, currency, cursor_after, safe_limit),
        ).fetchall()
    return {
        # 分批时只能推进到本批最后一条，不能越过尚未返回的奖励。
        'cursor': int(rows[-1]['id']) if rows else cursor_after,
        'items': [
            {
                'id': int(row['id']),
                'amount': int(row['free_delta'] or 0) + int(row['paid_delta'] or 0),
                'reason': str(row['reason'] or ''),
                'source_type': str(row['source_type'] or ''),
                'created_at': str(row['created_at'] or ''),
            }
            for row in rows
        ],
    }


def _thorn_dew_now():
    return datetime.now(THORN_DEW_TIMEZONE)


def _thorn_dew_date(value=None):
    dt = value or _thorn_dew_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(THORN_DEW_TIMEZONE).date().isoformat()


def _thorn_dew_day_bounds_utc(date_text=None):
    try:
        local_date = datetime.strptime(str(date_text or _thorn_dew_date()), '%Y-%m-%d').date()
    except Exception:
        local_date = _thorn_dew_now().date()
    start_local = datetime(local_date.year, local_date.month, local_date.day, tzinfo=THORN_DEW_TIMEZONE)
    end_local = start_local + timedelta(days=1)
    return utc_iso(start_local.astimezone(timezone.utc)), utc_iso(end_local.astimezone(timezone.utc))


def _currency_source_exists(conn, user_id, source_type, source_id):
    row = conn.execute(
        '''
        SELECT id FROM user_currency_transactions
        WHERE user_id = ? AND currency = 'thorn_dew' AND source_type = ? AND source_id = ?
        LIMIT 1
        ''',
        (int(user_id), str(source_type or ''), str(source_id or '')),
    ).fetchone()
    return row is not None


def _achievement_currency_awarded(conn, user_id, achievement_id):
    source_id = str(achievement_id or '')
    row = conn.execute(
        '''
        SELECT COALESCE(SUM(free_delta + paid_delta), 0) AS total
        FROM user_currency_transactions
        WHERE user_id = ?
          AND currency = 'thorn_dew'
          AND source_type = 'achievement'
          AND (source_id = ? OR source_id LIKE ?)
        ''',
        (int(user_id), source_id, f'{source_id}:topup:%'),
    ).fetchone()
    return int((row['total'] if row else 0) or 0)


def _thorn_dew_daily_multiplier(count_before):
    count = max(0, int(count_before or 0))
    if count < 10:
        return 1.0
    if count < 20:
        return 0.5
    return 0.2


def _thorn_dew_same_opponent_multiplier(count_before):
    count = max(0, int(count_before or 0))
    if count < 8:
        return 1.0
    if count < 15:
        return 0.8
    if count < 25:
        return 0.5
    return 0.25


def get_user_thorn_dew_center(user_id):
    return _thorn_dew_checkin.get_user_thorn_dew_center(
        user_id,
        get_db_connection=lambda: get_db_connection(),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        thorn_dew_date=lambda: _thorn_dew_date(),
        thorn_dew_now=lambda: _thorn_dew_now(),
        strptime=lambda value, format_text: datetime.strptime(value, format_text),
        days_delta=lambda *, days: timedelta(days=days),
        get_signin_rewards=lambda: THORN_DEW_SIGNIN_REWARDS,
        resolve_signin_modifiers=lambda: _apply_signin_modifiers_conn,
        resolve_earned_dew=lambda: _earned_dew_amount_conn,
        scale_dew_gain_conn=lambda conn, amount: scale_dew_gain_conn(conn, amount),
        list_user_thorn_dew_transactions=lambda uid, **kwargs: list_user_thorn_dew_transactions(uid, **kwargs),
        get_match_rewards=lambda: THORN_DEW_MODE_REWARDS,
        get_win_bonus=lambda: THORN_DEW_WIN_BONUS,
        get_draw_bonus=lambda: THORN_DEW_DRAW_BONUS,
    )


def claim_user_daily_checkin(user_id):
    return _thorn_dew_checkin.claim_user_daily_checkin(
        user_id,
        get_db_connection=lambda: get_db_connection(),
        thorn_dew_date=lambda: _thorn_dew_date(),
        thorn_dew_now=lambda: _thorn_dew_now(),
        days_delta=lambda *, days: timedelta(days=days),
        utc_now=lambda: utc_now(),
        unix_time=lambda: time.time(),
        get_signin_rewards=lambda: THORN_DEW_SIGNIN_REWARDS,
        resolve_signin_modifiers=lambda: _apply_signin_modifiers_conn,
        resolve_earned_dew=lambda: _earned_dew_amount_conn,
        scale_dew_gain_conn=lambda conn, amount: scale_dew_gain_conn(conn, amount),
        get_user_thorn_dew_center=lambda uid: get_user_thorn_dew_center(uid),
        warn=lambda message, *, flush: print(message, flush=flush),
    )


def award_match_thorn_dew(match_id, summary, award_time=None):
    from gtn.application.pvp_economy import award_match
    return _economy_ops.award_match_thorn_dew(
        match_id,
        summary,
        award_time,
        award_match=award_match,
    )


def _estimate_match_thorn_dew_awards_for_conn(conn, match_id, summary, award_time=None):
    from gtn.application.pvp_economy import settle_conn
    return _economy_ops._estimate_match_thorn_dew_awards_for_conn(
        conn,
        match_id,
        summary,
        award_time,
        settle_conn=settle_conn,
    )


def _prepare_match_thorn_dew_summary(conn, row, user_ids, username_key_to_id):
    return _economy_ops._prepare_match_thorn_dew_summary(
        conn,
        row,
        user_ids,
        username_key_to_id,
        _match_player_ids_for_stats=_match_player_ids_for_stats,
        _match_winner_user_ids_for_stats=_match_winner_user_ids_for_stats,
        _safe_json_loads=_safe_json_loads,
        utc_now=utc_now,
    )


def backfill_match_thorn_dew_from_matches(dry_run=True, limit=None):
    return _economy_ops.backfill_match_thorn_dew_from_matches(
        dry_run,
        limit,
        _estimate_match_thorn_dew_awards_for_conn=_estimate_match_thorn_dew_awards_for_conn,
        _prepare_match_thorn_dew_summary=_prepare_match_thorn_dew_summary,
        award_match_thorn_dew=award_match_thorn_dew,
        get_db_connection=get_db_connection,
        normalize_username_key=normalize_username_key,
    )


LEGACY_RANKED_SPLIT_CUTOFF_ISO = '2026-09-01T13:56:28Z'
LEGACY_MATCH_COMPENSATION_REASON = '旧对局荆露补偿'
LEGACY_MATCH_COMPENSATION_SOURCE_ID = 'legacy-match-dew-comp-v1'


def _legacy_match_compensation_skip_reason(summary):
    return _economy_ops._legacy_match_compensation_skip_reason(
        summary,
    )


def compensate_legacy_match_thorn_dew(
    dry_run=True,
    *,
    cutoff_iso=LEGACY_RANKED_SPLIT_CUTOFF_ISO,
    per_match=40,
):
    return _economy_ops.compensate_legacy_match_thorn_dew(
        dry_run,
        cutoff_iso=cutoff_iso,
        per_match=per_match,
        LEGACY_MATCH_COMPENSATION_REASON=LEGACY_MATCH_COMPENSATION_REASON,
        LEGACY_MATCH_COMPENSATION_SOURCE_ID=LEGACY_MATCH_COMPENSATION_SOURCE_ID,
        LEGACY_RANKED_SPLIT_CUTOFF_ISO=LEGACY_RANKED_SPLIT_CUTOFF_ISO,
        _safe_json_loads=_safe_json_loads,
        adjust_user_thorn_dew=adjust_user_thorn_dew,
        get_db_connection=get_db_connection,
    )


def _achievement_localized_text(defn, field, lang='zh'):
    return _achievement_storage._achievement_localized_text(defn, field, lang)


def _achievement_public_payload(defn, row=None, lang='zh', progress_override=None):
    return _achievement_storage._achievement_public_payload(
        defn, row, lang, progress_override,
        achievement_types=lambda: ACHIEVEMENT_TYPES,
        _achievement_localized_text=lambda: _achievement_localized_text,
    )


def get_user_achievement_center(user_id, lang='zh'):
    return _achievement_storage.get_user_achievement_center(
        user_id, lang,
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
        achievement_definitions=lambda: ACHIEVEMENT_DEFS,
        achievement_def_map=lambda: ACHIEVEMENT_DEF_MAP,
        achievement_types=lambda: ACHIEVEMENT_TYPES,
        _award_achievement_reward_conn=lambda: _award_achievement_reward_conn,
        _update_achievement_progress_conn=lambda: _update_achievement_progress_conn,
        _achievement_public_payload=lambda: _achievement_public_payload,
    )


def _award_achievement_reward_conn(conn, user_id, defn, now=None):
    return _achievement_storage._award_achievement_reward_conn(
        conn, user_id, defn, now,
        _reputation_allows_achievement_conn=lambda: _reputation_allows_achievement_conn,
        _achievement_currency_awarded=lambda: _achievement_currency_awarded,
        scale_dew_gain_conn=lambda: scale_dew_gain_conn,
        utc_now=lambda: utc_now(),
    )


def _award_achievement_title_conn(conn, user_id, defn):
    """Grant an optional title reward declared by a future achievement definition."""
    return _achievement_storage._award_achievement_title_conn(
        conn, user_id, defn,
        _normalize_title_id=lambda: _normalize_title_id,
        normalize_title_color=lambda: normalize_title_color,
        _ensure_title_catalog_revision_state_conn=lambda: _ensure_title_catalog_revision_state_conn,
        _title_catalog_snapshot_conn=lambda: _title_catalog_snapshot_conn,
        _upsert_title_catalog_conn=lambda: _upsert_title_catalog_conn,
        _record_title_catalog_mutation_conn=lambda: _record_title_catalog_mutation_conn,
        _grant_user_title_conn=lambda: _grant_user_title_conn,
    )


def _unlock_achievement_conn(conn, user_id, achievement_id, progress=None, now=None):
    return _achievement_storage._unlock_achievement_conn(
        conn, user_id, achievement_id, progress, now,
        achievement_def_map=lambda: ACHIEVEMENT_DEF_MAP,
        achievement_types=lambda: ACHIEVEMENT_TYPES,
        _reputation_allows_achievement_conn=lambda: _reputation_allows_achievement_conn,
        utc_now=lambda: utc_now(),
        _award_achievement_reward_conn=lambda: _award_achievement_reward_conn,
        _award_achievement_title_conn=lambda: _award_achievement_title_conn,
    )


def _update_achievement_progress_conn(conn, user_id, defn, value, now):
    return _achievement_storage._update_achievement_progress_conn(
        conn, user_id, defn, value, now,
        _reputation_allows_achievement_conn=lambda: _reputation_allows_achievement_conn,
        _unlock_achievement_conn=lambda: _unlock_achievement_conn,
    )


def _record_achievement_match_event_conn(conn, match_id, user_id, achievement_id, now=None):
    return _achievement_storage._record_achievement_match_event_conn(
        conn, match_id, user_id, achievement_id, now,
        utc_now=lambda: utc_now(),
        integrity_error=lambda: sqlite3.IntegrityError,
    )


def process_match_achievements(match_id, summary, allow_incremental_flags=True):
    return _achievement_storage.process_match_achievements(
        match_id, summary, allow_incremental_flags,
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
        achievement_definitions=lambda: ACHIEVEMENT_DEFS,
        _update_achievement_progress_conn=lambda: _update_achievement_progress_conn,
        _record_achievement_match_event_conn=lambda: _record_achievement_match_event_conn,
        _unlock_achievement_conn=lambda: _unlock_achievement_conn,
    )


def process_live_achievement_flags(flags_by_user):
    """Unlock single-step in-match achievements as soon as their flag is reached."""
    return _achievement_storage.process_live_achievement_flags(
        flags_by_user,
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
        achievement_definitions=lambda: ACHIEVEMENT_DEFS,
        _unlock_achievement_conn=lambda: _unlock_achievement_conn,
    )


CARDS_PLAYED_BACKFILL_VERSION = 2
CARDS_PLAYED_BACKFILL_FALLBACK = 15


def _summary_cards_played_by_player(summary, player_ids):
    return _achievement_backfill._summary_cards_played_by_player(
        summary,
        player_ids,
    )


def _apply_cards_played_backfill_match(match_id, summary, counts, sources, player_ids, pending_indices=None):
    return _achievement_backfill._apply_cards_played_backfill_match(
        match_id,
        summary,
        counts,
        sources,
        player_ids,
        pending_indices,
        ACHIEVEMENT_DEFS=ACHIEVEMENT_DEFS,
        CARDS_PLAYED_BACKFILL_FALLBACK=CARDS_PLAYED_BACKFILL_FALLBACK,
        CARDS_PLAYED_BACKFILL_VERSION=CARDS_PLAYED_BACKFILL_VERSION,
        _record_achievement_match_event_conn=_record_achievement_match_event_conn,
        _update_achievement_progress_conn=_update_achievement_progress_conn,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def backfill_cards_played_achievements_from_matches(dry_run=True, limit=None, user_id=None):
    from gtn.storage.replay_core import (
        CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES,
        CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES,
        load_replay_blob,
        recover_cards_played_from_replay_blob,
    )
    return _achievement_backfill.backfill_cards_played_achievements_from_matches(
        dry_run,
        limit,
        user_id,
        ACHIEVEMENT_DEFS=ACHIEVEMENT_DEFS,
        CARDS_PLAYED_BACKFILL_FALLBACK=CARDS_PLAYED_BACKFILL_FALLBACK,
        CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES=CARDS_PLAYED_RECOVERY_MAX_COMPRESSED_BYTES,
        CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES=CARDS_PLAYED_RECOVERY_MAX_DECODED_BYTES,
        _apply_cards_played_backfill_match=_apply_cards_played_backfill_match,
        _match_player_ids_for_stats=_match_player_ids_for_stats,
        _safe_json_loads=_safe_json_loads,
        get_db_connection=get_db_connection,
        load_replay_blob=load_replay_blob,
        normalize_username_key=normalize_username_key,
        recover_cards_played_from_replay_blob=recover_cards_played_from_replay_blob,
    )


def backfill_achievements_from_matches(dry_run=True, limit=None):
    return _achievement_backfill.backfill_achievements_from_matches(
        dry_run,
        limit,
        ACHIEVEMENT_DEFS=ACHIEVEMENT_DEFS,
        _safe_json_loads=_safe_json_loads,
        backfill_cards_played_achievements_from_matches=backfill_cards_played_achievements_from_matches,
        get_db_connection=get_db_connection,
        process_match_achievements=process_match_achievements,
    )


def _soft_reset_gr(value):
    return _economy_ops._soft_reset_gr(
        value,
        GR_INITIAL=GR_INITIAL,
        GR_SOFT_RESET_MAX=GR_SOFT_RESET_MAX,
        GR_SOFT_RESET_MIN=GR_SOFT_RESET_MIN,
        GR_SOFT_RESET_RATIO=GR_SOFT_RESET_RATIO,
    )


def _gr_season_period(season_id, fallback_end_at=None):
    return _economy_ops._gr_season_period(
        season_id,
        fallback_end_at,
        GR_SEASON_TIMEZONE=GR_SEASON_TIMEZONE,
        _parse_utc_datetime=_parse_utc_datetime,
        utc_iso=utc_iso,
    )


def _gr_season_valid_match_counts_for_conn(
    conn,
    user_ids,
    season_id,
    fallback_end_at=None,
):
    return _economy_ops._gr_season_valid_match_counts_for_conn(
        conn,
        user_ids,
        season_id,
        fallback_end_at,
        GR_RANKED_ERA=GR_RANKED_ERA,
        RANKING_MIN_ACTIONS_PER_SIDE=RANKING_MIN_ACTIONS_PER_SIDE,
        RANKING_MIN_DURATION_SECONDS=RANKING_MIN_DURATION_SECONDS,
        _gr_season_period=_gr_season_period,
        _match_has_action_counts_for_stats=_match_has_action_counts_for_stats,
        _match_player_ids_for_stats=_match_player_ids_for_stats,
        _match_side_action_counts_for_stats=_match_side_action_counts_for_stats,
        _safe_json_loads=_safe_json_loads,
        normalize_username_key=normalize_username_key,
    )


def _gr_season_activity_random():
    return _economy_ops._gr_season_activity_random()


def _calculate_gr_season_activity_reward(season_gr, random_value):
    return _economy_ops._calculate_gr_season_activity_reward(
        season_gr,
        random_value,
        GR_INITIAL=GR_INITIAL,
        GR_SEASON_ACTIVITY_REWARD_CAP=GR_SEASON_ACTIVITY_REWARD_CAP,
    )


def _award_gr_season_activity_reward_for_conn(
    conn,
    user_id,
    previous_season_id,
    season_id,
    old_gr,
    valid_matches,
    created_at,
):
    return _economy_ops._award_gr_season_activity_reward_for_conn(
        conn,
        user_id,
        previous_season_id,
        season_id,
        old_gr,
        valid_matches,
        created_at,
        GR_SEASON_ACTIVITY_MIN_VALID_MATCHES=GR_SEASON_ACTIVITY_MIN_VALID_MATCHES,
        _calculate_gr_season_activity_reward=_calculate_gr_season_activity_reward,
        _currency_source_exists=_currency_source_exists,
        _earned_dew_amount_conn=_earned_dew_amount_conn,
        _gr_season_activity_random=_gr_season_activity_random,
        scale_dew_gain_conn=scale_dew_gain_conn,
    )


def ensure_current_gr_season_for_conn(conn, user_ids=None):
    return _economy_ops.ensure_current_gr_season_for_conn(
        conn,
        user_ids,
        GR_INITIAL=GR_INITIAL,
        GR_RANKED_ERA=GR_RANKED_ERA,
        _award_gr_season_activity_reward_for_conn=_award_gr_season_activity_reward_for_conn,
        _gr_season_valid_match_counts_for_conn=_gr_season_valid_match_counts_for_conn,
        _soft_reset_gr=_soft_reset_gr,
        current_gr_season=current_gr_season,
        utc_now=utc_now,
    )


def ensure_current_gr_season(user_ids=None):
    with get_db_connection() as conn:
        season = ensure_current_gr_season_for_conn(conn, user_ids)
        conn.commit()
        return season


def _leaderboard_payload(row, rank=None, scope='season', equipped_titles=None, name_style=None):
    return _leaderboard_storage._leaderboard_payload(
        row, rank=rank, scope=scope, equipped_titles=equipped_titles, name_style=name_style,
        rank_rules=lambda: _rank,
        current_gr_season=lambda: current_gr_season(),
        name_style_fallback_color=lambda style: _name_style_fallback_color(style),
    )


def list_leaderboard(min_games=None, limit=50, scope='season'):
    return _leaderboard_storage.list_leaderboard(
        min_games, limit, scope,
        get_db_connection=lambda: get_db_connection(),
        ensure_current_gr_season_for_conn=lambda conn: ensure_current_gr_season_for_conn(conn),
        season_min_games=lambda: GR_SEASON_MIN_GAMES,
        total_min_games=lambda: GR_TOTAL_MIN_GAMES,
        equipped_titles_by_user_conn=lambda conn, ids: _equipped_titles_by_user_conn(conn, ids),
        title_name_style_conn=lambda conn, uid: _title_name_style_conn(conn, uid),
        leaderboard_payload=lambda row, **kwargs: _leaderboard_payload(row, **kwargs),
    )


def list_leaderboard_ids(limit=10, scope='total', min_games=None):
    """榜单前 N 的 user_id 集合（匹配规则用，口径与 list_leaderboard 完全一致）。"""
    return _leaderboard_storage.list_leaderboard_ids(
        limit, scope, min_games,
        list_leaderboard=lambda **kwargs: list_leaderboard(**kwargs),
    )


def get_leaderboard_rank(user_id, min_games=None, scope='season'):
    return _leaderboard_storage.get_leaderboard_rank(
        user_id, min_games, scope,
        get_db_connection=lambda: get_db_connection(),
        ensure_current_gr_season_for_conn=lambda conn, ids: ensure_current_gr_season_for_conn(conn, ids),
        season_min_games=lambda: GR_SEASON_MIN_GAMES,
        total_min_games=lambda: GR_TOTAL_MIN_GAMES,
        equipped_titles_by_user_conn=lambda conn, ids: _equipped_titles_by_user_conn(conn, ids),
        title_name_style_conn=lambda conn, uid: _title_name_style_conn(conn, uid),
        leaderboard_payload=lambda row, **kwargs: _leaderboard_payload(row, **kwargs),
    )


def _user_account_initialize_user_conn(conn, user_id, created_at):
    from gtn.application.account_integrity import initialize_user_conn
    return initialize_user_conn(conn, user_id, created_at)

def _user_account_list_owned_player_skins(conn, user_id):
    from gtn.storage.cosmetics import player_skins
    return player_skins.list_owned_player_skins(conn, user_id)

def _user_account_list_owned_eye_shapes(conn, user_id):
    from gtn.storage.cosmetics import eye_styles
    return eye_styles.list_owned_eye_shapes(conn, user_id)

def _user_account_list_owned_mouth_shapes(conn, user_id):
    from gtn.storage.cosmetics import mouth_styles
    return mouth_styles.list_owned_mouth_shapes(conn, user_id)

def _user_account_dependencies():
    return _user_accounts_storage.UserAccountDependencies(
        get_db_connection=lambda *args, **kwargs: get_db_connection(*args, **kwargs),
        utc_now=lambda *args, **kwargs: utc_now(*args, **kwargs),
        utc_now_dt=lambda *args, **kwargs: utc_now_dt(*args, **kwargs),
        utc_iso=lambda *args, **kwargs: utc_iso(*args, **kwargs),
        row_to_user=lambda *args, **kwargs: row_to_user(*args, **kwargs),
        sanitize_username=lambda *args, **kwargs: sanitize_username(*args, **kwargs),
        normalize_username_key=lambda *args, **kwargs: normalize_username_key(*args, **kwargs),
        validate_username=lambda *args, **kwargs: validate_username(*args, **kwargs),
        validate_password=lambda *args, **kwargs: validate_password(*args, **kwargs),
        normalize_skin_config=lambda *args, **kwargs: normalize_skin_config(*args, **kwargs),
        generate_player_id=lambda *args, **kwargs: generate_player_id(*args, **kwargs),
        generate_password_hash=lambda *args, **kwargs: generate_password_hash(*args, **kwargs),
        check_password_hash=lambda *args, **kwargs: check_password_hash(*args, **kwargs),
        format_duration_zh=lambda *args, **kwargs: format_duration_zh(*args, **kwargs),
        ensure_current_gr_season_for_conn=lambda *args, **kwargs: ensure_current_gr_season_for_conn(*args, **kwargs),
        find_user_row_by_username_key=lambda *args, **kwargs: _find_user_row_by_username_key(*args, **kwargs),
        ensure_builtin_role_for_row=lambda *args, **kwargs: _ensure_builtin_role_for_row(*args, **kwargs),
        clear_expired_user_ban=lambda *args, **kwargs: _clear_expired_user_ban(*args, **kwargs),
        get_user_ban_status=lambda *args, **kwargs: get_user_ban_status(*args, **kwargs),
        remaining_seconds_until=lambda *args, **kwargs: _remaining_seconds_until(*args, **kwargs),
        dummy_login_password_hash=_DUMMY_LOGIN_PASSWORD_HASH,
        player_id_re=PLAYER_ID_RE,
        remember_token_days=REMEMBER_TOKEN_DAYS,
        initialize_user_conn=_user_account_initialize_user_conn,
        list_owned_player_skins=_user_account_list_owned_player_skins,
        list_owned_eye_shapes=_user_account_list_owned_eye_shapes,
        list_owned_mouth_shapes=_user_account_list_owned_mouth_shapes,
    )

def create_user(username, password):
    return _user_accounts_storage.create_user(_user_account_dependencies(), username, password)


_DUMMY_LOGIN_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(32))


def verify_user(username, password):
    return _user_accounts_storage.verify_user(_user_account_dependencies(), username, password)

def mark_user_last_seen(user_id):
    return _user_accounts_storage.mark_user_last_seen(_user_account_dependencies(), user_id)

def begin_user_online_session(user_id):
    return _user_accounts_storage.begin_user_online_session(_user_account_dependencies(), user_id)

def change_user_password(user_id, old_password, new_password):
    return _user_accounts_storage.change_user_password(_user_account_dependencies(), user_id, old_password, new_password)

def change_username(user_id, new_username):
    return _user_accounts_storage.change_username(_user_account_dependencies(), user_id, new_username)

def soft_delete_user(user_id, password):
    return _user_accounts_storage.soft_delete_user(_user_account_dependencies(), user_id, password)

def update_user_skin(user_id, skin_config):
    return _user_accounts_storage.update_user_skin(_user_account_dependencies(), user_id, skin_config)

def find_user_for_admin(identifier):
    return _user_accounts_storage.find_user_for_admin(_user_account_dependencies(), identifier)

def admin_change_username(identifier, new_username):
    return _user_accounts_storage.admin_change_username(_user_account_dependencies(), identifier, new_username)


def list_achievement_definitions():
    return [dict(item) for item in ACHIEVEMENT_DEFS]


def admin_grant_user_achievement(identifier, achievement_id):
    user = find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    aid = str(achievement_id or '').strip()
    defn = ACHIEVEMENT_DEF_MAP.get(aid)
    if not defn:
        return None, '成就不存在'
    now = utc_now()
    with get_db_connection() as conn:
        before = conn.execute(
            'SELECT unlocked FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
            (user['id'], aid),
        ).fetchone()
        already_unlocked = bool(before and int(before['unlocked'] or 0))
        unlocked = _unlock_achievement_conn(conn, user['id'], aid, now=now)
        conn.commit()
        row = conn.execute(
            'SELECT * FROM user_achievements WHERE user_id = ? AND achievement_id = ?',
            (user['id'], aid),
        ).fetchone()
        achievement = unlocked or _achievement_public_payload(defn, row=row, lang='zh')
    return {
        'user': find_user_for_admin(user['id']) or user,
        'achievement': achievement,
        'newly_unlocked': not already_unlocked,
    }, None


def admin_change_user_password(identifier, new_password):
    return _user_accounts_storage.admin_change_user_password(_user_account_dependencies(), identifier, new_password)

def admin_set_user_ban(identifier, banned=True, reason='', duration_seconds=None):
    return _user_accounts_storage.admin_set_user_ban(_user_account_dependencies(), identifier, banned, reason, duration_seconds)

def admin_restore_deleted_user(identifier):
    return _user_accounts_storage.admin_restore_deleted_user(_user_account_dependencies(), identifier)

def update_active_user_ban(identifier, reason='', duration_seconds=None):
    return _user_accounts_storage.update_active_user_ban(_user_account_dependencies(), identifier, reason, duration_seconds)


def _row_to_ip_ban(row):
    return _moderation_storage._row_to_ip_ban(
        row,
    )


def _clear_expired_ip_ban(conn, row):
    return _moderation_storage._clear_expired_ip_ban(
        conn,
        row,
        utc_now_dt=utc_now_dt,
    )


def set_ip_ban(ip, banned=True, reason='', duration_seconds=None, banned_by=''):
    return _moderation_storage.set_ip_ban(
        ip,
        banned,
        reason,
        duration_seconds,
        banned_by,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_now=utc_now,
        utc_iso=utc_iso,
    )


def update_active_ip_ban(ip, reason='', duration_seconds=None):
    return _moderation_storage.update_active_ip_ban(
        ip,
        reason,
        duration_seconds,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
    )


def get_ip_ban_status(ip):
    return _moderation_storage.get_ip_ban_status(
        ip,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
    )


def list_ip_bans(active_only=True, limit=100, offset=0, query=''):
    return _moderation_storage.list_ip_bans(
        active_only,
        limit,
        offset,
        query,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
    )


def _parse_utc(value):
    return _moderation_storage._parse_utc(
        value,
    )


def _remaining_seconds_until(value):
    return _moderation_storage._remaining_seconds_until(
        value,
        utc_now_dt=utc_now_dt,
    )


def _clear_expired_user_ban(conn, row):
    return _moderation_storage._clear_expired_user_ban(
        conn,
        row,
        utc_now_dt=utc_now_dt,
    )


def get_user_ban_status(user_id=None, username=None):
    return _moderation_storage.get_user_ban_status(
        user_id,
        username,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        row_to_user=row_to_user,
        find_user_row_by_username_key=_find_user_row_by_username_key,
    )


def record_chat_message(room_id, channel, sender_user_id, sender_name, message, normalized_message='', risk_level=0, hidden=False):
    return _chat_messages.record_chat_message(
        room_id, channel, sender_user_id, sender_name, message,
        normalized_message, risk_level, hidden,
        get_db_connection=get_db_connection, utc_now=utc_now,
    )


def recall_chat_message(message_id, *, actor_user_id=0, actor_name=''):
    """管理员撤回一条聊天消息（软删除：只置 hidden，原文保留便于追责）。

    返回被撤回消息的定位信息（room_id/channel/发送者），供广播与占位提示使用。
    """
    return _chat_messages.recall_chat_message(
        message_id, actor_user_id=actor_user_id, actor_name=actor_name,
        get_db_connection=get_db_connection, utc_now=utc_now,
    )


def get_chat_message_info(message_id):
    """只读查询一条聊天消息的定位信息（撤回前的权限判定用）。"""
    return _chat_messages.get_chat_message_info(message_id, get_db_connection=get_db_connection)


def recall_chat_messages_from_sender(sender_name, limit=20):
    """按昵称（或玩家号）取最近的消息 id，供控制台批量撤回。"""
    return _chat_messages.recall_chat_messages_from_sender(
        sender_name, limit, get_db_connection=get_db_connection,
    )


def list_lobby_chat_entries(beta_mode=False, limit=500):
    """大厅聊天历史：未撤回的消息照常返回；已撤回的返回原位占位（不带原文）。"""
    return _chat_messages.list_lobby_chat_entries(
        beta_mode, limit, get_db_connection=get_db_connection, utc_now=utc_now,
    )


def get_chat_message_with_context(message_id, context_limit=8):
    return _chat_messages.get_chat_message_with_context(
        message_id, context_limit, get_db_connection=get_db_connection,
    )


def set_user_mute(user_id, username='', seconds=600, reason='', muted_by=''):
    return _moderation_storage.set_user_mute(
        user_id,
        username,
        seconds,
        reason,
        muted_by,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
    )


def is_user_muted_db(user_id):
    return _moderation_storage.is_user_muted_db(
        user_id,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_now=utc_now,
    )


def list_active_mutes(limit=50, offset=0):
    return _moderation_storage.list_active_mutes(
        limit,
        offset,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_now=utc_now,
    )


def clear_user_mute(user_id):
    return _moderation_storage.clear_user_mute(
        user_id,
        get_db_connection=get_db_connection,
    )


def list_reputation_ledger_entries(user_id, limit=20):
    return _moderation_storage.list_reputation_ledger_entries(
        user_id,
        limit,
        get_db_connection=get_db_connection,
        safe_json_loads=_safe_json_loads,
    )


def _row_to_report(row):
    return _moderation_storage._row_to_report(
        row,
    )


def _report_evidence_summary_from_items(evidence_items):
    return _moderation_storage._report_evidence_summary_from_items(
        evidence_items,
    )


def _report_evidence_summary_for_conn(conn, report_id):
    return _moderation_storage._report_evidence_summary_for_conn(
        conn,
        report_id,
    )


def create_report_entry(
    reporter_user_id,
    object_type,
    object_id,
    category,
    reason_text='',
    target_user_id=None,
    target_username='',
    risk_level=0,
    evidence=None,
):
    return _moderation_storage.create_report_entry(
        reporter_user_id,
        object_type,
        object_id,
        category,
        reason_text,
        target_user_id,
        target_username,
        risk_level,
        evidence,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
    )


def list_reports(status='pending', limit=50, offset=0):
    return _moderation_storage.list_reports(
        status,
        limit,
        offset,
        get_db_connection=get_db_connection,
    )


def get_report_detail(report_id):
    return _moderation_storage.get_report_detail(
        report_id,
        get_db_connection=get_db_connection,
        safe_json_loads=_safe_json_loads,
    )


def resolve_report_entry(
    report_id,
    action,
    moderation_action='none',
    admin_username='',
    note='',
    duration_seconds=None,
    target_moderation_action=None,
    reporter_moderation_action=None,
):
    return _moderation_storage.resolve_report_entry(
        report_id,
        action,
        moderation_action,
        admin_username,
        note,
        duration_seconds,
        target_moderation_action,
        reporter_moderation_action,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
        get_report_detail=get_report_detail,
    )


def get_active_user_warnings(user_id, limit=3):
    return _moderation_storage.get_active_user_warnings(
        user_id,
        limit,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def list_active_moderation_records(kind='all', limit=50, offset=0):
    return _moderation_storage.list_active_moderation_records(
        kind,
        limit,
        offset,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_now=utc_now,
    )


def update_user_warning(action_id, reason='', duration_seconds=3600, active=True):
    return _moderation_storage.update_user_warning(
        action_id,
        reason,
        duration_seconds,
        active,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
    )


def _title_style_from_row(row):
    return _titles_storage._title_style_from_row(
        row,
        normalize_title_color=normalize_title_color,
        normalize_title_style=normalize_title_style,
        solid_title_style=solid_title_style,
    )


def _title_row_payload(row, equipped_slots=None):
    return _titles_storage._title_row_payload(
        row,
        equipped_slots,
        max_equipped=TITLE_MAX_EQUIPPED,
        title_style_fallback_color=title_style_fallback_color,
        normalize_title_color=normalize_title_color,
        _title_style_from_row=_title_style_from_row,
    )


def _list_user_titles_conn(conn, user_id, include_inactive=False):
    return _titles_storage._list_user_titles_conn(
        conn,
        user_id,
        include_inactive,
        _title_row_payload=_title_row_payload,
    )


def _equipped_titles_by_user_conn(conn, user_ids):
    return _titles_storage._equipped_titles_by_user_conn(
        conn,
        user_ids,
        max_equipped=TITLE_MAX_EQUIPPED,
        title_style_fallback_color=title_style_fallback_color,
        normalize_title_color=normalize_title_color,
        _title_style_from_row=_title_style_from_row,
    )


def _title_name_style_conn(conn, user_id):
    return _titles_storage._title_name_style_conn(
        conn,
        user_id,
        _title_style_from_row=_title_style_from_row,
        title_style_segment=title_style_segment,
    )


def _title_identity_fields_conn(conn, user_id):
    return _titles_storage._title_identity_fields_conn(
        conn,
        user_id,
        _equipped_titles_by_user_conn=_equipped_titles_by_user_conn,
        _title_name_style_conn=_title_name_style_conn,
        title_style_fallback_color=title_style_fallback_color,
    )


def public_identity_batch_conn(conn, user_ids):
    return _titles_storage.public_identity_batch_conn(
        conn,
        user_ids,
        _equipped_titles_by_user_conn=_equipped_titles_by_user_conn,
        _title_style_from_row=_title_style_from_row,
        title_style_segment=title_style_segment,
        title_style_fallback_color=title_style_fallback_color,
    )


def _compact_equipped_titles_conn(conn, user_id):
    return _titles_storage._compact_equipped_titles_conn(conn, user_id, max_equipped=TITLE_MAX_EQUIPPED)


def _upsert_title_catalog_conn(
    conn,
    title_id,
    name,
    color,
    source_type='admin',
    source_ref='',
    price_free=None,
    price_paid=None,
    purchasable=False,
    active=True,
    style=None,
    style_markup='',
    shop_weight=0,
):
    return _titles_storage._upsert_title_catalog_conn(
        conn,
        title_id,
        name,
        color,
        source_type,
        source_ref,
        price_free,
        price_paid,
        purchasable,
        active,
        style,
        style_markup,
        shop_weight,
        _normalize_title_id=_normalize_title_id,
        normalize_title_color=normalize_title_color,
        normalize_title_style=normalize_title_style,
        solid_title_style=solid_title_style,
        title_style_plain_text=title_style_plain_text,
        title_style_fallback_color=title_style_fallback_color,
        title_style_json=title_style_json,
        utc_now=utc_now,
    )


def _seed_title_shop_catalog_conn(conn):
    return _titles_storage._seed_title_shop_catalog_conn(
        conn,
        title_shop_catalog=TITLE_SHOP_CATALOG,
        _normalize_title_id=_normalize_title_id,
        parse_title_style=parse_title_style,
        title_style_fallback_color=title_style_fallback_color,
        _upsert_title_catalog_conn=_upsert_title_catalog_conn,
    )


def _title_style_markup_from_style(style):
    return _titles_storage._title_style_markup_from_style(style)


def _title_catalog_snapshot_conn(conn):
    return _titles_storage._title_catalog_snapshot_conn(
        conn,
        _title_style_from_row=_title_style_from_row,
        normalize_title_color=normalize_title_color,
        title_style_fallback_color=title_style_fallback_color,
        _title_style_markup_from_style=_title_style_markup_from_style,
    )


def _title_catalog_snapshot_json(snapshot):
    return _titles_storage._title_catalog_snapshot_json(snapshot)


def _title_catalog_snapshot_hash(snapshot):
    return _titles_storage._title_catalog_snapshot_hash(
        snapshot,
        _title_catalog_snapshot_json=_title_catalog_snapshot_json,
    )


def _title_catalog_revision_payload(row):
    return _titles_storage._title_catalog_revision_payload(row)


def _insert_title_catalog_revision_conn(
    conn, snapshot, parent_revision_id=None, kind='publish', actor=None, message='',
):
    return _titles_storage._insert_title_catalog_revision_conn(
        conn,
        snapshot,
        parent_revision_id,
        kind,
        actor,
        message,
        _title_catalog_snapshot_json=_title_catalog_snapshot_json,
        utc_now=utc_now,
    )


def _ensure_title_catalog_revision_state_conn(conn):
    return _titles_storage._ensure_title_catalog_revision_state_conn(
        conn,
        _title_catalog_snapshot_conn=_title_catalog_snapshot_conn,
        _insert_title_catalog_revision_conn=_insert_title_catalog_revision_conn,
        utc_now=utc_now,
    )


def _title_editor_optional_int(value, field_name, maximum=1000000000):
    return _titles_storage._title_editor_optional_int(value, field_name, maximum)


def _normalize_title_editor_catalog(raw_catalog, current_snapshot=None):
    return _titles_storage._normalize_title_editor_catalog(
        raw_catalog,
        current_snapshot,
        _normalize_title_id=_normalize_title_id,
        normalize_title_color=normalize_title_color,
        parse_title_style=parse_title_style,
        normalize_title_style=normalize_title_style,
        title_style_plain_text=title_style_plain_text,
        _title_style_markup_from_style=_title_style_markup_from_style,
        title_style_fallback_color=title_style_fallback_color,
        _title_editor_optional_int=_title_editor_optional_int,
    )


def _title_catalog_diff_conn(conn, current_snapshot, target_snapshot):
    return _titles_storage._title_catalog_diff_conn(
        conn,
        current_snapshot,
        target_snapshot,
        title_style_segment=title_style_segment,
    )


def _apply_title_catalog_snapshot_conn(conn, snapshot):
    return _titles_storage._apply_title_catalog_snapshot_conn(
        conn,
        snapshot,
        _upsert_title_catalog_conn=_upsert_title_catalog_conn,
        title_style_segment=title_style_segment,
    )


def _title_catalog_backup_root():
    return _titles_storage._title_catalog_backup_root(
        configured_backup_dir=os.environ.get('GTN_TITLE_CATALOG_BACKUP_DIR'),
        db_path=DB_PATH,
    )


def _write_title_catalog_backup(revision_id, snapshot, created_at=None):
    return _titles_storage._write_title_catalog_backup(
        revision_id,
        snapshot,
        created_at,
        _title_catalog_backup_root=_title_catalog_backup_root,
        _title_catalog_snapshot_json=_title_catalog_snapshot_json,
        _parse_utc_datetime=_parse_utc_datetime,
        utc_now=utc_now,
        backend_timezone=THORN_DEW_TIMEZONE,
        revision_retention=TITLE_CATALOG_REVISION_RETENTION,
        daily_backup_days=TITLE_CATALOG_DAILY_BACKUP_DAYS,
    )


def _record_title_catalog_mutation_conn(
    conn,
    before_snapshot,
    parent_revision_id,
    actor=None,
    kind='admin',
    message='',
):
    return _titles_storage._record_title_catalog_mutation_conn(
        conn,
        before_snapshot,
        parent_revision_id,
        actor,
        kind,
        message,
        _title_catalog_snapshot_conn=_title_catalog_snapshot_conn,
        _title_catalog_snapshot_hash=_title_catalog_snapshot_hash,
        _apply_title_catalog_snapshot_conn=_apply_title_catalog_snapshot_conn,
        _title_catalog_diff_conn=_title_catalog_diff_conn,
        _insert_title_catalog_revision_conn=_insert_title_catalog_revision_conn,
        _title_editor_audit_conn=_title_editor_audit_conn,
        _title_editor_affected_user_ids_conn=_title_editor_affected_user_ids_conn,
        _prune_title_editor_revisions_conn=_prune_title_editor_revisions_conn,
        utc_now=utc_now,
    )


def _write_title_catalog_change_backups(
    prior_revision_id,
    prior_snapshot,
    prior_created_at,
    result,
):
    return _titles_storage._write_title_catalog_change_backups(
        prior_revision_id,
        prior_snapshot,
        prior_created_at,
        result,
        _write_title_catalog_backup=_write_title_catalog_backup,
        utc_now=utc_now,
    )


def _grant_user_title_conn(
    conn,
    user_id,
    title_id,
    acquired_source='admin',
    acquired_ref='',
    equip=False,
    quantity=1,
    allow_duplicate=False,
):
    return _titles_storage._grant_user_title_conn(
        conn,
        user_id,
        title_id,
        acquired_source,
        acquired_ref,
        equip,
        quantity,
        allow_duplicate,
        _normalize_title_id=_normalize_title_id,
        max_equipped=TITLE_MAX_EQUIPPED,
        _compact_equipped_titles_conn=_compact_equipped_titles_conn,
        utc_now=utc_now,
    )


def _remove_legacy_role_titles_conn(conn):
    return _titles_storage._remove_legacy_role_titles_conn(
        conn,
        _compact_equipped_titles_conn=_compact_equipped_titles_conn,
    )


def list_user_titles(user_id, include_inactive=False):
    return _titles_storage.list_user_titles(
        user_id,
        include_inactive,
        get_db_connection=get_db_connection,
        _list_user_titles_conn=_list_user_titles_conn,
    )


def get_user_title_center(user_id):
    return _titles_storage.get_user_title_center(
        user_id,
        get_db_connection=get_db_connection,
        max_equipped=TITLE_MAX_EQUIPPED,
        _list_user_titles_conn=_list_user_titles_conn,
        _equipped_titles_by_user_conn=_equipped_titles_by_user_conn,
        _title_name_style_conn=_title_name_style_conn,
    )


def set_user_equipped_titles(user_id, title_ids):
    return _titles_storage.set_user_equipped_titles(
        user_id,
        title_ids,
        get_db_connection=get_db_connection,
        max_equipped=TITLE_MAX_EQUIPPED,
        _normalize_title_id=_normalize_title_id,
        get_user_title_center=get_user_title_center,
    )


def set_user_title_name_style(user_id, title_id='', segment_id=''):
    return _titles_storage.set_user_title_name_style(
        user_id,
        title_id,
        segment_id,
        get_db_connection=get_db_connection,
        _normalize_title_id=_normalize_title_id,
        _title_style_from_row=_title_style_from_row,
        title_style_segment=title_style_segment,
        utc_now=utc_now,
        get_user_title_center=get_user_title_center,
    )


def _title_shop_now():
    return datetime.now(THORN_DEW_TIMEZONE)


def _title_shop_date(now=None):
    return (now or _title_shop_now()).strftime('%Y-%m-%d')


def _title_shop_seconds_to_refresh(now=None):
    current = now or _title_shop_now()
    tomorrow = (current + timedelta(days=1)).date()
    boundary = datetime.combine(tomorrow, datetime.min.time(), tzinfo=THORN_DEW_TIMEZONE)
    return max(0, int((boundary - current).total_seconds()))


# Resolve facade hooks when called, including patches shared with the cosmetic shops.
def _weighted_unique_title_ids(rows, count):
    return _title_shop_storage._weighted_unique_title_ids(
        rows, count, new_chooser=lambda: random.SystemRandom(),
    )


def _create_title_shop_set_conn(conn, shop_date, scope_key, kind):
    return _title_shop_storage._create_title_shop_set_conn(
        conn, shop_date, scope_key, kind,
        offer_count=lambda: TITLE_SHOP_OFFER_COUNT,
        token_hex=lambda n: secrets.token_hex(n),
        utc_now=lambda: utc_now(),
        weighted_unique_title_ids=lambda rows, count: _weighted_unique_title_ids(rows, count),
    )


def _ensure_global_title_shop_set_conn(conn, shop_date):
    return _title_shop_storage._ensure_global_title_shop_set_conn(
        conn, shop_date,
        offer_count=lambda: TITLE_SHOP_OFFER_COUNT,
        create_set=lambda c, date, scope, kind: _create_title_shop_set_conn(c, date, scope, kind),
    )


def _ensure_title_shop_user_state_conn(conn, user_id, shop_date):
    return _title_shop_storage._ensure_title_shop_user_state_conn(
        conn, user_id, shop_date,
        ensure_global_set=lambda c, date: _ensure_global_title_shop_set_conn(c, date),
        utc_now=lambda: utc_now(),
    )


def _title_shop_payload_conn(conn, user_id, state, now=None):
    return _title_shop_storage._title_shop_payload_conn(
        conn, user_id, state, now=now,
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        seconds_to_refresh=lambda current: _title_shop_seconds_to_refresh(current),
        title_row_payload=lambda row: _title_row_payload(row),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        offer_count=lambda: TITLE_SHOP_OFFER_COUNT,
        refresh_base_cost=lambda: TITLE_SHOP_REFRESH_BASE_COST,
        refresh_cost_step=lambda: TITLE_SHOP_REFRESH_COST_STEP,
    )


def get_user_title_shop(user_id):
    return _title_shop_storage.get_user_title_shop(
        user_id,
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        connect=lambda: get_db_connection(),
        ensure_user_state=lambda c, uid, date: _ensure_title_shop_user_state_conn(c, uid, date),
        shop_payload=lambda c, uid, state, *, now: _title_shop_payload_conn(c, uid, state, now=now),
    )


def refresh_user_title_shop(user_id):
    return _title_shop_storage.refresh_user_title_shop(
        user_id,
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        connect=lambda: get_db_connection(),
        ensure_user_state=lambda c, uid, date: _ensure_title_shop_user_state_conn(c, uid, date),
        shop_payload=lambda c, uid, state, *, now: _title_shop_payload_conn(c, uid, state, now=now),
        create_set=lambda c, date, scope, kind: _create_title_shop_set_conn(c, date, scope, kind),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        utc_now=lambda: utc_now(),
        refresh_base_cost=lambda: TITLE_SHOP_REFRESH_BASE_COST,
        refresh_cost_step=lambda: TITLE_SHOP_REFRESH_COST_STEP,
    )


def set_user_title_shop_locked(user_id, locked):
    return _title_shop_storage.set_user_title_shop_locked(
        user_id, locked,
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        connect=lambda: get_db_connection(),
        ensure_user_state=lambda c, uid, date: _ensure_title_shop_user_state_conn(c, uid, date),
        shop_payload=lambda c, uid, state, *, now: _title_shop_payload_conn(c, uid, state, now=now),
        ensure_global_set=lambda c, date: _ensure_global_title_shop_set_conn(c, date),
        utc_now=lambda: utc_now(),
    )


def purchase_user_title_shop_offer(user_id, set_id, slot):
    return _title_shop_storage.purchase_user_title_shop_offer(
        user_id, set_id, slot,
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        connect=lambda: get_db_connection(),
        ensure_user_state=lambda c, uid, date: _ensure_title_shop_user_state_conn(c, uid, date),
        shop_payload=lambda c, uid, state, *, now: _title_shop_payload_conn(c, uid, state, now=now),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        grant_title=lambda c, uid, title, *, acquired_source, acquired_ref, quantity, allow_duplicate: (
            _grant_user_title_conn(
                c, uid, title, acquired_source=acquired_source, acquired_ref=acquired_ref,
                quantity=quantity, allow_duplicate=allow_duplicate,
            )
        ),
        read_title_center=lambda uid: get_user_title_center(uid),
        utc_now=lambda: utc_now(),
    )


def admin_grant_user_title(
    identifier,
    name,
    color,
    title_id='',
    equip=False,
    source_type='admin',
    source_ref='',
    quantity=1,
):
    return _titles_storage.admin_grant_user_title(
        identifier,
        name,
        color,
        title_id,
        equip,
        source_type,
        source_ref,
        quantity,
        find_user_for_admin=find_user_for_admin,
        normalize_title_color=normalize_title_color,
        parse_title_style=parse_title_style,
        title_style_plain_text=title_style_plain_text,
        title_style_fallback_color=title_style_fallback_color,
        _normalize_title_id=_normalize_title_id,
        _generated_title_id=_generated_title_id,
        title_style_json=title_style_json,
        get_db_connection=get_db_connection,
        _ensure_title_catalog_revision_state_conn=_ensure_title_catalog_revision_state_conn,
        _title_catalog_snapshot_conn=_title_catalog_snapshot_conn,
        _upsert_title_catalog_conn=_upsert_title_catalog_conn,
        _record_title_catalog_mutation_conn=_record_title_catalog_mutation_conn,
        _grant_user_title_conn=_grant_user_title_conn,
        _write_title_catalog_change_backups=_write_title_catalog_change_backups,
        get_user_title_center=get_user_title_center,
    )


def admin_remove_user_title(identifier, title_identifier, quantity=1):
    return _titles_storage.admin_remove_user_title(
        identifier,
        title_identifier,
        quantity,
        find_user_for_admin=find_user_for_admin,
        get_db_connection=get_db_connection,
        _compact_equipped_titles_conn=_compact_equipped_titles_conn,
        get_user_title_center=get_user_title_center,
    )


def admin_set_title_catalog_style(title_identifier, style_markup):
    return _titles_storage.admin_set_title_catalog_style(
        title_identifier,
        style_markup,
        parse_title_style=parse_title_style,
        get_db_connection=get_db_connection,
        _ensure_title_catalog_revision_state_conn=_ensure_title_catalog_revision_state_conn,
        _title_catalog_snapshot_conn=_title_catalog_snapshot_conn,
        title_style_plain_text=title_style_plain_text,
        title_style_fallback_color=title_style_fallback_color,
        title_style_json=title_style_json,
        utc_now=utc_now,
        _record_title_catalog_mutation_conn=_record_title_catalog_mutation_conn,
        _title_row_payload=_title_row_payload,
        _write_title_catalog_change_backups=_write_title_catalog_change_backups,
    )


def admin_list_title_catalog(query='', limit=100):
    token = str(query or '').strip()
    safe_limit = max(1, min(int(limit or 100), 300))
    with get_db_connection() as conn:
        if token:
            rows = conn.execute(
                '''
                SELECT * FROM title_catalog
                WHERE title_id LIKE ? OR name LIKE ?
                ORDER BY active DESC, name COLLATE NOCASE, title_id
                LIMIT ?
                ''',
                (f'%{token}%', f'%{token}%', safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                '''
                SELECT * FROM title_catalog
                ORDER BY active DESC, name COLLATE NOCASE, title_id
                LIMIT ?
                ''',
                (safe_limit,),
            ).fetchall()
        return [_title_row_payload(row) for row in rows]


# Keep host hooks live at the original lookup points, including test fixture patches.
def _title_editor_history_conn(conn, limit=50):
    return _title_editor_storage._title_editor_history_conn(
        conn, limit,
        _title_catalog_revision_payload=lambda row: _title_catalog_revision_payload(row),
    )


def _title_editor_audit_conn(conn, actor, action, revision_id=None, detail=None):
    return _title_editor_storage._title_editor_audit_conn(
        conn, actor, action, revision_id, detail, utc_now=lambda: utc_now(),
    )


def _prune_title_editor_revisions_conn(conn):
    return _title_editor_storage._prune_title_editor_revisions_conn(
        conn, revision_retention=lambda: TITLE_CATALOG_REVISION_RETENTION,
    )


def _title_editor_workspace_conn(conn, user_id, history_limit=50):
    return _title_editor_storage._title_editor_workspace_conn(
        conn, user_id, history_limit,
        _ensure_title_catalog_revision_state_conn=lambda c: _ensure_title_catalog_revision_state_conn(c),
        _title_catalog_snapshot_conn=lambda c: _title_catalog_snapshot_conn(c),
        _title_catalog_snapshot_hash=lambda snapshot: _title_catalog_snapshot_hash(snapshot),
        _title_catalog_diff_conn=lambda c, current, draft: _title_catalog_diff_conn(c, current, draft),
        _title_catalog_revision_payload=lambda row: _title_catalog_revision_payload(row),
        _title_editor_history_conn=lambda c, limit: _title_editor_history_conn(c, limit),
    )


def get_title_editor_workspace(user_id, history_limit=50):
    return _title_editor_storage.get_title_editor_workspace(
        user_id, history_limit,
        get_db_connection=lambda: get_db_connection(),
        _title_editor_workspace_conn=lambda c, uid, *, history_limit: _title_editor_workspace_conn(
            c, uid, history_limit=history_limit,
        ),
        _title_catalog_backup_root=lambda: _title_catalog_backup_root(),
        local_backup_date=lambda: datetime.now(THORN_DEW_TIMEZONE).date().isoformat(),
        _write_title_catalog_backup=lambda revision, snapshot, created: _write_title_catalog_backup(
            revision, snapshot, created,
        ),
    )


def save_title_editor_draft(user_id, base_revision_id, raw_catalog):
    return _title_editor_storage.save_title_editor_draft(
        user_id, base_revision_id, raw_catalog,
        get_db_connection=lambda: get_db_connection(),
        _ensure_title_catalog_revision_state_conn=lambda c: _ensure_title_catalog_revision_state_conn(c),
        _title_catalog_snapshot_conn=lambda c: _title_catalog_snapshot_conn(c),
        _normalize_title_editor_catalog=lambda raw, *, current_snapshot: _normalize_title_editor_catalog(
            raw, current_snapshot=current_snapshot,
        ),
        _title_catalog_snapshot_json=lambda snapshot: _title_catalog_snapshot_json(snapshot),
        _title_catalog_diff_conn=lambda c, current, draft: _title_catalog_diff_conn(c, current, draft),
        utc_now=lambda: utc_now(),
    )


def discard_title_editor_draft(user_id, actor=None):
    return _title_editor_storage.discard_title_editor_draft(
        user_id, actor,
        get_db_connection=lambda: get_db_connection(),
        _title_editor_audit_conn=lambda c, by, action: _title_editor_audit_conn(c, by, action),
    )


def _title_editor_affected_user_ids_conn(conn, title_ids):
    return _title_editor_storage._title_editor_affected_user_ids_conn(conn, title_ids)


def _publish_title_catalog_snapshot_conn(
    conn, target_snapshot, actor, kind, message, parent_revision_id,
):
    return _title_editor_storage._publish_title_catalog_snapshot_conn(
        conn, target_snapshot, actor, kind, message, parent_revision_id,
        _title_catalog_snapshot_conn=lambda c: _title_catalog_snapshot_conn(c),
        _normalize_title_editor_catalog=lambda raw, *, current_snapshot: _normalize_title_editor_catalog(
            raw, current_snapshot=current_snapshot,
        ),
        _title_catalog_diff_conn=lambda c, current, target: _title_catalog_diff_conn(c, current, target),
        _title_catalog_snapshot_hash=lambda snapshot: _title_catalog_snapshot_hash(snapshot),
        _apply_title_catalog_snapshot_conn=lambda c, snapshot: _apply_title_catalog_snapshot_conn(c, snapshot),
        _insert_title_catalog_revision_conn=lambda c, snapshot, *, parent_revision_id, kind, actor, message: (
            _insert_title_catalog_revision_conn(
                c, snapshot, parent_revision_id=parent_revision_id, kind=kind, actor=actor, message=message,
            )
        ),
        utc_now=lambda: utc_now(),
        _title_editor_audit_conn=lambda c, by, action, revision, detail: _title_editor_audit_conn(
            c, by, action, revision, detail,
        ),
        _title_editor_affected_user_ids_conn=lambda c, ids: _title_editor_affected_user_ids_conn(c, ids),
        _prune_title_editor_revisions_conn=lambda c: _prune_title_editor_revisions_conn(c),
    )


def publish_title_editor_draft(user_id, actor=None, message=''):
    return _title_editor_storage.publish_title_editor_draft(
        user_id, actor, message,
        get_db_connection=lambda: get_db_connection(),
        _ensure_title_catalog_revision_state_conn=lambda c: _ensure_title_catalog_revision_state_conn(c),
        _title_catalog_snapshot_conn=lambda c: _title_catalog_snapshot_conn(c),
        _publish_title_catalog_snapshot_conn=lambda c, target, by, kind, note, parent: (
            _publish_title_catalog_snapshot_conn(c, target, by, kind, note, parent)
        ),
        utc_now=lambda: utc_now(),
        _write_title_catalog_backup=lambda revision, snapshot, created: _write_title_catalog_backup(
            revision, snapshot, created,
        ),
    )


def rollback_title_catalog_revision(user_id, target_revision_id, actor=None, message=''):
    return _title_editor_storage.rollback_title_catalog_revision(
        user_id, target_revision_id, actor, message,
        get_db_connection=lambda: get_db_connection(),
        _ensure_title_catalog_revision_state_conn=lambda c: _ensure_title_catalog_revision_state_conn(c),
        _title_catalog_snapshot_conn=lambda c: _title_catalog_snapshot_conn(c),
        _publish_title_catalog_snapshot_conn=lambda c, target, by, kind, note, parent: (
            _publish_title_catalog_snapshot_conn(c, target, by, kind, note, parent)
        ),
        utc_now=lambda: utc_now(),
        _write_title_catalog_backup=lambda revision, snapshot, created: _write_title_catalog_backup(
            revision, snapshot, created,
        ),
    )


def _name_style_fallback_color(name_style):
    if not isinstance(name_style, dict) or not name_style.get('paint'):
        return None
    return title_style_fallback_color({
        'segments': [{'text': '', 'paint': name_style.get('paint') or {}}],
    }, None)


def _user_role_dependencies() -> _user_roles_storage.UserRoleDependencies:
    # Resolve hooks when called, including the profile fallback and clear-to-set delegation.
    return _user_roles_storage.UserRoleDependencies(
        get_db_connection=lambda: get_db_connection(),
        find_user_row_by_username_key=lambda conn, token: _find_user_row_by_username_key(conn, token),
        ensure_builtin_role_for_row=lambda conn, row: _ensure_builtin_role_for_row(conn, row),
        seed_builtin_user_roles=lambda conn: _seed_builtin_user_roles(conn),
        title_identity_fields_conn=lambda conn, uid: _title_identity_fields_conn(conn, uid),
        role_row_to_profile=lambda user, role, titles, style: _role_row_to_profile(user, role, titles, style),
        name_style_fallback_color=lambda style: _name_style_fallback_color(style),
        role_defaults=lambda role: _role_defaults(role),
        normalize_role_color=lambda color, fallback: _normalize_role_color(color, fallback),
        normalize_role_type=lambda role: _normalize_role_type(role),
        sanitize_username=lambda query: sanitize_username(query),
        normalize_username_key=lambda name: normalize_username_key(name),
        find_user_for_admin=lambda identifier: find_user_for_admin(identifier),
        utc_now=lambda: utc_now(),
        row_to_user=lambda row: row_to_user(row),
        admin_set_user_role=lambda uid, role: admin_set_user_role(uid, role),
    )


def _role_row_to_profile(user_row, role_row, equipped_titles=None, name_style=None):
    return _user_roles_storage._role_row_to_profile(
        _user_role_dependencies(), user_row, role_row, equipped_titles, name_style,
    )


def get_user_role_profile(identifier):
    return _user_roles_storage.get_user_role_profile(_user_role_dependencies(), identifier)


def user_role_can_direct_friend(user_row_or_id):
    return _user_roles_storage.user_role_can_direct_friend(_user_role_dependencies(), user_row_or_id)


def list_user_roles(query='', limit=100):
    return _user_roles_storage.list_user_roles(_user_role_dependencies(), query, limit)


def admin_set_user_role(identifier, role_type):
    return _user_roles_storage.admin_set_user_role(_user_role_dependencies(), identifier, role_type)


def admin_clear_user_role(identifier):
    return _user_roles_storage.admin_clear_user_role(_user_role_dependencies(), identifier)


def get_user_by_id(user_id):
    return _user_accounts_storage.get_user_by_id(_user_account_dependencies(), user_id)

def get_user_by_id_for_session(user_id):
    return _user_accounts_storage.get_user_by_id_for_session(_user_account_dependencies(), user_id)

def get_user_by_username(username):
    return _user_accounts_storage.get_user_by_username(_user_account_dependencies(), username)

def _remember_token_hash(token):
    return _user_accounts_storage._remember_token_hash(_user_account_dependencies(), token)

def _split_remember_cookie(value):
    return _user_accounts_storage._split_remember_cookie(_user_account_dependencies(), value)

def create_remember_token(user_id):
    return _user_accounts_storage.create_remember_token(_user_account_dependencies(), user_id)

def verify_remember_token(cookie_value):
    return _user_accounts_storage.verify_remember_token(_user_account_dependencies(), cookie_value)

def revoke_remember_token(cookie_value):
    return _user_accounts_storage.revoke_remember_token(_user_account_dependencies(), cookie_value)


ADMIN_USER_SORTS = {
    'id': 'id',
    'player_id': 'player_id',
    'username': 'username_lower',
    'created_at': 'created_at',
    'last_login_at': 'last_login_at',
    'games_played': 'games_played',
    'wins': 'wins',
    'losses': 'losses',
    'draws': 'draws',
    'play_seconds': 'play_seconds',
    'reputation': 'reputation',
    'win_rate': 'CASE WHEN games_played > 0 THEN CAST(wins AS REAL) / games_played ELSE 0 END',
    'dew_earned_total': 'COALESCE(dew_sort.dew_earned_total, 0)',
    'dew_current_total': '(thorn_dew_free + thorn_dew_paid)',
    'dew_daily_avg_7d': 'COALESCE(dew_sort.dew_daily_avg_7d, 0)',
    'dew_daily_avg_30d': 'COALESCE(dew_sort.dew_daily_avg_30d, 0)',
    'golden_dew_earned_total': 'COALESCE(dew_sort.golden_dew_earned_total, 0)',
    'golden_dew_current_total': 'golden_dew',
    'golden_dew_daily_avg_7d': 'COALESCE(dew_sort.golden_dew_daily_avg_7d, 0)',
    'golden_dew_daily_avg_30d': 'COALESCE(dew_sort.golden_dew_daily_avg_30d, 0)',
}

# 只有这些流水统计项需要先按全部流水汇总再排序；余额可直接读 users 字段。
ADMIN_USER_DEW_SORTS = {
    'dew_earned_total',
    'dew_daily_avg_7d',
    'dew_daily_avg_30d',
}
ADMIN_USER_GOLDEN_SORTS = {
    'golden_dew_earned_total',
    'golden_dew_daily_avg_7d',
    'golden_dew_daily_avg_30d',
}


CARD_DRAFT_STAT_SORTS = _card_stats_storage.CARD_DRAFT_STAT_SORTS


OPENING_EVENT_STAT_SORTS = _card_stats_storage.OPENING_EVENT_STAT_SORTS


CARD_DRAFT_STATS_SPECIAL_MODES = _card_stats_storage.CARD_DRAFT_STATS_SPECIAL_MODES
CARD_DRAFT_STATS_QUEUE_MODES = _card_stats_storage.CARD_DRAFT_STATS_QUEUE_MODES


def card_draft_stats_mode_key(mode):
    return _card_stats_storage.card_draft_stats_mode_key(
        mode,
    )


def _card_draft_stats_mode_clause(mode):
    return _card_stats_storage._card_draft_stats_mode_clause(
        mode,
    )


def _card_draft_stats_mode_from_summary(summary, fallback_mode=''):
    return _card_stats_storage._card_draft_stats_mode_from_summary(
        summary,
        fallback_mode,
    )


def record_card_draft_pick(mode, option_ids, picked_id, rank_tier=0):
    return _card_stats_storage.record_card_draft_pick(
        mode,
        option_ids,
        picked_id,
        rank_tier,
        get_db_connection=get_db_connection,
        current_week_start=current_week_start,
        utc_now=utc_now,
    )


def record_card_draft_counts(mode, card_counts, rank_tier=0):
    return _card_stats_storage.record_card_draft_counts(
        mode,
        card_counts,
        rank_tier,
        get_db_connection=get_db_connection,
        current_week_start=current_week_start,
        utc_now=utc_now,
    )


def record_opening_event_pick_counts(mode, event_counts):
    return _card_stats_storage.record_opening_event_pick_counts(
        mode,
        event_counts,
        get_db_connection=get_db_connection,
        current_week_start=current_week_start,
        utc_now=utc_now,
    )


def record_opening_event_win_result(mode, player_event_ids, winner_indices=None, result='finished'):
    return _card_stats_storage.record_opening_event_win_result(
        mode,
        player_event_ids,
        winner_indices,
        result,
        get_db_connection=get_db_connection,
        current_week_start=current_week_start,
        utc_now=utc_now,
    )


def record_card_draft_win_result(mode, player_card_ids, winner_indices=None, result='finished', player_rank_tiers=None):
    return _card_stats_storage.record_card_draft_win_result(
        mode,
        player_card_ids,
        winner_indices,
        result,
        player_rank_tiers,
        get_db_connection=get_db_connection,
        current_week_start=current_week_start,
        utc_now=utc_now,
    )


def _match_draft_card_ids_by_player(summary):
    return _card_stats_storage._match_draft_card_ids_by_player(
        summary,
    )


def _match_winner_player_indices_for_card_stats(row, summary):
    return _card_stats_storage._match_winner_player_indices_for_card_stats(
        row,
        summary,
    )


def _match_player_rank_tiers_for_card_stats(summary, player_count):
    return _card_stats_storage._match_player_rank_tiers_for_card_stats(
        summary,
        player_count,
    )


def rebuild_card_draft_win_stats_from_matches():
    return _card_stats_storage.rebuild_card_draft_win_stats_from_matches(
        get_db_connection=get_db_connection,
        week_start_for_iso=week_start_for_iso,
        utc_now=utc_now,
        _safe_json_loads=_safe_json_loads,
    )


def rebuild_opening_event_win_stats_from_matches():
    return _card_stats_storage.rebuild_opening_event_win_stats_from_matches(
        get_db_connection=get_db_connection,
        week_start_for_iso=week_start_for_iso,
        utc_now=utc_now,
        _safe_json_loads=_safe_json_loads,
    )


def list_card_draft_stats(mode='', sort='pick_rate', order='desc', limit=300, offset=0, merge_modes=False, scope='total', week_start=None, winner_only=False, card_ids=None, rank_min=None, rank_max=None):
    return _card_stats_storage.list_card_draft_stats(
        mode,
        sort,
        order,
        limit,
        offset,
        merge_modes,
        scope,
        week_start,
        winner_only,
        card_ids,
        rank_min,
        rank_max,
        get_db_connection=get_db_connection,
        week_start_for_iso=week_start_for_iso,
    )


def list_opening_event_stats(mode='', sort='pick_rate', order='desc', limit=300, offset=0, merge_modes=False, scope='total', week_start=None, winner_only=False):
    return _card_stats_storage.list_opening_event_stats(
        mode,
        sort,
        order,
        limit,
        offset,
        merge_modes,
        scope,
        week_start,
        winner_only,
        get_db_connection=get_db_connection,
        week_start_for_iso=week_start_for_iso,
    )


def list_average_round_stats(scope='total', mode='', recent_days=7):
    return _card_stats_storage.list_average_round_stats(
        scope,
        mode,
        recent_days,
        get_db_connection=get_db_connection,
        utc_now_dt=utc_now_dt,
        _safe_json_loads=_safe_json_loads,
    )


def _dew_stats_for_users(conn, user_ids, now=None):
    return _card_stats_storage._dew_stats_for_users(
        conn,
        user_ids,
        now,
        utc_now_dt=utc_now_dt,
        utc_iso=utc_iso,
        _parse_utc_datetime=_parse_utc_datetime,
    )


def _apply_dew_stats(users, stats):
    return _card_stats_storage._apply_dew_stats(
        users,
        stats,
    )


def list_admin_users(query='', sort='last_login_at', order='desc', limit=30, offset=0, deleted=None,
                     reputation_min=None, reputation_max=None):
    return _admin_accounts_storage.list_admin_users(
        query,
        sort,
        order,
        limit,
        offset,
        deleted,
        reputation_min,
        reputation_max,
        ADMIN_USER_DEW_SORTS=ADMIN_USER_DEW_SORTS,
        ADMIN_USER_GOLDEN_SORTS=ADMIN_USER_GOLDEN_SORTS,
        ADMIN_USER_SORTS=ADMIN_USER_SORTS,
        _apply_dew_stats=_apply_dew_stats,
        _dew_stats_for_users=_dew_stats_for_users,
        get_db_connection=get_db_connection,
        row_to_admin_user=row_to_admin_user,
        sanitize_username=sanitize_username,
        utc_iso=utc_iso,
        utc_now_dt=utc_now_dt,
    )


def _safe_json_loads(value, fallback):
    try:
        return json.loads(value or '')
    except Exception:
        return fallback


def _match_winner_keys(row, player_names, summary):
    return _admin_accounts_storage._match_winner_keys(
        row,
        player_names,
        summary,
        _match_projection=_match_projection,
        normalize_username_key=normalize_username_key,
    )


def _match_result_for_username(row, username, player_names, summary):
    return _admin_accounts_storage._match_result_for_username(
        row,
        username,
        player_names,
        summary,
        _match_projection=_match_projection,
        _match_winner_keys=_match_winner_keys,
        normalize_username_key=normalize_username_key,
    )


def _match_result_for_user(row, perspective_user_id=None, perspective_username=None, player_names=None, player_ids=None, summary=None):
    return _admin_accounts_storage._match_result_for_user(
        row,
        perspective_user_id,
        perspective_username,
        player_names,
        player_ids,
        summary,
        _match_projection=_match_projection,
        _match_result_for_username=_match_result_for_username,
    )


def _row_to_match_summary(row, perspective_username=None, perspective_user_id=None):
    return _admin_accounts_storage._row_to_match_summary(
        row,
        perspective_username,
        perspective_user_id,
        _match_projection=_match_projection,
        _match_result_for_user=_match_result_for_user,
        _safe_json_loads=_safe_json_loads,
    )


def get_admin_user_detail(user_id, match_limit=30):
    return _admin_accounts_storage.get_admin_user_detail(
        user_id,
        match_limit,
        _apply_dew_stats=_apply_dew_stats,
        _dew_stats_for_users=_dew_stats_for_users,
        _row_to_match_summary=_row_to_match_summary,
        _safe_json_loads=_safe_json_loads,
        get_db_connection=get_db_connection,
        normalize_username_key=normalize_username_key,
        row_to_admin_user=row_to_admin_user,
    )


def _match_row_json(row):
    return _admin_accounts_storage._match_row_json(
        row,
        _safe_json_loads=_safe_json_loads,
    )


def _match_player_names(row, summary=None):
    return _admin_accounts_storage._match_player_names(
        row,
        summary,
        _safe_json_loads=_safe_json_loads,
    )


def _match_player_ids(row, summary=None):
    return _admin_accounts_storage._match_player_ids(
        row,
        summary,
        _safe_json_loads=_safe_json_loads,
    )


def _user_ip_summary_for_ids(conn, user_ids, limit_per_user=4):
    return _admin_accounts_storage._user_ip_summary_for_ids(
        conn,
        user_ids,
        limit_per_user,
    )


def _assess_match_risk(conn, row):
    return _admin_accounts_storage._assess_match_risk(
        conn,
        row,
        RANKING_MIN_DURATION_SECONDS=RANKING_MIN_DURATION_SECONDS,
        _match_player_ids=_match_player_ids,
        _match_player_names=_match_player_names,
        _match_row_json=_match_row_json,
        _user_ip_summary_for_ids=_user_ip_summary_for_ids,
    )


def _handling_match_to_dict(conn, row):
    return _admin_accounts_storage._handling_match_to_dict(
        conn,
        row,
        _assess_match_risk=_assess_match_risk,
        _row_to_match_summary=_row_to_match_summary,
    )


def _handling_candidate_user_ids(token, like):
    return _admin_accounts_storage._handling_candidate_user_ids(
        token,
        like,
        get_db_connection=get_db_connection,
    )


def search_handling_matches(query='', mode='', risk='all', limit=30, offset=0):
    return _admin_accounts_storage.search_handling_matches(
        query,
        mode,
        risk,
        limit,
        offset,
        _handling_candidate_user_ids=_handling_candidate_user_ids,
        _handling_match_to_dict=_handling_match_to_dict,
        get_db_connection=get_db_connection,
    )


def _identity_from_title_map(user_id, titles_by_user):
    return _social_identity_storage.identity_from_title_map(user_id, titles_by_user)


def _public_social_user(row, conn=None, titles_by_user=None, role_by_user=None):
    # Keep legacy facade hooks late-bound within the projection.
    return _social_identity_storage.public_social_user(
        row, conn, titles_by_user, role_by_user,
        row_to_admin_user=lambda row: row_to_admin_user(row),
        identity_from_title_map=lambda uid, titles: _identity_from_title_map(uid, titles),
        title_identity_fields_conn=lambda conn, uid: _title_identity_fields_conn(conn, uid),
        title_name_style_conn=lambda conn, uid: _title_name_style_conn(conn, uid),
        name_style_fallback_color=lambda style: _name_style_fallback_color(style),
        role_row_to_profile=lambda user, role, titles, style: _role_row_to_profile(user, role, titles, style),
        get_user_role_profile=lambda uid: get_user_role_profile(uid),
    )


def _basic_social_user(row, conn=None, titles_by_user=None):
    return _social_identity_storage.basic_social_user(
        row, conn, titles_by_user,
        row_to_user=lambda row: row_to_user(row),
        identity_from_title_map=lambda uid, titles: _identity_from_title_map(uid, titles),
        title_identity_fields_conn=lambda conn, uid: _title_identity_fields_conn(conn, uid),
        title_name_style_conn=lambda conn, uid: _title_name_style_conn(conn, uid),
        name_style_fallback_color=lambda style: _name_style_fallback_color(style),
        get_user_role_profile=lambda uid: get_user_role_profile(uid),
    )


def _user_row_is_deleted(row) -> bool:
    return _social_identity_storage.user_row_is_deleted(row)


def _cleanup_expired_friend_requests(conn, force=False):
    global _FRIEND_CLEANUP_LAST_TS
    now_ts = time.time()
    if not force and now_ts - _FRIEND_CLEANUP_LAST_TS < _FRIEND_CLEANUP_INTERVAL_SECONDS:
        return
    cutoff = utc_iso(utc_now_dt() - timedelta(days=FRIEND_REQUEST_TTL_DAYS))
    try:
        conn.execute(
            '''
            DELETE FROM friendships
            WHERE status = ? AND (
                (expires_at IS NOT NULL AND expires_at < ?)
                OR (expires_at IS NULL AND created_at < ?)
            )
            ''',
            ('pending', cutoff, cutoff),
        )
        _FRIEND_CLEANUP_LAST_TS = now_ts
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower():
            raise
        print(f'[db] skip expired friend request cleanup: {exc}', flush=True)


def cleanup_expired_friend_requests_once(force=False):
    started = time.perf_counter()
    try:
        with get_db_connection() as conn:
            _cleanup_expired_friend_requests(conn, force=force)
            conn.commit()
        db_slow_log('background', (time.perf_counter() - started) * 1000, 'friend_cleanup')
        return True, None
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc).lower():
            print(f'[db] skip expired friend request cleanup: {exc}', flush=True)
            return False, str(exc)
        raise


def mark_friend_notifications_read_for_user(user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False, '请先登录账号'
    started = time.perf_counter()
    with get_db_connection() as conn:
        row = conn.execute('SELECT id FROM users WHERE id = ?', (uid,)).fetchone()
        if row is None:
            return False, '请先登录账号'
        _mark_friend_notifications_read(conn, uid)
        conn.commit()
    db_slow_log('social', (time.perf_counter() - started) * 1000, 'friend_mark_read')
    return True, None


def _friend_request_expires_at():
    return utc_iso(utc_now_dt() + timedelta(days=FRIEND_REQUEST_TTL_DAYS))


def _is_auto_friend_requester(row, conn=None):
    return _friendships.is_auto_friend_requester(
        row, conn, ensure_builtin_role_for_row=_ensure_builtin_role_for_row,
        role_row_to_profile=_role_row_to_profile, user_role_can_direct_friend=user_role_can_direct_friend,
    )


def _mark_friend_notifications_read(conn, user_id):
    return _friendships.mark_friend_notifications_read(conn, user_id, utc_now=utc_now)


def _friend_unread_count(conn, user_id):
    return _friendships.friend_unread_count(conn, user_id)


def _recent_matches_for_user(conn, user_id, username='', limit=5):
    return _friendships.recent_matches_for_user(
        conn, user_id, username, limit, row_to_match_summary=_row_to_match_summary,
    )


def _recent_matches_for_username(conn, username, limit=5):
    return _recent_matches_for_user(conn, None, username, limit)


def get_user_social_settings(user_id):
    return _friendships.get_user_social_settings(user_id, get_user_by_id=get_user_by_id)


def update_user_social_settings(user_id, settings):
    return _friendships.update_user_social_settings(
        user_id, settings, get_db_connection=get_db_connection, get_user_social_settings=get_user_social_settings,
    )


def _find_social_target(conn, identifier):
    return _friendships.find_social_target(
        conn, identifier, player_id_re=PLAYER_ID_RE, sanitize_username=sanitize_username,
        find_user_row_by_username_key=_find_user_row_by_username_key, user_row_is_deleted=_user_row_is_deleted,
    )


def list_friends(user_id, mark_read=False):
    # Read marking is still handled by mark_friend_notifications_read_for_user.
    return _friendships.list_friends(
        user_id, mark_read, get_db_connection=get_db_connection,
        perf_counter=time.perf_counter, db_slow_log=db_slow_log, user_row_is_deleted=_user_row_is_deleted,
        equipped_titles_by_user=_equipped_titles_by_user_conn, friend_unread_count=_friend_unread_count,
        public_social_user=_public_social_user, basic_social_user=_basic_social_user,
        recent_matches_for_user=_recent_matches_for_user,
    )


def add_friend_request(user_id, identifier):
    return _friendships.add_friend_request(
        user_id, identifier, get_db_connection=get_db_connection, utc_now=utc_now,
        user_row_is_deleted=_user_row_is_deleted, find_social_target=_find_social_target,
        is_auto_friend_requester=_is_auto_friend_requester, friend_request_expires_at=_friend_request_expires_at,
        list_friends=list_friends,
    )


def respond_friend_request(user_id, request_id, action):
    return _friendships.respond_friend_request(
        user_id, request_id, action, get_db_connection=get_db_connection, utc_now=utc_now, list_friends=list_friends,
    )


def remove_friend(user_id, friend_user_id):
    return _friendships.remove_friend(user_id, friend_user_id, get_db_connection=get_db_connection, list_friends=list_friends)


def _friendship_status(conn, user_a, user_b):
    return _friendships.friendship_status(conn, user_a, user_b)


def cleanup_old_dm_messages_once():
    return _direct_messages.cleanup_old_dm_messages_once(
        get_db_connection=get_db_connection, utc_now_dt=utc_now_dt, utc_iso=utc_iso,
        retention_days=DM_RETENTION_DAYS, perf_counter=time.perf_counter, db_slow_log=db_slow_log,
    )


def social_unread_counts(user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None, '请先登录账号'
    with get_db_connection() as conn:
        user = conn.execute('SELECT id, deleted_at FROM users WHERE id = ?', (uid,)).fetchone()
        if user is None or _user_row_is_deleted(user):
            return None, '请先登录账号'
        return {
            'friend_unread_count': _friend_unread_count(conn, uid),
            'dm_unread_count': _dm_unread_count_conn(conn, uid),
        }, None


def _message_sender_profiles_conn(conn, user_ids):
    return _social_identity_storage.message_sender_profiles_conn(
        conn, user_ids,
        equipped_titles_by_user_conn=lambda conn, ids: _equipped_titles_by_user_conn(conn, ids),
        title_name_style_conn=lambda conn, uid: _title_name_style_conn(conn, uid),
        name_style_fallback_color=lambda style: _name_style_fallback_color(style),
        is_known_role=lambda role: role in ROLE_TYPES,
    )


def dm_unread_count(user_id):
    return _direct_messages.dm_unread_count(user_id, get_db_connection=get_db_connection)


def list_dm_threads(user_id, limit=50):
    return _direct_messages.list_dm_threads(
        user_id, limit, get_db_connection=get_db_connection,
        perf_counter=time.perf_counter, db_slow_log=db_slow_log,
        user_row_is_deleted=_user_row_is_deleted, equipped_titles_by_user=_equipped_titles_by_user_conn,
        basic_social_user=_basic_social_user, friendship_status=_friendship_status,
    )


def get_dm_messages(user_id, thread_id, mark_read=True, limit=50):
    return _direct_messages.get_dm_messages(
        user_id, thread_id, mark_read, limit, get_db_connection=get_db_connection,
        user_row_is_deleted=_user_row_is_deleted, monotonic=time.monotonic,
        mark_read_last_at=_DM_MARK_READ_LAST_AT, utc_now=utc_now,
        sender_profiles_conn=_message_sender_profiles_conn, role_type_for_user=_role_type_for_user_conn,
        basic_social_user=_basic_social_user, friendship_status=_friendship_status,
    )


# ------------------------------------------------- 客户端设置账号侧备份（GB-391）

def get_client_settings(user_id):
    return _client_settings_storage.get_client_settings(
        user_id, get_db_connection=lambda: get_db_connection(),
        resolve_closing=lambda: closing, resolve_json=lambda: json,
    )


def save_client_settings(user_id, settings):
    return _client_settings_storage.save_client_settings(
        user_id, settings, get_db_connection=lambda: get_db_connection(),
        resolve_closing=lambda: closing, resolve_json=lambda: json,
        utc_now_dt=lambda: utc_now_dt(), resolve_utc_iso=lambda: utc_iso,
    )


def send_dm_message(sender_user_id, target_identifier=None, target_user_id=None, message='', normalized_message='', risk_level=0, hidden=False):
    return _direct_messages.send_dm_message(
        sender_user_id, target_identifier, target_user_id, message, normalized_message, risk_level, hidden,
        get_db_connection=get_db_connection, user_row_is_deleted=_user_row_is_deleted,
        find_social_target=_find_social_target, friendship_status=_friendship_status,
        utc_now=utc_now, thread_max_bytes=DM_THREAD_MAX_BYTES, get_dm_messages=get_dm_messages,
        sender_profiles_conn=_message_sender_profiles_conn, role_type_for_user=_role_type_for_user_conn,
    )


FEEDBACK_CATEGORIES = {'bug', 'suggestion', 'account', 'report', 'appeal', 'other'}
FEEDBACK_STATUSES = {'open', 'pending', 'closed'}
FEEDBACK_DEPRECATED_PUBLIC_CATEGORIES = frozenset({'bug', 'suggestion', 'other'})


def _role_type_for_user_conn(conn, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 'none'
    row = conn.execute('SELECT role_type, visible FROM user_roles WHERE user_id = ?', (uid,)).fetchone()
    if row is None or not bool(row['visible']):
        return 'none'
    role = str(row['role_type'] or 'none').strip().lower()
    return role if role in ROLE_TYPES else 'none'


def feedback_is_staff(user_id):
    with get_db_connection() as conn:
        return _role_type_for_user_conn(conn, user_id) in {'admin', 'staff'}


def user_role_type(user_id):
    """用户角色类型（admin/staff/contributor/sponsor/none），撤回权限判定用。"""
    try:
        with get_db_connection() as conn:
            return _role_type_for_user_conn(conn, user_id)
    except Exception:
        return 'none'


def _feedback_user(conn, user_id):
    return _legacy_feedback._feedback_user(
        conn, user_id, user_row_is_deleted=_user_row_is_deleted,
        basic_social_user=_basic_social_user, role_defaults=_role_defaults,
        normalize_role_color=_normalize_role_color,
    )


def _feedback_thread_to_dict(conn, row, viewer_user_id=None, staff_view=False):
    return _legacy_feedback._feedback_thread_to_dict(
        conn, row, viewer_user_id, staff_view, feedback_user=_feedback_user,
    )


def get_user_keybindings(user_id):
    return _get_user_keybindings(user_id, get_db_connection=get_db_connection)


def update_user_keybindings(user_id, payload, expected_revision=None):
    return _update_user_keybindings(
        user_id, payload, expected_revision, get_db_connection=get_db_connection
    )


def _feedback_message_to_dict(row, sender_profiles=None):
    return _legacy_feedback._feedback_message_to_dict(row, sender_profiles)


def feedback_unread_count(user_id):
    return _legacy_feedback.feedback_unread_count(
        user_id, get_db_connection=get_db_connection, role_type_for_user=_role_type_for_user_conn,
    )


def list_feedback_threads(user_id, staff_view=False, status='', limit=50):
    return _legacy_feedback.list_feedback_threads(
        user_id, staff_view, status, limit, get_db_connection=get_db_connection,
        user_row_is_deleted=_user_row_is_deleted, role_type_for_user=_role_type_for_user_conn,
        statuses=FEEDBACK_STATUSES, thread_to_dict=_feedback_thread_to_dict,
        unread_count=feedback_unread_count,
    )


def get_feedback_messages(user_id, thread_id, mark_read=True, limit=100):
    return _legacy_feedback.get_feedback_messages(
        user_id, thread_id, mark_read, limit, get_db_connection=get_db_connection,
        role_type_for_user=_role_type_for_user_conn,
        deprecated_public_categories=FEEDBACK_DEPRECATED_PUBLIC_CATEGORIES, utc_now=utc_now,
        sender_profiles_conn=_message_sender_profiles_conn, thread_to_dict=_feedback_thread_to_dict,
        message_to_dict=_feedback_message_to_dict, unread_count=feedback_unread_count,
    )


def send_feedback_message(
    user_id,
    text,
    thread_id=None,
    category='other',
    title='',
    normalized_message='',
    risk_level=0,
    replay_id=None,
):
    return _legacy_feedback.send_feedback_message(
        user_id, text, thread_id, category, title, normalized_message, risk_level, replay_id,
        get_db_connection=get_db_connection, user_row_is_deleted=_user_row_is_deleted,
        role_type_for_user=_role_type_for_user_conn, utc_now=utc_now, categories=FEEDBACK_CATEGORIES,
        deprecated_public_categories=FEEDBACK_DEPRECATED_PUBLIC_CATEGORIES,
        read_feedback_messages=get_feedback_messages,
    )


def update_feedback_status(user_id, thread_id, status):
    return _legacy_feedback.update_feedback_status(
        user_id, thread_id, status, get_db_connection=get_db_connection,
        role_type_for_user=_role_type_for_user_conn, utc_now=utc_now, statuses=FEEDBACK_STATUSES,
        deprecated_public_categories=FEEDBACK_DEPRECATED_PUBLIC_CATEGORIES,
        read_feedback_messages=get_feedback_messages,
    )


def save_match_summary(summary):
    data = dict(summary or {})
    with get_db_connection() as conn:
        cur = conn.execute(
            '''
            INSERT INTO matches (
                mode, started_at, ended_at, duration_seconds, player_names_json, player_ids_json,
                winner_name, winner_index, rounds, mod_source, mod_hash, result, summary_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                data.get('mode'),
                data.get('started_at'),
                data.get('ended_at'),
                data.get('duration_seconds'),
                json.dumps(data.get('players') or [], ensure_ascii=False),
                json.dumps(data.get('player_ids') or [], ensure_ascii=False),
                data.get('winner_name'),
                data.get('winner_index'),
                data.get('rounds'),
                data.get('mod_source'),
                data.get('mod_hash'),
                data.get('result'),
                json.dumps(data, ensure_ascii=False),
            ),
        )
        match_id = int(cur.lastrowid or 0)
        participants = []
        for raw_user_id in data.get('player_ids') or []:
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                continue
            if user_id > 0:
                participants.append((match_id, user_id))
        if participants:
            conn.executemany(
                'INSERT OR IGNORE INTO match_participants(match_id, user_id) VALUES (?, ?)',
                participants,
            )
        conn.commit()
        return match_id


def _resolve_user_ids_for_stats(conn, values):
    resolved = []
    seen = set()
    for value in values or []:
        row = None
        try:
            uid = int(value)
            row = conn.execute('SELECT id FROM users WHERE id = ?', (uid,)).fetchone()
        except (TypeError, ValueError):
            name = sanitize_username(value)
            if name:
                row = _find_user_row_by_username_key(conn, name)
        if row is None:
            continue
        uid = int(row['id'])
        if uid in seen:
            continue
        seen.add(uid)
        resolved.append(uid)
    return resolved


def increment_user_stats(users, winners=None, result='finished'):
    if not users:
        return
    is_draw = str(result or '').lower() == 'draw'
    with get_db_connection() as conn:
        user_ids = _resolve_user_ids_for_stats(conn, users)
        winner_values = winners if isinstance(winners, (list, tuple, set)) else [winners]
        winner_ids = set(_resolve_user_ids_for_stats(conn, winner_values))
        if not user_ids:
            return
        for uid in user_ids:
            if is_draw:
                conn.execute(
                    'UPDATE users SET games_played = games_played + 1, draws = draws + 1 WHERE id = ?',
                    (uid,),
                )
            elif uid in winner_ids:
                conn.execute(
                    'UPDATE users SET games_played = games_played + 1, wins = wins + 1 WHERE id = ?',
                    (uid,),
                )
            else:
                conn.execute(
                    'UPDATE users SET games_played = games_played + 1, losses = losses + 1 WHERE id = ?',
                    (uid,),
                )
        conn.commit()


def _gr_k_factor(total_ranked_games):
    games = max(0, int(total_ranked_games or 0))
    if games < 20:
        return 40.0
    if games < 100:
        return 28.0
    return 20.0


def _gr_repeat_factor(repeat_count):
    count = max(0, int(repeat_count or 0))
    ordinal = count + 1
    if ordinal <= 3:
        return 1.0
    if ordinal <= 6:
        return 0.85
    if ordinal <= 10:
        return 0.70
    return 0.50


def _gr_expected(own_rating, opponent_rating):
    return 1.0 / (1.0 + math.pow(10.0, (float(opponent_rating) - float(own_rating)) / 400.0))


def _gr_participants_key(mode, team_a, team_b):
    a = '-'.join(str(v) for v in sorted(team_a))
    b = '-'.join(str(v) for v in sorted(team_b))
    if str(mode or '').lower() == '2v2':
        teams = sorted([a, b])
        return f'2v2:{teams[0]}|{teams[1]}'
    return f'1v1:{min(team_a[0], team_b[0])}-{max(team_a[0], team_b[0])}'


def _gr_match_team_ids(summary):
    raw_ids = summary.get('player_ids') or []
    ids = []
    for value in raw_ids:
        try:
            ids.append(int(value) if value is not None else None)
        except (TypeError, ValueError):
            ids.append(None)
    mode = str(summary.get('mode') or '').lower()
    if mode == '2v2':
        if len(ids) < 4:
            return None, None
        return ids[:2], ids[2:4]
    if len(ids) < 2:
        return None, None
    return [ids[0]], [ids[1]]


def _gr_winner_side_from_summary(summary, team_a, team_b):
    result_text = str(summary.get('result') or '').lower()
    if result_text == 'draw':
        return None, True
    try:
        winner_index = int(summary.get('winner_index')) if summary.get('winner_index') is not None else None
    except (TypeError, ValueError):
        winner_index = None
    if winner_index is not None and winner_index < 0:
        return None, True
    winner_ids = set()
    for value in summary.get('winner_user_ids') or []:
        try:
            if value is not None:
                winner_ids.add(int(value))
        except (TypeError, ValueError):
            pass
    if winner_ids and winner_ids.issubset(set(team_a)):
        return 0, False
    if winner_ids and winner_ids.issubset(set(team_b)):
        return 1, False
    mode = str(summary.get('mode') or '').lower()
    if mode == '2v2' and winner_index in (0, 1):
        return winner_index, False
    if mode != '2v2' and winner_index in (0, 1):
        return winner_index, False
    return None, False


def preview_rank_match_result(mode, player_ids, viewer_user_id=None):
    return _rank_gr_storage.preview_rank_match_result(
        mode,
        player_ids,
        viewer_user_id,
        _rank=_rank,
        get_db_connection=get_db_connection,
        get_rank_global_special=get_rank_global_special,
    )


def preview_gr_match_result(mode, player_ids, viewer_user_id=None):
    return _rank_gr_storage.preview_gr_match_result(
        mode,
        player_ids,
        viewer_user_id,
        GR_2V2_FACTOR=GR_2V2_FACTOR,
        GR_INITIAL=GR_INITIAL,
        _gr_expected=_gr_expected,
        _gr_k_factor=_gr_k_factor,
        _gr_participants_key=_gr_participants_key,
        _gr_repeat_factor=_gr_repeat_factor,
        current_gr_season=current_gr_season,
        ensure_current_gr_season_for_conn=ensure_current_gr_season_for_conn,
        get_db_connection=get_db_connection,
        utc_iso=utc_iso,
    )


def _gr_prepare_match_summary(conn, row, user_ids, username_key_to_id):
    return _rank_gr_storage._gr_prepare_match_summary(
        conn,
        row,
        user_ids,
        username_key_to_id,
        _match_player_ids_for_stats=_match_player_ids_for_stats,
        _match_winner_user_ids_for_stats=_match_winner_user_ids_for_stats,
        _safe_json_loads=_safe_json_loads,
        utc_now=utc_now,
    )


def _simulate_gr_from_matches(conn):
    return _rank_gr_storage._simulate_gr_from_matches(
        conn,
        GR_2V2_FACTOR=GR_2V2_FACTOR,
        GR_INITIAL=GR_INITIAL,
        RANKING_MIN_ACTIONS_PER_SIDE=RANKING_MIN_ACTIONS_PER_SIDE,
        RANKING_MIN_DURATION_SECONDS=RANKING_MIN_DURATION_SECONDS,
        _gr_expected=_gr_expected,
        _gr_k_factor=_gr_k_factor,
        _gr_match_team_ids=_gr_match_team_ids,
        _gr_participants_key=_gr_participants_key,
        _gr_prepare_match_summary=_gr_prepare_match_summary,
        _gr_repeat_factor=_gr_repeat_factor,
        _gr_winner_side_from_summary=_gr_winner_side_from_summary,
        _match_has_action_counts_for_stats=_match_has_action_counts_for_stats,
        _match_side_action_counts_for_stats=_match_side_action_counts_for_stats,
        current_gr_season=current_gr_season,
        normalize_username_key=normalize_username_key,
        utc_iso=utc_iso,
    )


def rebuild_gr_from_matches(dry_run=True):
    return _rank_gr_storage.rebuild_gr_from_matches(
        dry_run,
        GR_INITIAL=GR_INITIAL,
        _simulate_gr_from_matches=_simulate_gr_from_matches,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def _legacy_gr_archive_restore_plan_for_conn(conn):
    return _rank_gr_storage._legacy_gr_archive_restore_plan_for_conn(
        conn,
        GR_2V2_FACTOR=GR_2V2_FACTOR,
        GR_RANKED_ERA=GR_RANKED_ERA,
        _gr_expected=_gr_expected,
        _gr_k_factor=_gr_k_factor,
        _safe_json_loads=_safe_json_loads,
        current_gr_season=current_gr_season,
    )


def restore_legacy_gr_archives(dry_run=True):
    return _rank_gr_storage.restore_legacy_gr_archives(
        dry_run,
        _legacy_gr_archive_restore_plan_for_conn=_legacy_gr_archive_restore_plan_for_conn,
        _safe_json_loads=_safe_json_loads,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def _backfill_ranks_from_season_gr(conn):
    return _rank_gr_storage._backfill_ranks_from_season_gr(
        conn,
    )


# 段位系统上线日（rank_system.py 引入并首次回填的部署日）。
RANK_RECALC_DEFAULT_SINCE = _rank_gr_storage.RANK_RECALC_DEFAULT_SINCE


def _season_gr_deltas_since(conn, since_iso):
    return _rank_gr_storage._season_gr_deltas_since(
        conn,
        since_iso,
    )


def recalc_ranks_from_gr(since_iso=None, dry_run=True, recent_weight=1.0, limit=None):
    return _rank_gr_storage.recalc_ranks_from_gr(
        since_iso,
        dry_run,
        recent_weight,
        limit,
        _season_gr_deltas_since=_season_gr_deltas_since,
        get_db_connection=get_db_connection,
    )


def get_user_rank_tiers(user_ids):
    return _rank_gr_storage.get_user_rank_tiers(
        user_ids,
        get_db_connection=get_db_connection,
    )


def get_user_rank_states(user_ids):
    return _rank_gr_storage.get_user_rank_states(
        user_ids,
        get_db_connection=get_db_connection,
    )


def get_rank_global_special(conn=None) -> float:
    return _rank_gr_storage.get_rank_global_special(
        conn,
        get_db_connection=get_db_connection,
    )


def set_rank_global_special(value: float):
    return _rank_gr_storage.set_rank_global_special(
        value,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def set_user_rank_special(identifier, value):
    return _rank_gr_storage.set_user_rank_special(
        identifier,
        value,
        find_user_for_admin=find_user_for_admin,
        get_db_connection=get_db_connection,
    )


# Keep these compatibility names and resolve them through the wrappers below.
RANK_CARD_FIRST_PRICE_DEW = _rank_cards.RANK_CARD_FIRST_PRICE_DEW
RANK_CARD_REPEAT_PRICE_GOLD = _rank_cards.RANK_CARD_REPEAT_PRICE_GOLD
RANK_CARD_TYPES = _rank_cards.RANK_CARD_TYPES


def rank_card_price(buys_today: int) -> tuple:
    return _rank_gr_storage.rank_card_price(
        buys_today,
        RANK_CARD_FIRST_PRICE_DEW=RANK_CARD_FIRST_PRICE_DEW,
        RANK_CARD_REPEAT_PRICE_GOLD=RANK_CARD_REPEAT_PRICE_GOLD,
        _rank_cards=_rank_cards,
    )


def rank_cards_payload(user_id) -> dict:
    return _rank_gr_storage.rank_cards_payload(
        user_id,
        _rank_cards=_rank_cards,
        get_db_connection=get_db_connection,
        rank_card_price=rank_card_price,
    )


def purchase_rank_card(user_id, card_type: str) -> tuple:
    return _rank_gr_storage.purchase_rank_card(
        user_id,
        card_type,
        RANK_CARD_TYPES=RANK_CARD_TYPES,
        _rank_cards=_rank_cards,
        adjust_user_golden_dew=adjust_user_golden_dew,
        get_db_connection=get_db_connection,
        get_user_golden_dew=get_user_golden_dew,
        get_user_thorn_dew=get_user_thorn_dew,
        rank_card_price=rank_card_price,
        rank_cards_payload=rank_cards_payload,
        spend_user_thorn_dew=spend_user_thorn_dew,
    )


def use_rank_card(user_id, card_type: str) -> tuple:
    return _rank_gr_storage.use_rank_card(
        user_id,
        card_type,
        RANK_CARD_TYPES=RANK_CARD_TYPES,
        _rank_cards=_rank_cards,
        get_db_connection=get_db_connection,
        rank_cards_payload=rank_cards_payload,
    )


def disarm_rank_card(user_id, card_type: str) -> tuple:
    return _rank_gr_storage.disarm_rank_card(
        user_id,
        card_type,
        RANK_CARD_TYPES=RANK_CARD_TYPES,
        _rank_cards=_rank_cards,
        get_db_connection=get_db_connection,
        rank_cards_payload=rank_cards_payload,
    )


def user_rank_payload(user_or_id, *, include_special=False):
    return _rank_gr_storage.user_rank_payload(
        user_or_id,
        include_special=include_special,
        get_db_connection=get_db_connection,
    )


def _rank_season_match_stats_for_conn(conn, user_id, ranked_season_id):
    """按已计分赛季记录汇总玩家数据，避免为结算回顾重扫全部对局。"""
    return _rank_settlement._rank_season_match_stats_for_conn(
        conn, user_id, ranked_season_id,
        safe_json_loads=lambda value, fallback: _safe_json_loads(value, fallback),
    )


def get_rank_season_settlement(user_id, month_key=None):
    """返回一次赛季结算的三页回顾数据；不写段位、库存或已读状态。"""
    return _rank_settlement.get_rank_season_settlement(
        user_id, month_key,
        get_db_connection=lambda: get_db_connection(),
        safe_json_loads=lambda value, fallback: _safe_json_loads(value, fallback),
        rank_rules=lambda: _rank,
        fullmatch=lambda pattern, value: re.fullmatch(pattern, value),
        ranked_era=lambda: GR_RANKED_ERA,
        rank_season_match_stats_for_conn=lambda conn, uid, season_id: (
            _rank_season_match_stats_for_conn(conn, uid, season_id)
        ),
    )


def claim_rank_season_settlement_animation(user_id, month_key):
    """原子认领一次动画展示；同一玩家同一赛季仅首个请求成功。"""
    return _rank_settlement.claim_rank_season_settlement_animation(
        user_id, month_key,
        get_db_connection=lambda: get_db_connection(),
        utc_now=lambda: utc_now(),
    )


def settle_ranks_monthly(month_key=None, *, limit=None, season_name=None):
    return _rank_gr_storage.settle_ranks_monthly(
        month_key,
        limit=limit,
        season_name=season_name,
        GR_RANKED_ERA=GR_RANKED_ERA,
        _gr_season_valid_match_counts_for_conn=_gr_season_valid_match_counts_for_conn,
        _grant_user_title_conn=_grant_user_title_conn,
        _normalize_title_id=_normalize_title_id,
        _rank=_rank,
        _upsert_title_catalog_conn=_upsert_title_catalog_conn,
        adjust_user_thorn_dew=adjust_user_thorn_dew,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def apply_gr_match_result(match_id, summary):
    return _rank_gr_storage.apply_gr_match_result(
        match_id,
        summary,
        GR_2V2_FACTOR=GR_2V2_FACTOR,
        GR_INITIAL=GR_INITIAL,
        _gr_expected=_gr_expected,
        _gr_k_factor=_gr_k_factor,
        _gr_match_team_ids=_gr_match_team_ids,
        _gr_participants_key=_gr_participants_key,
        _gr_repeat_factor=_gr_repeat_factor,
        _rank=_rank,
        _safe_json_loads=_safe_json_loads,
        current_gr_season=current_gr_season,
        ensure_current_gr_season_for_conn=ensure_current_gr_season_for_conn,
        get_db_connection=get_db_connection,
        get_rank_global_special=get_rank_global_special,
        utc_iso=utc_iso,
        utc_now=utc_now,
    )


def add_user_play_seconds(users, seconds):
    return _rank_gr_storage.add_user_play_seconds(
        users,
        seconds,
        _resolve_user_ids_for_stats=_resolve_user_ids_for_stats,
        get_db_connection=get_db_connection,
    )


def list_user_gr_snapshots(user_id, limit=60):
    return _rank_gr_storage.list_user_gr_snapshots(
        user_id,
        limit,
        GR_INITIAL=GR_INITIAL,
        current_gr_season=current_gr_season,
        ensure_current_gr_season_for_conn=ensure_current_gr_season_for_conn,
        get_db_connection=get_db_connection,
        utc_now=utc_now,
    )


def _insert_today_gr_snapshot(conn, row):
    return _rank_gr_storage._insert_today_gr_snapshot(
        conn,
        row,
        GR_INITIAL=GR_INITIAL,
        current_gr_season=current_gr_season,
        utc_now=utc_now,
    )


def admin_set_user_gr(identifier, scope='season', value=GR_INITIAL, reason=''):
    return _rank_gr_storage.admin_set_user_gr(
        identifier,
        scope,
        value,
        reason,
        GR_INITIAL=GR_INITIAL,
        _insert_today_gr_snapshot=_insert_today_gr_snapshot,
        ensure_current_gr_season_for_conn=ensure_current_gr_season_for_conn,
        find_user_for_admin=find_user_for_admin,
        get_db_connection=get_db_connection,
        row_to_user=row_to_user,
    )


def admin_adjust_user_gr(identifier, scope='season', delta=0, reason=''):
    return _rank_gr_storage.admin_adjust_user_gr(
        identifier,
        scope,
        delta,
        reason,
        GR_INITIAL=GR_INITIAL,
        _insert_today_gr_snapshot=_insert_today_gr_snapshot,
        admin_set_user_gr=admin_set_user_gr,
        ensure_current_gr_season_for_conn=ensure_current_gr_season_for_conn,
        find_user_for_admin=find_user_for_admin,
        get_db_connection=get_db_connection,
        row_to_user=row_to_user,
    )


def admin_snapshot_user_gr(identifier):
    user = find_user_for_admin(identifier)
    if not user:
        return None, '账号不存在'
    with get_db_connection() as conn:
        ensure_current_gr_season_for_conn(conn, [user['id']])
        row = conn.execute('SELECT * FROM users WHERE id = ?', (user['id'],)).fetchone()
        _insert_today_gr_snapshot(conn, row)
        conn.commit()
        return row_to_user(row), None


from gtn.storage import match_account_rebuild as _match_account_rebuild_storage


def _match_side_action_counts_for_stats(summary, mode=''):
    return _match_account_rebuild_storage._match_side_action_counts_for_stats(summary, mode)


def _match_has_action_counts_for_stats(summary):
    return _match_account_rebuild_storage._match_has_action_counts_for_stats(summary)


def _match_winner_user_ids_for_stats(row, summary, player_ids):
    return _match_account_rebuild_storage._match_winner_user_ids_for_stats(row, summary, player_ids)


def _match_player_ids_for_stats(conn, row, user_ids, username_key_to_id=None):
    return _match_account_rebuild_storage._match_player_ids_for_stats(
        conn, row, user_ids, username_key_to_id,
        load_json=lambda value, fallback: _safe_json_loads(value, fallback),
        sanitize_username=lambda raw: sanitize_username(raw),
        normalize_username_key=lambda raw: normalize_username_key(raw),
        find_user_row_by_username_key=lambda conn, name: _find_user_row_by_username_key(conn, name),
    )


def rebuild_user_stats_from_matches():
    """Recompute account W/L/D from persisted match summaries.

    This is intended for rule migrations, such as making guest-participant
    matches count once they satisfy the normal duration/action thresholds.
    """
    return _match_account_rebuild_storage.rebuild_user_stats_from_matches(
        connect=lambda: get_db_connection(),
        load_json=lambda value, fallback: _safe_json_loads(value, fallback),
        normalize_username_key=lambda raw: normalize_username_key(raw),
        get_min_duration_seconds=lambda: RANKING_MIN_DURATION_SECONDS,
        get_min_actions_per_side=lambda: RANKING_MIN_ACTIONS_PER_SIDE,
        has_action_counts=lambda summary: _match_has_action_counts_for_stats(summary),
        side_action_counts=lambda summary, mode: _match_side_action_counts_for_stats(summary, mode),
        resolve_player_ids=lambda conn, row, user_ids, keys: _match_player_ids_for_stats(conn, row, user_ids, keys),
        winner_user_ids=lambda row, summary, player_ids: _match_winner_user_ids_for_stats(row, summary, player_ids),
    )


def rebuild_user_play_seconds_from_matches():
    return _match_account_rebuild_storage.rebuild_user_play_seconds_from_matches(
        connect=lambda: get_db_connection(),
        normalize_username_key=lambda raw: normalize_username_key(raw),
        resolve_player_ids=lambda conn, row, user_ids, keys: _match_player_ids_for_stats(conn, row, user_ids, keys),
    )

# ===== 卡牌皮肤商店（设计 2026-09-26）：3 槽加权不重复，刷新规则同称号商店 =====
from gtn.storage import card_shop as _card_shop_storage

CARD_SKIN_OFFER_COUNT = _card_shop_storage.CARD_SKIN_OFFER_COUNT
CARD_SKIN_REFRESH_BASE_COST = _card_shop_storage.CARD_SKIN_REFRESH_BASE_COST
CARD_SKIN_REFRESH_COST_STEP = _card_shop_storage.CARD_SKIN_REFRESH_COST_STEP


def _card_skin_shop_date(now=None):
    return _card_shop_storage._card_skin_shop_date(
        now, shop_date_for=lambda current: _title_shop_date(current),
    )


def _weighted_unique_skin_ids(rows, count):
    return _card_shop_storage._weighted_unique_skin_ids(
        rows, count, new_chooser=lambda: random.SystemRandom(),
    )


def _create_card_skin_shop_set_conn(conn, shop_date, scope_key, kind):
    return _card_shop_storage._create_card_skin_shop_set_conn(
        conn, shop_date, scope_key, kind,
        token_hex=lambda n: secrets.token_hex(n),
        utc_now=lambda: utc_now(),
        weighted_unique_skin_ids=lambda rows, count: _weighted_unique_skin_ids(rows, count),
    )


def _ensure_global_card_skin_set_conn(conn, shop_date):
    return _card_shop_storage._ensure_global_card_skin_set_conn(
        conn, shop_date,
        create_set=lambda c, date, scope, kind: _create_card_skin_shop_set_conn(c, date, scope, kind),
    )


def _ensure_card_skin_user_state_conn(conn, user_id, shop_date):
    return _card_shop_storage._ensure_card_skin_user_state_conn(
        conn, user_id, shop_date,
        ensure_global_set=lambda c, date: _ensure_global_card_skin_set_conn(c, date),
        utc_now=lambda: utc_now(),
    )


def get_card_skin_shop(user_id):
    return _card_shop_storage.get_card_skin_shop(
        user_id,
        connect=lambda: get_db_connection(),
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        seconds_to_refresh=lambda current: _title_shop_seconds_to_refresh(current),
        ensure_user_state=lambda c, uid, date: _ensure_card_skin_user_state_conn(c, uid, date),
    )


def refresh_card_skin_shop(user_id):
    return _card_shop_storage.refresh_card_skin_shop(
        user_id,
        connect=lambda: get_db_connection(),
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        ensure_user_state=lambda c, uid, date: _ensure_card_skin_user_state_conn(c, uid, date),
        create_set=lambda c, date, scope, kind: _create_card_skin_shop_set_conn(c, date, scope, kind),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        utc_now=lambda: utc_now(),
        get_shop=lambda uid: get_card_skin_shop(uid),
    )


def purchase_card_skin_offer(user_id, set_id, slot):
    return _card_shop_storage.purchase_card_skin_offer(
        user_id, set_id, slot,
        connect=lambda: get_db_connection(),
        shop_now=lambda: _title_shop_now(),
        shop_date_for=lambda current: _title_shop_date(current),
        ensure_user_state=lambda c, uid, date: _ensure_card_skin_user_state_conn(c, uid, date),
        thorn_dew_payload=lambda row: _thorn_dew_payload(row),
        utc_now=lambda: utc_now(),
        get_shop=lambda uid: get_card_skin_shop(uid),
    )


def set_user_card_skin(user_id, skin_id):
    return _card_shop_storage.set_user_card_skin(
        user_id, skin_id,
        connect=lambda: get_db_connection(),
    )

# ---------------------------------------------------------------------------
# Local (browser-side) story runs: checkpoints and idempotent floor rewards.
# ---------------------------------------------------------------------------

from gtn.storage import story_checkpoints as _story_checkpoints


STORY_LOCAL_RUN_COLUMNS = _story_checkpoints.STORY_LOCAL_RUN_COLUMNS


def ensure_story_local_schema(conn=None):
    """Create the tables/columns used by browser-side story runs."""
    return _story_checkpoints.ensure_story_local_schema(
        conn,
        get_db_connection=lambda: get_db_connection(),
        get_run_columns=lambda: STORY_LOCAL_RUN_COLUMNS,
    )


def record_story_checkpoint_failure(
    conn,
    *,
    run_id,
    user_id,
    seq,
    reason,
    floor=0,
    kind='',
    client_digest='',
    server_digest='',
    actions=None,
):
    """Log one rejected checkpoint so staff can review it later."""
    return _story_checkpoints.record_story_checkpoint_failure(
        conn,
        run_id=run_id,
        user_id=user_id,
        seq=seq,
        reason=reason,
        floor=floor,
        kind=kind,
        client_digest=client_digest,
        server_digest=server_digest,
        actions=actions,
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )


def list_story_checkpoint_failures(limit=50, day=None):
    """Recent rejected checkpoints with usernames, newest first."""
    return _story_checkpoints.list_story_checkpoint_failures(
        limit,
        day,
        open_connection=lambda: closing(get_db_connection()),
    )


def story_checkpoint_failure_summary(day=None):
    """Counts of rejected checkpoints, overall and by reason."""
    return _story_checkpoints.story_checkpoint_failure_summary(
        day,
        open_connection=lambda: closing(get_db_connection()),
    )


def _story_checkpoint_payload(row):
    return _story_checkpoints._story_checkpoint_payload(row)


def commit_story_checkpoint(
    conn,
    *,
    run_id,
    user_id,
    seq,
    kind,
    floor,
    actions,
    client_digest,
    prev_digest='',
    chain_digest='',
    verify_status='pending',
    verify_reason='',
    server_digest='',
    verify_ms=0,
    state=None,
    verified_floor=None,
    action_count=None,
):
    """Insert one checkpoint (idempotent per ``run_id``+``seq``).

    Returns ``(checkpoint_payload, status)`` where status is ``'stored'``,
    ``'duplicate'`` (same seq already present) or ``'run_missing'``.
    """
    return _story_checkpoints.commit_story_checkpoint(
        conn,
        run_id=run_id,
        user_id=user_id,
        seq=seq,
        kind=kind,
        floor=floor,
        actions=actions,
        client_digest=client_digest,
        prev_digest=prev_digest,
        chain_digest=chain_digest,
        verify_status=verify_status,
        verify_reason=verify_reason,
        server_digest=server_digest,
        verify_ms=verify_ms,
        state=state,
        verified_floor=verified_floor,
        action_count=action_count,
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
        payload_from_row=lambda row: _story_checkpoint_payload(row),
    )


def latest_story_checkpoint(run_id, verified_only=True):
    """Newest checkpoint for a run, optionally only verified ones."""
    return _story_checkpoints.latest_story_checkpoint(
        run_id,
        verified_only,
        open_connection=lambda: closing(get_db_connection()),
        payload_from_row=lambda row: _story_checkpoint_payload(row),
    )


def list_story_checkpoints(run_id, limit=50):
    return _story_checkpoints.list_story_checkpoints(
        run_id,
        limit,
        open_connection=lambda: closing(get_db_connection()),
        payload_from_row=lambda row: _story_checkpoint_payload(row),
    )


def record_story_run_reward(conn, run_id, floor, kind, amount):
    """Idempotent reward row: returns True when this call created it."""
    return _story_checkpoints.record_story_run_reward(
        conn,
        run_id,
        floor,
        kind,
        amount,
        utc_now_iso=lambda: utc_iso(utc_now_dt()),
    )
