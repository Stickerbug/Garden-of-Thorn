"""Story action journals, checkpoints, and event presentation."""

import copy
from typing import Any

from gtn.content.story.story_content import (
    STORY_CARDS,
    STORY_STATUSES,
    STORY_TRAITS,
    STORY_TRAIT_VALUE_KEYS,
)
from gtn.rules.story_errors import _fail


_PRESENTATION_EFFECT_KEYS = (
    'shield', 'power', 'temporary_power', 'endurance', 'weak',
    'vulnerable', 'fragile', 'evade', 'poison', 'stun', 'reflection',
    'wither', 'broken', 'rockfall', 'blind', 'entangle',
    'negative_status_immunity', 'evil_eye', 'sturdy', 'shelter',
    'hidden', 'turn_shield', 'charging', 'charged', 'frenzy', 'vampire',
    'proliferation', 'regeneration', 'regenerations', 'bandage', 'miracle',
    'toxic_poison', 'stagnation', 'bleed', 'fire', 'blockade',
    'attack_blocked',
    'overload', 'magic_overload', 'static', 'untargetable',
    'static_hold', 'static_preserve',
    'fragment', 'psionic_connection', 'psionic_sustain', 'psionic_fountain', 'nest_instinct',
    'endurance_shell', 'toxic_conversion', 'bulb', 'hard_shell', 'obstacle',
    'segments', 'magic_shield', 'magic_blessing', 'magic_reflection',
    'magic', 'electric_web', 'super_beam', 'toxic_reflection',
    'reconstruction', 'integration', 'scrap', 'disc', 'toxic_pressure',
    'injured_summon', 'invincible', 'pressure',
)

_ZERO_PRESENTATION_EFFECTS = dict.fromkeys(_PRESENTATION_EFFECT_KEYS, 0)
# The dense effect dictionaries always had these same keys and key-union order.
_PRESENTATION_EFFECT_ORDER = {
    key: position
    for position, key in enumerate(
        _ZERO_PRESENTATION_EFFECTS.keys() | _ZERO_PRESENTATION_EFFECTS.keys()
    )
}


class _PresentationEffects(dict[str, int]):
    """Sparse internal values for an actor, expanded for its first public patch."""

    def __deepcopy__(self, _memo: dict[int, Any]) -> dict[str, int]:
        return _ZERO_PRESENTATION_EFFECTS | self


def _story_presentation_state(state):
    """Return the compact combat state that must track each visual event."""
    combat = state.get('combat')
    if not isinstance(combat, dict):
        return {}
    player = state.get('player') or {}

    def actor_state(actor, include_health=False):
        effects = _PresentationEffects()
        for key, value in actor.items():
            if value and key in _ZERO_PRESENTATION_EFFECTS:
                amount = int(value)
                if amount:
                    effects[key] = amount
        result = {'effects': effects}
        if include_health:
            result['health'] = int(actor.get('health') or 0)
            result['max_health'] = max(1, int(actor.get('max_health') or 1))
        return result

    enemies = {}
    for enemy in combat.get('enemies') or ():
        enemy_id = str(enemy.get('id') or '')
        if enemy_id:
            enemies[enemy_id] = actor_state(enemy, include_health=True)
    return {
        'player': {
            'health': int(player.get('health') or 0),
            'max_health': max(1, int(player.get('max_health') or 1)),
        },
        'combat': {
            'elixir': int(combat.get('elixir') or 0),
            'magic': int(combat.get('magic') or 0),
            **actor_state(combat),
        },
        'enemies': enemies,
    }


def _story_presentation_diff(before, after):
    """Build a small recursive patch; zero values are intentionally retained."""
    if before == after:
        return {}
    if isinstance(before, _PresentationEffects) and isinstance(after, _PresentationEffects):
        return {
            key: after.get(key, 0)
            for key in sorted(before.keys() | after.keys(), key=_PRESENTATION_EFFECT_ORDER.__getitem__)
            if before.get(key, 0) != after.get(key, 0)
        }
    if not isinstance(before, dict) or not isinstance(after, dict):
        return copy.deepcopy(after)
    patch = {}
    for key in before.keys() | after.keys():
        if key not in after:
            patch[key] = None
            continue
        if key not in before:
            patch[key] = copy.deepcopy(after[key])
            continue
        if before[key] == after[key]:
            continue
        if isinstance(before[key], dict) and isinstance(after[key], dict):
            child = _story_presentation_diff(before[key], after[key])
            if child:
                patch[key] = child
        else:
            patch[key] = copy.deepcopy(after[key])
    return patch


# Persisted states use scalar keys and values. In-memory states can also share
# mutable containers across the active player, seats, and generated cards.
_STORY_STATE_ATOMS = frozenset((str, int, float, bool, type(None)))
_DEFAULT_DEEPCOPY = copy.deepcopy
_STORY_STATE_COPY_DISPATCH = {
    kind: copy._deepcopy_dispatch.get(kind)
    for kind in (*_STORY_STATE_ATOMS, dict, list, tuple)
}
_COPYING_TUPLE = object()


class _UnsupportedStoryStateCopy(Exception):
    pass


def _copy_plain_story_value(value: Any, memo: dict[int, Any]) -> Any:
    identity = id(value)
    if identity in memo:
        clone = memo[identity]
        if clone is _COPYING_TUPLE:
            raise _UnsupportedStoryStateCopy
        return clone
    kind = type(value)
    if kind is dict:
        clone = {}
        memo[identity] = clone
        for key, child in value.items():
            if type(key) not in _STORY_STATE_ATOMS:
                raise _UnsupportedStoryStateCopy
            if type(child) not in _STORY_STATE_ATOMS:
                child = _copy_plain_story_value(child, memo)
            clone[key] = child
    elif kind is list:
        clone = value.copy()
        memo[identity] = clone
        for index, child in enumerate(value):
            if type(child) not in _STORY_STATE_ATOMS:
                clone[index] = _copy_plain_story_value(child, memo)
    elif kind is tuple:
        memo[identity] = _COPYING_TUPLE
        items = [
            child if type(child) in _STORY_STATE_ATOMS else _copy_plain_story_value(child, memo)
            for child in value
        ]
        clone = value if all(old is new for old, new in zip(value, items)) else tuple(items)
        memo[identity] = clone
    else:
        raise _UnsupportedStoryStateCopy
    return clone


def _copy_story_state(state: Any) -> Any:
    """Detach story containers while preserving shared player and seat references."""
    if copy.deepcopy is _DEFAULT_DEEPCOPY and all(
        copy._deepcopy_dispatch.get(kind) is copier
        for kind, copier in _STORY_STATE_COPY_DISPATCH.items()
    ):
        try:
            return _copy_plain_story_value(state, {})
        except (_UnsupportedStoryStateCopy, RecursionError):
            pass
    return copy.deepcopy(state)


def _checkpoint_snapshot(state):
    # Exclude earlier checkpoints and events before copying the owned snapshot.
    snapshot = {
        key: [] if key == 'last_events' else value
        for key, value in state.items()
        if key not in ('recovery_checkpoint', 'floor_entry_checkpoint')
    }
    snapshot.setdefault('last_events', [])
    return _copy_story_state(snapshot)


def _capture_recovery_checkpoint(state, kind):
    if state.get('phase') not in ('combat', 'room', 'reward'):
        state.pop('recovery_checkpoint', None)
        return
    state['recovery_checkpoint'] = {
        'version': 1,
        'kind': str(kind or 'node_entry'),
        'node_id': state.get('current_node_id'),
        'state': _checkpoint_snapshot(state),
        '_bank_before_restore': int(state.get('event_bank') or 0),
    }


def _restore_recovery_checkpoint(state, events):
    checkpoint = state.get('recovery_checkpoint')
    snapshot = checkpoint.get('state') if isinstance(checkpoint, dict) else None
    if not isinstance(snapshot, dict):
        _fail('NO_RECOVERY_CHECKPOINT', '当前节点没有可恢复的检查点')
    event_counter = int(state.get('presentation_event_counter') or 0)
    floor_entry_checkpoint = _copy_story_state(state.get('floor_entry_checkpoint'))
    restored = _copy_story_state(snapshot)
    state.clear()
    state.update(restored)
    # 2026-10-16 修复：银行回档刷钱——恢复检查点时银行余额取
    # max(快照值, 当前值)，防止「存款后回档→银行余额回旧值→但金已在身上」
    # 或「取款后回档→银行余额恢复→再取一次」。
    current_bank = int(checkpoint.get('_bank_before_restore') or 0) if isinstance(checkpoint, dict) else 0
    if int(state.get('event_bank') or 0) != current_bank:
        state['event_bank'] = min(
            int(state.get('event_bank') or 0),
            current_bank,
        ) if current_bank >= 0 else 0
    if isinstance(floor_entry_checkpoint, dict):
        state['floor_entry_checkpoint'] = floor_entry_checkpoint
    state['presentation_event_counter'] = max(
        event_counter,
        int(state.get('presentation_event_counter') or 0),
    )
    _capture_recovery_checkpoint(state, checkpoint.get('kind'))
    events.append({
        'type': 'checkpoint_restored',
        'checkpoint_kind': checkpoint.get('kind'),
        'node_id': state.get('current_node_id'),
    })


def _capture_floor_entry_checkpoint(state):
    if state.get('phase') not in ('combat', 'room', 'reward'):
        state.pop('floor_entry_checkpoint', None)
        return
    state['floor_entry_checkpoint'] = {
        'version': 1,
        'node_id': state.get('current_node_id'),
        'state': _checkpoint_snapshot(state),
    }


def _restore_floor_entry_checkpoint(state, events):
    checkpoint = state.get('floor_entry_checkpoint')
    snapshot = checkpoint.get('state') if isinstance(checkpoint, dict) else None
    if not isinstance(snapshot, dict):
        _fail('NO_FLOOR_ENTRY_CHECKPOINT', '当前层没有可重新开始的检查点')
    bank_before = int(checkpoint.get('_bank_before_restore') or 0) if isinstance(checkpoint, dict) else 0
    event_counter = int(state.get('presentation_event_counter') or 0)
    restored = _copy_story_state(snapshot)
    state.clear()
    state.update(restored)
    # 2026-11-08：记录本旅程用过「重新开始本层」，结局文案的神秘人物伤害
    # 与通关结算的 SL 系数保持一致（结算侧仍以数据库动作日志为准）。
    state['sl_used'] = True
    # 2026-10-16 修复：与恢复检查点同口径的银行保护
    if int(state.get('event_bank') or 0) > bank_before:
        state['event_bank'] = bank_before
    state['presentation_event_counter'] = max(
        event_counter,
        int(state.get('presentation_event_counter') or 0),
    )
    _capture_floor_entry_checkpoint(state)
    _capture_recovery_checkpoint(state, f'{state.get("phase")}_entry')
    events.append({
        'type': 'floor_restarted',
        'node_id': state.get('current_node_id'),
    })


def _localized(value, lang='zh'):
    if isinstance(value, dict):
        return value.get(lang) or value.get('en') or value.get('zh') or ''
    return str(value or '')


def _story_term_name(key, lang='zh'):
    key = str(key or '')
    for registry in (STORY_STATUSES, STORY_TRAITS):
        definition = registry.get(key)
        if definition:
            name = _localized(definition.get('name'), lang)
            if name:
                return name
    # Enemy state fields and trait ids are not always identical (for example,
    # ``charging`` is rendered by the ``charging_up`` trait). Resolve those
    # aliases here so intent text never falls back to an internal state key.
    for trait_id, value_key in STORY_TRAIT_VALUE_KEYS.items():
        if value_key != key:
            continue
        definition = STORY_TRAITS.get(trait_id)
        if definition:
            name = _localized(definition.get('name'), lang)
            if name:
                return name
    fallback = {
        'health': {'zh': 'H', 'en': 'H'},
        'magic': {'zh': 'M', 'en': 'M'},
        'power': {'zh': '力量', 'en': 'Power'},
        'temporary_power': {'zh': '暂时力量', 'en': 'Temporary Power'},
        'shield': {'zh': '护盾', 'en': 'Shield'},
    }.get(key)
    if fallback:
        return _localized(fallback, lang)
    return '特殊效果' if lang == 'zh' else key.replace('_', ' ').title()


def _node_lookup(state):
    return {
        node['id']: node
        for floor in state.get('map', {}).get('floors', [])
        for node in floor.get('nodes', [])
    }


def _route_log_entered(state):
    """旅程路线日志（2026-10-14，旅程历史用）：进入节点时记录
    幕/层/类型/敌人/事件等细节，完成时由 _route_log_completed 补卡牌获取。"""
    node_id = str(state.get('current_node_id') or '')
    if not node_id:
        return
    node = _node_lookup(state).get(node_id) or {}
    combat = state.get('combat') if isinstance(state.get('combat'), dict) else None
    room = state.get('room') if isinstance(state.get('room'), dict) else {}
    entry = {
        'stage': int(state.get('stage') or 1),
        'floor': int(node.get('floor') or state.get('current_floor') or 0),
        'type': str(node.get('type') or 'unknown'),
        'node_id': node_id,
        'enemies': (
            [str(enemy.get('def_id') or '') for enemy in combat.get('enemies') or []]
            if combat else []
        ),
        'event_id': str(room.get('event_id') or '') or None,
        'cards_gained': [],
        'completed': False,
    }
    entry['deck_ids'] = sorted(
        str(card.get('instance_id') or '')
        for card in state.get('player', {}).get('deck') or []
    )
    state.setdefault('journey_route', []).append(entry)


def _route_log_completed(state):
    """节点完成：对最后一个未完成条目落账（本节点新增的卡牌奖励）。"""
    route = state.get('journey_route')
    if not isinstance(route, list):
        return
    for entry in reversed(route):
        if isinstance(entry, dict) and not entry.get('completed'):
            before = set(entry.get('deck_ids') or [])
            entry['cards_gained'] = [
                str(card.get('def_id') or '') + ('+' if card.get('upgraded') else '')
                for card in state.get('player', {}).get('deck') or []
                if str(card.get('instance_id') or '') not in before
            ]
            entry.pop('deck_ids', None)
            entry['completed'] = True
            break


def _story_event_target_ids(event, event_type=None):
    targets = event.get('target_ids')
    if isinstance(targets, (list, tuple)):
        return [str(target) for target in targets if target not in (None, '')]
    if event.get('target_id') not in (None, ''):
        return [str(event['target_id'])]
    if event_type is None:
        event_type = str(event.get('type') or '')
    if event_type in (
        'enemy_damage',
        'enemy_heal',
        'enemy_gain',
        'enemy_summoned',
        'enemy_skipped',
        'enemy_consumed',
        'enemy_death_trigger',
        'enemy_withered',
        'enemy_defeated',
    ) and event.get('enemy_id') not in (None, ''):
        return [str(event['enemy_id'])]
    if event_type in (
        'player_damage',
        'heal',
        'shield',
        'elixir',
        'magic',
        'revive',
        'game_over',
        'enemy_card_added',
        'card_created',
        'cards_created',
        'card_gained',
        'card_discarded',
        'card_exiled',
        'equipment_added',
    ):
        return ['player']
    return []


def _story_event_actor_id(event, event_type):
    if event.get('actor_id') not in (None, ''):
        return str(event['actor_id'])
    if event_type in (
        'enemy_action',
        'enemy_gain',
        'enemy_heal',
        'enemy_skipped',
        'enemy_summoned',
        'enemy_consumed',
    ):
        if event.get('enemy_id') not in (None, ''):
            return str(event['enemy_id'])
    if event_type == 'player_damage' and event.get('attacker_id') not in (None, ''):
        return str(event['attacker_id'])
    if event_type in (
        'card_played',
        'enemy_damage',
        'heal',
        'shield',
        'elixir',
        'magic',
        'draw',
        'status',
        'card_created',
        'cards_created',
        'card_gained',
        'card_discarded',
        'card_exiled',
        'equipment_added',
        'reward_claimed',
    ):
        return 'player'
    return None


_EVENT_PRESENTATION_DEFAULTS = {
    'card_played': (('motion', 'card'),),
    'player_damage': (('motion', 'hit'), ('float', 'damage')),
    'enemy_damage': (('motion', 'hit'), ('float', 'damage')),
    'enemy_gain': (('motion', 'gain'), ('float', 'gain')),
    'enemy_heal': (('motion', 'recover'), ('float', 'heal')),
    'enemy_summoned': (('motion', 'summon'),),
    'enemy_withered': (('motion', 'status'), ('float', 'status')),
    'enemy_defeated': (('motion', 'defeat'),),
    'heal': (('motion', 'recover'), ('float', 'heal')),
    'shield': (('motion', 'gain'), ('float', 'shield')),
    'status': (('motion', 'status'), ('float', 'status')),
    'draw': (('motion', 'draw'),),
    'card_created': (('motion', 'insert'),),
    'cards_created': (('motion', 'insert'),),
    'enemy_card_added': (('motion', 'insert'),),
    'card_discarded': (('motion', 'discard'),),
    'card_exiled': (('motion', 'exile'),),
    'equipment_added': (('motion', 'equipment'),),
}


def _story_event_presentation(event, event_type):
    presentation = event.get('presentation')
    result = dict(presentation) if isinstance(presentation, dict) else {}
    if event_type == 'enemy_damage' and bool(event.get('lethal')):
        defaults = (('motion', 'none'), ('float', 'none'))
    else:
        defaults = _EVENT_PRESENTATION_DEFAULTS.get(event_type, ())
    for key, value in defaults:
        result.setdefault(key, value)
    return result


def _extract_deck_log(state, events, combat_scoped=False):
    """建议 #332：从事件流提取卡组变更日志（最近20条）。

    追踪 card_gained / card_removed / card_upgraded / card_created /
    card_modified / card_exiled 六类事件，按发生顺序记录卡名与动作，
    写入 state['player']['deck_log']——客户端在卡组查看器底部渲染。
    combat_scoped=True（#363）：战斗内动作的获取/放逐是战斗机制（虚无放逐、
    魔法球临时入组等），不写入卡组变化日志。
    """
    player = state.get('player')
    if not isinstance(player, dict):
        return
    if combat_scoped:
        return
    log = player.get('deck_log')
    if not isinstance(log, list):
        log = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        et = str(ev.get('type') or '')
        if et == 'card_gained':
            card_id = str(ev.get('card_id') or '')
            name = STORY_CARDS.get(card_id, {}).get('name', {}).get('zh', card_id)
            if ev.get('upgraded'):
                name += '+'
            log.append({'action': 'gain', 'card': name, 'source': str(ev.get('source') or '')})
        elif et == 'card_created':
            card_id = str(ev.get('def_id') or '')
            name = STORY_CARDS.get(card_id, {}).get('name', {}).get('zh', card_id)
            log.append({'action': 'create', 'card': name, 'source': str(ev.get('source') or '')})
        elif et == 'card_removed':
            card_id = str(ev.get('def_id') or '')
            name = STORY_CARDS.get(card_id, {}).get('name', {}).get('zh', card_id)
            log.append({'action': 'remove', 'card': name, 'source': str(ev.get('source') or '')})
        elif et == 'card_upgraded':
            inst_id = ev.get('card_instance_id')
            card = next((c for c in player.get('deck', []) if c.get('instance_id') == inst_id), None)
            if card:
                name = STORY_CARDS.get(card.get('def_id', ''), {}).get('name', {}).get('zh', card.get('def_id', '?'))
                log.append({'action': 'upgrade', 'card': name, 'source': str(ev.get('source') or '')})
        elif et == 'card_modified':
            card_id = str(ev.get('def_id') or '')
            name = STORY_CARDS.get(card_id, {}).get('name', {}).get('zh', card_id)
            log.append({'action': 'modify', 'card': name, 'source': str(ev.get('source') or '')})
        elif et == 'card_exiled':
            card_id = str(ev.get('def_id') or '')
            name = STORY_CARDS.get(card_id, {}).get('name', {}).get('zh', card_id)
            log.append({'action': 'exile', 'card': name, 'source': str(ev.get('source') or '')})
    if log:
        player['deck_log'] = log[-20:]
    elif 'deck_log' not in player:
        player['deck_log'] = []


def _finalize_story_events(state, events):
    counter = int(state.get('presentation_event_counter') or 0)
    finalized = []
    for sequence, source_event in enumerate(events, start=1):
        event = source_event
        event_type = str(event.get('type') or 'event')
        counter += 1
        event.setdefault('event_id', f'story-event-{counter:08d}')
        event.setdefault('sequence', sequence)
        event['kind'] = event_type
        actor_id = _story_event_actor_id(event, event_type)
        event.setdefault('actor_id', actor_id)
        event.setdefault('target_ids', _story_event_target_ids(event, event_type))
        hit_count = max(
            0,
            int(event.get('hit_count') or event.get('hits') or 0),
        )
        event['hit_count'] = hit_count
        event.setdefault('hit_index', 1 if hit_count else 0)
        history = event.get('history')
        if isinstance(history, list) and history:
            if isinstance(history[0], dict):
                event.setdefault('before', history[0].get('before'))
            if isinstance(history[-1], dict):
                event.setdefault('after', history[-1].get('after'))
        if (
            event_type == 'enemy_damage'
            and event.get('before') is not None
            and event.get('after') is not None
            and int(event.get('before') or 0) > 0
            and int(event.get('after') or 0) <= 0
        ):
            event.setdefault('lethal', True)
        event.setdefault('before', None)
        event.setdefault('after', None)
        event.setdefault('amount', None)
        event.setdefault('source_card_instance_id', None)
        event.setdefault('source_definition_id', None)
        event.setdefault('parallel_group', None)
        event['presentation'] = _story_event_presentation(event, event_type)
        finalized.append(event)
    state['presentation_event_counter'] = counter
    return finalized
