# -*- coding: utf-8 -*-
"""2048 小游戏的服务端：云存档 + 增量同步 + 排行榜 + 每周冠军荆露。

规则核心在 ``minigame_2048.py``（纯函数）；这一层只做持久化、验证编排、
排行榜窗口与结算。**不信任客户端自报的分数/棋盘/身份**：分数一律由服务端
重放得出，账号一律取自会话。

设计要点（对应验收用例 5、7、8、10–14）：

* 一局 = ``(seed, ops)``；库里只存"检查点 + 增量"，验证从检查点重放；
* 幂等：``(game_id, op_index)`` 唯一索引 + ``from_index`` 重叠判定，
  重复批次/乱序批次不会重复计分，也不会把存档改回去；
* 只有**相对该局已验证进度的真实增长**才写新记录（刷新 14 天窗口），
  重复上传同一个分数、纯读取、不加分的移动都不刷新；
* 排行榜每账号一行，先总分降序、再最高方块降序，完全相同并列；
* 结算按 UTC+8 周一 00:00 的**固定截止点**取滚动 14 天窗口，
  奖期行与荆露入账在同一事务里写，``UNIQUE(period_key, user_id)`` 防重复发奖。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from . import minigame_2048 as g

try:  # 仓库内导入才用 db 层（测试会传自己的连接）
    import db as db_module
except Exception:  # pragma: no cover - 极端环境下只影响默认连接
    db_module = None

GAME_KEY = "2048"
GAME_TITLE = "2048"
# 管理控制台（minigame record add）按 svc.RULES_VERSION 读规则版本；
# 与 minigame_suika_service 的模块级常量布局对齐，避免 AttributeError。
RULES_VERSION = g.RULES_VERSION
SAVE_VERSION = g.SAVE_VERSION
# 周榜奖励（2026-09-23 起）：前三名固定名次奖金，取代旧的「300 奖池由并列冠军均分」。
# 同分并列同名次（竞赛排名 1,1,3 式）：并列者均分该名次的奖金。
PRIZE_BY_RANK = {1: 1000, 2: 500, 3: 200}
CHAMPION_MIN_ACCOUNTS = 3
RULES_WINDOW_DAYS = 14
DEFAULT_LEADERBOARD_LIMIT = 100
MAX_SYNC_OPS = 4096
# 游戏结束直接奖励（设计 2026-10-09）：2048 结算 floor(分数/50) 荆露，
# 合成大花花结算 floor(分数/10) 荆露；与周榜名次奖并行，各自独立发放。
GAME_OVER_DEW_DIVISOR = 50

# 2048 操作限速（设计 2026-09-26）：全程累计「每经过 1 秒最多 2 次操作」。
# 以本局第一次操作的时间为起点，操作数 op_index 超过 2×经过秒数 + 突发余量则拒绝该批。
OPS_RATE_LIMIT_PER_SECOND = 2
OPS_RATE_BURST_ALLOWANCE = 4
CHECKPOINT_EVERY = 64
CZ_TZ = timezone(timedelta(hours=8))
SYNC_SOURCES = ("online", "offline")
# 排行榜三类（设计 2026-09-26）：ticket=门票限时模式；normal=其他（含免费时段、老记录）。
# 限时榜只看 ticket，14 天普通榜只看 normal，总榜全计。
PLAY_MODES = ("normal", "ticket")
FEATURE_EPOCH_CZ = datetime(2026, 9, 20, 0, 0, tzinfo=CZ_TZ)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS minigame_2048_games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    game_uid TEXT NOT NULL UNIQUE,
    seed INTEGER NOT NULL,
    rules_version INTEGER NOT NULL DEFAULT 1,
    save_version INTEGER NOT NULL DEFAULT 1,
    ops TEXT NOT NULL DEFAULT '',
    op_index INTEGER NOT NULL DEFAULT 0,
    checkpoint_index INTEGER NOT NULL DEFAULT 0,
    checkpoint_cells TEXT NOT NULL DEFAULT '[]',
    checkpoint_score INTEGER NOT NULL DEFAULT 0,
    checkpoint_rng_state INTEGER NOT NULL DEFAULT 0,
    score INTEGER NOT NULL DEFAULT 0,
    max_tile INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    reached_2048 INTEGER NOT NULL DEFAULT 0,
    continued INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'online',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    first_op_at TEXT,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mg2048_games_user ON minigame_2048_games(user_id, status);
CREATE TABLE IF NOT EXISTS minigame_2048_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    game_id INTEGER NOT NULL,
    score INTEGER NOT NULL,
    max_tile INTEGER NOT NULL,
    op_index INTEGER NOT NULL,
    rules_version INTEGER NOT NULL,
    verified_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'online',
    created_at TEXT NOT NULL,
    play_mode TEXT NOT NULL DEFAULT 'normal'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mg2048_records_game_op
    ON minigame_2048_records(game_id, op_index);
CREATE INDEX IF NOT EXISTS idx_mg2048_records_window
    ON minigame_2048_records(rules_version, verified_at, score DESC, max_tile DESC);
CREATE TABLE IF NOT EXISTS minigame_2048_periods (
    period_key TEXT PRIMARY KEY,
    cutoff_at TEXT NOT NULL,
    participants INTEGER NOT NULL DEFAULT 0,
    pool INTEGER NOT NULL DEFAULT 0,
    winners_json TEXT NOT NULL DEFAULT '[]',
    amounts_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS minigame_2048_rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_key TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(period_key, user_id)
);
CREATE TABLE IF NOT EXISTS minigame_2048_prefs (
    user_id INTEGER PRIMARY KEY,
    decline_invites INTEGER NOT NULL DEFAULT 0,
    show_numbers INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS minigame_2048_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    game_id INTEGER,
    kind TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
"""


def ensure_schema(conn) -> None:
    """幂等建表（``db.init_db`` 会调用；测试用临时库也直接调）。"""

    conn.executescript(SCHEMA_SQL)
    # 记录表共用给多个小游戏：老库补一列 game_key（纯增量，默认 '2048'，老数据/老榜单不受影响）。
    columns = {row[1] for row in conn.execute("PRAGMA table_info(minigame_2048_records)").fetchall()}
    if "game_key" not in columns:
        conn.execute("ALTER TABLE minigame_2048_records ADD COLUMN game_key TEXT NOT NULL DEFAULT '2048'")
    game_columns = {row[1] for row in conn.execute("PRAGMA table_info(minigame_2048_games)").fetchall()}
    if "first_op_at" not in game_columns:
        conn.execute("ALTER TABLE minigame_2048_games ADD COLUMN first_op_at TEXT")
    record_columns = {row[1] for row in conn.execute("PRAGMA table_info(minigame_2048_records)").fetchall()}
    if "play_mode" not in record_columns:
        conn.execute("ALTER TABLE minigame_2048_records ADD COLUMN play_mode TEXT NOT NULL DEFAULT 'normal'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mg_records_play_mode ON minigame_2048_records(rules_version, verified_at, play_mode)")
    # 反馈（休闲分档存档）：活动局也带 play_mode——免费时段(normal)与门票
    # 限时(ticket)各自有独立的活动局，互不关闭互不清除；成绩记录按对局归属
    # 计分，不再按同步时刻的会话状态（防止免费记录被计进限时榜或反之）。
    if "play_mode" not in game_columns:
        conn.execute("ALTER TABLE minigame_2048_games ADD COLUMN play_mode TEXT NOT NULL DEFAULT 'normal'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_mg_records_game_window"
        " ON minigame_2048_records(game_key, rules_version, verified_at, score DESC, max_tile DESC)"
    )
    conn.commit()


def now_iso(now=None) -> str:
    if now is None:
        now = datetime.now(timezone.utc)
    if isinstance(now, str):
        return now
    return now.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(text) -> Optional[datetime]:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _audit(conn, user_id, game_id, kind: str, detail) -> None:
    conn.execute(
        "INSERT INTO minigame_2048_audit (user_id, game_id, kind, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (user_id, game_id, str(kind)[:60],
         json.dumps(detail, ensure_ascii=False)[:2000], now_iso()),
    )


# ---------------------------------------------------------------- 权限


def role_name(profile) -> str:
    if not isinstance(profile, dict):
        return ""
    return str(profile.get("role_type") or profile.get("role") or "").strip().lower()


def can_access_minigame(user_id=None, username="") -> bool:
    """开放门槛：只要是**服务端会话确认过的登录账号**就能进（不再限制 staff / admin）。

    仍然要求有账号：未登录 / 游客一律拒绝；身份只取服务端会话，不信客户端自报。
    数据库不可用时依旧关闭（存档、榜单都依赖它）。
    """

    if db_module is None:
        return False
    return bool(user_id or username)


# ---------------------------------------------------------------- 存档


def _game_state(row) -> Dict[str, object]:
    if row is None:
        return {}
    return {
        "game_id": int(row["id"]),
        "game_uid": row["game_uid"],
        "user_id": int(row["user_id"]),
        "seed": int(row["seed"]),
        "rules_version": int(row["rules_version"]),
        "save_version": int(row["save_version"]),
        "ops": row["ops"] or "",
        "op_index": int(row["op_index"]),
        "checkpoint_index": int(row["checkpoint_index"]),
        "checkpoint_cells": json.loads(row["checkpoint_cells"] or "[]"),
        "checkpoint_score": int(row["checkpoint_score"]),
        "checkpoint_rng_state": int(row["checkpoint_rng_state"] or 0),
        "score": int(row["score"]),
        "max_tile": int(row["max_tile"]),
        "status": row["status"],
        "reached_2048": bool(row["reached_2048"]),
        "continued": bool(row["continued"]),
        "source": row["source"],
        "play_mode": str(row["play_mode"] or "normal") if "play_mode" in row.keys() else "normal",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _active_game(conn, user_id: int, play_mode: str = "normal"):
    mode = play_mode if play_mode in PLAY_MODES else "normal"
    return conn.execute(
        "SELECT * FROM minigame_2048_games WHERE user_id = ? AND status = 'active' AND play_mode = ?"
        " ORDER BY id DESC LIMIT 1",
        (int(user_id), mode),
    ).fetchone()


def _progress_at(conn, game_id: int) -> Tuple[int, int]:
    """已验证进度 ``(op_index, score)``。"""

    row = conn.execute(
        "SELECT op_index, score FROM minigame_2048_records WHERE game_id = ?"
        " ORDER BY op_index DESC LIMIT 1",
        (int(game_id),),
    ).fetchone()
    if row is None:
        return 0, 0
    return int(row["op_index"]), int(row["score"])


def _replay_state(state: Dict[str, object]) -> Dict[str, object]:
    """按"检查点 + 尾巴"还原当前棋盘。"""

    seed = int(state["seed"])
    checkpoint_index = int(state["checkpoint_index"])
    ops = str(state["ops"])
    tail = ops[checkpoint_index: int(state["op_index"])]
    if checkpoint_index <= 0:
        return g.replay(seed, ops[: int(state["op_index"])])
    cells = list(state["checkpoint_cells"]) or None
    rng_state = int(state["checkpoint_rng_state"] or 0)
    if not cells or not rng_state:                     # 旧档/退化：从种子重放
        return g.replay(seed, ops[: int(state["op_index"])])
    checkpoint = {
        "seed": seed,
        "rng_state": rng_state,
        "cells": cells,
        "score": int(state["checkpoint_score"]),
    }
    return g.replay(seed, tail, start_state=checkpoint)


def create_game(conn, user_id: int, *, seed=None, source: str = "online", now=None,
                game_uid: Optional[str] = None, play_mode: str = "normal") -> Dict[str, object]:
    """开新局：只关闭**同模式**的旧活动局（另一模式的存档不受影响；旧局记录与未同步操作都保留）。"""

    source = source if source in SYNC_SOURCES else "online"
    mode = play_mode if play_mode in PLAY_MODES else "normal"
    stamp = now_iso(now)
    if seed is None:
        seed = g.seed_from_text(f"{user_id}:{stamp}:{os.urandom(8).hex()}")
    seed_value = g.normalize_seed(seed)
    initial = g.initial_state(seed_value)
    uid = str(game_uid or "").strip() or f"{int(user_id)}-{seed_value:x}"
    # 同一账号拿同一个种子重开时（例如"重新开始"带上同一个客户端种子），
    # 默认 uid 会撞上历史局的 UNIQUE 约束 → 这里补随机后缀，保证每次开新局都是新局。
    if conn.execute("SELECT 1 FROM minigame_2048_games WHERE game_uid = ?", (uid,)).fetchone():
        while True:
            candidate = f"{uid}-{os.urandom(4).hex()}"
            if not conn.execute("SELECT 1 FROM minigame_2048_games WHERE game_uid = ?",
                                (candidate,)).fetchone():
                uid = candidate
                break
    conn.execute(
        "UPDATE minigame_2048_games SET status='closed', closed_at=?, updated_at=?"
        " WHERE user_id=? AND status='active' AND play_mode = ?",
        (stamp, stamp, int(user_id), mode),
    )
    conn.execute(
        """INSERT INTO minigame_2048_games
           (user_id, game_uid, seed, rules_version, save_version, ops, op_index,
            checkpoint_index, checkpoint_cells, checkpoint_score, checkpoint_rng_state,
            score, max_tile, status, reached_2048, continued, source, created_at, updated_at,
            play_mode)
           VALUES (?, ?, ?, ?, ?, '', 0, 0, ?, 0, ?, 0, ?, 'active', 0, 0, ?, ?, ?, ?)""",
        (int(user_id), uid, seed_value, g.RULES_VERSION, g.SAVE_VERSION,
         json.dumps(initial["cells"]), int(initial["rng_state"]),
         g.max_tile(initial["cells"]), source, stamp, stamp, mode),
    )
    conn.commit()
    return load_state(conn, user_id, play_mode=mode)


def _archive_outdated_game(conn, user_id: int, row, *, now=None) -> bool:
    """规则版本升级后作废旧活动局（最省事：不迁移 4×4 棋盘，直接开新局）。

    旧局本身不删：状态改成 closed，审计里留一条 rules_upgraded，
    旧成绩记录也仍按自己的 rules_version 留在库里（不进新榜）。
    """

    if row is None or int(row["rules_version"]) == g.RULES_VERSION:
        return False
    stamp = now_iso(now)
    conn.execute(
        "UPDATE minigame_2048_games SET status='closed', closed_at=?, updated_at=? WHERE id=?",
        (stamp, stamp, int(row["id"])),
    )
    _audit(conn, user_id, int(row["id"]), "rules_upgraded",
           {"from": int(row["rules_version"]), "to": g.RULES_VERSION})
    conn.commit()
    return True


def load_state(conn, user_id: int, *, create: bool = True, play_mode: str = "normal") -> Dict[str, object]:
    """读当前模式的活动局（没有就开一局）；顺带给出棋盘快照与已验证进度。"""

    row = _active_game(conn, user_id, play_mode)
    upgraded = _archive_outdated_game(conn, user_id, row)
    if upgraded:
        row = None
    if row is None:
        if not create:
            return {"game": None, "board": None, "verified": {"op_index": 0, "score": 0},
                    "rules_upgraded": upgraded}
        create_game(conn, user_id, play_mode=play_mode)
        row = _active_game(conn, user_id, play_mode)
    state = _game_state(row)
    board = _replay_state(state)
    verified_index, verified_score = _progress_at(conn, state["game_id"])
    return {
        "game": state,
        "board": board,
        "verified": {"op_index": verified_index, "score": verified_score},
        "rules_upgraded": upgraded,
        "prefs": get_prefs(conn, user_id),
        "rules": {
            "protocol_version": g.PROTOCOL_VERSION,
            "rules_version": g.RULES_VERSION,
            "save_version": g.SAVE_VERSION,
            "rarity_table": g.rarity_table_payload(),
        },
    }


def _checkpoint_after_append(conn, state: Dict[str, object], board: Dict[str, object]) -> None:
    op_index = int(state["op_index"])
    if op_index - int(state["checkpoint_index"]) < CHECKPOINT_EVERY:
        return
    conn.execute(
        "UPDATE minigame_2048_games SET checkpoint_index=?, checkpoint_cells=?,"
        " checkpoint_score=?, checkpoint_rng_state=? WHERE id=?",
        (op_index, json.dumps(board["cells"]), int(board["score"]),
         int(board["rng_state"]), int(state["game_id"])),
    )


def _record_progress(conn, state: Dict[str, object], board: Dict[str, object],
                     *, source: str, now=None, game_key: str = "2048",
                     play_mode: str = "normal") -> Optional[Dict[str, object]]:
    """得分相对已验证进度真实增长时写一条新的已验证记录（刷新窗口）。

    ``game_key`` 让同一套记录表给多个小游戏共用（默认 2048，老调用行为不变）。
    """

    verified_index, verified_score = _progress_at(conn, state["game_id"])
    score = int(board["score"])
    if score <= verified_score:
        return None
    stamp = now_iso(now)
    cursor = conn.execute(
        """INSERT OR IGNORE INTO minigame_2048_records
           (user_id, game_id, score, max_tile, op_index, rules_version, verified_at, source, created_at, game_key, play_mode)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (int(state["user_id"]), int(state["game_id"]), score, int(board["max_tile"]),
         int(state["op_index"]), int(state["rules_version"]), stamp,
         source if source in SYNC_SOURCES else "online", stamp, str(game_key or "2048"),
         play_mode if play_mode in PLAY_MODES else "normal"),
    )
    if not cursor.rowcount:
        return None
    return {"score": score, "max_tile": int(board["max_tile"]), "op_index": int(state["op_index"]),
            "verified_at": stamp, "source": source}


def sync_progress(conn, user_id: int, game_uid: str, from_index: int, ops,
                  *, claimed_score=None, claimed_cells=None, source: str = "online",
                  reached_2048: bool = False, continued=None, now=None,
                  new_game: bool = False, replace_active: bool = False,
                  seed=None, play_mode: str = "normal") -> Dict[str, object]:
    """增量同步：从 ``from_index`` 起补操作，服务端重放验证后再落库。

    返回 ``{"status": "ok"|"conflict"|"gap"|"rejected"|"stale_game", ...}``。
    """

    # 反馈（休闲分档存档）：优先按客户端带来的 game_uid 精确对局——分档后
    # 两种模式各有一局活动局，按"当前模式活动局"解析会把另一模式的同步
    # 误判成 stale_game。uid 对不上才回退到当前模式的活动局。
    if game_uid:
        row = conn.execute(
            "SELECT * FROM minigame_2048_games WHERE user_id = ? AND game_uid = ? AND status = 'active'",
            (int(user_id), str(game_uid)[:80]),
        ).fetchone()
    else:
        row = None
    if row is None:
        row = _active_game(conn, user_id, play_mode)
    if _archive_outdated_game(conn, user_id, row, now=now):
        # 规则升级（4×4 → 5×5 + 合并失败）：旧局作废、直接开新局，
        # 客户端拿到 stale_game 后会用返回的新状态继续（本地老档由它自己丢弃）。
        create_game(conn, user_id, now=now, play_mode=play_mode)
        fresh = _active_game(conn, user_id, play_mode)
        return {"status": "stale_game", "rules_upgraded": True,
                "active_game_uid": str(fresh["game_uid"]) if fresh is not None else ""}
    if row is None and new_game and seed is not None and game_uid:
        # 全新账号/没活动局时的离线开局补传：直接按客户端种子建档。
        create_game(conn, user_id, seed=seed, source=source, now=now,
                    game_uid=str(game_uid), play_mode=play_mode)
        row = _active_game(conn, user_id, play_mode)
    if row is None:
        return {"status": "no_game"}
    state = _game_state(row)
    if game_uid and str(game_uid) != str(state["game_uid"]):
        # 离线开局的补传：客户端带着自己的种子和完整操作来，服务端从起点重放验证。
        # 只有服务端当前局还是全新的（没有任何操作/分数），或客户端明确表示
        # 这是"玩家主动重开"时，才允许覆盖活动局；否则一律让客户端回到服务端
        # 分支。这样刷新时误判成"本地新局"不会把有进度的存档关掉。
        server_has_progress = (
            int(state.get("op_index") or 0) > 0
            or int(state.get("score") or 0) > 0
        )
        if new_game and seed is not None and (replace_active or not server_has_progress):
            create_game(conn, user_id, seed=seed, source=source, now=now,
                        game_uid=str(game_uid), play_mode=play_mode)
            row = _active_game(conn, user_id, play_mode)
            state = _game_state(row)
            _audit(conn, user_id, state["game_id"], "adopt_client_game",
                   {"game_uid": str(game_uid)[:80], "source": source,
                    "seed": int(g.normalize_seed(seed))})
            conn.commit()
        else:
            kind = "new_game_blocked" if (new_game and seed is not None and server_has_progress) else "stale_game"
            _audit(conn, user_id, state["game_id"], kind,
                   {"client": str(game_uid)[:80], "active": state["game_uid"],
                    "op_index": int(state.get("op_index") or 0)})
            conn.commit()
            return {"status": "stale_game", "active_game_uid": state["game_uid"]}
    text = g.ops_from_list(ops)
    if len(text) > MAX_SYNC_OPS:
        return {"status": "rejected", "reason": f"单批操作超过上限 {MAX_SYNC_OPS}"}
    try:
        from_index = int(from_index)
    except (TypeError, ValueError):
        return {"status": "rejected", "reason": "from_index 必须是整数"}
    server_index = int(state["op_index"])
    if from_index < 0:
        return {"status": "rejected", "reason": "from_index 不能为负"}
    if from_index > server_index:
        return {"status": "gap", "reason": "客户端起点超过服务端进度，请从服务端进度续传",
                "server_index": server_index}
    if from_index < server_index:
        overlap = server_index - from_index
        applied = str(state["ops"])[from_index:server_index]
        if text[:overlap] != applied:
            _audit(conn, user_id, state["game_id"], "conflict",
                   {"from_index": from_index, "client": text[:64], "server": applied[:64]})
            conn.commit()
            return {"status": "conflict", "reason": "与服务器已接受的分支不一致",
                    "server_index": server_index}
        text = text[overlap:]
    baseline = _replay_state(state)
    if text:
        # 操作限速：累计操作数不得超过 2 × 本局经过秒数 + 余量（全程硬限速，
        # 断网补传大批操作会因时间不够而被拒——客户端按同样规则本地限速，正常玩不受影响）。
        first_op_raw = row["first_op_at"] if "first_op_at" in row.keys() else None
        if first_op_raw is None:
            # 首批操作（含离线开局补传）按操作数回拨起点：这批操作至少需要
            # op_count/rate 秒的游玩时长才合法——保留速率约束语义，同时不再
            # 把"服务端见到的第一批"误判为瞬时爆发（否则离线补传必然被拒）。
            reference_dt = parse_iso(now_iso(now))
            needed = int(state["op_index"]) + len(text)
            if reference_dt is not None and needed > OPS_RATE_BURST_ALLOWANCE:
                backdated = reference_dt - timedelta(seconds=needed / OPS_RATE_LIMIT_PER_SECOND)
                first_op_raw = backdated.strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                first_op_raw = now_iso(now)
            conn.execute(
                "UPDATE minigame_2048_games SET first_op_at = ? WHERE id = ?",
                (first_op_raw, int(state["game_id"])),
            )
        first_op = parse_iso(first_op_raw)
        if first_op is not None:
            reference = parse_iso(now_iso(now)) or first_op
            elapsed_seconds = max(0.0, (reference - first_op).total_seconds())
            allowed_ops = int(state["op_index"]) + len(text)
            budget = elapsed_seconds * OPS_RATE_LIMIT_PER_SECOND + OPS_RATE_BURST_ALLOWANCE
            if allowed_ops > budget:
                _audit(conn, user_id, state["game_id"], "ops_rate_limited",
                       {"op_index": int(state["op_index"]), "batch": len(text),
                        "elapsed": round(elapsed_seconds, 2), "budget": round(budget, 2)})
                conn.commit()
                return {"status": "rejected",
                        "reason": "操作过快：请按正常节奏游玩（每秒最多 2 次操作）"}
        check = g.verify_submission(
            state["seed"], text,
            start_state={"seed": state["seed"], "rng_state": baseline["rng_state"],
                         "cells": baseline["cells"], "score": baseline["score"]},
            claimed_score=claimed_score, claimed_cells=claimed_cells,
        )
        if not check["ok"]:
            _audit(conn, user_id, state["game_id"], "verify_failed",
                   {"reason": check.get("reason"), "from_index": from_index,
                    "ops": text[:64]})
            conn.commit()
            return {"status": "rejected", "reason": check.get("reason") or "验证失败"}
        board = check["result"]
    else:
        board = baseline
    if int(board["score"]) > 10 ** 12:
        return {"status": "rejected", "reason": "分数超出可信范围"}
    if text:
        new_ops = str(state["ops"]) + text
        conn.execute(
            "UPDATE minigame_2048_games SET ops=?, op_index=?, score=?, max_tile=?,"
            " reached_2048=MAX(reached_2048, ?), continued=COALESCE(?, continued), updated_at=?"
            " WHERE id=?",
            (new_ops, int(state["op_index"]) + len(text),
             int(board["score"]), int(board["max_tile"]),
             1 if reached_2048 or int(board["max_tile"]) >= g.ETERNAL_VALUE else 0,
             (1 if continued else 0) if continued is not None else None,
             now_iso(now), int(state["game_id"])),
        )
        state["ops"] = new_ops
        state["op_index"] = int(state["op_index"]) + len(text)
        state["score"] = int(board["score"])
        state["max_tile"] = int(board["max_tile"])
        _checkpoint_after_append(conn, state, board)
    # 限时（门票）模式：记录的模式归属取**对局自身的 play_mode**（建档时
    # 已定档），而不是同步时刻的会话状态——免费局跨到限时时段继续玩，
    # 成绩仍归免费档，反之亦然（反馈：分档存档防串档计分）。老局行没有
    # play_mode 时回退到调用方传的当前模式。
    game_mode = str(row["play_mode"] or "").strip() if "play_mode" in row.keys() else ""
    record = _record_progress(
        conn, state, board, source=source, now=now,
        play_mode=game_mode if game_mode in PLAY_MODES else play_mode,
    )
    # 游戏结束直接奖励（2026-10-09）：分数由服务端重放得出，结算可信；
    # 幂等键见 credit_game_over_dew，重复同步不会重复发。
    dew_awarded = 0
    if bool(board.get("game_over")):
        dew_awarded = credit_game_over_dew(
            conn, user_id, int(state["game_id"]), int(board["score"]),
            divisor=GAME_OVER_DEW_DIVISOR, now=now,
        )
    conn.commit()
    verified_index, verified_score = _progress_at(conn, state["game_id"])
    return {
        "status": "ok",
        "game_uid": state["game_uid"],
        "op_index": int(state["op_index"]),
        "score": int(board["score"]),
        "max_tile": int(board["max_tile"]),
        "cells": board["cells"],
        "rng_state": int(board["rng_state"]),
        "game_over": bool(board.get("game_over")),
        "dew_awarded": dew_awarded,
        "reached_2048": bool(state["reached_2048"]),
        "verified": {"op_index": verified_index, "score": verified_score},
        "record": record,
        "applied": len(text),
    }


def restart_game(conn, user_id: int, *, seed=None, source: str = "online", now=None,
                 play_mode: str = "normal") -> Dict[str, object]:
    """重新开始：只关当前模式的旧局、开新局（旧局记录/未同步操作保留）。"""

    return create_game(conn, user_id, seed=seed, source=source, now=now, play_mode=play_mode)


# ---------------------------------------------------------------- 偏好


def get_prefs(conn, user_id: int) -> Dict[str, object]:
    row = conn.execute(
        "SELECT * FROM minigame_2048_prefs WHERE user_id = ?", (int(user_id),)
    ).fetchone()
    if row is None:
        return {"decline_invites": False, "show_numbers": False}
    return {"decline_invites": bool(row["decline_invites"]),
            "show_numbers": bool(row["show_numbers"])}


def set_prefs(conn, user_id: int, *, decline_invites=None, show_numbers=None, now=None) -> Dict[str, object]:
    current = get_prefs(conn, user_id)
    decline = current["decline_invites"] if decline_invites is None else bool(decline_invites)
    numbers = current["show_numbers"] if show_numbers is None else bool(show_numbers)
    conn.execute(
        """INSERT INTO minigame_2048_prefs (user_id, decline_invites, show_numbers, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             decline_invites=excluded.decline_invites,
             show_numbers=excluded.show_numbers,
             updated_at=excluded.updated_at""",
        (int(user_id), 1 if decline else 0, 1 if numbers else 0, now_iso(now)),
    )
    conn.commit()
    return get_prefs(conn, user_id)


def prefs_decline_invites(conn, user_id: int) -> bool:
    """邀请处理处用的查询（服务端判定，不靠前端禁用按钮）。"""

    try:
        return bool(get_prefs(conn, user_id)["decline_invites"])
    except Exception:
        return False


# ---------------------------------------------------------------- 排行榜


def _window_bounds(window: str, now=None) -> Tuple[Optional[datetime], Optional[datetime]]:
    if str(window) not in ("14d", "timed", "all"):
        raise ValueError("window 只能是 14d、timed 或 all")
    now_dt = parse_iso(now_iso(now))
    if str(window) == "all":
        return None, None
    return now_dt - timedelta(days=RULES_WINDOW_DAYS), now_dt


def _display_name(row) -> str:
    keys = row.keys() if hasattr(row, "keys") else []
    for key in ("display_name", "nickname", "username"):
        if key in keys and row[key]:
            return str(row[key])
    return ""


def leaderboard(conn, *, window: str = "14d", limit: int = DEFAULT_LEADERBOARD_LIMIT,
                now=None, rules_version: int = g.RULES_VERSION,
                game_key: str = "2048") -> Dict[str, object]:
    """滚动 14 天 / 历史最高：每账号一行，总分降序 + 最高方块降序，全同并列。"""

    start, end = _window_bounds(window, now)
    where = " WHERE r.rules_version = ? AND r.score > 0 AND r.game_key = ?"
    params: List[object] = [int(rules_version), str(game_key or "2048")]
    if str(window) == "timed":
        where += " AND r.play_mode = 'ticket'"
    elif str(window) == "14d":
        where += " AND r.play_mode != 'ticket'"
    if start is not None and end is not None:
        where += " AND r.verified_at >= ? AND r.verified_at < ?"
        params.extend([now_iso(start), now_iso(end)])
    # 每个账号只留「分数最高、同分方块最大、再按 id 最小」的那一行：用窗口函数
    # 在 SQL 里先排好再取 rn = 1，不再把窗口内全部记录搬进 Python 排序去重。
    sql = (
        "WITH b29_best AS ("
        "SELECT r.id, r.user_id, r.game_id, r.score, r.max_tile, r.op_index,"
        " r.verified_at, r.source, r.rules_version,"
        " ROW_NUMBER() OVER (PARTITION BY r.user_id"
        " ORDER BY r.score DESC, r.max_tile DESC, r.id ASC) AS b29_rn"
        " FROM minigame_2048_records r" + where + ")"
        " SELECT r.id, r.user_id, r.game_id, r.score, r.max_tile, r.op_index,"
        " r.verified_at, r.source, r.rules_version, u.username AS username"
        " FROM b29_best r JOIN users u ON u.id = r.user_id"
        " WHERE r.b29_rn = 1"
        " ORDER BY r.score DESC, r.max_tile DESC, r.id ASC"
    )
    rows = conn.execute(sql, tuple(params)).fetchall()
    entries: List[Dict[str, object]] = []
    for row in rows:
        entries.append({
            "user_id": int(row["user_id"]),
            "username": _display_name(row),
            "score": int(row["score"]),
            "max_tile": int(row["max_tile"]),
            "max_rarity": g.rarity_name(int(row["max_tile"])),
            "verified_at": row["verified_at"],
            "game_id": int(row["game_id"]),
            "op_index": int(row["op_index"]),
            "source": row["source"],
        })
    entries = sorted(
        entries,
        key=lambda item: (-int(item["score"]), -int(item["max_tile"]), int(item["user_id"])),
    )
    ranked: List[Dict[str, object]] = []
    previous: Optional[Tuple[int, int]] = None
    rank = 0
    for index, item in enumerate(entries, start=1):
        key = (int(item["score"]), int(item["max_tile"]))
        if key != previous:
            rank = index
            previous = key
        entry = dict(item)
        entry["rank"] = rank
        ranked.append(entry)
    safe_limit = max(0, min(int(limit or 0), 500))
    return {
        "window": window,
        "limit": safe_limit,
        "participants": len(ranked),
        "entries": ranked[:safe_limit] if safe_limit else ranked,
    }


def self_entry(conn, user_id: int, *, window: str = "14d", now=None,
               game_key: str = "2048",
               rules_version: int = g.RULES_VERSION) -> Optional[Dict[str, object]]:
    """自己的名次；榜外也能查到（验收 7）。"""

    table = leaderboard(conn, window=window, limit=0, now=now,
                        game_key=game_key, rules_version=rules_version)
    for item in table["entries"]:
        if int(item["user_id"]) == int(user_id):
            return item
    return None


# 排行榜短 TTL 缓存。窗口内成绩变化很慢，但原实现每次请求都要把窗口内所有
# 记录全量扫一遍（``self_entry`` 还会再扫第二遍）；多人同时玩时 `/leaderboard`
# 每次 ~600ms，单线程事件循环被占满，登录/连接请求就会排队。
_LEADERBOARD_CACHE_TTL_SECONDS = 15.0
_LEADERBOARD_CACHE: Dict[Tuple[str, int, str], Tuple[float, Dict[str, object]]] = {}


def invalidate_leaderboard_cache() -> None:
    _LEADERBOARD_CACHE.clear()


def leaderboard_cached(conn, *, window: str = "14d", limit: int = DEFAULT_LEADERBOARD_LIMIT,
                       now=None, rules_version: int = g.RULES_VERSION,
                       game_key: str = "2048") -> Dict[str, object]:
    """``leaderboard`` 的进程内短缓存：同一窗口 15 秒内只算一次。"""

    key = (str(window), int(rules_version), str(game_key or "2048"))
    clock = time.monotonic()
    cached = _LEADERBOARD_CACHE.get(key)
    if cached is None or cached[0] <= clock:
        table = leaderboard(conn, window=window, limit=0, now=now,
                            rules_version=rules_version, game_key=game_key)
        _LEADERBOARD_CACHE[key] = (clock + _LEADERBOARD_CACHE_TTL_SECONDS, table)
    else:
        table = cached[1]
    safe_limit = max(0, min(int(limit or 0), 500))
    return {
        "window": table["window"],
        "limit": safe_limit,
        "participants": table["participants"],
        "entries": table["entries"][:safe_limit] if safe_limit else table["entries"],
    }


def self_entry_from_table(table: Dict[str, object], user_id) -> Optional[Dict[str, object]]:
    """从已经算好的榜单里取自己那一行，避免再扫一遍全表。"""

    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    for item in (table.get("entries") or []):
        try:
            if int(item.get("user_id") or -1) == uid:
                return item
        except (TypeError, ValueError):
            continue
    return None


# ---------------------------------------------------------------- 每周结算


def period_key_for(cutoff: datetime, game_key: str = "2048") -> str:
    """奖期键：``<game_key>-YYYY-MM-DD``。前缀就是分账依据——不同小游戏同一天互不串账。"""

    return f"{str(game_key or '2048')}-" + cutoff.astimezone(CZ_TZ).strftime("%Y-%m-%d")


def week_cutoffs(now=None, *, start: Optional[datetime] = None) -> List[datetime]:
    """从功能启用到 ``now`` 之间、**已经到点**的 UTC+8 周一 00:00（含补做）。"""

    now_dt = parse_iso(now_iso(now))
    epoch = (start or FEATURE_EPOCH_CZ).astimezone(CZ_TZ)
    cursor = epoch.replace(hour=0, minute=0, second=0, microsecond=0)
    # 对齐到周一（weekday: 周一=0）
    cursor -= timedelta(days=cursor.weekday())
    cutoff = cursor
    out: List[datetime] = []
    while cutoff <= now_dt.astimezone(CZ_TZ):
        if cutoff > epoch:          # 不追发功能启用之前的奖期
            out.append(cutoff)
        cutoff = cutoff + timedelta(days=7)
    return out


def _split_pool(pool: int, winners: List[int]) -> Dict[int, int]:
    """整数均分，余数按稳定账号 ID 顺序发（不改变并列排名）。"""

    if not winners:
        return {}
    base = int(pool) // len(winners)
    remainder = int(pool) - base * len(winners)
    ordered = sorted(int(item) for item in winners)
    amounts = {user_id: base for user_id in ordered}
    for index in range(remainder):
        amounts[ordered[index]] += 1
    return amounts


def prize_amounts(entries: List[Dict[str, object]]) -> Dict[int, int]:
    """按名次发奖：1/2/3 名各得 PRIZE_BY_RANK 里的奖金；同分并列均分该名次奖金。"""

    amounts: Dict[int, int] = {}
    for rank, prize in PRIZE_BY_RANK.items():
        winners = [int(item["user_id"]) for item in entries
                   if int(item.get("rank") or 0) == int(rank)]
        for user_id, amount in _split_pool(int(prize), winners).items():
            amounts[user_id] = amounts.get(user_id, 0) + amount
    return amounts


def _credit_dew(conn, user_id: int, amount: int, *, period_key: str, reason: str,
                now=None) -> bool:
    """荆露入账（与奖期写在同一个事务里）；重复调用不会重复入账。"""
    # 荆露获取全局倍率（控制台调控）
    from db import scale_dew_gain_conn
    amount = scale_dew_gain_conn(conn, amount)
    if amount <= 0:
        return False
    cursor = conn.execute(
        "INSERT OR IGNORE INTO minigame_2048_rewards (period_key, user_id, amount, created_at)"
        " VALUES (?, ?, ?, ?)",
        (period_key, int(user_id), int(amount), now_iso(now)),
    )
    if not cursor.rowcount:
        return False
    row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if row is None:
        conn.execute("DELETE FROM minigame_2048_rewards WHERE period_key=? AND user_id=?",
                     (period_key, int(user_id)))
        return False
    free_before = int(row["thorn_dew_free"] or 0) if "thorn_dew_free" in row.keys() else 0
    paid_before = int(row["thorn_dew_paid"] or 0) if "thorn_dew_paid" in row.keys() else 0
    free_after = free_before + int(amount)
    conn.execute("UPDATE users SET thorn_dew_free = ? WHERE id = ?", (free_after, int(user_id)))
    conn.execute(
        """INSERT INTO user_currency_transactions
           (user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
            balance_free_after, balance_paid_after, admin_username, created_at)
           VALUES (?, 'thorn_dew', ?, 0, ?, 'minigame_2048_champion', ?, ?, ?, '', ?)""",
        (int(user_id), int(amount), str(reason)[:300], period_key,
         free_after, paid_before, now_iso(now)),
    )
    return True


def credit_game_over_dew(conn, user_id: int, game_id: int, score: int, *,
                         divisor: int, game_key: str = GAME_KEY, now=None) -> int:
    """游戏结束直接发荆露（2026-10-09 设计：2048=分数/50，suika=分数/10）。

    幂等复用奖期表的 ``UNIQUE(period_key, user_id)``：period_key 固定为
    ``gameover-<game_key>-<game_id>``，同一局无论同步/补传/重试多少次都只发一次。
    返回实际入账的荆露数（不该发或已发过返回 0）。
    """

    amount = max(0, int(score)) // max(1, int(divisor))
    if amount <= 0:
        return 0
    # 荆露获取全局倍率（控制台调控）
    from db import scale_dew_gain_conn
    amount = scale_dew_gain_conn(conn, amount)
    if amount <= 0:
        return 0
    period_key = f"gameover-{game_key}-{int(game_id)}"
    cursor = conn.execute(
        "INSERT OR IGNORE INTO minigame_2048_rewards (period_key, user_id, amount, created_at)"
        " VALUES (?, ?, ?, ?)",
        (period_key, int(user_id), amount, now_iso(now)),
    )
    if not cursor.rowcount:
        return 0
    row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if row is None:
        conn.execute("DELETE FROM minigame_2048_rewards WHERE period_key=? AND user_id=?",
                     (period_key, int(user_id)))
        return 0
    free_before = int(row["thorn_dew_free"] or 0) if "thorn_dew_free" in row.keys() else 0
    paid_before = int(row["thorn_dew_paid"] or 0) if "thorn_dew_paid" in row.keys() else 0
    free_after = free_before + amount
    conn.execute("UPDATE users SET thorn_dew_free = ? WHERE id = ?", (free_after, int(user_id)))
    conn.execute(
        """INSERT INTO user_currency_transactions
           (user_id, currency, free_delta, paid_delta, reason, source_type, source_id,
            balance_free_after, balance_paid_after, admin_username, created_at)
           VALUES (?, 'thorn_dew', ?, 0, ?, ?, ?, ?, ?, '', ?)""",
        (int(user_id), amount,
         f"游戏结束奖励：{int(score)} 分 ÷ {int(divisor)}",
         f"minigame_{game_key}_gameover", period_key, free_after, paid_before, now_iso(now)),
    )
    _audit(conn, user_id, int(game_id), "game_over_dew",
           {"score": int(score), "amount": amount, "divisor": int(divisor)})
    return amount


def player_history(conn, user_id: int, limit: int = 20) -> List[Dict[str, object]]:
    """玩家的休闲花园游玩记录（两游戏合并）：游戏种类 + 最终得分等。

    供玩家自查与管理终端共用；调用方需先对两个服务 ``ensure_schema``。
    """

    uid = int(user_id)
    rows = conn.execute(
        """
        SELECT g.kind, g.game_id, g.score, g.best, g.play_mode, g.status, g.updated_at,
               (SELECT r.amount FROM minigame_2048_rewards r
                WHERE r.period_key = 'gameover-' || g.kind || '-' || g.game_id
                  AND r.user_id = ?) AS dew
        FROM (
            SELECT '2048' AS kind, id AS game_id, score, max_tile AS best,
                   play_mode, status, updated_at
            FROM minigame_2048_games WHERE user_id = ?
            UNION ALL
            SELECT 'suika' AS kind, id AS game_id, score, max_tier AS best,
                   play_mode, status, updated_at
            FROM minigame_suika_games WHERE user_id = ?
        ) AS g
        ORDER BY g.updated_at DESC LIMIT ?
        """,
        (uid, uid, uid, max(1, min(100, int(limit)))),
    ).fetchall()
    titles = {"2048": "Craft Eternal", "suika": "合成大花花"}
    return [
        {
            "game": str(row["kind"]),
            "title": titles.get(str(row["kind"]), str(row["kind"])),
            "score": int(row["score"] or 0),
            "best": int(row["best"] or 0),
            "best_kind": "tile" if str(row["kind"]) == "2048" else "tier",
            "play_mode": str(row["play_mode"] or "normal"),
            "status": str(row["status"] or ""),
            "dew": int(row["dew"] or 0),
            "updated_at": str(row["updated_at"] or ""),
        }
        for row in rows
    ]


def settle_due(conn, *, now=None,
               min_accounts: int = CHAMPION_MIN_ACCOUNTS,
               game_key: str = "2048") -> List[Dict[str, object]]:
    """结算所有已到点的奖期（补做也走同一条路，用**原截止时点**取榜单）。"""

    results: List[Dict[str, object]] = []
    for cutoff in week_cutoffs(now=now):
        period_key = period_key_for(cutoff, game_key)
        existing = conn.execute(
            "SELECT * FROM minigame_2048_periods WHERE period_key = ?", (period_key,)
        ).fetchone()
        # 已终结奖期的结果不可再被 late upload 改写；不要在每 15 分钟的补做扫描里
        # 重算并随即丢弃完整排行榜。生产上两个小游戏会因此重复扫十二次记录表，
        # 同步 SQLite 查询曾在事件循环里造成 5–7 秒的全服停顿。
        if existing is not None and existing["status"] in ("paid", "skipped"):
            results.append({"period_key": period_key, "status": existing["status"],
                            "participants": int(existing["participants"]), "credited": 0})
            continue
        window = leaderboard(conn, window="14d", limit=0,
                             now=cutoff.astimezone(timezone.utc), game_key=game_key)
        participants = int(window["participants"])
        winners = [item for item in window["entries"]
                   if int(item.get("rank") or 0) in PRIZE_BY_RANK] if participants else []
        amounts = prize_amounts(window["entries"]) if participants else {}
        pool_total = sum(int(value) for value in amounts.values())
        if existing is None:
            status = "pending" if winners else "skipped"
            reason = "" if winners else "窗口内没有达到资格的成绩"
            if winners and participants < int(min_accounts):
                status = "skipped"
                reason = f"有效账号不足 {int(min_accounts)}（当前 {participants}）"
            conn.execute(
                """INSERT OR IGNORE INTO minigame_2048_periods
                   (period_key, cutoff_at, participants, pool, winners_json, amounts_json,
                    status, reason, created_at, completed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (period_key, now_iso(cutoff.astimezone(timezone.utc)), participants, pool_total,
                 json.dumps([item["user_id"] for item in winners]), json.dumps(amounts),
                 status, reason, now_iso(now), now_iso(now) if status == "skipped" else None),
            )
            existing = conn.execute(
                "SELECT * FROM minigame_2048_periods WHERE period_key = ?", (period_key,)
            ).fetchone()
        if existing is None:
            continue
        if existing["status"] in ("paid", "skipped"):
            results.append({"period_key": period_key, "status": existing["status"],
                            "participants": int(existing["participants"]), "credited": 0})
            continue
        stored_amounts = json.loads(existing["amounts_json"] or "{}")
        credited = 0
        for raw_user_id, amount in stored_amounts.items():
            if _credit_dew(conn, int(raw_user_id), int(amount), period_key=period_key,
                           reason=f"休闲花园周冠军（{period_key}）", now=now):
                credited += 1
        conn.execute(
            "UPDATE minigame_2048_periods SET status='paid', completed_at=? WHERE period_key=?",
            (now_iso(now), period_key),
        )
        results.append({"period_key": period_key, "status": "paid",
                        "participants": int(existing["participants"]), "credited": credited,
                        "amounts": stored_amounts})
    conn.commit()
    return results


def period_history(conn, limit: int = 12, game_key: str = "2048") -> List[Dict[str, object]]:
    rows = conn.execute(
        "SELECT * FROM minigame_2048_periods WHERE period_key LIKE ? ORDER BY cutoff_at DESC LIMIT ?",
        (f"{str(game_key or '2048')}-%", max(1, min(int(limit or 12), 100))),
    ).fetchall()
    return [
        {
            "period_key": row["period_key"],
            "cutoff_at": row["cutoff_at"],
            "participants": int(row["participants"]),
            "pool": int(row["pool"]),
            "winners": json.loads(row["winners_json"] or "[]"),
            "amounts": json.loads(row["amounts_json"] or "{}"),
            "status": row["status"],
            "reason": row["reason"] or "",
        }
        for row in rows
    ]
