# -*- coding: utf-8 -*-
"""2048 路由级权限（用户用例 5）：直达 URL / 接口 / 伪造身份都进不去。"""

from __future__ import annotations

import unittest
from unittest import mock

from gtn.minigames import minigame_2048_service as svc

try:
    import app as gtn
except Exception as exc:  # pragma: no cover - 缺依赖时明确跳过
    gtn = None
    IMPORT_ERROR = str(exc)
else:
    IMPORT_ERROR = ""


@unittest.skipIf(gtn is None, f"无法导入 app（{IMPORT_ERROR}）")
class RouteAccessTests(unittest.TestCase):
    def setUp(self):
        self.client = gtn.app.test_client()
        self.original_db = svc.db_module

    def tearDown(self):
        svc.db_module = self.original_db

    def test_anonymous_page_ok_apis_rejected(self):
        """游客可直接进页面（2026-09-25）；数据接口仍要登录。"""
        self.assertEqual(self.client.get("/minigame/2048").status_code, 200)
        self.assertEqual(self.client.get("/minigame").status_code, 200)
        self.assertEqual(self.client.get("/api/minigame/2048/state").status_code, 401)
        self.assertEqual(self.client.get("/api/minigame/2048/leaderboard").status_code, 401)
        post = self.client.post("/api/minigame/2048/sync", json={"ops": "lurd"})
        self.assertEqual(post.status_code, 401)

    def test_regular_account_can_enter(self):
        """门槛已放开：普通账号直达 URL 也能进（未登录仍然 401）。"""

        with self.client.session_transaction() as session:
            session["user_id"] = 4242
            session["username"] = "regular_player"

        class _Roles:
            def get_user_role_profile(self, identifier):
                return {"role_type": "player"}

        svc.db_module = _Roles()
        self.assertEqual(self.client.get("/minigame").status_code, 200)
        self.assertEqual(self.client.get("/minigame/2048").status_code, 200)
        if not getattr(gtn, "DB_AVAILABLE", False):
            self.skipTest("当前环境没有可用数据库：接口部分跳过")
        # 2026-10-14 门票门：进度接口（sync/restart）要求有效门票会话。
        # 无票 → 403 LEISURE_TICKET_REQUIRED；用票进入后 → 200。
        from gtn.minigames import leisure_ticket
        from db import get_db_connection, utc_now
        with get_db_connection() as conn:
            leisure_ticket._session_table(conn)
            conn.execute("DELETE FROM leisure_play_sessions WHERE user_id = 4242")
            conn.commit()
        restart = self.client.post("/api/minigame/2048/restart", json={})
        self.assertEqual(restart.status_code, 403)
        self.assertEqual((restart.get_json() or {}).get("code"), "LEISURE_TICKET_REQUIRED")
        with get_db_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO leisure_play_sessions "
                "(user_id, started_at, elapsed_seconds, active, updated_at) "
                "VALUES (4242, ?, 0, 1, ?)", (utc_now(), utc_now()))
            conn.commit()
        self.assertEqual(self.client.get("/api/minigame/2048/state").status_code, 200)
        self.assertEqual(
            self.client.post("/api/minigame/2048/restart", json={}).status_code, 200)

    def test_staff_can_use_the_api(self):
        if not getattr(gtn, "DB_AVAILABLE", False):
            self.skipTest("当前环境没有可用数据库")
        with self.client.session_transaction() as session:
            session["user_id"] = 4243
            session["username"] = "probe_staff"

        class _Roles:
            def get_user_role_profile(self, identifier):
                return {"role_type": "staff"}

        svc.db_module = _Roles()
        # 2026-10-14 门票门：进度接口同样要求门票会话（staff 不豁免）。
        from gtn.minigames import leisure_ticket
        from db import get_db_connection, utc_now
        with get_db_connection() as conn:
            leisure_ticket._session_table(conn)
            conn.execute("DELETE FROM leisure_play_sessions WHERE user_id = 4243")
            conn.execute(
                "INSERT INTO leisure_play_sessions "
                "(user_id, started_at, elapsed_seconds, active, updated_at) "
                "VALUES (4243, ?, 0, 1, ?)", (utc_now(), utc_now()))
            conn.commit()
        # 合成大花花 2026-09-23 起对全员开放（_minigame_suika_guard 只剩登录校验）：
        # 普通账号的 hub 里也必须渲染 suika 卡片与入口。
        self.assertEqual(self.client.get("/minigame/2048").status_code, 200)
        hub = self.client.get("/minigame")
        self.assertEqual(hub.status_code, 200)
        hub_html = hub.get_data(as_text=True)
        self.assertIn("Craft Eternal", hub_html)
        self.assertIn("合成大花花", hub_html)
        self.assertIn("/minigame/suika", hub_html)
        self.assertNotIn("制作中", hub_html)
        state = self.client.get("/api/minigame/2048/state")
        self.assertEqual(state.status_code, 200)
        payload = state.get_json()
        self.assertEqual(len(payload["rules"]["rarity_table"]), 17)
        submission = {"game_uid": payload["game"]["game_uid"], "from_index": 0, "ops": "lurd"}
        first = gtn.eventlet.spawn(self.client.post, "/api/minigame/2048/sync", json=submission)
        second = gtn.eventlet.spawn(self.client.post, "/api/minigame/2048/sync", json=submission)
        results = [first.wait(), second.wait()]
        for response in results:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["status"], "ok")
        self.assertEqual(sorted(response.get_json()["applied"] for response in results), [0, 4])

    def test_lobby_entry_button_renders_for_any_logged_in_account(self):
        """大厅里的「休闲花园」入口：只看功能开关渲染（2026-09-26 起含未登录，
        修复部分设备自动登录建立会话晚于首屏渲染导致「刷新才有入口」）。"""

        class _Roles:
            @staticmethod
            def get_user_role_profile(identifier):
                return {"role_type": "staff" if str(identifier) == "entry_staff" else "player"}

        svc.db_module = _Roles()
        html = self.client.get("/").data.decode("utf-8", "replace")
        self.assertIn("btn-minigame-2048", html)             # 未登录也渲染（游客可进休闲花园）
        with self.client.session_transaction() as session:
            session["user_id"] = 9001
            session["username"] = "entry_player"
        html = self.client.get("/").data.decode("utf-8", "replace")
        self.assertIn("btn-minigame-2048", html)             # 普通玩家也能看到
        with self.client.session_transaction() as session:
            session["user_id"] = 9002
            session["username"] = "entry_staff"
        html = self.client.get("/").data.decode("utf-8", "replace")
        self.assertIn("btn-minigame-2048", html)


if __name__ == "__main__":
    unittest.main()
