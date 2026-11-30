# -*- coding: utf-8 -*-
"""2048 服务层验收（用户用例 5、7、8、10–14）。

全部跑在**独立临时库**（``:memory:``）上，不碰真实账号、真实荆露。
"""

from __future__ import annotations

import sqlite3
import unittest
import json

from gtn.minigames import minigame_2048 as g
from gtn.minigames import minigame_2048_service as svc


def make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL,
            thorn_dew_free INTEGER NOT NULL DEFAULT 0,
            thorn_dew_paid INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE user_currency_transactions (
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
            created_at TEXT NOT NULL
        );
        """
    )
    svc.ensure_schema(conn)
    for index in range(1, 6):
        conn.execute("INSERT INTO users (id, username) VALUES (?, ?)", (index, f"tester{index}"))
    conn.commit()
    return conn


def valid_ops(seed, count=6):
    """挑一组有效操作（跳过无效方向），保证前缀可重放。"""

    state = g.initial_state(seed)
    ops = []
    direction = 0
    guard = 0
    while len(ops) < count and guard < 200:
        guard += 1
        result = g.step(state, direction % 4)
        if result["changed"]:
            ops.append(g.DIRECTION_CHARS[direction % 4])
            state = {"seed": seed, "rng_state": result["rng_state"],
                     "cells": result["cells"], "score": result["score"]}
        direction += 1
    return "".join(ops)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.conn = make_conn()
        self.state = svc.create_game(self.conn, 1, seed=424242, now="2026-09-20T00:00:00Z")
        self.game = self.state["game"]
        self.ops = valid_ops(self.game["seed"], 6)
        self.assertTrue(self.ops)

    def test_first_batch_verifies_and_records_score(self):
        truth = g.replay(self.game["seed"], self.ops)
        result = svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                                   now="2026-09-20T01:00:00Z")
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["score"], truth["score"])
        self.assertEqual(result["cells"], truth["cells"])
        self.assertEqual(result["verified"]["score"], truth["score"])
        record = self.conn.execute("SELECT * FROM minigame_2048_records").fetchone()
        self.assertEqual(record["score"], truth["score"])
        self.assertEqual(record["verified_at"], "2026-09-20T01:00:00Z")

    def test_ticket_mode_sync_labels_records_as_ticket(self):
        """门票局自身的 play_mode 必须原样写入成绩记录。"""
        state = svc.create_game(
            self.conn, 1, seed=424243, now="2026-09-20T00:30:00Z", play_mode="ticket",
        )
        game = state["game"]
        ops = valid_ops(game["seed"], 6)
        result = svc.sync_progress(self.conn, 1, game["game_uid"], 0, ops,
                                   now="2026-09-20T01:00:00Z", play_mode="ticket")
        self.assertEqual(result["status"], "ok", result)
        record = self.conn.execute("SELECT * FROM minigame_2048_records").fetchone()
        self.assertIsNotNone(record)
        self.assertEqual("ticket", record["play_mode"])

    def test_repeat_batch_is_idempotent(self):
        first = svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                                  now="2026-09-20T01:00:00Z")
        again = svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                                  now="2026-09-20T02:00:00Z")
        self.assertEqual(again["status"], "ok")
        self.assertEqual(again["applied"], 0)
        self.assertEqual(again["verified"]["score"], first["verified"]["score"])
        rows = self.conn.execute("SELECT * FROM minigame_2048_records").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["verified_at"], "2026-09-20T01:00:00Z")  # 没有刷新窗口

    def test_prefix_conflict_keeps_the_server_branch(self):
        svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                          now="2026-09-20T01:00:00Z")
        other = "r" if self.ops[0] != "r" else "l"
        conflict = svc.sync_progress(self.conn, 1, self.game["game_uid"], 0,
                                     other + self.ops[1:], now="2026-09-20T03:00:00Z")
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual(svc.load_state(self.conn, 1)["game"]["ops"], self.ops)

    def test_tampered_score_is_rejected_and_audited(self):
        truth = g.replay(self.game["seed"], self.ops)
        bad = svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                                claimed_score=truth["score"] + 1000,
                                now="2026-09-20T01:00:00Z")
        self.assertEqual(bad["status"], "rejected")
        self.assertEqual(svc.load_state(self.conn, 1)["game"]["op_index"], 0)
        audit = self.conn.execute("SELECT * FROM minigame_2048_audit").fetchone()
        self.assertEqual(audit["kind"], "verify_failed")

    def test_gap_and_stale_game_are_rejected(self):
        gap = svc.sync_progress(self.conn, 1, self.game["game_uid"], 5, self.ops,
                                now="2026-09-20T01:00:00Z")
        self.assertEqual(gap["status"], "gap")
        stale = svc.sync_progress(self.conn, 1, "old-game-uid", 0, self.ops)
        self.assertEqual(stale["status"], "stale_game")

    def test_restart_keeps_old_records_and_rejects_late_requests(self):
        svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                          now="2026-09-20T01:00:00Z")
        before = self.conn.execute("SELECT COUNT(*) AS n FROM minigame_2048_records").fetchone()["n"]
        svc.restart_game(self.conn, 1, seed=999, now="2026-09-20T05:00:00Z")
        after = self.conn.execute("SELECT COUNT(*) AS n FROM minigame_2048_records").fetchone()["n"]
        self.assertEqual(before, after)
        old = self.conn.execute("SELECT * FROM minigame_2048_games WHERE game_uid = ?",
                                (self.game["game_uid"],)).fetchone()
        self.assertEqual(old["status"], "closed")
        self.assertEqual(old["ops"], self.ops)
        late = svc.sync_progress(self.conn, 1, self.game["game_uid"], len(self.ops), "l")
        self.assertEqual(late["status"], "stale_game")

    def test_prefs_round_trip(self):
        self.assertEqual(svc.get_prefs(self.conn, 1),
                         {"decline_invites": False, "show_numbers": False})
        svc.set_prefs(self.conn, 1, decline_invites=True, show_numbers=True)
        self.assertTrue(svc.prefs_decline_invites(self.conn, 1))
        self.assertTrue(svc.get_prefs(self.conn, 1)["show_numbers"])

    def test_offline_started_game_is_adopted_and_verified(self):
        """离线自开的局：带种子+完整操作补传，服务端从起点重放后才入库。"""

        client_seed = 777001
        ops = valid_ops(client_seed, 5)
        truth = g.replay(client_seed, ops)
        result = svc.sync_progress(
            self.conn, 1, "local-777001", 0, ops,
            claimed_score=truth["score"], claimed_cells=truth["cells"],
            source="offline", new_game=True, seed=client_seed,
            now="2026-09-20T09:00:00Z",
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["score"], truth["score"])
        game = svc.load_state(self.conn, 1)["game"]
        self.assertEqual(game["game_uid"], "local-777001")
        self.assertEqual(game["source"], "offline")
        record = self.conn.execute("SELECT * FROM minigame_2048_records").fetchone()
        self.assertEqual(record["source"], "offline")
        self.assertEqual(record["score"], truth["score"])
        kinds = {row["kind"] for row in self.conn.execute("SELECT * FROM minigame_2048_audit")}
        self.assertIn("adopt_client_game", kinds)

    def test_offline_adopt_rejects_tampered_score(self):
        client_seed = 555111
        ops = valid_ops(client_seed, 4)
        truth = g.replay(client_seed, ops)
        bad = svc.sync_progress(
            self.conn, 2, "local-555111", 0, ops,
            claimed_score=truth["score"] + 999, source="offline",
            new_game=True, seed=client_seed, now="2026-09-20T09:05:00Z",
        )
        self.assertEqual(bad["status"], "rejected")
        self.assertEqual(svc.load_state(self.conn, 2)["game"]["op_index"], 0)

    def test_new_game_does_not_clobber_progressed_server_game(self):
        """刷新时误判成"本地新局"：服务端有进度，必须保留服务器分支。"""

        svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                          now="2026-09-20T01:00:00Z")
        before = svc.load_state(self.conn, 1)["game"]
        client_seed = 424242
        ops = valid_ops(client_seed, 4)
        truth = g.replay(client_seed, ops)

        blocked = svc.sync_progress(
            self.conn, 1, "local-424242", 0, ops,
            claimed_score=truth["score"], claimed_cells=truth["cells"],
            source="offline", new_game=True, seed=client_seed,
            now="2026-09-20T09:10:00Z",
        )

        self.assertEqual(blocked["status"], "stale_game")
        after = svc.load_state(self.conn, 1)["game"]
        self.assertEqual(after["game_uid"], before["game_uid"])
        self.assertEqual(after["op_index"], before["op_index"])
        kinds = {row["kind"] for row in self.conn.execute("SELECT * FROM minigame_2048_audit")}
        self.assertIn("new_game_blocked", kinds)

    def test_explicit_replace_active_can_adopt_offline_restart(self):
        """玩家主动重开（/restart 失败后离线开的新局）才允许覆盖活动局。"""

        svc.sync_progress(self.conn, 1, self.game["game_uid"], 0, self.ops,
                          now="2026-09-20T01:00:00Z")
        client_seed = 424243
        ops = valid_ops(client_seed, 4)
        truth = g.replay(client_seed, ops)

        result = svc.sync_progress(
            self.conn, 1, "local-424243", 0, ops,
            claimed_score=truth["score"], claimed_cells=truth["cells"],
            source="offline", new_game=True, replace_active=True, seed=client_seed,
            now="2026-09-20T09:15:00Z",
        )

        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(svc.load_state(self.conn, 1)["game"]["game_uid"], "local-424243")


class LeaderboardTests(unittest.TestCase):
    def setUp(self):
        self.conn = make_conn()

    def _record(self, user_id, score, max_tile, verified_at, game_id=None, op_index=10):
        self.conn.execute(
            """INSERT INTO minigame_2048_records
               (user_id, game_id, score, max_tile, op_index, rules_version, verified_at, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'online', ?)""",
            (user_id, game_id or (1000 + user_id), score, max_tile, op_index,
             g.RULES_VERSION, verified_at, verified_at),
        )
        self.conn.commit()

    def test_rolling_window_excludes_old_and_history_keeps_it(self):
        now = "2026-10-01T00:00:00Z"
        self._record(1, 50000, 4096, "2026-09-01T00:00:00Z")   # 30 天前
        self._record(2, 1000, 256, "2026-09-25T00:00:00Z")     # 窗口内
        rolling = svc.leaderboard(self.conn, window="14d", now=now)
        self.assertEqual([item["user_id"] for item in rolling["entries"]], [2])
        history = svc.leaderboard(self.conn, window="all", now=now)
        self.assertEqual([item["user_id"] for item in history["entries"]], [1, 2])

    def test_one_row_per_account_keeps_the_best(self):
        now = "2026-10-01T00:00:00Z"
        self._record(1, 100, 128, "2026-09-25T00:00:00Z", game_id=11)
        self._record(1, 900, 512, "2026-09-26T00:00:00Z", game_id=12)
        table = svc.leaderboard(self.conn, window="14d", now=now)
        self.assertEqual(len(table["entries"]), 1)
        self.assertEqual(table["entries"][0]["score"], 900)

    def test_ties_share_rank_and_max_tile_breaks_it(self):
        now = "2026-10-01T00:00:00Z"
        self._record(1, 500, 256, "2026-09-25T00:00:00Z")
        self._record(2, 500, 256, "2026-09-25T02:00:00Z")
        self._record(3, 500, 512, "2026-09-25T03:00:00Z")
        table = svc.leaderboard(self.conn, window="14d", now=now)
        ranks = {item["user_id"]: item["rank"] for item in table["entries"]}
        self.assertEqual(ranks[3], 1)
        self.assertEqual(ranks[1], 2)
        self.assertEqual(ranks[2], 2)

    def test_self_entry_visible_outside_the_top_list(self):
        now = "2026-10-01T00:00:00Z"
        for index in range(1, 6):
            self._record(index, 100 + index, 128, "2026-09-25T00:00:00Z")
        entry = svc.self_entry(self.conn, 5, window="14d", now=now)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["score"], 105)


class SettlementTests(unittest.TestCase):
    def setUp(self):
        self.conn = make_conn()

    def _record(self, user_id, score, max_tile, verified_at):
        self.conn.execute(
            """INSERT INTO minigame_2048_records
               (user_id, game_id, score, max_tile, op_index, rules_version, verified_at, source, created_at)
               VALUES (?, ?, ?, ?, 5, ?, ?, 'online', ?)""",
            (user_id, 500 + user_id, score, max_tile, g.RULES_VERSION, verified_at, verified_at),
        )
        self.conn.commit()

    def test_cutoffs_are_monday_midnight_utc8_and_catch_up(self):
        cutoffs = svc.week_cutoffs("2026-10-05T00:00:00+08:00")
        self.assertEqual([item.strftime("%Y-%m-%d") for item in cutoffs],
                         ["2026-09-21", "2026-09-28", "2026-10-05"])
        self.assertEqual(svc.week_cutoffs("2026-09-20T00:00:00+08:00"), [])

    def test_top_three_ranks_get_fixed_prizes(self):
        for user_id in (1, 2, 3):
            self._record(user_id, 1000 * user_id, 256 * user_id, "2026-09-25T00:00:00Z")
        results = svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        # 09-21 那期窗口内还没有成绩 → skipped；09-28 那期发了奖
        self.assertEqual([item["status"] for item in results], ["skipped", "paid"])
        rows = self.conn.execute("SELECT * FROM minigame_2048_periods").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["status"], "paid")
        self.assertEqual(int(rows[1]["participants"]), 3)
        # 1/2/3 名固定奖金；奖池列存实际发放总额
        rewards = {int(row["user_id"]): int(row["amount"])
                   for row in self.conn.execute("SELECT * FROM minigame_2048_rewards").fetchall()}
        self.assertEqual(rewards, {3: 1000, 2: 500, 1: 200})
        self.assertEqual(int(rows[1]["pool"]), 1700)
        ledger = self.conn.execute(
            "SELECT SUM(free_delta) AS total FROM user_currency_transactions").fetchone()["total"]
        self.assertEqual(int(ledger), 1700)

    def test_tied_leaders_split_the_first_prize(self):
        # 三人同分并列第 1（没有人排第 2/3 名）：均分第一名奖金 1000
        for user_id in (2, 3, 4):
            self._record(user_id, 777, 256, "2026-09-25T00:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        rewards = self.conn.execute("SELECT * FROM minigame_2048_rewards").fetchall()
        self.assertEqual(len(rewards), 3)
        self.assertEqual(sum(int(row["amount"]) for row in rewards), 1000)
        self.assertEqual(sorted(int(row["amount"]) for row in rewards), [333, 333, 334])

    def test_two_tied_first_then_third_rank(self):
        # 竞赛排名 1,1,3：并列第 1 均分 1000，第 3 名拿 200，第 2 名奖金无人领
        self._record(2, 777, 256, "2026-09-25T00:00:00Z")
        self._record(3, 777, 256, "2026-09-25T01:00:00Z")
        self._record(4, 500, 256, "2026-09-25T02:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        rewards = {int(row["user_id"]): int(row["amount"])
                   for row in self.conn.execute("SELECT * FROM minigame_2048_rewards").fetchall()}
        self.assertEqual(rewards, {2: 500, 3: 500, 4: 200})

    def test_settlement_is_idempotent_and_late_uploads_do_not_rewrite_it(self):
        for user_id in (1, 2, 3):
            self._record(user_id, 1000 * user_id, 256 * user_id, "2026-09-25T00:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        snapshot = self.conn.execute("SELECT * FROM minigame_2048_periods").fetchone()
        balances = {row["id"]: int(row["thorn_dew_free"])
                    for row in self.conn.execute("SELECT * FROM users").fetchall()}
        second = svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        self.assertEqual(second[0]["credited"], 0)
        self._record(4, 999999, 8192, "2026-09-29T00:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        after = self.conn.execute("SELECT * FROM minigame_2048_periods").fetchone()
        self.assertEqual(after["winners_json"], snapshot["winners_json"])
        self.assertEqual(int(after["participants"]), int(snapshot["participants"]))
        self.assertEqual({row["id"]: int(row["thorn_dew_free"])
                          for row in self.conn.execute("SELECT * FROM users").fetchall()},
                         balances)

    def test_finalized_periods_skip_leaderboard_recomputation(self):
        """补做扫描只读终结状态，不为 paid/skipped 旧奖期重扫成绩表。"""
        from unittest.mock import patch

        now = "2026-10-01T00:00:00+08:00"
        for index, cutoff in enumerate(svc.week_cutoffs(now)):
            status = "paid" if index % 2 == 0 else "skipped"
            self.conn.execute(
                """INSERT INTO minigame_2048_periods
                   (period_key, cutoff_at, participants, pool, winners_json, amounts_json,
                    status, reason, created_at, completed_at)
                   VALUES (?, ?, 7, 0, '[]', '{}', ?, '', ?, ?)""",
                (svc.period_key_for(cutoff), svc.now_iso(cutoff), status,
                 svc.now_iso(cutoff), svc.now_iso(cutoff)),
            )
        self.conn.commit()
        with patch.object(
            svc,
            "leaderboard",
            side_effect=AssertionError("finalized period recomputed its leaderboard"),
        ):
            results = svc.settle_due(self.conn, now=now)
        self.assertEqual([item["status"] for item in results], ["paid", "skipped"])
        self.assertEqual([item["participants"] for item in results], [7, 7])
        self.assertEqual([item["credited"] for item in results], [0, 0])

    def test_two_accounts_are_not_enough(self):
        for user_id in (1, 2):
            self._record(user_id, 500, 256, "2026-09-25T00:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        period = self.conn.execute(
            "SELECT * FROM minigame_2048_periods ORDER BY cutoff_at DESC LIMIT 1").fetchone()
        self.assertEqual(period["status"], "skipped")
        self.assertIn("不足", period["reason"] or "")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) AS n FROM minigame_2048_rewards").fetchone()["n"], 0)

    def test_old_verified_scores_can_win_again_next_week(self):
        for user_id in (1, 2, 3):
            self._record(user_id, 100 * user_id, 128 * user_id, "2026-09-25T00:00:00Z")
        svc.settle_due(self.conn, now="2026-10-01T00:00:00+08:00")
        results = svc.settle_due(self.conn, now="2026-10-06T00:00:00+08:00")
        periods = self.conn.execute("SELECT * FROM minigame_2048_periods ORDER BY cutoff_at").fetchall()
        # 09-21 skipped、09-28 paid、10-05 paid（同一批旧成绩仍在 14 天窗口内）
        self.assertEqual([row["period_key"] for row in periods],
                         ["2048-2026-09-21", "2048-2026-09-28", "2048-2026-10-05"])
        self.assertEqual([row["status"] for row in periods], ["skipped", "paid", "paid"])
        self.assertEqual(results[-1]["status"], "paid")


class RulesUpgradeTests(unittest.TestCase):
    """规则升级（v1 的 4×4 → v2 的 5×5 + 合并失败）：旧局作废、自动开新局，不删数据。"""

    def setUp(self):
        self.conn = make_conn()
        stamp = "2026-09-19T00:00:00Z"
        legacy_cells = [0] * 16
        legacy_cells[0] = 2
        legacy_cells[6] = 2
        self.conn.execute(
            "INSERT INTO minigame_2048_games"
            " (user_id, game_uid, seed, rules_version, save_version, ops, op_index,"
            "  checkpoint_index, checkpoint_cells, checkpoint_score, checkpoint_rng_state,"
            "  score, max_tile, status, reached_2048, continued, source, created_at, updated_at)"
            " VALUES (1, 'legacy-1', 12345, 1, 1, '', 0, 0, ?, 0, 12345, 0, 2,"
            "         'active', 0, 0, 'online', ?, ?)",
            (json.dumps(legacy_cells), stamp, stamp),
        )
        self.conn.commit()

    def test_load_state_archives_old_game_and_starts_a_new_one(self):
        state = svc.load_state(self.conn, 1)
        self.assertTrue(state["rules_upgraded"])
        self.assertEqual(state["rules"]["rules_version"], g.RULES_VERSION)
        self.assertEqual(int(state["game"]["rules_version"]), g.RULES_VERSION)
        self.assertEqual(len(state["board"]["cells"]), g.CELL_COUNT)
        legacy = self.conn.execute(
            "SELECT * FROM minigame_2048_games WHERE game_uid = 'legacy-1'").fetchone()
        self.assertEqual(legacy["status"], "closed")          # 不删，只关闭
        self.assertEqual(legacy["rules_version"], 1)          # 仍记着自己的规则版本
        audit = self.conn.execute(
            "SELECT * FROM minigame_2048_audit WHERE kind = 'rules_upgraded'").fetchone()
        self.assertIsNotNone(audit)
        active = self.conn.execute(
            "SELECT COUNT(*) AS n FROM minigame_2048_games WHERE status = 'active'").fetchone()
        self.assertEqual(active["n"], 1)

    def test_second_load_is_not_flagged_again(self):
        svc.load_state(self.conn, 1)
        again = svc.load_state(self.conn, 1)
        self.assertFalse(again["rules_upgraded"])

    def test_sync_from_old_rules_game_reports_upgrade(self):
        result = svc.sync_progress(self.conn, 1, "legacy-1", 0, "")
        self.assertEqual(result["status"], "stale_game")
        self.assertTrue(result["rules_upgraded"])
        state = svc.load_state(self.conn, 1)
        self.assertEqual(len(state["board"]["cells"]), g.CELL_COUNT)
        self.assertFalse(state["rules_upgraded"])

    def test_restart_with_the_same_seed_still_gets_a_fresh_game(self):
        # 曾经的 bug：同一种子重开会撞 game_uid 的唯一约束，restart 直接 500。
        first = svc.create_game(self.conn, 1, seed=424242)
        second = svc.create_game(self.conn, 1, seed=424242)
        self.assertNotEqual(first["game"]["game_uid"], second["game"]["game_uid"])
        self.assertEqual(int(second["game"]["rules_version"]), g.RULES_VERSION)
        self.assertEqual(second["game"]["seed"], first["game"]["seed"])


if __name__ == "__main__":
    unittest.main()
