"""Preview card play and responses by running the live rules on isolated state."""

from __future__ import annotations

import copy
import json
from contextvars import ContextVar
from collections.abc import Iterable
from typing import Any, TYPE_CHECKING

from cards import CardInstance
from gtn.rules.card_state_copy import copy_prediction_engine

if TYPE_CHECKING:
    from game_engine import GameEngine


_OWNED_PLAY_PREDICTION = ContextVar('owned_play_prediction', default=None)


def drive_pending_prediction(engine: GameEngine, player_id: int, max_steps: int = 40) -> None:
    """把模拟中的暂停点全部按预测口径推进到底。

    choice → 默认选择（AI 同款）；response → 无人反制（基线）；
    request_ui → 取消（可选效果默认不触发）。"""
    for _ in range(max_steps):
        if getattr(engine, 'game_over', False):
            return
        pending = getattr(engine, 'pending_response', None)
        if isinstance(pending, dict):
            if pending.get('forced_wait'):
                try:
                    engine.resolve_forced_response()
                except Exception:
                    engine.pending_response = None
                continue
            actor = int(pending.get('player_id', -1))
            for rid in range(len(engine.players)):
                if not isinstance(getattr(engine, 'pending_response', None), dict):
                    break
                if rid == actor or engine.players[rid].health <= 0:
                    continue
                try:
                    engine.handle_response(rid, None)
                except Exception:
                    pass
            if isinstance(getattr(engine, 'pending_response', None), dict):
                engine.pending_response = None
            continue
        pending_choice = getattr(engine, 'pending_choice', None)
        if isinstance(pending_choice, dict):
            try:
                chooser = int(pending_choice.get('player_id', player_id))
            except Exception:
                chooser = player_id
            resolved = False
            try:
                generated = engine._default_choice_for_pending(pending_choice)
                if isinstance(generated, dict):
                    result = engine.resolve_choice(chooser, generated)
                    resolved = bool(isinstance(result, dict) and result.get('success'))
            except Exception:
                resolved = False
            if not resolved:
                try:
                    engine.resolve_choice(chooser, {'cancel': True})
                except Exception:
                    engine.pending_choice = None
            continue
        pending_ui = getattr(engine, 'pending_v2_ui', None)
        if isinstance(pending_ui, dict):
            try:
                chooser = int(pending_ui.get('player_id', player_id))
            except Exception:
                chooser = player_id
            request_id = pending_ui.get('request_id')
            try:
                engine.handle_v2_ui_response(chooser, request_id, {'button': 'cancel', 'values': {}})
            except Exception:
                engine.pending_v2_ui = None
            continue
        return


def reads_hidden_filtered_zone(engine: GameEngine, card: CardInstance) -> bool:
    """出牌预测的信息泄露检测（GS-291）。

    带卡牌过滤的 zone_count（如机械导弹数对手手牌里的反制牌）在真实
    引擎模拟里会拿到确切数字，等于把隐藏手牌构成提前泄露给预测方。
    仅匹配「隐藏区 + 有过滤 + 目标可能不是出牌者自己」的计数；普通
    手牌数（无过滤，公开信息）与自己区域的计数不受影响。
    """
    events = getattr(getattr(card, 'card_def', None), 'v2_events', None)
    if not isinstance(events, dict):
        return False

    def walk(node):
        if isinstance(node, dict):
            if (
                str(node.get('op') or '') == 'zone_count'
                and str(node.get('zone') or '') in engine._PREDICTION_HIDDEN_ZONES
                and bool(node.get('filter'))
            ):
                target = node.get('target')
                target_text = target if isinstance(target, str) else json.dumps(target, ensure_ascii=False)
                if target_text.strip().lower() not in engine._PREDICTION_SAFE_ZONE_TARGETS:
                    return True
            return any(walk(value) for value in node.values())
        if isinstance(node, list):
            return any(walk(item) for item in node)
        return False

    return any(walk(event_def) for event_def in events.values())


def simulate_owned_card_play(engine: GameEngine, player_id: int, card_instance_id: int, choice: dict | None) -> dict:
    """Run one preview on a disposable training snapshot owned by the caller."""
    token = _OWNED_PLAY_PREDICTION.set(engine)
    try:
        return engine.simulate_card_play_prediction(player_id, card_instance_id, choice)
    finally:
        _OWNED_PLAY_PREDICTION.reset(token)


def simulate_card_play(
    engine: GameEngine, player_id: int, card_instance_id: int, choice: dict | None,
) -> dict:
    """出牌预测：在副本上把这张手牌真实打出（自动选择/无人反制/可选UI取消）。

    返回 {'ok', 'def_id', 'target_player_id', 'players': {pid: {...}}, ...}，
    与客户端预测行展示的口径一致。"""
    result = {
        'ok': False,
        'player_id': int(player_id),
        'card_instance_id': int(card_instance_id),
        'def_id': '',
        'target_player_id': None,
        'players': {},
        'error': '',
    }
    sim = None
    try:
        player_id = int(player_id)
        card_instance_id = int(card_instance_id)
        if not (0 <= player_id < len(engine.players)):
            result['error'] = 'invalid-player'
            return result
        card = engine.players[player_id].find_hand_card(card_instance_id)
        if card is None:
            result['error'] = 'card-not-in-hand'
            return result
        # GS-291：效果读取他人手牌的「带过滤计数」（如机械导弹按对手
        # 反制牌数量加伤）时，真实模拟会把隐藏信息提前写进预测值，
        # 悬停即可免费探出对手手牌构成——这类卡不提供出牌预测。
        if engine._prediction_reads_hidden_filtered_zone(player_id, card):
            result['error'] = 'hidden-info'
            return result
        result['def_id'] = str(getattr(card, 'def_id', '') or '')
        if _OWNED_PLAY_PREDICTION.get() is engine:
            _OWNED_PLAY_PREDICTION.set(None)
            sim = engine
        else:
            sim = copy_prediction_engine(engine)
        # 预测基线：丢弃未决交互。真实局里 pending_response（等待反制的
        # 那张牌）会在模拟的 drive 阶段被消化，其效果日志与扣费混入
        # 「这张悬停牌」的预测（串显）；预测只展示本牌效果，直接清掉。
        for pending_attr in ('pending_response', 'pending_choice', 'pending_v2_ui'):
            if getattr(sim, pending_attr, None) is not None:
                setattr(sim, pending_attr, None)
        before = sim._prediction_outcome_snapshot()
        names = sim._prediction_name_map()
        # 卡费补回口径：只补这张牌本身的 cost+extra（play_card 同式计算），
        # 效果性资源变化（吸魔/回费等）是引擎真值照常进入 diff
        sim_card = sim.players[player_id].find_hand_card(card_instance_id)
        paid_e = max(0, int(getattr(sim_card, 'cost_e', 0) or 0)
                     + int(sim._get_extra_e_for_card(player_id, sim_card) or 0))
        paid_m = max(0, int(getattr(sim_card, 'cost_m', 0) or 0))
        spent = {player_id: {'elixir': paid_e, 'magic': paid_m}}
        sim._auto_resolve_choices_for = player_id
        sim._allow_out_of_turn_auto_play_for = player_id
        log_start = len(sim.log)
        play_choice = dict(choice or {}) if isinstance(choice, dict) else {}
        target_id = -1
        for key in ('target_player_id', 'target_player', 'target_id'):
            try:
                raw = int(play_choice.get(key, -1))
            except Exception:
                raw = -1
            if raw >= 0:
                target_id = raw
                break
        if target_id < 0:
            target_id = sim._default_auto_target_choice(player_id, allow_self=False)
        if 0 <= target_id < len(sim.players):
            play_choice.setdefault('target_player_id', target_id)
            play_choice.setdefault('target_player', target_id)
            play_choice.setdefault('target_id', target_id)
            result['target_player_id'] = int(target_id)
        try:
            import inspect
            accepts_target = 'target_player_id' in inspect.signature(type(sim).play_card).parameters
        except Exception:
            accepts_target = False
        try:
            if accepts_target:
                play_result = sim.play_card(player_id, card_instance_id, target_player_id=target_id, choice=play_choice)
            else:
                play_result = sim.play_card(player_id, card_instance_id, play_choice)
        except Exception:
            play_result = {'success': False}
        played_ok = bool(isinstance(play_result, dict) and play_result.get('success'))
        result['played'] = played_ok
        sim._prediction_drive_pending(player_id)
        # 费用补回只在真的打出并结算时生效：打出失败时费用根本没扣，
        # 照样补回会把「没发生的支付」显示成「对自己获得 X 资源」。
        result.update(sim._prediction_extract_outcome(
            log_start, before, names, spent if played_ok else None,
        ))
        result['ok'] = True
        return result
    except Exception:
        result['error'] = 'simulate-failed'
        return result
    finally:
        engine._release_prediction_copy_callbacks(sim)


def _response_prediction_target_id(engine: GameEngine, responder_id: int) -> int:
    pending = engine.pending_response or {}
    target_id = pending.get('target_player_id')
    try:
        target_id = int(target_id)
    except Exception:
        target_id = responder_id
    if not (0 <= target_id < len(engine.players)):
        target_id = responder_id
    if not (0 <= target_id < len(engine.players)):
        target_id = 0
    return target_id


def _restrict_response_to_seat(pending: Any, responder_id: int, *, passing: bool) -> None:
    if not isinstance(pending, dict):
        return
    # A prediction answers one seat's window. Preserve the existing pass path
    # that offers only this seat's counters when confirming an unopposed play.
    if passing:
        entries = pending.get('counter_cards') or []
        if any(isinstance(entry, dict) and 'responder_id' in entry for entry in entries):
            pending['counter_cards'] = [
                entry for entry in entries
                if isinstance(entry, dict) and str(entry.get('responder_id')) == str(responder_id)
            ]

    explicit_responders = {
        int(item) for item in pending.get('responder_ids') or []
        if isinstance(item, int) or str(item).lstrip('-').isdigit()
    }
    if explicit_responders:
        seat = int(responder_id)
        pending['responder_ids'] = [seat] if seat in explicit_responders else []


def simulate_pending_response_damage(
    engine: GameEngine, responder_id: int, card_instance_id: int | None, *, include_outcome: bool,
) -> dict:
    if engine.pending_response is None:
        return {'total': 0, 'parts': [], 'display': ''}
    target_id = _response_prediction_target_id(engine, responder_id)
    sim = None
    try:
        sim = copy_prediction_engine(engine)
        sim_target_id = _response_prediction_target_id(sim, responder_id)
        before_health = int(getattr(sim.players[sim_target_id], 'health', 0))
        before_poison = int(getattr(sim.players[sim_target_id], 'poison', 0))
        sim._prediction_capture_target_id = sim_target_id
        sim._prediction_first_attack_damage = 0
        outcome_before = sim._prediction_outcome_snapshot() if include_outcome else None
        outcome_names = sim._prediction_name_map() if include_outcome else None
        log_start = len(sim.log)
        _restrict_response_to_seat(sim.pending_response, responder_id, passing=card_instance_id is None)
        sim.handle_response(responder_id, card_instance_id)
        parts = sim._prediction_damage_parts_from_log(log_start, sim_target_id)
        total = sum(parts)
        first_hit = int(getattr(sim, '_prediction_first_attack_damage', 0) or 0)
        if total <= 0:
            after_health = int(getattr(sim.players[sim_target_id], 'health', before_health))
            total = max(0, before_health - after_health)
            parts = [total] if total > 0 else []
            if first_hit <= 0:
                first_hit = total
        after_poison = int(getattr(sim.players[sim_target_id], 'poison', before_poison))
        result = {
            'target_player_id': target_id,
            'total': int(total),
            'parts': parts,
            'first_hit': int(first_hit),
            'poison': max(0, after_poison - before_poison),
            'display': engine._format_damage_parts(parts) if parts else ('0D' if total == 0 else f'{total}D'),
        }
        if include_outcome:
            sim._prediction_drive_pending(int(responder_id))
            result['outcome'] = sim._prediction_extract_outcome(log_start, outcome_before, outcome_names)
        return result
    except Exception:
        return {'target_player_id': target_id, 'total': 0, 'parts': [], 'display': ''}
    finally:
        engine._release_prediction_copy_callbacks(sim)


def build_response_damage_prediction(
    engine: GameEngine, responder_id: int, counter_cards: Iterable[CardInstance | dict] | None,
) -> dict:
    baseline = engine._simulate_pending_response_damage(responder_id, None, include_outcome=True)
    base_total = int(baseline.get('total') or 0)
    predictions = {}
    for entry in counter_cards or []:
        if isinstance(entry, CardInstance):
            instance_id = entry.instance_id
        elif isinstance(entry, dict):
            instance_id = entry.get('instance_id')
        else:
            instance_id = None
        try:
            instance_id = int(instance_id)
        except Exception:
            continue
        after = engine._simulate_pending_response_damage(responder_id, instance_id)
        after_total = int(after.get('total') or 0)
        reduction = max(0, base_total - after_total)
        predictions[str(instance_id)] = {
            'after': after,
            'reduction': reduction,
            'reduction_display': f'-{engine._format_damage_parts([reduction])}' if reduction > 0 else '',
        }
    return {
        'no_counter': baseline,
        'counters': predictions,
    }


def build_disguised_response_prediction(
    engine: GameEngine, responder_id: int, played_card: dict, counter_cards: Iterable[CardInstance | dict] | None,
) -> dict:
    disguised = engine._sewers_confusion_disguise(responder_id, played_card)
    if not disguised:
        return engine.build_response_damage_prediction(responder_id, counter_cards or [])
    sim = copy_prediction_engine(engine)
    try:
        if isinstance(getattr(sim, 'pending_response', None), dict):
            sim.pending_response = copy.deepcopy(sim.pending_response)
            sim.pending_response['card'] = disguised
            try:
                fake_card = CardInstance.from_dict(disguised)
                sim.pending_response['is_precision'] = 'precision' in sim._effective_card_flags(fake_card)
            except Exception:
                pass
        return sim.build_response_damage_prediction(responder_id, counter_cards or [])
    finally:
        engine._release_prediction_copy_callbacks(sim)


def pending_response_would_be_lethal_for(engine: GameEngine, player_id: int) -> bool:
    pending = engine.pending_response or getattr(engine, '_pending_response_preview', None)
    if pending is None or not (0 <= player_id < len(engine.players)):
        return False
    if int(getattr(engine.players[player_id], 'health', 0) or 0) <= 0:
        return False
    sim = None
    try:
        sim = copy_prediction_engine(engine)
        if sim.pending_response is None:
            preview = getattr(sim, '_pending_response_preview', None)
            if preview is not None:
                sim.pending_response = preview
        if sim.pending_response is None or not (0 <= player_id < len(sim.players)):
            return False
        before = int(getattr(sim.players[player_id], 'health', 0) or 0)
        if before <= 0:
            return False
        # The preview can run before any seat is admitted to the response window.
        sim.pending_response['forced_wait'] = True
        if not sim.resolve_forced_response().get('success'):
            return False
        after = int(getattr(sim.players[player_id], 'health', before) or 0)
        return after <= 0
    except Exception:
        return False
    finally:
        engine._release_prediction_copy_callbacks(sim)
