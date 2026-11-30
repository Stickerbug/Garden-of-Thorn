"""Staff-only co-op engine demo HTTP views.

Registered at their original host slots; every host dependency is resolved through a
late-bound port at its original use site.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify, render_template, request


@dataclass(frozen=True)
class CoopDemoHttpPorts:
    """Resolve each live host dependency only at its original use site."""

    COOP_DEMO_LOCK: Callable[[], Any]
    COOP_DEMO_ROOMS: Callable[[], Any]
    COOP_DEMO_RUNS: Callable[[], Any]
    COOP_DEMO_USER_ROOM: Callable[[], Any]
    STORY_CONTENT_VERSION: Callable[[], Any]
    coop_demo_allowed: Callable[..., Any]
    coop_demo_event_lines: Callable[..., Any]
    coop_demo_seat_skins: Callable[..., Any]
    coop_demo_session_user: Callable[..., Any]
    coop_demo_snapshot: Callable[..., Any]
    json_error: Callable[..., Any]


def install_coop_demo_api(app: Flask, *, ports: CoopDemoHttpPorts) -> None:
    """Register the staff-only co-op demo views in their original order."""

    @app.route('/api/coop-demo/run', methods=['GET'])
    def coop_demo_run_get():
        """合作演示：以单人 run API 的契约返回双席旅程（viewer 席位视角）。"""
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        from gtn.rules.story_engine import _mount_seat, _refresh_combat_projections
        entry = ports.COOP_DEMO_RUNS().get(int(user['id']))
        if not entry:
            return jsonify({'success': True, 'run': None,
                            'progress': {}, 'discoveries': [], 'new_discoveries': []})
        try:
            seat = int(request.args.get('seat') or 0)
        except (TypeError, ValueError):
            seat = 0
        seat = max(0, min(seat, len(entry['state'].get('players') or [{}]) - 1))
        from gtn.rules.story_coop_engine import (
            coop_coord_summary, mount_coop_reward_view, mount_coop_room_view,
            mount_coop_deck_ops_view,
        )
        # 联机房间成员：读写共享对局，席位以房间分配为准。
        room_code = ports.COOP_DEMO_USER_ROOM().get(int(user['id']))
        invite_code = None
        if room_code and room_code in ports.COOP_DEMO_ROOMS():
            room = ports.COOP_DEMO_ROOMS()[room_code]
            member_seat = room['members'].get(int(user['id']))
            if member_seat is not None:
                entry = room
                seat = member_seat
                invite_code = room_code
        _mount_seat(entry['state'], seat)
        # 各席账号皮肤（队友克隆体渲染用）
        ports.coop_demo_seat_skins(entry, user['id'])
        # 奖励协调期间给观看席投影本席待选奖励（否则 state['reward'] 为空，
        # 前端只能看到"跳过"，另一席无法选择）。
        mount_coop_reward_view(entry['state'], seat)
        mount_coop_room_view(entry['state'], seat)
        # 待选牌操作窗口只投影本席（裂解/升级/删除等不串到队友）
        mount_coop_deck_ops_view(entry['state'], seat)
        # 可玩牌/伤害预测按"当前挂载席的手牌"计算（共享键）：读视角必须为观看席
        # 重算，否则拿到的是队友动作时刷新的列表，本席部分手牌会被误禁用。
        # _refresh_combat_projections 已实证不消耗 RNG，读路径重算安全。
        if entry['state'].get('phase') == 'combat':
            _refresh_combat_projections(entry['state'])
        return jsonify({
            'success': True,
            'run': {
                'id': 'coop-demo',
                'state': entry['state'],
                'state_version': entry['version'],
                'content_version': ports.STORY_CONTENT_VERSION(),
                'status': 'active',
                'compatible': True,
                'expected_content_version': ports.STORY_CONTENT_VERSION(),
                'coop_coord': coop_coord_summary(entry['state']),
                # 房间成员有权知道邀请码：前端 location.href 跳页后 window 变量不存活，
                # 必须由服务端随 run 下发才能稳定展示。
                'invite_code': invite_code,
            },
            'progress': {}, 'discoveries': [], 'new_discoveries': [],
        })

    @app.route('/api/coop-demo/action', methods=['POST'])
    def coop_demo_story_action():
        """合作演示：接受单人模式同款 action 请求（viewer 席位结算；end_turn 后
    演示模式下其余席位自动就绪，驱动敌方回合立即结算）。"""
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        with ports.COOP_DEMO_LOCK():
            entry = ports.COOP_DEMO_RUNS().get(int(user['id']))
            room_code = ports.COOP_DEMO_USER_ROOM().get(int(user['id']))
            if room_code and room_code in ports.COOP_DEMO_ROOMS():
                room = ports.COOP_DEMO_ROOMS()[room_code]
                member_seat = room['members'].get(int(user['id']))
                if member_seat is not None:
                    entry = room
            if not entry:
                return ports.json_error('尚未开始战斗，请先打开演示入口', 400)
            from gtn.rules.story_engine import StoryActionError, _mount_seat
            from gtn.rules.story_coop_engine import apply_coop_action
            data = request.get_json(silent=True) or {}
            action_type = str(data.get('action_type') or '').strip().lower()
            state = entry['state']
            if room_code and room_code in ports.COOP_DEMO_ROOMS():
                member_seat = ports.COOP_DEMO_ROOMS()[room_code]['members'].get(int(user['id']))
                seat = member_seat if member_seat is not None else 0
            else:
                try:
                    seat = int(data.get('demo_seat') or 0)
                except (TypeError, ValueError):
                    seat = 0
                seat = max(0, min(seat, len(state.get('players') or [{}]) - 1))
            entry['active_seat'] = seat
            _mount_seat(state, seat)
            # 每局随机种子（2026-10-18）：旧对局无 seed 字段时回退演示通道名。
            run_seed = str(entry.get('seed') or 'coop-demo')
            try:
                state, events = apply_coop_action(
                    state, seat, action_type, data.get('payload') or {}, run_seed)
            except StoryActionError as exc:
                _mount_seat(state, seat)
                return ports.json_error(exc.message, 400, code=exc.code)
            entry['state'] = state
            entry['version'] = int(entry.get('version') or 0) + 1
            _mount_seat(state, seat)
            # 行动者自己可能还有多项奖励未领完（金币+卡牌等），响应同样投影本席余下奖励。
            from gtn.rules.story_coop_engine import (
                coop_coord_summary, mount_coop_reward_view, mount_coop_room_view,
            )
            mount_coop_reward_view(state, seat)
            mount_coop_room_view(state, seat)
            # 待选牌操作窗口只投影本席
            from gtn.rules.story_coop_engine import mount_coop_deck_ops_view
            mount_coop_deck_ops_view(state, seat)
            # 各席账号皮肤（队友克隆体渲染用；entry 可能是房间 dict）
            ports.coop_demo_seat_skins(entry, user['id'])
            # 动作链路末尾（如敌方回合+新一轮开始）挂载的可能是另一席：为行动者
            # 重算可玩牌/伤害预测，保证响应里的列表对应本席手牌。
            if state.get('phase') == 'combat':
                from gtn.rules.story_engine import _refresh_combat_projections
                _refresh_combat_projections(state)
            return jsonify({
                'success': True,
                'duplicate': False,
                'run': {
                    'id': 'coop-demo',
                    'state': state,
                    'state_version': entry['version'],
                    'content_version': state.get('content_version'),
                    'status': 'active',
                    'compatible': True,
                    'expected_content_version': state.get('content_version'),
                    'coop_coord': coop_coord_summary(state),
                },
                'events': events,
                'progress': {}, 'new_discoveries': [],
            })

    @app.route('/coop-demo')
    def coop_demo_page():
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        return render_template('coop_demo.html')

    @app.route('/api/coop-demo/host', methods=['POST'])
    def coop_demo_host():
        """创建联机对局：房主=席0，返回邀请码。与单人一致从区域/难度/模式选择
    开始（phase=journey_setup），种子每局随机（地图与随机流不再固定）。"""
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        import copy as _copy
        import secrets as _secrets
        from gtn.rules import story_mode as _sm
        seed = f'coop-{_secrets.token_hex(6)}'
        state = _sm.build_initial_story_state(seed, 'common_flower')
        state['players'] = [_copy.deepcopy(state['player']), _copy.deepcopy(state['player'])]
        state['coord'] = {}
        code = ''.join(_secrets.choice('ABCDEFGHJKMNPQRSTUVWXYZ23456789') for _ in range(6))
        with ports.COOP_DEMO_LOCK():
            ports.COOP_DEMO_ROOMS()[code] = {
                'state': state, 'version': 1, 'members': {int(user['id']): 0}, 'seed': seed,
            }
            ports.COOP_DEMO_USER_ROOM()[int(user['id'])] = code
            # 房主同时拥有单人演示入口（兼容原 ?coopdemo 通道）。
            ports.COOP_DEMO_RUNS()[int(user['id'])] = {
                'state': state, 'active_seat': 0, 'version': 1, 'seed': seed,
            }
        return jsonify({'success': True, 'invite_code': code, 'seat': 0})

    @app.route('/api/coop-demo/join', methods=['POST'])
    def coop_demo_join():
        """凭邀请码加入：加入者=席1（席位已满则拒绝）。"""
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        payload = request.get_json(silent=True) or {}
        code = str(payload.get('invite_code') or '').strip().upper()
        with ports.COOP_DEMO_LOCK():
            room = ports.COOP_DEMO_ROOMS().get(code)
            if not room:
                return ports.json_error('邀请码无效或对局已结束', 404)
            if int(user['id']) in room['members']:
                seat = room['members'][int(user['id'])]
            else:
                taken = set(room['members'].values())
                free = [seat for seat in (0, 1) if seat not in taken]
                if not free:
                    return ports.json_error('该对局已满员（2席）', 409)
                seat = free[0]
                room['members'][int(user['id'])] = seat
            ports.COOP_DEMO_USER_ROOM()[int(user['id'])] = code
            ports.COOP_DEMO_RUNS()[int(user['id'])] = {
                'state': room['state'], 'active_seat': seat, 'version': room['version'],
            }
        return jsonify({'success': True, 'invite_code': code, 'seat': seat})

    @app.route('/api/coop-demo/leave', methods=['POST'])
    def coop_demo_leave():
        """退出联机对局（不清对局，其他成员可继续）。"""
        user = ports.coop_demo_session_user()
        if not user:
            return ports.json_error('未登录', 403)
        with ports.COOP_DEMO_LOCK():
            code = ports.COOP_DEMO_USER_ROOM().pop(int(user['id']), None)
            if code and code in ports.COOP_DEMO_ROOMS():
                ports.COOP_DEMO_ROOMS()[code]['members'].pop(int(user['id']), None)
            ports.COOP_DEMO_RUNS().pop(int(user['id']), None)
        return jsonify({'success': True})

    @app.route('/api/coop-demo/start', methods=['POST'])
    def coop_demo_start():
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        import copy as _copy
        import secrets as _secrets
        from gtn.rules import story_mode as _sm
        # 与单人一致从难度选择开始，种子每局随机。
        seed = f'coop-{_secrets.token_hex(6)}'
        state = _sm.build_initial_story_state(seed, 'common_flower')
        state['players'] = [_copy.deepcopy(state['player']), _copy.deepcopy(state['player'])]
        state['coord'] = {}
        events = [{'type': 'combat_start', 'enemy_ids': []}]
        with ports.COOP_DEMO_LOCK():
            ports.COOP_DEMO_RUNS()[int(user['id'])] = {
                'state': state, 'active_seat': 0, 'version': 1, 'seed': seed,
            }
        return jsonify({'success': True, 'snapshot': ports.coop_demo_snapshot(user['id']),
                        'events': ports.coop_demo_event_lines(events)})

    @app.route('/api/coop-demo/action', methods=['POST'])
    def coop_demo_action():
        user = ports.coop_demo_session_user()
        if not user or not ports.coop_demo_allowed(user.get('id')):
            return ports.json_error('仅工作人员可见的引擎演示', 403)
        payload = request.get_json(silent=True) or {}
        atype = str(payload.get('type') or '')
        with ports.COOP_DEMO_LOCK():
            entry = ports.COOP_DEMO_RUNS().get(int(user['id']))
            if not entry:
                return ports.json_error('尚未开始战斗', 400)
            from gtn.rules.story_engine import StoryActionError, _mount_seat, apply_story_action
            state = entry['state']
            active = entry['active_seat']
            _mount_seat(state, active)
            combat = state.get('combat') or {}
            try:
                if atype == 'switch':
                    entry['active_seat'] = 1 - active
                    events = []
                elif state.get('phase') != 'combat':
                    return ports.json_error('战斗已结束，请开新的一局', 400)
                elif atype == 'play_card':
                    state, events = apply_story_action(state, 'play_card', {
                        'card_instance_id': payload.get('card_instance_id'),
                        'target_id': (combat.get('enemies') or [{}])[0].get('id'),
                    }, 'coop-demo')
                elif atype == 'end_turn':
                    state, events = apply_story_action(state, 'end_turn', {}, 'coop-demo')
                elif atype == 'cancel_ready':
                    state, events = apply_story_action(state, 'end_turn', {'cancel_ready': True}, 'coop-demo')
                else:
                    return ports.json_error('未知操作', 400)
            except StoryActionError as exc:
                return jsonify({'success': False, 'error': str(exc)})
            entry['state'] = state
        return jsonify({'success': True, 'snapshot': ports.coop_demo_snapshot(user['id']),
                        'events': ports.coop_demo_event_lines(events)})

