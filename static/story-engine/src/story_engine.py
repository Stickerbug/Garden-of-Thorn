"""Server-authoritative story-mode state machine."""

import copy
import hashlib
import math
import random
from contextlib import contextmanager, nullcontext

from story_content import (
    STORY_BLESSINGS,
    STORY_BIOMES,
    STORY_BOSS_RELIC_IDS,
    STORY_CARD_IMAGE_URLS,
    STORY_CARDS,
    STORY_EASY_RELIC_IDS,
    STORY_ENCOUNTERS,
    STORY_ENEMIES,
    STORY_ENCHANTMENT_BOOKS,
    STORY_EVENTS,
    STORY_PLAYER_ATTACK_EFFECT_TYPES,
    STORY_RELICS,
    STORY_RULES,
    STORY_SINGLE_LAYER_RELIC_IDS,
    STORY_STATUSES,
    STORY_SUMMONS,
    STORY_TRAITS,
    STORY_TRAIT_VALUE_KEYS,
    story_combat_starting_magic,
    story_reward_card_ids,
    story_shop_card_ids,
)
import story_events_12 as events12


_NEGATIVE_STATUSES = frozenset({
    'attack_blocked', 'blind', 'bleed', 'blockade', 'broken', 'entangle',
    'fire', 'fragile', 'poison', 'stagnation', 'stun', 'toxic_poison',
    'vulnerable', 'weak',
})
# GS-277：眩晕补入负面向表——敌人施加的眩晕此前不在表内，药丸拦不住，
# 实战观感是"什么都不免疫"（其余敌人负面 12 种本就能拦，单测验证）

# The story workbook defines these as start-of-turn decay. Keep the smaller
# end-of-turn list explicit so unrelated statuses never decay by default.
_TURN_START_DECAY_STATUSES = ('weak', 'vulnerable', 'fragile')
_TURN_END_DECAY_STATUSES = ('attack_blocked',)

# 反馈 #116：保护附魔书给的「坚毅」要覆盖所有护盾类效果——蜂蜡
# （shield_with_power）与冰（decaying_shield）都是护盾效果，之前只有 shield 吃加成。
_STORY_SHIELD_EFFECT_TYPES = frozenset({
    'shield', 'decaying_shield', 'shield_with_power',
})

# 开发表格14《爬塔怪物设计》R64：灵能绑定改写为「最大生命值减半、生命值不会低于1，
# 若是生命值=2则眩晕1回合并失去所有力量」。落地取上界语义：伤害把生命值打进
# ≤2 的临界区就触发（这样「不会低于1」的保底才有实际触发点），且只眩晕 1 回合。
_PSIONIC_SUSTAIN_TRIGGER_HEALTH = 2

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


# ---------------------------------------------------------------- 多席位（双人合作，2026-10-11）
# combat 中的共享治理键：回合/敌人/投影等。其余键（资源、状态、牌堆、装备、
# 轨道、召唤物、各类标记）全部属于"当前挂载席位"，挂载切换时随席位走。
# 新增战斗内玩家侧键不需要登记——反着来：新增共享治理键才需要加到这里。
SHARED_COMBAT_KEYS = frozenset({
    'round', 'turn', 'turn_kind', 'reward_room_type', 'enemies',
    'next_battle_reward_multiplier',
    'damage_predictions', 'playable_card_ids',
    'ready_seats',
})

_SEAT_META_KEYS = frozenset({'seat_states', 'mounted_seat'})


def _seat_players(state):
    """席位化后的玩家列表；v9 存量惰性迁移为单席。"""
    players = state.get('players')
    if isinstance(players, list) and players:
        return players
    player = state.get('player')
    players = [player if isinstance(player, dict) else {}]
    state['players'] = players
    return players


def _seat_count(state):
    return max(1, len(_seat_players(state)))


def _unmount_seat(state):
    """把 combat 顶层席位键写回 seat_states[当前席]。"""
    combat = state.get('combat')
    if not isinstance(combat, dict) or not isinstance(combat.get('seat_states'), dict):
        return
    seat = int(combat.get('mounted_seat') or 0)
    seat_state = combat['seat_states'].setdefault(seat, {})
    for key in list(combat.keys()):
        if key in SHARED_COMBAT_KEYS or key in _SEAT_META_KEYS:
            continue
        seat_state[key] = combat[key]


def _mount_seat(state, seat):
    """把 seat_states[seat] 挂载为 combat 顶层扁平键，并让 state['player']
    别名指向该席的持久层数据。已挂载同席时为无操作（保护未写回的现场值）。
    引擎内其余函数继续直接读写 combat['shield'] / state['player'] 等扁平键，
    即"结算谁的 action，就先挂载谁"。"""
    players = _seat_players(state)
    seat = max(0, min(int(seat), len(players) - 1))
    combat = state.get('combat')
    if not isinstance(combat, dict):
        state['player'] = players[seat]
        return
    if not isinstance(combat.get('seat_states'), dict):
        combat['seat_states'] = {}
    current = combat.get('mounted_seat')
    if current is None:
        current = 0
        combat['mounted_seat'] = 0
    if int(current) != seat:
        _unmount_seat(state)
        combat['mounted_seat'] = seat
        seat_state = combat['seat_states'].setdefault(seat, {})
        for key, value in seat_state.items():
            combat[key] = value
    state['player'] = players[seat]


@contextmanager
def _seat_scope(state, seat):
    """临时挂载某席结算（如敌方回合攻击目标席），结束后恢复原挂载。"""
    combat = state.get('combat')
    previous = int(combat.get('mounted_seat') or 0) if isinstance(combat, dict) else seat
    _mount_seat(state, seat)
    try:
        yield seat
    finally:
        _mount_seat(state, previous)


def _sync_mounted_seat(state):
    """把挂载席的扁平键同步写回 seat_states[mounted]（不切换挂载）。
    保持"扁平键与 seat_states[mounted] 永远一致"的不变量，供序列化与
    未切换路径读取。"""
    combat = state.get('combat')
    if not isinstance(combat, dict) or not isinstance(combat.get('seat_states'), dict):
        return
    seat = int(combat.get('mounted_seat') or 0)
    combat['seat_states'][seat] = {
        key: value for key, value in combat.items()
        if key not in SHARED_COMBAT_KEYS and key not in _SEAT_META_KEYS
    }


def _story_presentation_state(state):
    """Return the compact combat state that must track each visual event."""
    combat = state.get('combat')
    if not isinstance(combat, dict):
        return {}
    player = state.get('player') or {}

    def actor_state(actor, include_health=False):
        result = {
            'effects': {
                key: int(actor.get(key) or 0)
                for key in _PRESENTATION_EFFECT_KEYS
            },
        }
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


class _StoryEventList(list):
    """Attach authoritative presentation deltas at the moment events are emitted."""

    def __init__(self, state):
        super().__init__()
        self._state = state
        self._presentation_state = _story_presentation_state(state)

    def append(self, event):
        if isinstance(event, dict):
            current = _story_presentation_state(self._state)
            patch = _story_presentation_diff(self._presentation_state, current)
            if patch:
                event.setdefault('presentation_patch', patch)
            self._presentation_state = current
        super().append(event)

    def capture_pending(self):
        current = _story_presentation_state(self._state)
        if _story_presentation_diff(self._presentation_state, current):
            self.append({'type': 'state_sync'})


def _mysterious_person_damage(state):
    """神秘人物事件伤害 = 本次旅程得分（与通关奖励同一套分数公式）。

    SL 系数与结算同口径：用过「重新开始本层」/手动读档即为 1.0，否则 1.5。
    引擎状态里用 ``sl_used`` 记录，避免结局文案比实际到账多算 1.5 倍。
    """
    try:
        from story_score import compute_score
        load_count = int(state.get('_load_count') or 0)
        if not load_count and state.get('sl_used'):
            load_count = 1
        total, _ = compute_score(state, str(state.get('difficulty') or 'normal'), load_count)
        return max(1, total)
    except Exception:
        return 9961


def _difficulty(state):
    value = str(state.get('difficulty') or 'normal').lower()
    return value if value in ('easy', 'normal', 'hard', 'lunatic') else 'normal'


def _effect_amount(state, effect):
    if _difficulty(state) == 'lunatic' and effect.get('lunatic_amount') is not None:
        return int(effect['lunatic_amount'])
    return int(effect.get('amount') or 0)


def _effect_hits(state, effect):
    if _difficulty(state) == 'lunatic' and effect.get('lunatic_hits') is not None:
        return max(1, int(effect['lunatic_hits']))
    return max(1, int(effect.get('hits') or 1))


def _normalize_legacy_story_state(state):
    state.setdefault('journey_mode', 'standard')
    state['rng_version'] = 2
    if not isinstance(state.get('rng_streams'), dict):
        state['rng_streams'] = {}
    try:
        pity_offset = float(
            state.get('rare_card_pity_offset', STORY_RULES['rare_card_pity_initial'])
        )
    except (TypeError, ValueError):
        pity_offset = float(STORY_RULES['rare_card_pity_initial'])
    state['rare_card_pity_offset'] = min(
        float(STORY_RULES['rare_card_pity_cap']),
        max(
            float(STORY_RULES['rare_card_pity_initial']),
            pity_offset,
        ),
    )
    for player in _seat_players(state):
        if not isinstance(player, dict) or not player:
            continue
        raw_books = player.get('enchantment_books')
        raw_books = raw_books if isinstance(raw_books, list) else []
        normalized_books = []
        seen_instances = set()
        next_serial = max(1, int(player.get('next_enchantment_book_serial') or 1))
        for raw_book in raw_books[:_enchantment_slot_limit(state)]:
            if isinstance(raw_book, dict):
                book_id = str(raw_book.get('book_id') or '')
                instance_id = str(raw_book.get('instance_id') or '')
            else:
                book_id = str(raw_book or '')
                instance_id = ''
            if book_id not in STORY_ENCHANTMENT_BOOKS:
                continue
            if not instance_id or instance_id in seen_instances:
                instance_id = f'seb-{next_serial:05d}'
                next_serial += 1
            seen_instances.add(instance_id)
            normalized_books.append({
                'instance_id': instance_id,
                'book_id': book_id,
            })
        player['enchantment_books'] = normalized_books
        player['next_enchantment_book_serial'] = next_serial
    state.pop('curses', None)
    room = state.get('room')
    if isinstance(room, dict) and room.get('type') == 'journey_setup':
        room.setdefault('modes', ['standard', 'boss_rush'])
    if isinstance(room, dict) and room.get('type') == 'stage_choice':
        room.pop('curses', None)
        room.pop('allow_repeated_curses', None)
    combat = state.get('combat')
    if isinstance(combat, dict):
        legacy_locked = combat.pop('locked', None)
        if legacy_locked:
            combat['blockade'] = max(0, int(combat.get('blockade') or 0)) + max(
                0,
                int(legacy_locked),
            )
    # 席位化：v9 存量战斗的扁平玩家键收进 seat_states[当前席] 并完成挂载。
    # 扁平键对挂载席永远是权威值（无论来自内存还是 JSON 反序列化），因此
    # 无条件从扁平键重建 seat_states[mounted]。
    players = _seat_players(state)
    if isinstance(combat, dict):
        if not isinstance(combat.get('seat_states'), dict):
            combat['seat_states'] = {}
        mounted = combat.get('mounted_seat')
        if not isinstance(mounted, int) or not 0 <= int(mounted) < len(players):
            mounted = 0
        combat['mounted_seat'] = int(mounted)
        _sync_mounted_seat(state)
        _mount_seat(state, int(mounted))
    else:
        # 无战斗阶段：保留现有别名指向（apply_coop_action 已挂载行动席——
        # 2026-10-12 修复：此前无条件绑回 players[0]，导致合作模式席1在
        # 奖励/赐福/商店等旅程阶段的卡组与数值变更写进席0）。
        # 别名不在 players 内（旧档反序列化/损坏）时才回退席0（单人语义）。
        current = state.get('player')
        if not any(current is player for player in players):
            state['player'] = players[0]


def _book_instance(state, instance_id):
    instance_id = str(instance_id or '')
    return next(
        (
            item for item in state.get('player', {}).get('enchantment_books', [])
            if str(item.get('instance_id') or '') == instance_id
        ),
        None,
    )


def _enchantment_slot_limit(state):
    return int(STORY_RULES['enchantment_book_slots']) + (
        2 * _relic_count(state, 'book_slots')
        if _has_relic(state, 'book_slots')
        else 0
    )


def _remove_enchantment_book(state, instance_id, events, reason='used'):
    book = _book_instance(state, instance_id)
    if book is None:
        _fail('INVALID_ENCHANTMENT_BOOK', '未持有该附魔书')
    state['player']['enchantment_books'].remove(book)
    events.append({
        'type': 'enchantment_book_removed',
        'book_id': book['book_id'],
        'book_instance_id': book['instance_id'],
        'reason': str(reason or 'used'),
    })
    return book


def _gain_enchantment_book(state, book_id, events, *, source='reward', replace_instance_id=''):
    book_id = str(book_id or '')
    if book_id not in STORY_ENCHANTMENT_BOOKS:
        _fail('UNKNOWN_ENCHANTMENT_BOOK', '未知附魔书')
    player = state['player']
    books = player.setdefault('enchantment_books', [])
    slot_limit = _enchantment_slot_limit(state)
    if len(books) >= slot_limit:
        replacement = _book_instance(state, replace_instance_id)
        if replacement is None:
            _fail('ENCHANTMENT_BOOK_SLOTS_FULL', '附魔书槽已满，请先选择要丢弃的附魔书')
        _remove_enchantment_book(state, replacement['instance_id'], events, reason='replaced')
    serial = max(1, int(player.get('next_enchantment_book_serial') or 1))
    player['next_enchantment_book_serial'] = serial + 1
    book = {'instance_id': f'seb-{serial:05d}', 'book_id': book_id}
    books.append(book)
    events.append({
        'type': 'enchantment_book_gained',
        'book_id': book_id,
        'book_instance_id': book['instance_id'],
        'source': str(source or 'reward'),
    })
    return book


def _enchantment_card_selection(state, payload, target_kind):
    combat = state.get('combat') or {}
    raw_ids = payload.get('selected_card_ids')
    if raw_ids is None and payload.get('card_instance_id'):
        raw_ids = [payload.get('card_instance_id')]
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    if not isinstance(raw_ids, list):
        raw_ids = []
    selected = []
    seen = set()
    for raw_id in raw_ids:
        instance_id = str(raw_id or '')
        if not instance_id or instance_id in seen:
            continue
        card = next((
            item for item in combat.get('hand', [])
            if str(item.get('instance_id') or '') == instance_id
        ), None)
        if card is None:
            _fail('INVALID_ENCHANTMENT_CARD', '所选卡牌不在手牌中')
        selected.append(card)
        seen.add(instance_id)
    required = 3 if target_kind == 'three_cards' else (0 if target_kind == 'any_cards' else 1)
    if target_kind == 'three_cards' and len(selected) != required:
        _fail('ENCHANTMENT_CARD_SELECTION_REQUIRED', '请选择3张手牌')
    if target_kind not in ('three_cards', 'any_cards') and len(selected) != 1:
        _fail('ENCHANTMENT_CARD_SELECTION_REQUIRED', '请选择1张手牌')
    if target_kind == 'attack_card' and _card_values(selected[0]).get('type') != 'thorn':
        _fail('INVALID_ENCHANTMENT_CARD_TYPE', '请选择攻击牌')
    if target_kind == 'skill_card' and _card_values(selected[0]).get('type') != 'bloom':
        _fail('INVALID_ENCHANTMENT_CARD_TYPE', '请选择技能牌')
    if target_kind == 'exile_card' and 'exile' not in _card_tags(_card_values(selected[0])):
        _fail('INVALID_ENCHANTMENT_CARD_TYPE', '请选择具有放逐的牌')
    if target_kind == 'cost_card':
        values = _card_values(selected[0])
        numeric_cost = sum(
            max(0, int(values.get(key) or 0))
            for key in ('cost_e', 'cost_m')
            if values.get(key) != 'X'
        )
        if numeric_cost <= 0:
            _fail('INVALID_ENCHANTMENT_CARD_TYPE', '请选择非0E0M牌')
    return selected


def _discard_enchantment_book(state, payload, events):
    _remove_enchantment_book(
        state,
        str(payload.get('book_instance_id') or ''),
        events,
        reason='discarded',
    )


def _use_enchantment_book(state, payload, seed, events):
    if state.get('phase') != 'combat' or not isinstance(state.get('combat'), dict):
        _fail('NOT_IN_COMBAT', '附魔书只能在战斗中使用')
    combat = state['combat']
    if combat.get('turn') != 'player' or combat.get('pending_card_choice'):
        _fail('NOT_PLAYER_TURN', '当前无法使用附魔书')
    book = _book_instance(state, payload.get('book_instance_id'))
    if book is None:
        _fail('INVALID_ENCHANTMENT_BOOK', '未持有该附魔书')
    definition = STORY_ENCHANTMENT_BOOKS[book['book_id']]
    if definition.get('character_id') and definition.get('character_id') != state['player'].get('character_id'):
        _fail('ENCHANTMENT_BOOK_CHARACTER_RESTRICTED', '当前角色无法使用该附魔书')
    script = str(definition.get('script') or '')
    if script == 'lethal_guard':
        _fail('ENCHANTMENT_BOOK_AUTOMATIC', '魔法世界树之叶会在受到致命伤害时自动使用')
    if script == 'escape':
        if str(combat.get('reward_room_type') or '') == 'boss':
            _fail('BOSS_ESCAPE_FORBIDDEN', '无法逃离首领战')
        _remove_enchantment_book(state, book['instance_id'], events, reason='used')
        before = int(state['player'].get('health') or 0)
        state['player']['health'] = before - max(0, int(definition.get('amount') or 0))
        events.append({
            'type': 'enchantment_book_used',
            'book_id': book['book_id'],
            'book_instance_id': book['instance_id'],
            'health_before': before,
            'health_after': int(state['player']['health']),
        })
        if int(state['player']['health']) <= 0:
            _resolve_player_death(state, events)
        else:
            events.append({'type': 'combat_escaped', 'source': book['book_id']})
            _complete_current_node(state, events, seed)
        return
    if script == 'copy_book':
        target = _book_instance(state, payload.get('target_book_instance_id'))
        if target is None:
            _fail('ENCHANTMENT_BOOK_TARGET_REQUIRED', '请选择要复制的附魔书')
        copied_book_id = target['book_id']
        _remove_enchantment_book(state, book['instance_id'], events, reason='used')
        _gain_enchantment_book(state, copied_book_id, events, source='unlimited')
        events.append({
            'type': 'enchantment_book_used',
            'book_id': book['book_id'],
            'book_instance_id': book['instance_id'],
            'copied_book_id': copied_book_id,
        })
        return
    selected = _enchantment_card_selection(state, payload, definition.get('target'))
    book_id = book['book_id']
    for card in selected:
        modifiers = card.setdefault('modifiers', {})
        labels = modifiers.setdefault('enchantment_labels', {})
        labels[str(definition.get('script') or book_id)] = book_id
        amount = max(0, int(definition.get('amount') or 0))
        if script == 'damage_bonus':
            modifiers['damage_bonus'] = int(modifiers.get('damage_bonus') or 0) + amount
            # 卡牌威力（[[tag:power]]）在打出后消耗，只有增幅类效果才保留。
            # 单独记账，便于出牌结算时只清掉附魔书给的那部分威力。
            modifiers['enchantment_power'] = (
                int(modifiers.get('enchantment_power') or 0) + amount
            )
        elif script == 'shield_bonus_once':
            modifiers['enchantment_shield_bonus_once'] = int(modifiers.get('enchantment_shield_bonus_once') or 0) + amount
        elif script == 'remove_exile':
            modifiers['remove_exile'] = True
        elif script == 'swift':
            modifiers['swift'] = int(modifiers.get('swift') or 0) + amount
        elif script == 'temporary_swift':
            modifiers['swift'] = int(modifiers.get('swift') or 0) + amount
            modifiers['temporary_swift'] = int(modifiers.get('temporary_swift') or 0) + amount
        elif script == 'wide':
            extra_tags = set(modifiers.get('extra_tags') or ())
            extra_tags.add('wide')
            modifiers['extra_tags'] = sorted(extra_tags)
        elif script == 'armor_break':
            modifiers['enchantment_armor_break'] = True
        elif script == 'electric_damage':
            modifiers['enchantment_electric_damage'] = int(modifiers.get('enchantment_electric_damage') or 0) + amount
        elif script == 'retain':
            modifiers['retain'] = True
        elif script == 'exile_void':
            modifiers['force_exile'] = True
            modifiers['force_void'] = True
        elif script == 'dense':
            modifiers['damage_bonus'] = int(modifiers.get('damage_bonus') or 0) + amount
            # 致密给的 30 层威力同样是卡牌威力，打出后清除。
            modifiers['enchantment_power'] = (
                int(modifiers.get('enchantment_power') or 0) + amount
            )
            modifiers['cost_e_delta'] = int(modifiers.get('cost_e_delta') or 0) + 1
            modifiers['temporary_heavy'] = int(modifiers.get('temporary_heavy') or 0) + 1
        elif script == 'health_cost':
            values = _card_values(card)
            if values.get('cost_e') != 'X' and int(values.get('cost_e') or 0) > 0:
                modifiers['cost_e_delta'] = int(modifiers.get('cost_e_delta') or 0) - 1
            else:
                modifiers['cost_m_delta'] = int(modifiers.get('cost_m_delta') or 0) - 1
            modifiers['enchantment_health_cost'] = int(modifiers.get('enchantment_health_cost') or 0) + amount
        elif script == 'rebound':
            modifiers['enchantment_rebound'] = True
        else:
            one_shot_keys = {
                'draw_to_full_once': 'enchantment_draw_to_full_once',
                'disc_once': 'enchantment_disc_once',
                'fire_on_hit_once': 'enchantment_fire_on_hit_once',
                'immunity_once': 'enchantment_immunity_once',
                'repeat_on_kill': 'enchantment_repeat_on_kill',
                'weak_once': 'enchantment_weak_once',
                'double_reward_on_kill': 'enchantment_double_reward_on_kill',
                'repeat_once': 'enchantment_repeat_once',
                'power_once': 'enchantment_power_once',
                'impact_once': 'enchantment_impact_once',
                'retrieve_once': 'enchantment_retrieve_once',
                'reflection_once': 'enchantment_reflection_once',
                'vulnerable_once': 'enchantment_vulnerable_once',
            }
            key = one_shot_keys.get(script)
            if key:
                modifiers[key] = max(1, amount) if amount else True
    _remove_enchantment_book(state, book['instance_id'], events, reason='used')
    events.append({
        'type': 'enchantment_book_used',
        'book_id': book_id,
        'book_instance_id': book['instance_id'],
        'card_instance_ids': [card['instance_id'] for card in selected],
    })


def _random_enchantment_book(state, seed, namespace, rarity=None):
    rng = _rng(state, seed, namespace)
    if rarity is None:
        roll = rng.random()
        rarity = 'common' if roll < 0.60 else ('rare' if roll < 0.90 else 'ultra')
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    pool = [
        book_id for book_id, definition in STORY_ENCHANTMENT_BOOKS.items()
        if definition.get('rarity') == rarity
        and (
            not definition.get('character_id')
            or definition.get('character_id') == character_id
        )
    ]
    return rng.choice(pool) if pool else None


def _combat_enchantment_book_drop(state, seed, room_type):
    chance = {'combat': 0.30, 'elite': 0.60, 'boss': 1.0}.get(str(room_type), 0.0)
    if chance <= 0:
        return None
    if _rng(state, seed, f'enchantment_book_drop:{room_type}').random() >= chance:
        return None
    return _random_enchantment_book(
        state,
        seed,
        f'enchantment_book_rarity:{room_type}',
    )


def _turn_elixir_baseline(state, combat=None):
    combat = combat or state.get('combat') or {}
    reward_room_type = combat.get('reward_room_type')
    if not reward_room_type:
        current_node = _node_lookup(state).get(state.get('current_node_id')) or {}
        reward_room_type = current_node.get('type')
    amount = max(1, int(state.get('player', {}).get('max_elixir') or 1))
    for relic_id in state.get('player', {}).get('relics', []):
        relic = STORY_RELICS.get(relic_id) or {}
        script = relic.get('script')
        bonus = int(relic.get('amount') or 0)
        if script in {
            'boss_no_bloom', 'boss_no_heal', 'quantized_cost', 'boss_blind',
            'boss_poison', 'skip_shop', 'avoid_elite', 'must_take_cards',
            'decaying_elixir', 'boss_broken', 'boss_no_extra_draw',
            'turn_elixir', 'boss_locked',
        }:
            amount += bonus
        elif script == 'elite_boss_elixir' and reward_room_type in ('elite', 'boss'):
            amount += bonus
    if _has_relic(state, 'cognitive_bias'):
        amount -= max(0, int(combat.get('cognitive_bias_loss') or 0))
    return max(1, amount)


class StoryActionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def _fail(code, message):
    raise StoryActionError(code, message)


def _checkpoint_snapshot(state):
    # 旧检查点在快照中本来就会被丢弃；先排除再深拷贝，避免每个动作
    # 都递归复制两份完整的旧旅程快照。浅层选取不会破坏剩余字段间的别名。
    snapshot = copy.deepcopy({
        key: value
        for key, value in state.items()
        if key not in ('recovery_checkpoint', 'floor_entry_checkpoint')
    })
    snapshot['last_events'] = []
    return snapshot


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
    floor_entry_checkpoint = copy.deepcopy(state.get('floor_entry_checkpoint'))
    restored = copy.deepcopy(snapshot)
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
    bank_before = max(0, int(state.get('event_bank') or 0))
    event_counter = int(state.get('presentation_event_counter') or 0)
    restored = copy.deepcopy(snapshot)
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


def _rng(state, seed, namespace):
    namespace = str(namespace or 'default')
    streams = state.get('rng_streams')
    if not isinstance(streams, dict):
        streams = {}
        state['rng_streams'] = streams
    try:
        stream_counter = max(0, int(streams.get(namespace) or 0))
    except (TypeError, ValueError):
        stream_counter = 0
    streams[namespace] = stream_counter + 1

    # Keep the aggregate counter for old saves and diagnostics, but never use it
    # to move another subsystem's random sequence. Combat shuffles or intents
    # must not reroll later rooms, card rewards, or relic rewards.
    try:
        counter = max(0, int(state.get('rng_counter') or 0))
    except (TypeError, ValueError):
        counter = 0
    state['rng_counter'] = counter + 1
    state['rng_version'] = 2
    digest = hashlib.sha256(
        f'{seed}:story-rng-v2:{namespace}:{stream_counter}'.encode('utf-8')
    ).digest()
    return random.Random(int.from_bytes(digest[:16], 'big'))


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


def _outgoing_node_ids(state, node_id):
    return [
        edge['to'] for edge in state.get('map', {}).get('edges', [])
        if edge.get('from') == node_id
    ]


def _copy_card_instance(state, card):
    """按原卡复制新实例（反馈 #368 根因：锻造卡 def_id 是 titan:XXXX 且依赖
    generated 字段，走 _new_card 会报「未知故事卡牌」把对局卡死——generated
    卡直接深拷贝原卡并换新 instance_id；普通卡维持旧行为按 def_id 重建）。"""
    if isinstance((card or {}).get('generated'), dict):
        copied = copy.deepcopy(card)
        serial = int(state['player'].get('next_card_serial') or 1)
        state['player']['next_card_serial'] = serial + 1
        copied['instance_id'] = f'sc-{serial:05d}'
        copied.pop('track_persistent', None)
        copied.pop('track_captured', None)
        return copied
    return _new_card(
        state,
        str((card or {}).get('def_id') or ''),
        bool((card or {}).get('upgraded')),
    )


def _new_card(state, def_id, upgraded=False, modifiers=None):
    if def_id not in STORY_CARDS:
        _fail('UNKNOWN_CARD', '未知故事卡牌')
    player = state['player']
    serial = int(player.get('next_card_serial') or 1)
    player['next_card_serial'] = serial + 1
    card = {
        'instance_id': f'sc-{serial:05d}',
        'def_id': def_id,
        'upgraded': bool(upgraded),
    }
    if (STORY_CARDS[def_id].get('upgrade') or {}).get('infinite'):
        card['upgrade_level'] = 1 if upgraded else 0
    if modifiers:
        card['modifiers'] = copy.deepcopy(modifiers)
    if (
        state.get('phase') == 'combat'
        and _has_relic(state, 'steady')
        and STORY_CARDS[def_id].get('rarity') == 'primary'
    ):
        card.setdefault('modifiers', {})['primary_bonus'] = int(
            _relic_amount(state, 'steady')
        )
    if (
        _has_relic(state, 'return_to_origin')
        and STORY_CARDS[def_id].get('rarity') == 'primary'
    ):
        card.setdefault('modifiers', {})['primary_multiplier'] = _relic_multiplier(
            state,
            'return_to_origin',
        )
    return card


def _card_def(card):
    generated = card.get('generated') if isinstance(card, dict) else None
    if isinstance(generated, dict):
        return copy.deepcopy(generated)
    definition = STORY_CARDS.get(str(card.get('def_id') or ''))
    if not definition:
        # 反馈 #368：泰坦锻造卡（titan:XXXX 依赖 generated 字段）在个别流转
        # 路径丢掉 generated 后，硬报 UNKNOWN_CARD 会把对局卡死。退化为一张
        # 无效果占位牌，对局可以继续。
        if str(card.get('def_id') or '').startswith('titan:'):
            return {
                'name': {'zh': '残缺的锻造卡', 'en': 'Damaged Forged Card'},
                'effects': (),
                'tags': (),
                'description': {
                    'zh': '锻造数据受损的卡牌，效果无法读取。',
                    'en': 'A forged card with damaged data; its effects are unreadable.',
                },
            }
        _fail('UNKNOWN_CARD', '未知故事卡牌')
    return definition


def _is_story_primary_card(card):
    if isinstance(card, dict) and isinstance(card.get('generated'), dict):
        return False
    return (
        STORY_CARDS.get(str(card.get('def_id') or ''), {}).get('rarity')
        == 'primary'
    )


def _enchantment_damage_effect(effect, damage_bonus):
    """把附魔书给的「伤害+D」挂到攻击效果上（反馈 #103，GB-206 改口径）。

    加成**不再直接折进 amount**：每段基础伤害在运行期才知道段数（damage 的
    hits、damage_per_status 的层数、damage_per_elixir 的 X 消耗），折进 amount
    会让每一段都吃满 D（3 段 +15 变 +45）。这里只挂 ``enchantment_damage_bonus``
    字段，由 ``_player_attack_effect_segment`` 按当次段数 ceil(D/段数) 分摊——
    与多人模式 ``ceil(power/hits)`` 同口径。``damage_from_shield`` 的 ``bonus``
    是一次性平添（段数为 1），同样走新字段。
    """
    effect_type = str(effect.get('type') or '')
    if effect_type == 'damage_from_shield' or effect_type in STORY_PLAYER_ATTACK_EFFECT_TYPES:
        bonus = max(0, int(damage_bonus or 0))
        if not bonus:
            return effect
        return {
            **effect,
            'enchantment_damage_bonus': max(0, int(effect.get('enchantment_damage_bonus') or 0)) + bonus,
        }
    return effect


def _card_values(card):
    definition = _card_def(card)
    values = copy.deepcopy(definition)
    upgrade_level = max(
        int(card.get('upgrade_level') or 0),
        1 if card.get('upgraded') else 0,
    )
    if upgrade_level:
        values.update(copy.deepcopy(definition.get('upgrade') or {}))
    if (definition.get('upgrade') or {}).get('infinite'):
        damage = 18 + 6 * upgrade_level
        values['effects'] = tuple(
            {**effect, 'amount': damage}
            if effect.get('type') == 'damage'
            else effect
            for effect in values.get('effects') or ()
        )
        values['description'] = {
            'zh': f'对目标造成{damage}D；此牌可无限升级。',
            'en': f'Deal {damage} D. This card can be upgraded indefinitely.',
        }
    # 表15 轨道使（正方形）：参数化无限升级——基础+每级增量作用于指定效果类型。
    infinite_formula = (definition.get('upgrade') or {}).get('infinite_formula')
    if isinstance(infinite_formula, dict):
        kind = str(infinite_formula.get('kind') or 'damage')
        total = int(infinite_formula.get('base') or 0) + int(infinite_formula.get('per') or 0) * upgrade_level
        values['effects'] = tuple(
            {**effect, 'amount': total}
            if effect.get('type') == kind
            else effect
            for effect in values.get('effects') or ()
        )
        template = infinite_formula.get('description') or {'zh': f'获得{total}层护盾；此牌可无限升级。', 'en': f'Gain {total} S. This card can be upgraded indefinitely.'}
        values['description'] = {
            'zh': str(template.get('zh') or '').format(n=total),
            'en': str(template.get('en') or '').format(n=total),
        }
    modifiers = card.get('modifiers') if isinstance(card.get('modifiers'), dict) else {}
    if modifiers:
        extra_tags = tuple(str(tag) for tag in modifiers.get('extra_tags') or ())
        if extra_tags:
            values['tags'] = tuple(dict.fromkeys(
                tuple(values.get('tags') or ()) + extra_tags
            ))
        if modifiers.get('remove_exile'):
            values['tags'] = tuple(
                tag for tag in values.get('tags') or ()
                if str(tag) not in ('exile', 'void')
            )
        if isinstance(values.get('cost_e'), (int, float)):
            values['cost_e'] = max(0, int(values['cost_e']) + int(modifiers.get('cost_e_delta') or 0))
        if isinstance(values.get('cost_m'), (int, float)):
            values['cost_m'] = max(
                0,
                int(values['cost_m'])
                + int(modifiers.get('cost_m_delta') or 0)
                + int(modifiers.get('temporary_cost_m_delta') or 0),
            )
        if int(modifiers.get('swift') or 0) > 0 and isinstance(values.get('cost_e'), (int, float)):
            values['cost_e'] = max(0, int(values['cost_e']) - int(modifiers['swift']))
        if int(modifiers.get('magic_swift') or 0) > 0 and isinstance(values.get('cost_m'), (int, float)):
            values['cost_m'] = max(0, int(values['cost_m']) - int(modifiers['magic_swift']))
        if modifiers.get('free_play'):
            values['cost_e'] = 0
            values['cost_m'] = 0
        if modifiers.get('temporary_free_e'):
            values['cost_e'] = 0
        if modifiers.get('temporary_swap_costs'):
            current_e = values.get('cost_e')
            current_m = values.get('cost_m')
            if isinstance(current_e, (int, float)) and isinstance(current_m, (int, float)):
                values['cost_e'], values['cost_m'] = int(current_m), int(current_e)
        primary_bonus = int(modifiers.get('primary_bonus') or 0)
        if primary_bonus:
            boosted_effects = []
            for effect in values.get('effects') or ():
                boosted = copy.deepcopy(effect)
                if boosted.get('type') in ('damage', 'shield'):
                    boosted['amount'] = max(
                        0,
                        int(boosted.get('amount') or 0) + primary_bonus,
                    )
                boosted_effects.append(boosted)
            values['effects'] = tuple(boosted_effects)
        damage_bonus = int(modifiers.get('damage_bonus') or 0)
        if damage_bonus:
            # 只挂字段，不折 amount：段数在运行期才知道，分摊在
            # _player_attack_effect_segment 里按 ceil(D/段数) 做（GB-206）。
            values['effects'] = tuple(
                _enchantment_damage_effect(effect, damage_bonus)
                for effect in values.get('effects') or ()
            )
        shield_bonus = int(modifiers.get('enchantment_shield_bonus_once') or 0)
        if shield_bonus:
            values['effects'] = tuple(
                {
                    **effect,
                    'amount': max(0, int(effect.get('amount') or 0) + shield_bonus),
                }
                if effect.get('type') in _STORY_SHIELD_EFFECT_TYPES
                else effect
                for effect in values.get('effects') or ()
            )
    if (
        values.get('rarity') == 'primary'
        and modifiers.get('primary_multiplier')
    ):
        multiplier = max(1.0, float(modifiers.get('primary_multiplier') or 1))
        multiplied_effects = []
        for effect in values.get('effects') or ():
            multiplied = copy.deepcopy(effect)
            if multiplied.get('type') in ('damage', 'shield'):
                multiplied['amount'] = max(
                    0,
                    math.floor(int(multiplied.get('amount') or 0) * multiplier),
                )
            multiplied_effects.append(multiplied)
        values['effects'] = tuple(multiplied_effects)
    return values


def _card_tags(values):
    return set(str(tag) for tag in values.get('tags', ()))


def _card_has_tag(card, tag):
    return str(tag) in _card_tags(_card_values(card))


def _card_is_upgradable(card):
    if isinstance(card.get('generated'), dict):
        return False
    upgrade = STORY_CARDS.get(str(card.get('def_id') or ''), {}).get('upgrade')
    if not upgrade:
        return False
    # 无限升级两式：旧式 upgrade.infinite 与表15参数化 upgrade.infinite_formula
    if upgrade.get('infinite') or upgrade.get('infinite_formula'):
        return True
    return not bool(card.get('upgraded'))


def _ensure_card_removable(card):
    if _card_has_tag(card, 'eternal'):
        _fail('CARD_ETERNAL', '带有永恒的牌无法从牌组中删除')


def _living_enemies(combat):
    return [enemy for enemy in combat.get('enemies', []) if int(enemy.get('health') or 0) > 0]


def _enemy_has_trait(enemy, trait):
    definition = STORY_ENEMIES.get(str(enemy.get('def_id') or ''), {})
    if trait not in definition.get('traits', ()):
        return False
    value_key = STORY_TRAIT_VALUE_KEYS.get(trait)
    return value_key is None or int(enemy.get(value_key) or 0) > 0


def _living_enemies_with_trait(combat, trait):
    return [enemy for enemy in _living_enemies(combat) if _enemy_has_trait(enemy, trait)]


def _enemy_base_health(state, definition, spec=None):
    spec = spec or {}
    if spec.get('health') is not None:
        return max(1, int(spec['health']))
    if _difficulty(state) == 'lunatic':
        return max(
            1,
            int(
                definition.get('lunatic_max_health')
                or definition.get('max_health')
                or 1
            ),
        )
    return max(1, int(definition.get('max_health') or 1))


def _build_enemy(state, def_id, serial, spec=None):
    """Build every encounter and summon through the same rule pipeline."""
    spec = spec if isinstance(spec, dict) else {}
    definition = STORY_ENEMIES[def_id]
    base_health = _enemy_base_health(state, definition, spec)
    max_health = base_health
    health_multiplier = float(spec.get('health_multiplier') or 1)
    if health_multiplier > 0 and health_multiplier != 1:
        max_health = max(1, math.ceil(base_health * health_multiplier))
    # 合作（多席位，2026-10-12）：敌人获得双倍血量（含召唤物，走同一管线）。
    if _seat_count(state) > 1:
        max_health = max(1, math.ceil(max_health * _seat_count(state)))
    initial = copy.deepcopy(definition.get('initial') or {})
    if _difficulty(state) == 'lunatic':
        initial.update(copy.deepcopy(definition.get('lunatic_initial') or {}))
    initial.update({
        key: value
        for key, value in spec.items()
        if key not in {'def_id', 'health', 'max_health'}
    })
    # 合作：敌方初始护盾同步翻倍（与血量同口径）。
    if _seat_count(state) > 1 and isinstance(initial.get('shield'), (int, float)):
        initial['shield'] = max(0, int(initial['shield']) * _seat_count(state))
    enemy = {
        'id': f'enemy-{serial}',
        'def_id': def_id,
        'name': definition['name'],
        'health': max_health,
        'max_health': max_health,
        'shield': 0,
        'power': 0,
        'temporary_power': 0,
        'weak': 0,
        'vulnerable': 0,
        'fragile': 0,
        'stun': 0,
        'poison': 0,
        'evade': 0,
        'reflection': 0,
        'wither': 0,
        'move_index': int(spec.get('move_index') or 0),
        'move_step': _initial_move_step(def_id, spec.get('move_index') or 0),
        'damage_taken_round': 0,
    }
    for key, value in initial.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            enemy[str(key)] = int(value)
        else:
            enemy[str(key)] = copy.deepcopy(value)
    if definition.get('script') == 'evil_centipede':
        enemy['segment_origin'] = max(
            int(enemy.get('segments') or 0),
            int(enemy.get('segment_origin') or 0),
        )
    return enemy


def _initial_move_step(def_id, move_index):
    """Map an explicit starting move into a move_order position."""
    definition = STORY_ENEMIES.get(str(def_id) or '') or {}
    order = definition.get('move_order') or definition.get('lunatic_move_order')
    if not order:
        return 0
    moves = definition.get('moves') or ()
    target = int(move_index or 0) % max(1, len(moves))
    for step, ordered_index in enumerate(order):
        if int(ordered_index or 0) % max(1, len(moves)) == target:
            return step
    return 0


def _find_enemy(combat, enemy_id):
    return next(
        (
            enemy for enemy in combat.get('enemies', [])
            if enemy.get('id') == enemy_id and int(enemy.get('health') or 0) > 0
        ),
        None,
    )


def _equipment_effects(combat, script=None):
    results = []
    for equipment in combat.get('equipment', []):
        values = _card_values(equipment)
        for effect in values.get('effects') or ():
            if effect.get('type') != 'equipment':
                continue
            if script is None or effect.get('script') == script:
                results.append((equipment, effect))
    return results


def _has_relic(state, relic_id):
    return relic_id in state.get('player', {}).get('relics', [])


def _relic_count(state, relic_id):
    return sum(
        1 for item in state.get('player', {}).get('relics', [])
        if item == relic_id
    )


def _relic_amount(state, relic_id):
    relic = STORY_RELICS.get(relic_id) or {}
    return int(relic.get('amount') or 0) * _relic_count(state, relic_id)


def _relic_multiplier(state, relic_id):
    relic = STORY_RELICS.get(relic_id) or {}
    count = _relic_count(state, relic_id)
    if count <= 0:
        return 1.0
    return max(1.0, float(relic.get('amount') or 1)) ** count


def _stacked_percentage_reduction(value, percent, count):
    value = max(0, int(value or 0))
    percent = min(100, max(0, int(percent or 0)))
    count = max(0, int(count or 0))
    if value <= 0 or percent <= 0 or count <= 0:
        return value
    remaining = 100 - percent
    return value * (remaining ** count) // (100 ** count)


def _trigger_blade(state, enemy, events):
    """利刃（2026-10-24 改版）：本场战斗第一次命中敌人后施加1层易伤。

    「命中」＝攻击段未被闪避——伤害被护盾/无敌完全挡下、甚至0伤攻击
    也算命中；毒、烧、反伤、开局闪电等非攻击伤害不再触发。
    """
    combat = state.get('combat') or {}
    if not enemy or combat.get('blade_used') or not _has_relic(state, 'blade'):
        return
    combat['blade_used'] = True
    _apply_status(
        state,
        enemy,
        'vulnerable',
        _relic_amount(state, 'blade'),
        events,
        source='blade',
    )


def _gain_shield(state, amount, events, source='card', enemy=None):
    amount = max(0, int(amount))
    # 合作（多席位）：敌方获得的护盾量与血量同口径翻倍。
    if enemy is not None and _seat_count(state) > 1:
        amount = amount * _seat_count(state)
    if enemy is not None:
        before = int(enemy.get('shield') or 0)
        enemy['shield'] = before + amount
        events.append({
            'type': 'enemy_gain',
            'enemy_id': enemy['id'],
            'effect_kind': 'shield',
            'amount': amount,
            'before': before,
            'after': int(enemy['shield']),
            'source': source,
        })
        if (
            amount > 0
            and STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
            == 'mechanical_flower'
        ):
            _player_raw_damage(
                state,
                amount,
                events,
                'electronic_shield',
            )
        return amount
    combat = state['combat']
    if source == 'card':
        amount += int(combat.get('endurance') or 0)
        if int(combat.get('fragile') or 0) > 0:
            amount = math.floor(amount * 0.75)
    before = int(combat.get('shield') or 0)
    combat['shield'] = before + amount
    events.append({
        'type': 'shield',
        'amount': amount,
        'before': before,
        'after': int(combat['shield']),
        'source': source,
    })
    return amount


def _heal_player(state, amount, events, source='card'):
    if _has_relic(state, 'last_stand'):
        events.append({
            'type': 'heal_blocked',
            'amount': max(0, int(amount)),
            'source': source,
        })
        return 0
    player = state['player']
    before = int(player.get('health') or 0)
    player['health'] = min(int(player.get('max_health') or 1), before + max(0, int(amount)))
    healed = int(player['health']) - before
    if healed:
        events.append({
            'type': 'heal',
            'amount': healed,
            'before': before,
            'after': int(player['health']),
            'source': source,
        })
    return healed


def _gain_deck_card(state, card_id, events, upgraded=False, source='reward'):
    if _has_relic(state, 'easy_study') and STORY_CARDS[card_id].get('upgrade'):
        upgraded = True
    card = _new_card(state, card_id, upgraded)
    card.get('modifiers', {}).pop('primary_bonus', None)
    if not card.get('modifiers'):
        card.pop('modifiers', None)
    state['player']['deck'].append(card)
    if _has_relic(state, 'diligent'):
        _heal_player(
            state,
            _relic_amount(state, 'diligent'),
            events,
            source='diligent',
        )
    events.append({
        'type': 'card_gained',
        'card_id': card_id,
        'upgraded': bool(card.get('upgraded')),
        'source': source,
    })
    return card


def _gain_generated_deck_card(state, generated, events, source='titan'):
    player = state['player']
    serial = int(player.get('next_card_serial') or 1)
    player['next_card_serial'] = serial + 1
    card = {
        'instance_id': f'sc-{serial:05d}',
        'def_id': f'titan:{serial:05d}',
        'upgraded': False,
        'generated': copy.deepcopy(generated),
    }
    player.setdefault('deck', []).append(card)
    events.append({
        'type': 'card_gained',
        'card_id': card['def_id'],
        'upgraded': False,
        'source': source,
        'generated': True,
    })
    return card


def _gain_modified_deck_card(state, source_card, events, source):
    """Gain a copy of an owned card, preserving tags/modifiers on the instance.

    Card-machine style copying must duplicate the exact state of the selected
    card (favorite/infect/extra tags etc.), not the raw template.
    """
    player = state['player']
    serial = int(player.get('next_card_serial') or 1)
    player['next_card_serial'] = serial + 1
    if isinstance(source_card.get('generated'), dict):
        card = {
            'instance_id': f'sc-{serial:05d}',
            'def_id': f'titan:{serial:05d}',
            'upgraded': False,
            'generated': copy.deepcopy(source_card['generated']),
        }
    else:
        card = {
            'instance_id': f'sc-{serial:05d}',
            'def_id': str(source_card.get('def_id') or ''),
            'upgraded': bool(source_card.get('upgraded')),
        }
        if isinstance(source_card.get('upgrade_level'), int):
            card['upgrade_level'] = source_card['upgrade_level']
    if isinstance(source_card.get('modifiers'), dict) and source_card['modifiers']:
        card['modifiers'] = copy.deepcopy(source_card['modifiers'])
    player.setdefault('deck', []).append(card)
    events.append({
        'type': 'card_gained',
        'card_id': card['def_id'],
        'upgraded': bool(card.get('upgraded')),
        'source': source,
        'generated': 'generated' in card,
    })
    return card


def _forge_story_cards(state, first, second, events, source):
    first_values = _card_values(first)
    second_values = _card_values(second)
    if str(first_values.get('type') or '') != str(second_values.get('type') or ''):
        _fail('INVALID_FORGE_TYPE', '泰坦锻造只能聚合同种类型的牌')
    zh_a = _localized(first_values.get('name'), 'zh')
    zh_b = _localized(second_values.get('name'), 'zh')
    en_a = _localized(first_values.get('name'), 'en')
    en_b = _localized(second_values.get('name'), 'en')
    first_tags = tuple(str(tag) for tag in first_values.get('tags') or ())
    second_tags = tuple(str(tag) for tag in second_values.get('tags') or ())
    effects = list(first_values.get('effects') or ()) + list(second_values.get('effects') or ())
    merged_type = str(first_values.get('type') or '')
    # 反馈 #127：锻造牌必须保留指向（thorn/guard 打敌人，其余指向自己），
    # 否则 _card_targets 会退回 [combat]，伤害类效果不结算。
    merged_target = str(
        first_values.get('target')
        or second_values.get('target')
        or ('enemy' if merged_type in ('thorn', 'guard') else 'self')
    )
    first_image = str(
        first_values.get('upgraded_image_url')
        or first_values.get('image_url')
        or STORY_CARD_IMAGE_URLS.get(first.get('def_id') or '', '')
    )
    second_image = str(
        second_values.get('upgraded_image_url')
        or second_values.get('image_url')
        or STORY_CARD_IMAGE_URLS.get(second.get('def_id') or '', '')
    )
    language_keys = []
    for source_values in (first_values, second_values):
        for key in (source_values.get('description') or {}):
            if key not in language_keys:
                language_keys.append(key)

    def clean(text):
        text = str(text or '').strip()
        while text.endswith(('。', '.', '；', ';')):
            text = text[:-1].rstrip()
        return text

    merged_description = {}
    for key in language_keys:
        first_text = clean((first_values.get('description') or {}).get(key))
        second_text = clean((second_values.get('description') or {}).get(key))
        merged_description[key] = '；'.join(
            part for part in (first_text, second_text) if part
        ) + '。'
    # 反馈 #151：泰坦锻造是把两张牌变成一张，源牌的实例修正（钟爱/传染/广域
    # 打击等 extra_tags、附魔数值）必须带过去，否则「钟爱」在合并时会丢。
    merged_modifiers = {}
    for source_card in (first, second):
        modifiers = source_card.get('modifiers') if isinstance(source_card.get('modifiers'), dict) else {}
        for key, value in modifiers.items():
            if key == 'extra_tags':
                merged_modifiers['extra_tags'] = list(dict.fromkeys(
                    [str(tag) for tag in (merged_modifiers.get('extra_tags') or [])]
                    + [str(tag) for tag in (value or [])]
                ))
            elif isinstance(value, bool) or value is None:
                merged_modifiers[key] = bool(value) or bool(merged_modifiers.get(key))
            elif isinstance(value, (int, float)):
                merged_modifiers[key] = max(
                    float(merged_modifiers.get(key) or 0),
                    float(value),
                )
                if float(merged_modifiers[key]).is_integer():
                    merged_modifiers[key] = int(merged_modifiers[key])
            elif key not in merged_modifiers or not merged_modifiers.get(key):
                merged_modifiers[key] = copy.deepcopy(value)
    generated = {
        'name': {'zh': f'{zh_a}·{zh_b}', 'en': f'{en_a}·{en_b}'},
        # 融合/生成牌时同样要容忍 'X' 费用（核弹），否则 int('X') 直接 500。
        'cost_e': max(
            0,
            (_card_numeric_cost(first_values.get('cost_e')) or 0)
            + (_card_numeric_cost(second_values.get('cost_e')) or 0),
        ),
        'cost_m': max(
            0,
            (_card_numeric_cost(first_values.get('cost_m')) or 0)
            + (_card_numeric_cost(second_values.get('cost_m')) or 0),
        ),
        'type': merged_type,
        'target': merged_target,
        'rarity': 'unique',
        'owner': 'neutral',
        'tags': tuple(dict.fromkeys(first_tags + second_tags)),
        'effects': tuple(copy.deepcopy(effect) for effect in effects),
        'image_halves': [first_image, second_image],
        'source_card_defs': [
            {'def_id': str(first.get('def_id') or ''), 'upgraded': bool(first.get('upgraded'))},
            {'def_id': str(second.get('def_id') or ''), 'upgraded': bool(second.get('upgraded'))},
        ],
        'description': merged_description,
        'image_url': first_image or second_image,
        'upgraded_image_url': second_image or first_image,
        'upgrade': None,
    }
    for card in (first, second):
        state['player']['deck'].remove(card)
        events.append({
            'type': 'card_removed',
            'card_instance_id': card['instance_id'],
            'def_id': card.get('def_id') or '',
            'source': source,
        })
    card = _gain_generated_deck_card(state, generated, events, source)
    if merged_modifiers:
        modifiers = card.setdefault('modifiers', {})
        modifiers.update(copy.deepcopy(merged_modifiers))
    return card


def _gain_elixir(state, amount, events):
    combat = state.get('combat')
    if combat is not None:
        before = int(combat.get('elixir') or 0)
        combat['elixir'] = max(0, before + int(amount))
        after = int(combat['elixir'])
    else:
        before = int(state['player'].get('elixir') or 0)
        state['player']['elixir'] = max(0, before + int(amount))
        after = int(state['player']['elixir'])
    if amount:
        events.append({
            'type': 'elixir',
            'amount': int(amount),
            'before': before,
            'after': after,
        })


def _gain_magic(state, amount, events):
    combat = state.get('combat')
    if combat is not None:
        before = int(combat.get('magic') or 0)
        combat['magic'] = max(0, before + int(amount))
        after = int(combat['magic'])
    else:
        before = int(state['player'].get('magic') or 0)
        state['player']['magic'] = max(0, before + int(amount))
        after = int(state['player']['magic'])
    gained = max(0, after - before)
    if amount:
        events.append({
            'type': 'magic',
            'amount': int(amount),
            'before': before,
            'after': after,
        })
    if gained and combat is not None:
        for equipment, effect in list(_equipment_effects(combat, 'magic_gain_shield')):
            _gain_shield(
                state,
                gained * max(0, int(effect.get('amount') or 0)),
                events,
                source=equipment.get('def_id') or 'magic_gain_shield',
            )
        for equipment, effect in list(
            _equipment_effects(combat, 'magic_gain_temp_power')
        ):
            power_gain = gained * max(0, int(effect.get('amount') or 0))
            if power_gain:
                before = int(combat.get('temporary_power') or 0)
                combat['temporary_power'] = before + power_gain
                events.append({
                    'type': 'status',
                    'target_id': 'player',
                    'status': 'temporary_power',
                    'amount': power_gain,
                    'before': before,
                    'after': int(combat['temporary_power']),
                    'source': equipment.get('def_id') or 'magic_elemental_force',
                })
        random_static = list(
            _equipment_effects(combat, 'magic_random_static')
        )
        if random_static and gained:
            rng_seed = str(
                state.get('journey_seed')
                or state.get('content_version')
                or 'story'
            )
            for _ in range(gained):
                living = _living_enemies(combat)
                if not living:
                    break
                target = _rng(
                    state,
                    rng_seed,
                    'magic_random_static',
                ).choice(living)
                for _, effect in random_static:
                    _apply_static(
                        state,
                        target,
                        max(0, int(effect.get('amount') or 0)),
                        events,
                        source='magic_nether_lightning',
                    )
    return gained


def _spend_magic(state, amount, events, source='card'):
    combat = state['combat']
    requested = max(0, int(amount or 0))
    before = max(0, int(combat.get('magic') or 0))
    spent = min(before, requested)
    if not spent:
        return 0
    combat['magic'] = before - spent
    combat['magic_spent_this_turn'] = int(combat.get('magic_spent_this_turn') or 0) + spent
    combat['magic_spent_this_combat'] = int(combat.get('magic_spent_this_combat') or 0) + spent
    events.append({
        'type': 'magic_spent',
        'amount': spent,
        'before': before,
        'after': int(combat['magic']),
        'source': source,
    })
    for equipment, effect in list(_equipment_effects(combat, 'magic_spend_shield')):
        _gain_shield(
            state,
            spent * max(0, int(effect.get('amount') or 0)),
            events,
            source=equipment.get('def_id') or 'magic_spend_shield',
        )
    turn_shield = max(0, int(combat.get('magic_spend_shield_turn') or 0))
    if turn_shield:
        _gain_shield(
            state,
            spent * turn_shield,
            events,
            source='mage_mask',
        )
    return spent


def _spend_elixir(state, amount, events, source='card'):
    combat = state['combat']
    requested = max(0, int(amount or 0))
    before = max(0, int(combat.get('elixir') or 0))
    spent = min(before, requested)
    combat['elixir'] = before - spent
    if not spent:
        return 0
    events.append({
        'type': 'elixir_spent',
        'amount': spent,
        'before': before,
        'after': int(combat['elixir']),
        'source': source,
    })
    for equipment, effect in list(_equipment_effects(combat, 'elixir_spend_magic')):
        threshold = max(1, int(effect.get('amount') or 1))
        previous = max(0, int(equipment.get('elixir_spend_progress') or 0))
        triggers, equipment['elixir_spend_progress'] = divmod(previous + spent, threshold)
        if triggers:
            _gain_magic(
                state,
                triggers * max(0, int(effect.get('magic') or 1)),
                events,
            )
    return spent


def _status_count(unit):
    keys = (
        'shield', 'power', 'temporary_power', 'endurance', 'weak',
        'vulnerable', 'fragile', 'evade', 'poison',
        'reflection', 'wither', 'broken', 'rockfall', 'blind', 'entangle',
        'negative_status_immunity', 'evil_eye', 'toxic_poison', 'stagnation',
        'bleed', 'fire', 'blockade', 'attack_blocked', 'fragment',
        'overload', 'magic_overload', 'static', 'untargetable',
    )
    return sum(1 for key in keys if int(unit.get(key) or 0) > 0)


def _apply_status(state, target, status, amount, events, source='card'):
    amount = int(amount)
    if not status or not amount:
        return
    if _has_relic(state, 'story_pill') and not target.get('id'):
        # 药丸（2026-10-12 终版）：玩家免疫任何来源的状态；
        # 对敌方目标施加状态（如玩家上毒）不受影响。
        events.append({
            'type': 'status_blocked',
            'target_id': 'player',
            'status': status,
            'amount': amount,
            'immunity_before': None,
            'immunity_after': None,
            'source': 'story_pill',
            'blocked_source': source,
        })
        return
    if status in _NEGATIVE_STATUSES and int(target.get('negative_status_immunity') or 0) > 0:
        before_immunity = int(target['negative_status_immunity'])
        target['negative_status_immunity'] = before_immunity - 1
        events.append({
            'type': 'status_blocked',
            'target_id': target.get('id') or 'player',
            'status': status,
            'amount': amount,
            'immunity_before': before_immunity,
            'immunity_after': int(target['negative_status_immunity']),
            'source': source,
        })
        return
    before = int(target.get(status) or 0)
    target_id = target.get('id') or 'player'
    # 毒气/魔法毒气（表15 轨道使）：对敌方施加中毒时按装备修正层数。
    if status == 'poison' and str(target_id).startswith('enemy'):
        adjusted = _orbit_poison_amount_bonus(state['combat'], amount)
        if adjusted != amount:
            events.append({
                'type': 'status',
                'target_id': target_id,
                'status': status,
                'amount': adjusted - amount,
                'before': before,
                'after': before,
                'source': 'orbit_poison_modifier',
            })
            amount = adjusted
    target[status] = max(0, before + amount)
    events.append({
        'type': 'status',
        'target_id': target_id,
        'status': status,
        'amount': amount,
        'before': before,
        'after': int(target[status]),
        'source': source,
        'category': 'action' if status == 'stun' else 'status',
    })
    # 干细胞/魔法干细胞/魔法癌细胞（表15 轨道使）：施加中毒后的装备触发。
    if status == 'poison' and str(target_id).startswith('enemy'):
        _apply_enemy_poison_hook(state, target, seed=str(state.get('seed') or 'status'), events=events)
    if status == 'vulnerable' and target_id != 'player':
        for _, effect in _equipment_effects(state['combat'], 'vulnerable_shield'):
            _gain_shield(state, int(effect.get('amount') or 0), events)


def _mechanical_flowers(combat):
    return [
        enemy for enemy in _living_enemies(combat)
        if STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
        == 'mechanical_flower'
    ]


def _card_exiled_by_void(card):
    modifiers = card.get('modifiers') or {}
    return bool(
        modifiers.get('force_void')
        or (
            'void' in _card_tags(_card_values(card))
            and not modifiers.get('remove_exile')
        )
    )


def _notify_exiled(state, card, events, seed):
    combat = state.get('combat') or {}
    flowers = _mechanical_flowers(combat)
    if flowers and _card_exiled_by_void(card):
        flower = flowers[0]
        if card in combat.get('exile_pile', []):
            combat['exile_pile'].remove(card)
        card['track_persistent'] = False
        card['track_captured'] = True
        flower.setdefault('mechanical_track', []).insert(0, card)
        events.append({
            'type': 'mechanical_track_captured',
            'enemy_id': flower['id'],
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
        })
        return
    events.append({
        'type': 'card_exiled',
        'card_instance_id': card['instance_id'],
        'def_id': card['def_id'],
    })


def _sync_persistent_card_modifier(state, card, key, amount):
    amount = int(amount)
    modifiers = card.setdefault('modifiers', {})
    modifiers[key] = int(modifiers.get(key) or 0) + amount
    instance_id = str(card.get('instance_id') or '')
    deck_card = next(
        (
            item for item in state.get('player', {}).get('deck', [])
            if str(item.get('instance_id') or '') == instance_id
        ),
        None,
    )
    if deck_card is not None and deck_card is not card:
        deck_modifiers = deck_card.setdefault('modifiers', {})
        deck_modifiers[key] = int(deck_modifiers.get(key) or 0) + amount


def _actively_discard_cards(state, cards, seed, events, source='card'):
    combat = state['combat']
    discarded = []
    for card in list(cards):
        if card not in combat.get('hand', []):
            continue
        combat['hand'].remove(card)
        combat['discard_pile'].append(card)
        discarded.append(card)
        combat['active_discards_this_turn'] = int(
            combat.get('active_discards_this_turn') or 0
        ) + 1
        combat['active_discards_this_combat'] = int(
            combat.get('active_discards_this_combat') or 0
        ) + 1
        events.append({
            'type': 'card_discarded',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'reason': 'active',
            'source': source,
        })
        script = _card_values(card).get('script')
        if script in ('azalea', 'azalea_plus'):
            _gain_shield(
                state,
                6 if script == 'azalea_plus' else 4,
                events,
                source=card['def_id'],
            )
        for equipment, effect in list(_equipment_effects(combat)):
            equipment_script = str(effect.get('script') or '')
            if equipment_script == 'pearl':
                enemies = _living_enemies(combat)
                if enemies:
                    target = _rng(state, seed, 'pearl_active_discard').choice(enemies)
                    _enemy_physical_damage(
                        state,
                        target,
                        int(effect.get('amount') or 3),
                        1,
                        events,
                        'pearl',
                        values={'power_scale': 0},
                        seed=seed,
                    )
            elif equipment_script == 'magic_pearl':
                _gain_shield(
                    state,
                    int(effect.get('amount') or 0),
                    events,
                    source=equipment.get('def_id') or 'magic_pearl',
                )
    if discarded and _has_relic(state, 'discard_mine'):
        before = max(0, int(combat.get('mine_discard_total') or 0))
        after = before + len(discarded)
        combat['mine_discard_total'] = after
        step = max(1, int(STORY_RELICS['discard_mine']['amount']))
        explosions = after // step - before // step
        for _ in range(explosions):
            living = _living_enemies(combat)
            if not living:
                break
            target = _rng(state, seed, 'discard_mine').choice(living)
            _enemy_raw_damage(state, target, 20, events, 'discard_mine', player_caused=True)
    return discarded


def _apply_active_turn_card_modifiers(state, card):
    combat = state.get('combat') or {}
    if combat.get('temporary_swap_costs'):
        card.setdefault('modifiers', {})['temporary_swap_costs'] = True


def _put_in_hand(state, card, events):
    combat = state['combat']
    if len(combat['hand']) >= int(STORY_RULES['hand_limit']):
        combat['discard_pile'].append(card)
        events.append({'type': 'hand_overflow', 'count': 1, 'card_instance_ids': [card['instance_id']]})
        return False
    if combat.get('sewage_active'):
        card.setdefault('modifiers', {})['temporary_free_e'] = True
    _apply_active_turn_card_modifiers(state, card)
    combat['hand'].append(card)
    events.append({
        'type': 'card_created',
        'card_instance_id': card['instance_id'],
        'def_id': card['def_id'],
        'destination': 'hand',
    })
    return True


def _on_card_drawn(state, card, seed, events, autoplay_depth):
    combat = state['combat']
    if combat.get('sewage_active'):
        card.setdefault('modifiers', {})['temporary_free_e'] = True
    if _has_relic(state, 'quantized'):
        card.setdefault('modifiers', {})['quantized_cost_e'] = _rng(
            state,
            seed,
            f'quantized:{card["instance_id"]}',
        ).randint(0, 3)
        base_cost = _card_def(card).get('cost_e')
        if isinstance(base_cost, int):
            card['modifiers']['cost_e_delta'] = int(card['modifiers']['quantized_cost_e']) - base_cost
    values = _card_values(card)
    if combat.get('turn') == 'player':
        for source_enemy in _living_enemies_with_trait(combat, 'electric_web'):
            _apply_status(
                state,
                combat,
                'entangle',
                1,
                events,
                source=source_enemy['def_id'],
            )
    if values.get('script') == 'slimed':
        alternatives = [item for item in state['combat']['hand'] if item is not card]
        if alternatives:
            victim = _rng(state, seed, 'slimed_discard').choice(alternatives)
            state['combat']['hand'].remove(victim)
            state['combat']['discard_pile'].append(victim)
            events.append({'type': 'card_discarded', 'card_instance_id': victim['instance_id'], 'reason': 'slimed'})
    if values.get('script') == 'static_electricity':
        for hand_card in state['combat']['hand']:
            hand_card.setdefault('modifiers', {})['charge'] = int(
                hand_card.get('modifiers', {}).get('charge') or 0
            ) + 1
        events.append({'type': 'hand_charged', 'amount': 1, 'source': 'static_electricity'})
    if 'ready' in _card_tags(values) and autoplay_depth < 24:
        if _is_card_playable(state, card, automatic=True):
            target = min(_living_enemies(state['combat']), key=lambda item: (int(item['health']), item['id']), default=None)
            _play_card(
                state,
                {'card_instance_id': card['instance_id'], 'target_id': target and target['id'], 'automatic': True},
                seed,
                events,
                autoplay_depth=autoplay_depth + 1,
            )


def _record_cards_drawn(state, card_instance_ids, events):
    combat = state['combat']
    count = len(card_instance_ids)
    if not count:
        return
    combat['cards_drawn_this_combat'] = int(
        combat.get('cards_drawn_this_combat') or 0
    ) + count
    for equipment, effect in list(_equipment_effects(combat, 'draw_power')):
        threshold = max(1, int(effect.get('amount') or 1))
        previous = max(0, int(equipment.get('draw_progress') or 0))
        total = previous + count
        triggers, equipment['draw_progress'] = divmod(total, threshold)
        if triggers:
            before = int(combat.get('power') or 0)
            combat['power'] = before + triggers
            events.append({
                'type': 'status',
                'target_id': 'player',
                'status': 'power',
                'amount': triggers,
                'before': before,
                'after': int(combat['power']),
                'source': equipment.get('def_id') or 'trident',
            })


def _card_numeric_cost(value):
    """卡牌费用转数字；``'X'``（核弹/魔法球）与非法值返回 ``None``。

    线上曾因把 ``'X'`` 直接 ``int()`` 抛 ValueError（核弹在抽牌堆里时，
    「抽一张 0 费牌」的过滤器会崩掉整次出牌），这里统一兜住。
    """
    if value is None or value == '':
        return 0
    if isinstance(value, str) and value.strip().upper() == 'X':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _draw_filter_matches(card, filter_name):
    if not filter_name:
        return True
    if filter_name == 'zero_e':
        # X 费用不属于「0 费」，不能参与 zero_e 抽牌。
        return _card_numeric_cost(_card_values(card).get('cost_e')) == 0
    if filter_name == 'positive_m':
        raw_m = _card_values(card).get('cost_m')
        cost = _card_numeric_cost(raw_m)
        if cost is None:
            return isinstance(raw_m, str) and raw_m.strip().upper() == 'X'
        return cost > 0
    return False


def _card_has_positive_e_cost(card) -> bool:
    """「正 E 费」判定：``'X'``（核弹）消耗全部 E，视为正费用；非法值按 0 计。"""
    raw = _card_values(card).get('cost_e')
    cost = _card_numeric_cost(raw)
    if cost is None:
        return isinstance(raw, str) and raw.strip().upper() == 'X'
    return cost > 0


def _apply_machine_learning_void(state, card, events, source):
    combat = state.get('combat') or {}
    flowers = _mechanical_flowers(combat)
    if not flowers:
        return False
    modifiers = card.setdefault('modifiers', {})
    if modifiers.get('force_void') or 'void' in _card_tags(_card_values(card)):
        return False
    modifiers['force_void'] = True
    events.append({
        'type': 'card_modified',
        'card_instance_id': card['instance_id'],
        'modifier': 'force_void',
        'amount': 1,
        'source': source,
        'enemy_id': flowers[0]['id'],
    })
    return True


def _draw_cards(state, count, seed, events, autoplay_depth=0, card_filter=None):
    combat = state['combat']
    if combat.get('cannot_draw'):
        return []
    drawn = []
    hand_limit = max(0, int(STORY_RULES['hand_limit']))
    for _ in range(max(0, int(count))):
        # A full hand stops the draw action before touching either pile.  In
        # particular, do not burn the next card or consume a reshuffle RNG
        # stream merely because the requested batch is larger than the
        # remaining hand capacity.
        if len(combat['hand']) >= hand_limit:
            break
        if not combat['draw_pile']:
            if not combat['discard_pile']:
                break
            combat['draw_pile'] = combat['discard_pile']
            combat['discard_pile'] = []
            _rng(state, seed, 'reshuffle').shuffle(combat['draw_pile'])
            events.append({'type': 'reshuffle'})
        draw_index = next(
            (
                index
                for index in range(len(combat['draw_pile']) - 1, -1, -1)
                if _draw_filter_matches(combat['draw_pile'][index], card_filter)
            ),
            None,
        )
        if draw_index is None:
            break
        card = combat['draw_pile'].pop(draw_index)
        _apply_active_turn_card_modifiers(state, card)
        combat['hand'].append(card)
        drawn.append(card['instance_id'])
        if combat.get('draw_phase_complete'):
            _apply_machine_learning_void(
                state,
                card,
                events,
                'machine_learning_draw',
            )
        _on_card_drawn(state, card, seed, events, autoplay_depth)
        if state.get('combat') is not combat:
            # 2026-11-14：抽到「就绪」牌会立即自动打出，可能直接结束这场战斗
            # （最后一名敌人死亡 / 玩家死亡）。此时 state['combat'] 已被清空，
            # 继续写这场已经结束的战斗会 AttributeError（线上 /api/story/run/action
            # 500 的来源，见 feedback 线程「结束回合后无法继续」）。
            break
        # 魔法更快（表15 轨道使）：自己回合内每抽1张牌，旋转轨道一次。
        if combat.get('turn') == 'player' and (_orbit(combat).get('petals') or []):
            for _, draw_effect in _equipment_effects(combat, 'orbit_on_draw'):
                _rotate_orbit(
                    state,
                    max(1, int(draw_effect.get('amount') or 1)),
                    seed,
                    events,
                    source='orbit_on_draw',
                )
    if drawn and state.get('combat') is combat:
        _record_cards_drawn(state, drawn, events)
        events.append({'type': 'draw', 'count': len(drawn), 'card_instance_ids': drawn})
    return drawn


def _play_ready_cards_in_hand(state, seed, events, autoplay_depth=0):
    combat = state.get('combat') or {}
    if combat.get('turn') != 'player' or autoplay_depth >= 24:
        return
    skipped = set()
    while state.get('phase') == 'combat':
        card = next(
            (
                item for item in list(combat.get('hand', []))
                if item['instance_id'] not in skipped
                and 'ready' in _card_tags(_card_values(item))
                and _is_card_playable(state, item, automatic=True)
            ),
            None,
        )
        if card is None:
            return
        values = _card_values(card)
        if any(
            effect.get('type') in ('choose_exile', 'copy_hand_card', 'discard_to_draw_top')
            for effect in values.get('effects') or ()
        ):
            skipped.add(card['instance_id'])
            continue
        target = min(
            _living_enemies(combat),
            key=lambda item: (int(item['health']), item['id']),
            default=None,
        )
        _play_card(
            state,
            {
                'card_instance_id': card['instance_id'],
                'target_id': target and target['id'],
                'automatic': True,
            },
            seed,
            events,
            autoplay_depth=autoplay_depth + 1,
        )


def _damage_summary(values):
    values = [max(0, int(value)) for value in values]
    if not values:
        return '0D'
    if len(values) > 1 and len(set(values)) == 1:
        return f'{values[0]}D×{len(values)}'
    if len(values) == 1:
        return f'{values[0]}D'
    return f"({' + '.join(str(value) for value in values)})D"


def _enemy_physical_hit_amount(state, attacker, base_amount):
    combat = state['combat']
    amount = max(
        0,
        int(base_amount)
        + int(attacker.get('power') or 0)
        + int(attacker.get('temporary_power') or 0)
        + int(attacker.get('charging') or 0),
    )
    if int(attacker.get('weak') or 0) > 0:
        amount = math.floor(amount * 0.75)
    if int(combat.get('vulnerable') or 0) > 0:
        amount = math.floor(amount * 1.5)
    return amount


def _player_magic_shield(state, amount, events, source):
    combat = state['combat']
    shield_values = [
        max(0, int(effect.get('amount') or 0))
        for _, effect in _equipment_effects(combat, 'magic_shield')
    ]
    shield_value = max(shield_values, default=0)
    magic = max(0, int(combat.get('magic') or 0))
    amount = max(0, int(amount or 0))
    if not amount or not shield_value or not magic:
        return amount, 0
    spent = min(magic, math.ceil(amount / shield_value))
    blocked = min(amount, spent * shield_value)
    _spend_magic(state, spent, events, source='magic_shield')
    events.append({
        'type': 'player_magic_shield',
        'amount': blocked,
        'magic_spent': spent,
        'source': source,
    })
    return amount - blocked, blocked


def _halve_damage_to_player_shield(combat, amount, events, source):
    amount = max(0, int(amount or 0))
    if (
        amount <= 0
        or int(combat.get('shield') or 0) <= 0
        or not combat.get('shield_damage_halved')
    ):
        return amount, 0
    reduced = math.floor(amount / 2)
    prevented = amount - reduced
    events.append({
        'type': 'damage_prevented',
        'amount': prevented,
        'source': 'mage_beeswax',
        'damage_source': source,
    })
    return reduced, prevented


def _enchantment_prevent_player_damage(state, dealt, blocked, events, source):
    """Apply story-only invincibility and the automatic Yggdrasil book."""
    dealt = max(0, int(dealt or 0))
    blocked = max(0, int(blocked or 0))
    if dealt <= 0:
        return dealt, blocked
    combat = state.get('combat') or {}
    if int(combat.get('invincible') or 0) > 0:
        events.append({
            'type': 'damage_prevented',
            'amount': dealt,
            'source': 'invincible',
            'damage_source': source,
        })
        return 0, blocked + dealt
    health = int(state.get('player', {}).get('health') or 0)
    if dealt < health or health <= 0:
        return dealt, blocked
    book = next((
        item for item in state.get('player', {}).get('enchantment_books', [])
        if STORY_ENCHANTMENT_BOOKS.get(str(item.get('book_id') or ''), {}).get('script')
        == 'lethal_guard'
    ), None)
    if book is None:
        return dealt, blocked
    definition = STORY_ENCHANTMENT_BOOKS[book['book_id']]
    _remove_enchantment_book(state, book['instance_id'], events, reason='triggered')
    combat['invincible'] = max(1, int(combat.get('invincible') or 0))
    combat['regeneration'] = int(combat.get('regeneration') or 0) + max(
        0,
        int(definition.get('amount') or 0),
    )
    events.append({
        'type': 'enchantment_book_triggered',
        'book_id': book['book_id'],
        'book_instance_id': book['instance_id'],
        'prevented': dealt,
        'source': source,
    })
    return 0, blocked + dealt


def _player_physical_hit(state, base_amount, attacker, events, source, victim_seat=None):
    # 合作（多席位，2026-10-12）：敌方攻击（attacker 为敌、未指定受击席）
    # 同时命中全部存活席。玩家侧自伤/反射等 attacker=None（经 _player_damage
    # 规范为空 dict，2026-10-18 修复：空 dict 为假值）不扇出。
    if (
        victim_seat is None
        and attacker                            # 空 dict（无来源攻击）不扇出
        and _seat_count(state) > 1
    ):
        last = None
        for seat in _enemy_player_target_seats(state):
            with _seat_scope(state, seat):
                last = _player_physical_hit(
                    state, base_amount, attacker, events, source, victim_seat=seat)
        return last
    # 多席位（合作）：指定 victim_seat 时临时挂载该席结算，单人零影响。
    if victim_seat is not None and _seat_count(state) > 1:
        _combat_ref = state.get('combat') or {}
        if int(victim_seat) != int(_combat_ref.get('mounted_seat') or 0):
            with _seat_scope(state, int(victim_seat)):
                return _player_physical_hit(
                    state, base_amount, attacker, events, source, victim_seat=victim_seat)

    combat = state['combat']
    amount = _enemy_physical_hit_amount(state, attacker, base_amount)
    health_before = int(state['player'].get('health') or 0)
    if int(combat.get('untargetable') or 0) > 0:
        events.append({'type': 'damage_prevented', 'amount': amount, 'source': 'untargetable'})
        return 0, amount, health_before
    if int(combat.get('evade') or 0) > 0:
        combat['evade'] = max(0, int(combat['evade']) - 1)
        events.append({'type': 'evade', 'target_id': 'player', 'amount': amount})
        return 0, amount, health_before
    if combat.get('disc_active'):
        amount = math.floor(amount / 2)
    amount, beeswax_blocked = _halve_damage_to_player_shield(combat, amount, events, source)
    shield = int(combat.get('shield') or 0)
    blocked = min(shield, amount)
    combat['shield'] = shield - blocked
    amount -= blocked
    dealt, magic_blocked = _player_magic_shield(state, amount, events, source)
    if _equipment_effects(combat, 'sponge'):
        poison = math.floor(dealt / 2)
        if poison:
            _apply_status(state, combat, 'poison', poison, events, source='sponge')
        dealt = 0
    if dealt > 0 and _has_relic(state, 'fearless_pain'):
        reduction = min(dealt, _relic_amount(state, 'fearless_pain'))
        dealt -= reduction
        blocked += reduction
    phoenix_used = max(0, int(combat.get('phoenix_used') or 0))
    if dealt > 0 and phoenix_used < _relic_count(state, 'phoenix'):
        combat['phoenix_used'] = phoenix_used + 1
        blocked += dealt
        dealt = 0
        events.append({'type': 'damage_prevented', 'source': 'phoenix'})
    dealt, blocked = _enchantment_prevent_player_damage(
        state,
        dealt,
        blocked,
        events,
        source,
    )
    before = health_before
    state['player']['health'] = before - dealt
    combat['damage_taken'] = int(combat.get('damage_taken') or 0) + dealt
    if dealt and not combat.get('first_damage_taken'):
        combat['first_damage_taken'] = True
        if _has_relic(state, 'solid_barrier'):
            _gain_elixir(state, _relic_amount(state, 'solid_barrier'), events)
    combat['damage_taken_this_turn'] = int(combat.get('damage_taken_this_turn') or 0) + dealt
    return dealt, blocked + magic_blocked + beeswax_blocked, before


def _player_raw_damage(state, amount, events, source, victim_seat=None):
    # 多席位（合作）：指定 victim_seat 时临时挂载该席结算，单人零影响。
    # 注意：本函数的调用方全是玩家状态结算（中毒/流血/腐化/自伤，按席各自
    # 挂载），绝不能做"敌方攻击扇出"。
    if victim_seat is not None and _seat_count(state) > 1:
        _combat_ref = state.get('combat') or {}
        if int(victim_seat) != int(_combat_ref.get('mounted_seat') or 0):
            with _seat_scope(state, int(victim_seat)):
                return _player_raw_damage(state, amount, events, source, victim_seat=victim_seat)

    amount = max(0, int(amount))
    combat = state['combat']
    amount, beeswax_blocked = _halve_damage_to_player_shield(combat, amount, events, source)
    shield = int(combat.get('shield') or 0)
    blocked = min(shield, amount)
    combat['shield'] = shield - blocked
    amount -= blocked
    dealt, magic_blocked = _player_magic_shield(state, amount, events, source)
    if dealt > 0 and _has_relic(state, 'fearless_pain'):
        reduction = min(dealt, _relic_amount(state, 'fearless_pain'))
        dealt -= reduction
        blocked += reduction
    phoenix_used = max(0, int(combat.get('phoenix_used') or 0))
    if dealt > 0 and phoenix_used < _relic_count(state, 'phoenix'):
        combat['phoenix_used'] = phoenix_used + 1
        blocked += dealt
        dealt = 0
        events.append({'type': 'damage_prevented', 'source': 'phoenix'})
    dealt, blocked = _enchantment_prevent_player_damage(
        state,
        dealt,
        blocked,
        events,
        source,
    )
    before = int(state['player']['health'])
    state['player']['health'] = before - dealt
    combat['damage_taken'] = int(combat.get('damage_taken') or 0) + dealt
    combat['damage_taken_this_turn'] = int(combat.get('damage_taken_this_turn') or 0) + dealt
    if dealt and not combat.get('first_damage_taken'):
        combat['first_damage_taken'] = True
        if _has_relic(state, 'solid_barrier'):
            _gain_elixir(state, _relic_amount(state, 'solid_barrier'), events)
    events.append({
        'type': 'player_damage',
        'amount': dealt,
        'hits': 1,
        'hit_index': 1,
        'hit_count': 1,
        'history': [{
            'before': before,
            'after': int(state['player']['health']),
            'blocked': blocked + magic_blocked + beeswax_blocked,
        }],
        'source': source,
        'attacker_id': None,
        # 多席位：事件生成时挂载席=受害席。
        **({'seat': int(combat.get('mounted_seat') or 0)} if _seat_count(state) > 1 else {}),
    })
    return dealt


def _player_damage(state, amount, hits, events, source, attacker=None, victim_seat=None):
    # 合作（多席位，2026-10-12）：敌方攻击（attacker 为敌、未指定受击席）
    # 同时命中全部存活席。玩家侧自伤/反射等 attacker=None 的调用不受影响
    # （2026-10-18 修复：防止规范成空 dict 后被内层误判为敌方攻击而扇出）。
    if (
        victim_seat is None
        and attacker                            # None 不扇出（反射/自伤）
        and _seat_count(state) > 1
    ):
        last = None
        for seat in _enemy_player_target_seats(state):
            with _seat_scope(state, seat):
                last = _player_damage(
                    state, amount, hits, events, source,
                    attacker=attacker, victim_seat=seat)
        return last
    # 多席位（合作）：指定 victim_seat 时临时挂载该席结算，单人零影响。
    if victim_seat is not None and _seat_count(state) > 1:
        _combat_ref = state.get('combat') or {}
        if int(victim_seat) != int(_combat_ref.get('mounted_seat') or 0):
            with _seat_scope(state, int(victim_seat)):
                return _player_damage(
                    state, amount, hits, events, source,
                    attacker=attacker, victim_seat=victim_seat)

    attacker = attacker or {}
    total = 0
    hit_count = max(1, int(hits))
    for hit_index in range(1, hit_count + 1):
        # victim_seat 透传给单段结算，避免内层再次按"敌方攻击扇出"重复命中。
        dealt, blocked, before = _player_physical_hit(
            state, amount, attacker, events, source,
            victim_seat=victim_seat if _seat_count(state) > 1 else None)
        total += dealt
        after = int(state['player']['health'])
        events.append({
            'type': 'player_damage',
            'amount': dealt,
            'hits': 1,
            'hit_index': hit_index,
            'hit_count': hit_count,
            'history': [{'before': before, 'after': after, 'blocked': blocked}],
            'before': before,
            'after': after,
            'source': source,
            'attacker_id': attacker.get('id'),
            # 多席位：事件生成时挂载席=受害席。
            **({'seat': int((state.get('combat') or {}).get('mounted_seat') or 0)} if _seat_count(state) > 1 else {}),
        })
        if attacker and int(attacker.get('health') or 0) > 0:
            for equipment, effect in list(_equipment_effects(state['combat'], 'static_on_attacked')):
                _apply_static(
                    state,
                    attacker,
                    max(0, int(effect.get('amount') or 0)),
                    events,
                    source=equipment.get('def_id') or 'battery',
                )
        if dealt and int(combat_reflection := state['combat'].get('reflection') or 0) > 0 and attacker:
            _enemy_raw_damage(
                state,
                attacker,
                combat_reflection,
                events,
                'reflection',
                player_caused=True,
            )
        salt_multipliers = state['combat'].get('salt_multipliers') or []
        if dealt > 0 and attacker and int(attacker.get('health') or 0) > 0 and salt_multipliers:
            multiplier = max(1, int(salt_multipliers.pop(0)))
            _enemy_raw_damage(
                state,
                attacker,
                dealt * multiplier,
                events,
                'salt',
                player_caused=True,
            )
        if dealt > 0 and attacker and int(attacker.get('health') or 0) > 0:
            vampire = max(0, int(attacker.get('vampire') or 0))
            if vampire:
                before_health = int(attacker['health'])
                attacker['health'] = min(
                    int(attacker.get('max_health') or before_health),
                    before_health + dealt * vampire,
                )
                events.append({
                    'type': 'enemy_heal',
                    'enemy_id': attacker['id'],
                    'amount': int(attacker['health']) - before_health,
                    'before': before_health,
                    'after': int(attacker['health']),
                    'source': 'vampire',
                })
            if 'bloodthirsty' in STORY_ENEMIES.get(attacker.get('def_id'), {}).get('traits', ()):
                before_power = int(attacker.get('power') or 0)
                attacker['power'] = before_power + 1
                events.append({
                    'type': 'enemy_gain',
                    'enemy_id': attacker['id'],
                    'effect_kind': 'power',
                    'amount': 1,
                    'before': before_power,
                    'after': int(attacker['power']),
                    'source': 'bloodthirsty',
                })
    return total


def _clear_enemy_power(enemy, events, source):
    """Clear an enemy's Power and Temporary Power, reporting both changes."""
    before_power = max(0, int(enemy.get('power') or 0))
    if before_power:
        enemy['power'] = 0
        events.append({
            'type': 'status_cleared',
            'target_id': enemy['id'],
            'status': 'power',
            'before': before_power,
            'after': 0,
            'source': source,
        })
    before_temporary = max(0, int(enemy.get('temporary_power') or 0))
    if before_temporary:
        enemy['temporary_power'] = 0
        events.append({
            'type': 'status_cleared',
            'target_id': enemy['id'],
            'status': 'temporary_power',
            'before': before_temporary,
            'after': 0,
            'source': source,
        })


def _apply_enemy_lethal_rules(state, enemy, before, dealt, events):
    """Apply one-use enemy survival mechanics and return recorded damage."""
    after = before - dealt
    if (
        dealt > 0
        and after <= _PSIONIC_SUSTAIN_TRIGGER_HEALTH
        and int(enemy.get('psionic_sustain') or 0) > 0
        and any(
            item.get('def_id') == 'termite_mound'
            for item in _living_enemies(state['combat'])
        )
    ):
        enemy['health'] = 1
        if not enemy.get('psionic_sustain_revive_pending'):
            # 表格14 R64：眩晕1回合，并失去所有力量（复活回满H与狂暴层力量在
            # 眩晕结束时结算，见 _enemy_turn）。
            enemy['stun'] = max(1, int(enemy.get('stun') or 0))
            _clear_enemy_power(enemy, events, 'psionic_sustain')
            enemy['psionic_sustain_revive_pending'] = True
            events.append({
                'type': 'enemy_survived',
                'enemy_id': enemy['id'],
                'source': 'psionic_sustain',
            })
        return max(0, before - 1)
    if after > 0:
        enemy['health'] = after
        return dealt
    script = STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
    if script == 'bandage_beetle' and enemy.get('bandage_triggered'):
        # The durable marker is authoritative even if an older/stale state
        # accidentally restores the visible stack counter.
        enemy['bandage'] = 0
    elif script == 'bandage_beetle' and int(enemy.get('bandage') or 0) > 0:
        enemy['bandage'] = 0
        enemy['health'] = 1
        enemy['bandage_triggered'] = True
        enemy['bandage_invincible_pending'] = True
        enemy['invincible'] = 1
        enemy['forced_move_index'] = 2
        events.append({'type': 'enemy_survived', 'enemy_id': enemy['id'], 'source': 'bandage'})
        return max(0, before - 1)
    if script == 'shiny_ladybug' and not enemy.get('yggdrasil_used'):
        enemy['yggdrasil_used'] = True
        enemy['yggdrasil_revive_pending'] = True
        enemy['invincible'] = 1
        enemy['stun'] = max(1, int(enemy.get('stun') or 0))
        enemy['health'] = 1
        events.append({'type': 'enemy_survived', 'enemy_id': enemy['id'], 'source': 'yggdrasil_power'})
        return max(0, before - 1)
    enemy['health'] = before - dealt
    return dealt


def _connected_enemies(combat, enemy):
    if not _enemy_has_trait(enemy, 'psionic_connection'):
        return []
    connected = _living_enemies_with_trait(combat, 'psionic_connection')
    if len(connected) <= 1:
        return []
    return [enemy] + [item for item in connected if item is not enemy]


def _split_damage(amount, targets):
    if not targets:
        return []
    quotient, remainder = divmod(max(0, int(amount)), len(targets))
    return [quotient + (1 if index < remainder else 0) for index in range(len(targets))]


def _enemy_magic_shield(enemy, amount, events, source):
    amount = max(0, int(amount))
    shield_value = max(0, int(enemy.get('magic_shield') or 0))
    magic = max(0, int(enemy.get('magic') or 0))
    if not amount or not shield_value or not magic or int(enemy.get('magic_shield_disabled') or 0) > 0:
        return amount, 0
    spent = min(magic, math.ceil(amount / shield_value))
    blocked = min(amount, spent * shield_value)
    enemy['magic'] = magic - spent
    events.append({
        'type': 'enemy_magic_shield',
        'enemy_id': enemy['id'],
        'amount': blocked,
        'magic_spent': spent,
        'source': source,
    })
    return amount - blocked, blocked


def _record_enemy_health_damage(enemy, dealt):
    if dealt <= 0:
        return
    enemy['damage_taken_round'] = int(enemy.get('damage_taken_round') or 0) + dealt
    if STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script') == 'fossil':
        enemy['fossil_awaken_pending'] = True


def _clear_rat_hidden(rat, source, events):
    """清掉机械鼠的隐藏层数；只在确实清掉时播报一次（反馈 #111）。"""
    before = int(rat.get('hidden') or 0)
    if before <= 0:
        return False
    rat['hidden'] = 0
    rat.pop('hidden_fresh', None)
    events.append({
        'type': 'status_cleared',
        'target_id': rat.get('id'),
        'status': 'hidden',
        'before': before,
        'source': source,
    })
    return True


def _reveal_rat_from_cover(state, cover, events):
    for rat in _living_enemies(state['combat']):
        if (
            STORY_ENEMIES.get(rat.get('def_id'), {}).get('script')
            != 'mechanical_rat'
            or rat.get('hidden_cover_id') != cover.get('id')
            or int(rat.get('hidden') or 0) <= 0
        ):
            continue
        _clear_rat_hidden(rat, cover.get('id'), events)


def _reveal_rats_without_living_cover(state, events):
    """兜底：记录里的掩体已经不在场上时，机械鼠不该继续隐藏（反馈 #111）。

    掩体被毒伤等非「被打」路径带走时不会经过 _enemy_raw_damage 的显形判定，
    这里按鼠身上记录的 hidden_cover_id 复核，且只在隐藏层数真的还在时才播报。
    """
    combat = state.get('combat') or {}
    living_cover_ids = {
        enemy.get('id')
        for enemy in _living_enemies(combat)
        if STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script') == 'brick_pile'
        and bool(enemy.get('cover_enemy'))
    }
    for rat in _living_enemies(combat):
        if (
            STORY_ENEMIES.get(rat.get('def_id'), {}).get('script') != 'mechanical_rat'
            or int(rat.get('hidden') or 0) <= 0
        ):
            continue
        cover_id = rat.get('hidden_cover_id')
        if cover_id and cover_id not in living_cover_ids:
            _clear_rat_hidden(rat, cover_id, events)


def _after_enemy_health_damage(state, enemy, dealt, events):
    if dealt <= 0 or int(enemy.get('health') or 0) <= 0:
        return
    script = STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
    if script != 'chimney':
        return
    threshold = max(1, int(enemy.get('injured_summon') or 100))
    progress = max(0, int(enemy.get('smoke_damage_progress') or 0)) + int(dealt)
    summon_count, enemy['smoke_damage_progress'] = divmod(progress, threshold)
    for _ in range(summon_count):
        _summon_enemy(
            state,
            'smoke',
            events,
            actor_id=enemy['id'],
            source_definition_id=enemy['def_id'],
        )
    if summon_count:
        events.append({
            'type': 'chimney_smoke_triggered',
            'enemy_id': enemy['id'],
            'count': summon_count,
            'remaining_damage': int(enemy['smoke_damage_progress']),
        })


def _propagate_centipede_linked(state, enemy, dealt, events):
    """紧连：受到伤害（含致死一击）时相邻体节承受一半实际伤害。"""
    if not dealt or STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script') != 'centipede':
        return
    enemies = state['combat']['enemies']
    try:
        index = enemies.index(enemy)
    except ValueError:
        return
    for adjacent_index in (index - 1, index + 1):
        if 0 <= adjacent_index < len(enemies):
            adjacent = enemies[adjacent_index]
            if STORY_ENEMIES.get(adjacent.get('def_id'), {}).get('script') == 'centipede':
                _enemy_raw_damage(
                    state,
                    adjacent,
                    math.floor(dealt / 2),
                    events,
                    'linked',
                    propagate=True,
                )


def _enemy_raw_damage(
    state,
    enemy,
    amount,
    events,
    source,
    propagate=False,
    player_caused=False,
):
    if not enemy or int(enemy.get('health') or 0) <= 0:
        return 0
    amount = max(0, int(amount))
    if player_caused and not propagate and _has_relic(state, 'frenzy_relic'):
        amount = math.floor(amount * _relic_multiplier(state, 'frenzy_relic'))
    connected = [] if propagate else _connected_enemies(state['combat'], enemy)
    if connected:
        return sum(
            _enemy_raw_damage(
                state,
                target,
                share,
                events,
                source,
                propagate=True,
                player_caused=player_caused,
            )
            for target, share in zip(connected, _split_damage(amount, connected))
        )
    if int(enemy.get('invincible') or 0) > 0:
        events.append({
            'type': 'enemy_damage',
            'enemy_id': enemy['id'],
            'amount': 0,
            'hits': 1,
            'hit_index': 1,
            'hit_count': 1,
            'history': [{'before': int(enemy['health']), 'after': int(enemy['health']), 'blocked': max(0, int(amount))}],
            'before': int(enemy['health']),
            'after': int(enemy['health']),
            'source': source,
        })
        return 0
    amount, magic_blocked = _enemy_magic_shield(enemy, amount, events, source)
    shield = int(enemy.get('shield') or 0)
    blocked = min(shield, amount)
    enemy['shield'] = shield - blocked
    dealt = amount - blocked
    incoming_health_damage = dealt
    before = int(enemy['health'])
    dealt = _apply_enemy_lethal_rules(state, enemy, before, dealt, events)
    _record_enemy_health_damage(enemy, dealt)
    damage_event = {
        'type': 'enemy_damage',
        'enemy_id': enemy['id'],
        'amount': dealt,
        'hits': 1,
        'hit_index': 1,
        'hit_count': 1,
        'history': [{'before': before, 'after': int(enemy['health']), 'blocked': blocked + magic_blocked}],
        'before': before,
        'after': int(enemy['health']),
        'source': source,
    }
    if before > 0 and int(enemy.get('health') or 0) <= 0:
        damage_event['lethal'] = True
    events.append(damage_event)
    if (
        incoming_health_damage > 0
        and STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
        == 'brick_pile'
        and bool(enemy.get('cover_enemy'))
    ):
        # 反馈 #111：掩体挨打就该暴露躲藏的机械鼠，一击致死也要生效，
        # 所以这条判定必须排在下面的致死分支之前。
        _reveal_rat_from_cover(state, enemy, events)
    if int(enemy.get('health') or 0) <= 0:
        if not propagate:
            _propagate_centipede_linked(state, enemy, dealt, events)
        return dealt
    _after_enemy_health_damage(state, enemy, dealt, events)
    if dealt and STORY_ENEMIES[enemy['def_id']].get('script') == 'swell':
        enemy['temporary_power'] = int(enemy.get('temporary_power') or 0) + 1
    if not propagate:
        _propagate_centipede_linked(state, enemy, dealt, events)
    return dealt


def _apply_static(state, enemy, amount, events, source='card'):
    if not enemy or int(enemy.get('health') or 0) <= 0:
        return 0
    amount = max(0, int(amount or 0))
    if not amount:
        return 0
    before = max(0, int(enemy.get('static') or 0))
    enemy['static'] = before + amount
    events.append({
        'type': 'status',
        'target_id': enemy['id'],
        'status': 'static',
        'amount': amount,
        'before': before,
        'after': int(enemy['static']),
        'source': source,
    })
    return amount


def _trigger_static_equipment(state, enemy, stacks, seed, events):
    combat = state['combat']
    events.append({
        'type': 'static_triggered',
        'enemy_id': enemy.get('id'),
        'amount': max(0, int(stacks or 0)),
    })
    for equipment, effect in list(_equipment_effects(combat, 'static_damage')):
        _enemy_raw_damage(
            state,
            enemy,
            max(0, int(effect.get('amount') or 0)),
            events,
            equipment.get('def_id') or 'ruby',
            player_caused=True,
        )
    for equipment, effect in list(_equipment_effects(combat, 'static_shield')):
        _gain_shield(
            state,
            max(0, int(effect.get('amount') or 0)),
            events,
            source=equipment.get('def_id') or 'mage_ruby',
        )
    for _, effect in list(_equipment_effects(combat, 'static_magic')):
        _gain_magic(state, max(0, int(effect.get('amount') or 0)), events)
    for _, effect in list(_equipment_effects(combat, 'static_draw')):
        _draw_cards(
            state,
            max(0, int(effect.get('amount') or 0)),
            seed,
            events,
        )


def _trigger_enemy_static_once(state, enemy, seed, events, source='static'):
    if not enemy or int(enemy.get('health') or 0) <= 0:
        return 0
    stacks = max(0, int(enemy.get('static') or 0))
    if stacks <= 0:
        return 0
    preserve = max(0, int(enemy.get('static_preserve') or 0))
    if preserve:
        enemy['static_preserve'] = preserve - 1
    else:
        enemy['static'] = 0
    dealt = _enemy_raw_damage(
        state,
        enemy,
        stacks,
        events,
        source,
        player_caused=True,
    )
    _trigger_static_equipment(state, enemy, stacks, seed, events)
    events.append({
        'type': 'static_triggered_once',
        'enemy_id': enemy.get('id'),
        'amount': stacks,
        'dealt': dealt,
        'preserved': bool(preserve),
    })
    return dealt


def _enemy_electric_damage(state, enemy, amount, hits, seed, events, source):
    if not enemy or int(enemy.get('health') or 0) <= 0:
        return 0
    combat = state['combat']
    hit_count = max(1, int(hits or 1))
    base_amount = max(0, int(amount or 0))
    total = 0
    for hit_index in range(1, hit_count + 1):
        if int(enemy.get('health') or 0) <= 0:
            break
        current = math.floor(
            base_amount * float(combat.get('turn_damage_multiplier') or 1)
        )
        static = max(0, int(enemy.get('static') or 0))
        if static > 0 and int(enemy.get('static_hold') or 0) > 0:
            static = 0
        if static <= 0:
            boost = sum(
                max(0, int(effect.get('amount') or 0))
                for _, effect in _equipment_effects(combat, 'static_boost')
            )
            applied = math.floor(current * (100 + boost) / 100)
            _apply_static(state, enemy, applied, events, source='electric_damage')
            events.append({
                'type': 'electric_damage',
                'enemy_id': enemy['id'],
                'amount': 0,
                'static_applied': applied,
                'hit_index': hit_index,
                'hit_count': hit_count,
                'source': source,
            })
            for _, effect in list(_equipment_effects(combat, 'electric_hit_static')):
                _apply_static(
                    state,
                    enemy,
                    max(0, int(effect.get('amount') or 0)),
                    events,
                    source='fractal_lightning',
                )
            if _equipment_effects(combat, 'electric_hit_trigger_static'):
                _trigger_enemy_static_once(
                    state,
                    enemy,
                    seed,
                    events,
                    source='usain_bolt',
                )
            continue
        enemy['static'] = 0
        dealt = _enemy_raw_damage(
            state,
            enemy,
            current + static,
            events,
            source,
            player_caused=True,
        )
        total += dealt
        events.append({
            'type': 'electric_damage',
            'enemy_id': enemy['id'],
            'amount': dealt,
            'static_consumed': static,
            'hit_index': hit_index,
            'hit_count': hit_count,
            'source': source,
        })
        _trigger_static_equipment(state, enemy, static, seed, events)
        for _, effect in list(_equipment_effects(combat, 'electric_hit_static')):
            _apply_static(
                state,
                enemy,
                max(0, int(effect.get('amount') or 0)),
                events,
                source='fractal_lightning',
            )
        if _equipment_effects(combat, 'electric_hit_trigger_static'):
            _trigger_enemy_static_once(
                state,
                enemy,
                seed,
                events,
                source='usain_bolt',
            )
    return total


def _player_attack_effect_segment(state, effect, target, context):
    """Return the base damage and hit count for one card attack effect."""
    combat = state['combat']
    effect_type = str(effect.get('type') or '')
    amount = int(effect.get('amount') or 0)
    if effect_type == 'damage':
        base_amount = amount
        hits = max(1, int(effect.get('hits') or 1))
    elif effect_type == 'damage_per_status':
        base_amount = amount
        hits = int(effect.get('base_hits') or 0) + _status_count(target)
    elif effect_type == 'damage_per_active_discard':
        base_amount = amount + int(combat.get('active_discards_this_combat') or 0)
        hits = 1
    elif effect_type == 'damage_from_shield':
        base_amount = (
            int(combat.get('shield') or 0) * amount
            + int(effect.get('bonus') or 0)
        )
        hits = 1
    elif effect_type == 'damage_per_elixir':
        base_amount = amount
        hits = int(context.get('x_cost') or 0)
    elif effect_type == 'damage_per_rotation':
        # 相对论（表15 轨道使）：基础伤害 ×（1+本回合已旋转次数）。
        base_amount = amount
        hits = 1 + int((state.get('combat', {}).get('orbit') or {}).get('rotations_this_turn') or 0)
    else:
        return None
    # 卡牌威力（附魔书「伤害+D」）只加成第一段（2026-10-13 设计，与多人
    # 9.27 口径一致）：不再按 ceil(D/段数) 分摊到每段（GB-206 旧口径），
    # 基础段值保持干净，首段加成由 _enemy_physical_damage / 预测读取
    # enchantment_damage_bonus 字段实现。
    return max(0, base_amount), max(0, hits)


def _player_power_bonus(state, effect=None):
    """威力（力量）加成（2026-10-13 设计）：加在每一攻击段上（此前只加
    首段）。power_scale=0 的效果（如珍珠装备伤）不享受威力。"""
    effect = effect or {}
    power_scale = int(effect['power_scale']) if 'power_scale' in effect else 1
    if power_scale <= 0:
        return 0
    combat = state['combat']
    power = int(combat.get('power') or 0) + int(combat.get('temporary_power') or 0)
    return max(0, power * power_scale)


def _player_attack_hit_amount(
    state,
    enemy,
    base_amount,
    effect=None,
    attack_multiplier=1,
    power_bonus=0,
):
    """Apply shared player-side and target-side modifiers to one physical hit."""
    combat = state['combat']
    effect = effect or {}
    # 威力（力量）按 2026-10-13 设计加在每一段：调用方对全部段传入
    # power_bonus（power_scale=0 的效果由 _player_power_bonus 返回 0）。
    amount = max(0, int(base_amount) + max(0, int(power_bonus)))
    amount = math.floor(amount * float(attack_multiplier or 1))
    amount = math.floor(amount * float(combat.get('turn_damage_multiplier') or 1))
    if effect.get('damage_multiplier'):
        amount = math.floor(amount * float(effect['damage_multiplier']))
    if _has_relic(state, 'frenzy_relic'):
        amount = math.floor(
            amount * _relic_multiplier(state, 'frenzy_relic')
        )
    if int(combat.get('weak') or 0) > 0:
        amount = math.floor(amount * 0.75)
    if int(enemy.get('vulnerable') or 0) > 0:
        amount = math.floor(amount * 1.5)
    return max(0, amount)


def _enemy_special_damage_amount(enemy, amount, consume=False):
    amount = max(0, int(amount))
    if amount <= 0:
        return 0
    if int(enemy.get('hidden') or 0) > 0:
        amount = min(amount, 1)
    evil_eye = int(enemy.get('evil_eye') or 0)
    if evil_eye > 0:
        if amount >= 10:
            amount = max(0, amount - 9)
            if consume:
                enemy['evil_eye'] = evil_eye - 1
        else:
            amount = 1
    hard_shell = max(0, int(enemy.get('hard_shell') or 0))
    if hard_shell:
        amount = max(0, amount - hard_shell)
    disc = max(0, int(enemy.get('disc') or 0))
    if disc:
        amount = math.floor(amount / disc)
    return amount


def _trigger_enemy_attack_reactions(state, enemy, amount, events, source):
    if amount <= 0 or not enemy or int(enemy.get('health') or 0) <= 0:
        return
    combat = state['combat']
    toxic = max(0, int(enemy.get('toxic_reflection') or 0))
    if toxic:
        _apply_status(state, combat, 'poison', toxic, events, source='toxic_reflection')
    if max(0, int(enemy.get('magic_reflection') or 0)):
        reflection_before = int(enemy['magic_reflection'])
        enemy['magic_reflection'] = reflection_before - 1
        before = int(enemy.get('magic') or 0)
        enemy['magic'] = before + 1
        events.append({
            'type': 'enemy_gain',
            'enemy_id': enemy['id'],
            'effect_kind': 'magic',
            'amount': 1,
            'before': before,
            'after': int(enemy['magic']),
            'source': 'magic_reflection',
        })
        events.append({
            'type': 'status_decay',
            'target_id': enemy['id'],
            'status': 'magic_reflection',
            'before': reflection_before,
            'after': int(enemy['magic_reflection']),
            'source': 'magic_reflection',
        })
    if _enemy_has_trait(enemy, 'nest_instinct'):
        for ally in _living_enemies(combat):
            before = int(ally.get('temporary_power') or 0)
            ally['temporary_power'] = before + 1
            events.append({
                'type': 'enemy_gain',
                'enemy_id': ally['id'],
                'effect_kind': 'temporary_power',
                'amount': 1,
                'before': before,
                'after': int(ally['temporary_power']),
                'source': 'nest_instinct',
            })


def _enemy_physical_damage(
    state,
    enemy,
    base_amount,
    hits,
    events,
    source,
    values=None,
    attack_multiplier=1,
    seed=None,
):
    combat = state['combat']
    values = values or {}
    hit_count = max(0, int(hits))
    if hit_count <= 0:
        return 0
    # 力量（combat power）加在每一段；卡牌威力（附魔书伤害+D）只加首段
    # （2026-10-13 设计：两者口径不同）。
    power_bonus = _player_power_bonus(state, values)
    enchant_bonus = max(0, int(values.get('enchantment_damage_bonus') or 0))
    base_hit_amount = _player_attack_hit_amount(
        state,
        enemy,
        base_amount,
        values,
        attack_multiplier=attack_multiplier,
        power_bonus=power_bonus,
    )
    first_hit_amount = (
        _player_attack_hit_amount(
            state,
            enemy,
            base_amount,
            values,
            attack_multiplier=attack_multiplier,
            power_bonus=power_bonus + enchant_bonus,
        )
        if enchant_bonus > 0
        else base_hit_amount
    )
    tags = _card_tags(values)
    precise = 'precise' in tags
    total = 0
    resolved_hit = False
    for hit_index in range(1, hit_count + 1):
        if int(enemy.get('health') or 0) <= 0:
            break
        hit_amount = first_hit_amount if hit_index == 1 else base_hit_amount
        evade = max(0, int(enemy.get('evade') or 0))
        if evade > 0:
            enemy['evade'] = evade - 1
            if precise:
                reduced = int(math.ceil(hit_amount / 2))
                prevented = max(0, hit_amount - reduced)
                hit_amount = reduced
            else:
                prevented = hit_amount
            events.append({
                'type': 'evade',
                'target_id': enemy['id'],
                'amount': prevented,
                'source': source,
                'precision': precise,
                'hit_index': hit_index,
                'hit_count': hit_count,
            })
            if not precise:
                before = int(enemy['health'])
                events.append({
                    'type': 'enemy_damage',
                    'enemy_id': enemy['id'],
                    'amount': 0,
                    'hits': 1,
                    'hit_index': hit_index,
                    'hit_count': hit_count,
                    'history': [{
                        'before': before,
                        'after': before,
                        'blocked': prevented,
                    }],
                    'before': before,
                    'after': before,
                    'source': source,
                })
                continue
        resolved_hit = True
        amount = _enemy_special_damage_amount(enemy, hit_amount, consume=True)
        connected = _connected_enemies(combat, enemy)
        if connected:
            split_total = 0
            for target, share in zip(connected, _split_damage(amount, connected)):
                split_total += _enemy_raw_damage(
                    state,
                    target,
                    share,
                    events,
                    source,
                    propagate=True,
                    player_caused=False,
                )
            total += split_total
            _trigger_enemy_attack_reactions(state, enemy, amount, events, source)
            continue
        amount, magic_blocked = _enemy_magic_shield(enemy, amount, events, source)
        shield = int(enemy.get('shield') or 0)
        invincible = int(enemy.get('invincible') or 0) > 0
        blocked = amount if invincible else min(shield, amount)
        if not invincible:
            enemy['shield'] = shield - blocked
        dealt = 0 if invincible else amount - blocked
        incoming_health_damage = dealt
        before = int(enemy['health'])
        dealt = _apply_enemy_lethal_rules(state, enemy, before, dealt, events)
        _record_enemy_health_damage(enemy, dealt)
        total += dealt
        after = int(enemy['health'])
        damage_event = {
            'type': 'enemy_damage',
            'enemy_id': enemy['id'],
            'amount': dealt,
            'hits': 1,
            'hit_index': hit_index,
            'hit_count': hit_count,
            'history': [{'before': before, 'after': after, 'blocked': blocked + magic_blocked}],
            'before': before,
            'after': after,
            'source': source,
        }
        if before > 0 and after <= 0:
            damage_event['lethal'] = True
        events.append(damage_event)
        if (
            incoming_health_damage > 0
            and STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
            == 'brick_pile'
            and bool(enemy.get('cover_enemy'))
        ):
            # 反馈 #111：多段攻击里第一段就把掩体打死时，机械鼠同样要显形。
            _reveal_rat_from_cover(state, enemy, events)
        if after <= 0:
            _propagate_centipede_linked(state, enemy, dealt, events)
            break
        _after_enemy_health_damage(state, enemy, dealt, events)
        reflection = int(enemy.get('reflection') or 0)
        if reflection > 0 and amount > 0:
            _player_damage(state, reflection, 1, events, 'reflection')
        _trigger_enemy_attack_reactions(state, enemy, amount, events, source)
        _propagate_centipede_linked(state, enemy, dealt, events)
    if resolved_hit:
        _trigger_blade(state, enemy, events)
    if not resolved_hit:
        return total
    if int(enemy.get('health') or 0) <= 0:
        return total
    definition = STORY_ENEMIES[enemy['def_id']]
    if 'swell' in definition.get('traits', ()):
        enemy['temporary_power'] = int(enemy.get('temporary_power') or 0) + 1
    if 'charged' in definition.get('traits', ()):
        charge = max(0, int(enemy.get('charged') or 0))
        if charge:
            for hand_card in combat.get('hand', []):
                hand_card.setdefault('modifiers', {})['charge'] = int(
                    hand_card.get('modifiers', {}).get('charge') or 0
                ) + charge
            events.append({
                'type': 'hand_charged',
                'amount': charge,
                'source': enemy['def_id'],
            })
    if definition.get('script') == 'random_intent' and len(definition.get('moves') or ()) > 1:
        current = int(enemy.get('move_index') or 0) % len(definition['moves'])
        choices = [index for index in range(len(definition['moves'])) if index != current]
        if choices:
            enemy['move_index'] = (
                _rng(state, seed, f'chaos:{enemy["id"]}').choice(choices)
                if seed is not None
                else choices[0]
            )
            events.append({'type': 'enemy_intent_changed', 'enemy_id': enemy['id'], 'reason': 'chaos'})
    return total


def _resolve_player_death(state, events):
    if int(state['player'].get('health') or 0) > 0:
        return False
    # 多席位（合作）：单席倒地不判负——倒地席退出行动，其余席位继续。
    if _seat_count(state) > 1:
        downed_seat = int((state.get('combat') or {}).get('mounted_seat') or 0)
        if any(
            seat != downed_seat
            and int(state['players'][seat].get('health') or 0) > 0
            for seat in range(_seat_count(state))
        ):
            if not state.get('flags', {}).get(f'coop_seat_downed_{downed_seat}'):
                state.setdefault('flags', {})[f'coop_seat_downed_{downed_seat}'] = True
                events.append({'type': 'seat_downed', 'seat': downed_seat})
            return False
    flags = state.setdefault('flags', {})
    used_leaves = max(0, int(flags.get('world_tree_leaf_used') or 0))
    if used_leaves < _relic_count(state, 'world_tree_leaf'):
        flags['world_tree_leaf_used'] = used_leaves + 1
        state['player']['health'] = int(state['player']['max_health'])
        combat = state.get('combat') or {}
        for key in (
            'weak', 'vulnerable', 'fragile', 'poison', 'stun', 'broken',
            'toxic_poison', 'stagnation', 'bleed', 'fire', 'blockade',
        ):
            combat[key] = 0
        events.append({
            'type': 'revive',
            'source': 'world_tree_leaf',
            'charge': used_leaves + 1,
            'charges': _relic_count(state, 'world_tree_leaf'),
        })
        return False
    state['player']['health'] = 0
    state['phase'] = 'game_over'
    events.append({'type': 'game_over'})
    return True


def _surrender_run(state, events):
    if state.get('phase') in ('complete', 'game_over'):
        _fail('STORY_RUN_ENDED', '旅程已经结束')
    if state.get('phase') == 'journey_setup':
        _fail('SURRENDER_NOT_ALLOWED', '当前无法投降')
    player = state.setdefault('player', {})
    before = int(player.get('health') or 0)
    player['health'] = 0
    state['phase'] = 'game_over'
    state.pop('pending_deck_operations', None)
    combat = state.get('combat')
    if isinstance(combat, dict):
        combat.pop('pending_card_choice', None)
        combat['turn'] = 'ended'
    state.pop('recovery_checkpoint', None)
    events.append({
        'type': 'player_damage',
        'amount': max(0, before),
        'source': 'surrender',
        'source_definition_id': 'surrender',
        'history': [{'before': before, 'after': 0, 'blocked': 0}],
    })
    events.append({'type': 'story_surrender'})
    events.append({'type': 'game_over'})


def _must_play_attack_card(state, card, value_resolver=None):
    resolve = value_resolver or _card_values
    if not _has_relic(state, 'frenzy_relic'):
        return False
    if resolve(card).get('type') == 'thorn':
        return False
    return any(
        resolve(hand_card).get('type') == 'thorn'
        for hand_card in (state.get('combat') or {}).get('hand', [])
    )


def _must_play_flagged_card(state, card, value_resolver=None):
    """恶魔的瘟疫（表15）：此牌在手牌中且可支付费用时，必须先打出此牌。"""
    resolve = value_resolver or _card_values
    combat = state.get('combat') or {}
    values = resolve(card)
    if values.get('must_play_first'):
        return False
    for hand_card in combat.get('hand', []):
        if hand_card is card:
            continue
        hand_values = resolve(hand_card)
        if not hand_values.get('must_play_first'):
            continue
        cost = max(0, int(hand_values.get('cost_e') or 0))
        extra = 0
        if int(combat.get('elixir') or 0) >= cost + extra:
            return True
    return False


def _is_card_playable(state, card, automatic=False, value_resolver=None):
    resolve = value_resolver or _card_values
    combat = state.get('combat') or {}
    values = resolve(card)
    tags = _card_tags(values)
    if (
        'unplayable' in tags
        or combat.get('turn') != 'player'
        or combat.get('opening_redraw_pending')
        or combat.get('pending_card_choice')
        or (not automatic and _must_play_attack_card(state, card, resolve))
        or (not automatic and _must_play_flagged_card(state, card, resolve))
        or (
            values.get('type') == 'thorn'
            and int(combat.get('attack_blocked') or 0) > 0
        )
    ):
        return False
    if values.get('requires_empty_orbit') and _orbit_count(combat) > 0:
        return False
    if (
        values.get('script') == 'requires_no_last_turn_damage'
        and int(combat.get('damage_taken_last_turn') or 0) > 0
    ):
        return False
    blockade = max(0, int(combat.get('blockade') or 0))
    if blockade and card in combat.get('hand', []):
        hand_index = combat['hand'].index(card)
        if hand_index % 2 == 1 and hand_index // 2 < blockade:
            return False
    locked = max(0, int(combat.get('locked') or 0))
    if locked and card in combat.get('hand', []):
        if combat['hand'].index(card) < locked:
            return False
    for effect in values.get('effects') or ():
        effect_type = str(effect.get('type') or '')
        if (
            effect_type in ('active_discard', 'random_active_discard')
            and effect.get('exact')
        ):
            # Play stays legal even when fewer discardable cards are available;
            # resolution discards whatever exists instead of blocking the play.
            pass
        if effect_type == 'recover_exiled' and not any(
            'sublime' not in _card_tags(_card_values(item))
            for item in combat.get('exile_pile', [])
        ):
            return False
    if combat.get('card_play_limit') is not None and int(combat.get('cards_played_this_turn') or 0) >= int(combat['card_play_limit']):
        return False
    if values.get('target') == 'enemy' and not _selectable_enemy_targets(combat, values):
        return False
    cost_e = values.get('cost_e')
    if cost_e == 'X':
        cost_e = 0
    # GB-395：胡萝卜——本回合使用过轨道卡时费用视为 0（可支付性判定同步）。
    if (
        values.get('free_if_orbit_played')
        and int(combat.get('orbit_cards_played_this_turn') or 0) > 0
    ):
        cost_e = 0
    cost_m = values.get('cost_m')
    if cost_m in ('X', 'x'):
        cost_m = 0
    if int((card.get('modifiers') or {}).get('enchantment_health_cost') or 0) > 0:
        # 经验修补（2026-10-22 修正口径）：全部花费改用H支付，每点1H——
        # 不再要求E/M，只需生命值高于总花费。
        return int(state.get('player', {}).get('health') or 0) > int(cost_e or 0) + int(cost_m or 0)
    return (
        int(combat.get('elixir') or 0) >= int(cost_e or 0)
        and int(combat.get('magic') or 0) >= int(cost_m or 0)
    )


def _selected_cards(combat, payload, source_card, key='selected_card_ids', pile='hand'):
    raw_ids = payload.get(key) or []
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    if not isinstance(raw_ids, list):
        _fail('INVALID_CARD_SELECTION', '卡牌选择无效')
    source = combat.get(pile, [])
    selected = []
    seen = set()
    for raw_id in raw_ids:
        instance_id = str(raw_id or '')
        if not instance_id or instance_id in seen:
            continue
        card = next((item for item in source if item.get('instance_id') == instance_id), None)
        if not card or card is source_card:
            _fail('INVALID_CARD_SELECTION', '所选卡牌不在可选范围内')
        if 'sublime' in _card_tags(_card_values(card)):
            _fail('INVALID_CARD_SELECTION', '带有崇高的牌无法被该行为选中')
        selected.append(card)
        seen.add(instance_id)
    return selected


def _validate_card_selections(combat, card, values, payload):
    for effect in values.get('effects') or ():
        effect_type = effect.get('type')
        if effect_type in ('choose_exile', 'copy_hand_card', 'make_card_free', 'active_discard'):
            selected = _selected_cards(combat, payload, card)
            maximum = max(1, int(effect.get('amount') or 1))
            exact = effect_type in ('copy_hand_card', 'make_card_free') or bool(effect.get('exact'))
            available = len([
                item for item in combat['hand']
                if item is not card and 'sublime' not in _card_tags(_card_values(item))
            ])
            if effect_type == 'choose_exile' and available == 0:
                required = 0
            elif effect_type == 'active_discard' and exact and available < maximum:
                required = available
            elif (
                effect_type == 'active_discard'
                and exact
                and available == maximum
                and not selected
            ):
                # 2026-10-24：剩余手牌刚好等于丢弃数——不弹选择窗，
                # 结算分支直接丢弃全部剩余手牌（不足的情形上面已钳到 available）。
                required = 0
            else:
                required = maximum
            if exact and available < required:
                _fail('CARD_NOT_PLAYABLE', '没有足够的可选择手牌')
            if exact and len(selected) != required:
                _fail('CARD_SELECTION_REQUIRED', f'请选择{required}张牌')
            if len(selected) > maximum:
                _fail('TOO_MANY_CARDS_SELECTED', '选择的牌过多')
        elif effect_type == 'recover_exiled':
            selected = _selected_cards(
                combat,
                payload,
                card,
                key='selected_exile_ids',
                pile='exile_pile',
            )
            required = max(1, int(effect.get('amount') or 1))
            if len(selected) != required:
                _fail('CARD_SELECTION_REQUIRED', f'请选择{required}张放逐区牌')
        elif effect_type == 'discard_to_draw_top':
            selected = _selected_cards(combat, payload, card, key='selected_discard_ids', pile='discard_pile')
            if combat['discard_pile'] and len(selected) != 1:
                _fail('CARD_SELECTION_REQUIRED', '请选择1张弃牌')


_REPEATED_CARD_SELECTION_KEYS = (
    'selected_card_ids',
    'selected_exile_ids',
    'selected_discard_ids',
)


def _repeated_card_base_payload(payload):
    return {
        key: copy.deepcopy(value)
        for key, value in (payload or {}).items()
        if key not in _REPEATED_CARD_SELECTION_KEYS
    }


def _repeated_card_selection_spec(combat, card, values):
    for effect in values.get('effects') or ():
        effect_type = str(effect.get('type') or '')
        if effect_type in ('choose_exile', 'copy_hand_card', 'make_card_free', 'active_discard'):
            cards = [
                item for item in combat.get('hand', [])
                if item is not card
                and 'sublime' not in _card_tags(_card_values(item))
            ]
            requested = max(1, int(effect.get('amount') or 1))
            exact = (
                effect_type in ('copy_hand_card', 'make_card_free')
                or bool(effect.get('exact'))
            )
            if effect_type == 'active_discard' and exact and len(cards) <= requested:
                # 2026-10-24：固定张数的主动丢弃，剩余手牌不足/刚好等于丢弃数——
                # 重复结算也不开窗，空选择由 active_discard 结算分支兜底全弃。
                # 2026-11-14：可选张数的牌（如魔法酸 exact=False）必须保留选择窗，
                # 不能因为手牌数小于请求上限就整手强制丢弃。
                return {
                    'possible': True,
                    'payload_key': 'selected_card_ids',
                    'minimum': 0,
                    'maximum': 0,
                    'cards': [],
                }
            required = (
                0
                if effect_type == 'choose_exile' and not cards
                else (
                    (requested if len(cards) >= requested else len(cards))
                    if effect_type == 'active_discard' and exact
                    else (requested if exact else 0)
                )
            )
            return {
                'possible': len(cards) >= required,
                'payload_key': 'selected_card_ids',
                'minimum': required,
                'maximum': min(requested, len(cards)),
                'cards': cards,
            }
        if effect_type == 'recover_exiled':
            cards = [
                item for item in combat.get('exile_pile', [])
                if 'sublime' not in _card_tags(_card_values(item))
            ]
            requested = max(1, int(effect.get('amount') or 1))
            return {
                'possible': len(cards) >= requested,
                'payload_key': 'selected_exile_ids',
                'minimum': requested,
                'maximum': min(requested, len(cards)),
                'cards': cards,
            }
        if effect_type == 'discard_to_draw_top':
            cards = [
                item for item in combat.get('discard_pile', [])
                if 'sublime' not in _card_tags(_card_values(item))
            ]
            required = 1 if combat.get('discard_pile') else 0
            return {
                'possible': len(cards) >= required,
                'payload_key': 'selected_discard_ids',
                'minimum': required,
                'maximum': min(1, len(cards)),
                'cards': cards,
            }
        if effect_type == 'random_active_discard' and effect.get('exact'):
            cards = [
                item for item in combat.get('hand', [])
                if item is not card
            ]
            requested = max(0, int(effect.get('amount') or 0))
            return {
                'possible': True,
                'payload_key': '',
                'minimum': 0,
                'maximum': 0,
                'cards': [],
            }
    return None


def _resolve_opening_redraw(state, payload, seed, events):
    if state.get('phase') != 'combat':
        _fail('NOT_IN_COMBAT', '当前不在战斗中')
    combat = state['combat']
    if combat.get('turn') != 'player' or not combat.get('opening_redraw_pending'):
        _fail('NO_OPENING_REDRAW', '当前没有待处理的冷却效果')
    selected = _selected_cards(combat, payload, None)
    for card in selected:
        combat['hand'].remove(card)
        combat['discard_pile'].append(card)
        events.append({
            'type': 'card_discarded',
            'card_instance_id': card['instance_id'],
            'reason': 'cooldown',
        })
    combat['opening_redraw_pending'] = False
    if selected:
        _draw_cards(state, len(selected), seed, events)
    _play_ready_cards_in_hand(state, seed, events)
    events.append({'type': 'opening_redraw_resolved', 'count': len(selected)})


def _resolve_pending_card_choice(state, payload, seed, events):
    if state.get('phase') != 'combat':
        _fail('NOT_IN_COMBAT', '当前不在战斗中')
    combat = state['combat']
    pending = combat.get('pending_card_choice')
    if not isinstance(pending, dict):
        _fail('NO_CARD_CHOICE', '当前没有待处理的卡牌选择')

    def finish_pending_choice():
        """选完后的公共收尾：裂变重复结算的续行（若有）+ 手牌自动结算 + 战斗终检。

        与 _resolve_card_choice 尾部语义一致——此前 orbit_petal/effect_choice
        分支直接 return，若选择发生在重复结算中途（after_choice_repeat），
        剩余重复段会被静默丢弃。"""
        after_choice_repeat = pending.get('after_choice_repeat')
        if isinstance(after_choice_repeat, dict):
            continuation_card = after_choice_repeat.get('card')
            if not isinstance(continuation_card, dict):
                _fail('INVALID_CARD_REPEAT', '待继续结算的卡牌数据无效')
            _continue_repeated_card_play(
                state,
                continuation_card,
                after_choice_repeat.get('target_ids') or [],
                after_choice_repeat.get('payload') or {},
                after_choice_repeat.get('repeat_index') or 0,
                after_choice_repeat.get('repeat_count') or 0,
                after_choice_repeat.get('context') or {},
                bool(after_choice_repeat.get('sewage_was_active')),
                seed,
                events,
            )
            if combat.get('pending_card_choice'):
                return
        _play_ready_cards_in_hand(state, seed, events)
        _check_combat_end(state, seed, events)

    kind = str(pending.get('kind') or '')
    if kind == 'summon_pick':
        summon_id = int(payload.get('selected_summon_id') or 0)
        summons = _summons(combat)
        summon = next(
            (item for item in summons if int(item.get('summon_id') or 0) == summon_id),
            None,
        )
        if summon is None:
            _fail('INVALID_SUMMON', '所选召唤物无效')
        combat.pop('pending_card_choice', None)
        _resolve_summon_effects(state, summon, 'passive', seed, events)
        finish_pending_choice()
        return
    if kind == 'orbit_petal':
        petal_id = int(payload.get('selected_petal_id') or 0)
        petals = _orbit(combat).get('petals') or []
        pos = next(
            (i for i, petal in enumerate(petals) if int(petal.get('petal_id') or 0) == petal_id),
            None,
        )
        if pos is None:
            _fail('INVALID_ORBIT_PETAL', '所选花瓣无效')
        combat.pop('pending_card_choice', None)
        orbit = _orbit(combat)
        orbit['pointer'] = pos % len(petals) if petals else 0
        events.append({'type': 'orbit_pointer_set', 'pointer': orbit['pointer']})
        _rotate_orbit(state, 1, seed, events, source='orbit_pick_and_rotate')
        finish_pending_choice()
        return
    if kind == 'effect_choice':
        # 抉择（表15 轨道使）：魔法碎片/魔法分裂器等在两个效果间选择一项。
        option_id = str(payload.get('selected_option_id') or '')
        options = [
            opt for opt in (pending.get('options') or [])
            if isinstance(opt, dict)
        ]
        option = next((opt for opt in options if str(opt.get('id')) == option_id), None)
        if option is None:
            _fail('INVALID_EFFECT_CHOICE', '所选选项无效')
        combat.pop('pending_card_choice', None)
        source_card = pending.get('source_card') or {}
        source_values = {
            'name': source_card.get('name') or {'zh': '抉择'},
            'type': source_card.get('type') or 'bloom',
            'effects': tuple(option.get('effects') or ()),
            'tags': tuple(source_card.get('tags') or ()),
        }
        pseudo_card = {
            'def_id': source_card.get('def_id'),
            'instance_id': source_card.get('instance_id'),
            'upgraded': False,
            'modifiers': {},
        }
        events.append({
            'type': 'effect_choice_resolved',
            'option_id': option_id,
            'source_definition_id': source_card.get('def_id'),
        })
        for effect in option.get('effects') or ():
            targets = _card_targets(combat, source_values, payload)
            _resolve_effect(
                state, pseudo_card, source_values, effect, targets,
                payload, seed, events, {'autoplay_depth': 0},
            )
        finish_pending_choice()
        return
    raw_ids = payload.get('selected_card_ids')
    if not isinstance(raw_ids, list):
        raw_ids = []
    selected_ids = [str(item or '') for item in raw_ids if str(item or '')]
    if len(selected_ids) != len(set(selected_ids)):
        _fail('DUPLICATE_CARD_SELECTION', '不能重复选择同一张牌')
    minimum = max(0, int(pending.get('minimum') or 0))
    maximum = max(minimum, int(pending.get('maximum') or 0))
    if not minimum <= len(selected_ids) <= maximum:
        _fail('INVALID_CARD_SELECTION_COUNT', f'请选择{minimum}至{maximum}张牌')
    options = pending.get('cards') if isinstance(pending.get('cards'), list) else []
    by_id = {
        str(option.get('instance_id') or ''): option
        for option in options
        if isinstance(option, dict)
    }
    if any(instance_id not in by_id for instance_id in selected_ids):
        _fail('INVALID_CARD_SELECTION', '所选卡牌不属于本次选项')
    kind = str(pending.get('kind') or '')
    after_choice_repeat = pending.get('after_choice_repeat')
    combat.pop('pending_card_choice', None)
    if kind == 'generated_card':
        selected = by_id[selected_ids[0]]
        modifiers = selected.setdefault('modifiers', {})
        modifiers['swift'] = max(99, int(modifiers.get('swift') or 0))
        modifiers['force_exile'] = True
        modifiers['force_void'] = True
        _put_in_hand(state, selected, events)
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    elif kind == 'inspect_draw':
        selected_set = set(selected_ids)
        for option in options:
            if str(option.get('instance_id') or '') in selected_set:
                _put_in_hand(state, option, events)
            else:
                combat['discard_pile'].append(option)
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    elif kind == 'active_discard':
        hand_by_id = {
            str(item.get('instance_id') or ''): item
            for item in combat.get('hand', [])
        }
        selected = [hand_by_id.get(instance_id) for instance_id in selected_ids]
        if any(item is None for item in selected):
            _fail('INVALID_CARD_SELECTION', '所选卡牌已不在手牌中')
        _actively_discard_cards(
            state,
            selected,
            seed,
            events,
            source=str(pending.get('source') or 'card'),
        )
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    elif kind == 'retrieve_from_piles':
        if len(selected_ids) != 1:
            _fail('CARD_SELECTION_REQUIRED', '请选择1张牌')
        instance_id = selected_ids[0]
        selected_option = by_id[instance_id]
        pile_name = str(selected_option.get('source_pile') or '')
        if pile_name not in ('draw_pile', 'discard_pile'):
            _fail('INVALID_CARD_SELECTION', '卡牌来源无效')
        selected = next(
            (
                item for item in combat.get(pile_name, [])
                if str(item.get('instance_id') or '') == instance_id
            ),
            None,
        )
        if selected is None:
            _fail('INVALID_CARD_SELECTION', '所选卡牌已不在牌堆中')
        combat[pile_name].remove(selected)
        _put_in_hand(state, selected, events)
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    elif kind == 'enchantment_retrieve':
        selected_options = [by_id[instance_id] for instance_id in selected_ids]
        source_counts = {'draw_pile': 0, 'discard_pile': 0}
        for option in selected_options:
            pile_name = str(option.get('source_pile') or '')
            if pile_name not in source_counts:
                _fail('INVALID_CARD_SELECTION', '卡牌来源无效')
            source_counts[pile_name] += 1
        required_piles = {
            str(option.get('source_pile') or '')
            for option in options
            if str(option.get('source_pile') or '') in source_counts
        }
        if any(source_counts[pile_name] != 1 for pile_name in required_piles):
            _fail('CARD_SELECTION_REQUIRED', '请从抽牌堆与弃牌堆各选择1张牌')
        for option in selected_options:
            instance_id = str(option.get('instance_id') or '')
            pile_name = str(option.get('source_pile') or '')
            selected = next((
                item for item in combat.get(pile_name, [])
                if str(item.get('instance_id') or '') == instance_id
            ), None)
            if selected is None:
                _fail('INVALID_CARD_SELECTION', '所选卡牌已不在牌堆中')
            combat[pile_name].remove(selected)
            _put_in_hand(state, selected, events)
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
            'source': 'rapids',
        })
    elif kind == 'hand_to_draw_top':
        hand_by_id = {
            str(item.get('instance_id') or ''): item
            for item in combat.get('hand', [])
        }
        selected = [hand_by_id.get(instance_id) for instance_id in selected_ids]
        if any(item is None for item in selected):
            _fail('INVALID_CARD_SELECTION', '所选卡牌已不在手牌中')
        for selected_card in selected:
            combat['hand'].remove(selected_card)
        for selected_card in reversed(selected):
            combat['draw_pile'].append(selected_card)
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    elif kind == 'repeat_card_play':
        continuation = pending.get('continuation')
        if not isinstance(continuation, dict):
            _fail('INVALID_CARD_REPEAT', '待继续结算的卡牌数据无效')
        repeat_payload = copy.deepcopy(continuation.get('payload') or {})
        payload_key = str(pending.get('payload_key') or '')
        if payload_key:
            repeat_payload[payload_key] = selected_ids
        _resume_repeated_card_play(
            state,
            continuation,
            repeat_payload,
            seed,
            events,
        )
        return
    elif kind == 'elemental_repeat_choice':
        if len(selected_ids) != 1 or selected_ids[0] not in by_id:
            _fail('INVALID_CARD_SELECTION', '请选择一项元素之力效果')
        card_for_repeat = after_choice_repeat.get('card') or {}
        _apply_elemental_repeat_choice(
            state,
            selected_ids[0],
            seed,
            events,
            after_choice_repeat.get('context') or {},
            card_for_repeat,
        )
        events.append({
            'type': 'card_choice_resolved',
            'kind': kind,
            'selected_card_ids': selected_ids,
        })
    else:
        _fail('UNKNOWN_CARD_CHOICE', '无法处理该卡牌选择')
    if isinstance(after_choice_repeat, dict):
        continuation_card = after_choice_repeat.get('card')
        if not isinstance(continuation_card, dict):
            _fail('INVALID_CARD_REPEAT', '待继续结算的卡牌数据无效')
        _continue_repeated_card_play(
            state,
            continuation_card,
            after_choice_repeat.get('target_ids') or [],
            after_choice_repeat.get('payload') or {},
            after_choice_repeat.get('repeat_index') or 0,
            after_choice_repeat.get('repeat_count') or 0,
            after_choice_repeat.get('context') or {},
            bool(after_choice_repeat.get('sewage_was_active')),
            seed,
            events,
        )
        if combat.get('pending_card_choice'):
            return
    _play_ready_cards_in_hand(state, seed, events)
    _check_combat_end(state, seed, events)


def _selectable_enemy_targets(combat, values):
    living = _living_enemies(combat)
    if not living:
        return []
    if 'wide' in _card_tags(values):
        return living
    bulbs = [enemy for enemy in living if int(enemy.get('bulb') or 0) > 0]
    if bulbs:
        living = bulbs
    return living


def _card_targets(combat, values, payload):
    living = _selectable_enemy_targets(combat, values)
    # GB-401/403：广域优先于目标取向判定——bloom/root 型 wide 卡（氰化物
    # 药丸、铀）默认 target=self，此前先走 self 分支把"对所有敌人"的效果
    # 结算到了玩家自己身上。
    if 'wide' in _card_tags(values):
        return living
    if values.get('target') != 'enemy':
        return [combat]
    target_id = str(payload.get('target_id') or '')
    target = next(
        (enemy for enemy in living if str(enemy.get('id') or '') == target_id),
        None,
    )
    if target is None and len(living) == 1:
        target = living[0]
    if target is None:
        _fail('NO_TARGET', '请选择一个可选中的生物')
    return [target]


# ---------------------------------------------------------------- 轨道系统
# 表15 / 轨道使：轨道卡打出后在其轨道末尾生成耐久为X的花瓣；旋转一次触发
# 转到的花瓣并使耐久-1；旋转一圈=当前所有花瓣各触发一次；每回合结束自动
# 旋转一次。花瓣被触发时按卡效果再结算一次（目标规则与打出时一致）。

def _orbit(combat):
    orbit = combat.get('orbit')
    if not isinstance(orbit, dict):
        orbit = {}
        combat['orbit'] = orbit
    orbit.setdefault('petals', [])
    orbit.setdefault('pointer', 0)
    orbit.setdefault('rotations_this_turn', 0)
    orbit.setdefault('rotations_this_combat', 0)
    orbit.setdefault('serial', 0)
    return orbit


def _orbit_petal_snapshot(petal):
    return {
        'petal_id': petal.get('petal_id'),
        'def_id': petal.get('def_id'),
        'name': petal.get('name'),
        'durability': int(petal.get('durability') or 0),
    }


def _orbit_new_petal(state, combat, def_id, values, durability, events, source, effects_override=None):
    """把一张卡（或模板）作为花瓣放上轨道末尾。"""
    orbit = _orbit(combat)
    orbit['serial'] = int(orbit.get('serial') or 0) + 1
    petal_effects = effects_override
    if petal_effects is None:
        petal_effects = values.get('orbit_effects') or values.get('effects') or ()
    petal = {
        'petal_id': orbit['serial'],
        'def_id': str(def_id),
        'name': values.get('name') or {'zh': str(def_id), 'en': str(def_id)},
        'durability': max(1, int(durability or 1)),
        'effects': [copy.deepcopy(eff) for eff in petal_effects],
        'tags': list(values.get('tags') or ()),
        'card_type': str(values.get('type') or ''),
        # GB-394：花瓣触发时的目标取向沿用卡面（thorn/guard=enemy，其余 self）。
        'target': str(values.get('target') or 'self'),
        'vars': {},
    }
    orbit['petals'].append(petal)
    events.append({
        'type': 'orbit_petal_added',
        'petal': _orbit_petal_snapshot(petal),
        'source': source,
    })
    return petal


def _orbit_resolve_petal(state, petal, seed, events, depth=0):
    """触发一个花瓣：以该卡的轨道效果结算一次。"""
    combat = state['combat']
    if not isinstance(petal, dict) or state.get('phase') != 'combat':
        return
    values = {
        'name': petal.get('name') or {'zh': petal.get('def_id')},
        'type': petal.get('card_type') or 'bloom',
        'effects': tuple(petal.get('effects') or ()),
        'tags': tuple(petal.get('tags') or ()),
        'target': str(petal.get('target') or 'self'),
    }
    pseudo_card = {'def_id': petal.get('def_id'), 'instance_id': -1, 'upgraded': False, 'modifiers': {}}
    events.append({'type': 'orbit_petal_triggered', 'petal': _orbit_petal_snapshot(petal)})
    repeats = 1
    # 分裂器：所有轨道卡会额外触发一次
    for _, _effect in _equipment_effects(combat, 'orbit_splitter'):
        repeats += max(1, int(_effect.get('amount') or 1))
    living = _living_enemies(combat)
    default_payload = {}
    if values['target'] == 'enemy' and living:
        # GB-394 + 表15 I232 红标注释：敌向花瓣触发时没有玩家选择——
        # 若非指向自己或所有敌人，则默认指向随机敌方目标。
        picked_id = str(
            _rng(state, seed, 'orbit_petal_target').choice(living).get('id') or ''
        )
        default_payload = {'target_id': picked_id, 'target_player': picked_id, 'target_player_id': picked_id}
    for _ in range(repeats):
        if state.get('phase') != 'combat':
            return
        try:
            targets = _card_targets(combat, values, default_payload)
        except StoryActionError as exc:
            # 目标解析失败（如本回合结束旋转中前置花瓣已击杀全部敌人）
            # 不能向上传播——否则 end_turn 等自动动作会失败并软锁死旅程。
            # 与效果级异常同口径：记 orbit_petal_skipped 后结束本花瓣。
            events.append({
                'type': 'orbit_petal_skipped',
                'petal_id': petal.get('petal_id'),
                'code': str(getattr(exc, 'code', '') or ''),
            })
            return
        for effect in values['effects']:
            try:
                _resolve_effect(
                    state,
                    pseudo_card,
                    values,
                    effect,
                    targets,
                    default_payload,
                    seed,
                    events,
                    {
                        'autoplay_depth': 0,
                        'orbit': True,
                        'orbit_vars': petal.get('vars') or {},
                        'orbit_depth': depth,
                    },
                )
            except StoryActionError as exc:
                # 单个花瓣效果失败（无目标等）不再中断整次旋转。
                events.append({
                    'type': 'orbit_petal_skipped',
                    'petal_id': petal.get('petal_id'),
                    'code': str(getattr(exc, 'code', '') or ''),
                })


def _orbit_on_rotate_hooks(state, seed, events, depth=0):
    """每次旋转结算后触发的装备效果（闪避护符/魔法闪避护符/布加迪/量子）。"""
    combat = state['combat']
    if state.get('phase') != 'combat':
        return
    for _, effect in _equipment_effects(combat, 'orbit_on_rotate_shield'):
        _gain_shield(state, max(0, int(effect.get('amount') or 0)), events)
    for _, effect in _equipment_effects(combat, 'orbit_on_rotate_damage'):
        living = _living_enemies(combat)
        if living:
            enemy = _rng(state, seed, 'orbit_rotate_damage').choice(living)
            _enemy_physical_damage(
                state,
                enemy,
                max(0, int(effect.get('amount') or 0)),
                1,
                events,
                effect.get('_source_name') or 'orbit_on_rotate_damage',
            )
    for _, effect in _equipment_effects(combat, 'orbit_rotate_draw'):
        every = max(1, int(effect.get('every') or 3))
        orbit = _orbit(combat)
        if int(orbit.get('rotations_this_combat') or 0) % every == 0:
            _draw_cards(state, 1, seed, events, 0)
    if depth < 16:
        for _, effect in _equipment_effects(combat, 'orbit_rotate_extra'):
            every = max(1, int(effect.get('every') or 4))
            orbit = _orbit(combat)
            if int(orbit.get('rotations_this_combat') or 0) % every == 0:
                _rotate_orbit(state, 1, seed, events, source='orbit_rotate_extra', depth=depth + 1)


def _rotate_orbit(state, times, seed, events, source='play', depth=0):
    """旋转轨道 times 次：每次触发指针指向的花瓣，耐久-1，归零移除。"""
    if depth > 24:
        events.append({'type': 'orbit_rotate_skipped', 'reason': 'depth', 'source': source})
        return 0
    combat = state['combat']
    orbit = _orbit(combat)
    triggered = 0
    for _ in range(max(0, int(times))):
        petals = orbit['petals']
        if not petals:
            break
        pointer = int(orbit.get('pointer') or 0)
        idx = pointer % len(petals)
        petal = petals[idx]
        orbit['rotations_this_turn'] = int(orbit.get('rotations_this_turn') or 0) + 1
        orbit['rotations_this_combat'] = int(orbit.get('rotations_this_combat') or 0) + 1
        # 耐久先扣（防自旋递归），但 expired 事件推迟到效果结算之后——
        # 表现层按「转到位置→扣耐久→效果→(归零)消散→下一位置」播放。
        petal['durability'] = int(petal.get('durability') or 0) - 1
        expired = int(petal.get('durability')) <= 0
        slot_count = len(petals)
        if expired:
            petals.pop(idx)
            orbit['pointer'] = idx % len(petals) if petals else 0
        else:
            orbit['pointer'] = (idx + 1) % len(petals)
        events.append({
            'type': 'orbit_rotate',
            'pointer': idx,
            'petal': _orbit_petal_snapshot(petal),
            'petal_index': idx,
            'petal_total': slot_count,
            'durability_after': int(petal.get('durability') or 0),
            'expired': expired,
            'source': source,
        })
        _orbit_resolve_petal(state, petal, seed, events, depth)
        triggered += 1
        if state.get('phase') != 'combat':
            return triggered
        if expired:
            # 效果播完才宣布消散（客户端先看到结算浮字，再看花瓣离场）。
            events.append({'type': 'orbit_petal_expired', 'petal_id': petal.get('petal_id')})
        petals = orbit['petals']
        pos = next(
            (i for i, p in enumerate(petals) if p.get('petal_id') == petal.get('petal_id')),
            None,
        )
        if pos is not None and int(petals[pos].get('durability') or 0) <= 0:
            petals.pop(pos)
            events.append({'type': 'orbit_petal_expired', 'petal_id': petal.get('petal_id')})
            orbit['pointer'] = min(orbit['pointer'], max(0, len(petals) - 1))
        _orbit_on_rotate_hooks(state, seed, events, depth)
    return triggered


def _rotate_orbit_full(state, seed, events, source='play', depth=0):
    """旋转一圈：当前轨道上的每个花瓣各被触发一次。"""
    orbit = _orbit(state['combat'])
    return _rotate_orbit(state, len(orbit.get('petals') or []), seed, events, source=source, depth=depth)


def _orbit_count(combat):
    return len(_orbit(combat).get('petals') or [])


def _settle_enemy_poison(state, enemy, events):
    """结算目标中毒一次：结算伤害→滞留时减半→剧毒追加（与回合结算同口径）。"""
    poison = max(0, int(enemy.get('poison') or 0))
    if poison <= 0:
        return 0
    _enemy_raw_damage(
        state,
        enemy,
        poison,
        events,
        'poison',
        player_caused=True,
    )
    if int(enemy.get('stagnation') or 0) <= 0:
        enemy['poison'] = math.floor(poison / 2)
    enemy['poison'] = int(enemy.get('poison') or 0) + max(0, int(enemy.get('toxic_poison') or 0))
    return poison


def _apply_enemy_poison_hook(state, enemy, seed, events):
    """每次对敌方施加中毒后触发的轨道使装备效果（干细胞/魔法干细胞/魔法癌细胞）。"""
    combat = state['combat']
    if state.get('phase') != 'combat' or not isinstance(enemy, dict):
        return
    for _, effect in _equipment_effects(combat, 'orbit_poison_shield'):
        _gain_shield(state, max(0, int(effect.get('amount') or 0)), events)
    for _, effect in _equipment_effects(combat, 'orbit_poison_damage'):
        living = _living_enemies(combat)
        if living:
            target = _rng(state, seed, 'orbit_poison_damage').choice(living)
            _enemy_physical_damage(
                state,
                target,
                max(0, int(effect.get('amount') or 0)),
                1,
                events,
                'orbit_poison_damage',
            )
    for _, effect in _equipment_effects(combat, 'orbit_poison_draw'):
        every = max(1, int(effect.get('every') or 2))
        combat['orbit_poison_applies'] = int(combat.get('orbit_poison_applies') or 0) + 1
        if combat['orbit_poison_applies'] % every == 0:
            _draw_cards(state, 1, seed, events, 0)


def _orbit_poison_amount_bonus(combat, amount):
    """毒气/魔法毒气：对敌方施加中毒时按装备修正层数。"""
    bonus = 0
    for _, effect in _equipment_effects(combat, 'orbit_poison_bonus'):
        bonus += int(effect.get('amount') or 0)
    multiplier = 1.0
    for _, effect in _equipment_effects(combat, 'orbit_poison_multiplier'):
        multiplier *= float(effect.get('multiplier') or 1.0)
    return max(0, int(math.floor((amount + bonus) * multiplier)))


# ---------------------------------------------------------------- 召唤系统
# 表15 / 召唤师：3个召唤槽；召唤X把召唤物放进第一个空槽（全满则牺牲队首，
# 其余前移一格后在末槽召唤）；号令X=触发队首召唤物的主动效果并移到队尾，
# 重复X次；被动效果在回合结束自动触发一次；被顶出的召唤物触发牺牲效果。

SUMMON_SLOT_LIMIT = 3


def _summons(combat):
    summons = combat.get('summons')
    if not isinstance(summons, list):
        summons = []
        combat['summons'] = summons
    return summons


def _resolve_summon_effects(state, summon, effect_key, seed, events, depth=0):
    """按召唤物定义结算一段效果（passive/active/sacrifice）。"""
    combat = state['combat']
    if state.get('phase') != 'combat' or not isinstance(summon, dict):
        return
    definition = STORY_SUMMONS.get(str(summon.get('def_id') or '')) or {}
    effects = definition.get(effect_key) or ()
    if not effects:
        return
    values = {
        'name': definition.get('name') or {'zh': summon.get('def_id')},
        'type': 'bloom',
        'effects': tuple(effects),
        'tags': (),
    }
    pseudo_card = {'def_id': summon.get('def_id'), 'instance_id': -1, 'upgraded': False, 'modifiers': {}}
    events.append({
        'type': 'summon_triggered',
        'summon_def_id': summon.get('def_id'),
        'effect_kind': effect_key,
    })
    targets = _card_targets(combat, values, None)
    for effect in effects:
        _resolve_effect(
            state, pseudo_card, values, effect, targets, {},
            seed, events, {'autoplay_depth': 0, 'summon_depth': depth},
        )


def _sacrifice_summon_at(state, index, seed, events, depth=0):
    summons = _summons(state['combat'])
    if not summons or not (0 <= index < len(summons)):
        return None
    summon = summons.pop(index)
    events.append({'type': 'summon_sacrificed', 'summon_def_id': summon.get('def_id')})
    _resolve_summon_effects(state, summon, 'sacrifice', seed, events, depth)
    return summon


def _summon(state, def_id, count=1, seed='', events=None):
    """召唤 count 个召唤物：进第一个空槽；全满则先牺牲队首再在末槽召唤。"""
    combat = state['combat']
    events = events if events is not None else []
    for _ in range(max(1, int(count or 1))):
        if state.get('phase') != 'combat':
            break
        summons = _summons(combat)
        while len(summons) >= SUMMON_SLOT_LIMIT:
            _sacrifice_summon_at(state, 0, seed, events)
        definition = STORY_SUMMONS.get(str(def_id))
        if definition is None:
            break
        if not summons and not combat.get('first_summon_def_id'):
            # 第三只眼天赋（表15 召唤师）关注“首个召唤出来的召唤物”。
            combat['first_summon_def_id'] = str(def_id)
        summon = {
            'summon_id': int(combat.get('summon_serial', 0) or 0) + 1,
            'def_id': str(def_id),
        }
        combat['summon_serial'] = summon['summon_id']
        summons.append(summon)
        events.append({
            'type': 'summon_added',
            'summon_def_id': str(def_id),
            'summon_id': summon['summon_id'],
        })
        _resolve_summon_effects(state, summon, 'on_summon', seed, events)
    return events


def _order_summons(state, times, seed, events, depth=0):
    """号令X：触发队首召唤物的主动效果并移到队尾，重复X次。"""
    combat = state['combat']
    for _ in range(max(0, int(times or 0))):
        if state.get('phase') != 'combat':
            break
        summons = _summons(combat)
        if not summons:
            break
        head = summons.pop(0)
        summons.append(head)
        events.append({'type': 'summon_ordered', 'summon_def_id': head.get('def_id')})
        _resolve_summon_effects(state, head, 'active', seed, events, depth)


def _summons_turn_end_passives(state, seed, events):
    """每个召唤物的被动效果在回合结束自动触发一次。"""
    combat = state['combat']
    for summon in list(_summons(combat)):
        if state.get('phase') != 'combat':
            break
        _resolve_summon_effects(state, summon, 'passive', seed, events)


def _apply_elemental_repeat_choice(state, choice, seed, events, context, card):
    combat = state['combat']
    choice = str(choice or '').strip()
    if choice == 'elixir':
        _gain_elixir(state, 1, events)
    elif choice == 'magic':
        _gain_magic(state, 1, events)
    elif choice == 'draw':
        _draw_cards(
            state,
            1,
            seed,
            events,
            context.get('autoplay_depth', 0),
        )
    elif choice == 'power':
        before = int(combat.get('power') or 0)
        combat['power'] = before + 1
        events.append({
            'type': 'status',
            'target_id': 'player',
            'status': 'power',
            'amount': 1,
            'before': before,
            'after': int(combat['power']),
            'source': card.get('def_id') or 'elemental_force',
        })
    elif choice == 'shield':
        _gain_shield(state, 3, events)
    else:
        _fail('INVALID_ELEMENTAL_REPEAT', '元素之力的额外触发选择无效')


def _resolve_effect(state, card, values, effect, targets, payload, seed, events, context):
    combat = state['combat']
    effect_type = str(effect.get('type') or '')
    amount = effect.get('amount', 0)
    if effect_type == 'orbit_clear_for_elixir':
        orbit = _orbit(combat)
        destroyed = len(orbit.get('petals') or [])
        if destroyed:
            orbit['petals'] = []
            orbit['pointer'] = 0
            gain = destroyed * max(1, int(effect.get('per') or 1))
            _gain_elixir(state, gain, events)
            events.append({'type': 'orbit_cleared', 'destroyed': destroyed})
        return
    if effect_type == 'orbit_upgrade_random_pile':
        pile_key = str(effect.get('pile') or 'draw_pile')
        card_type_filter = str(effect.get('card_type') or '')
        bonus = max(1, int(amount or 2))
        candidates = [
            item for item in combat.get(pile_key, [])
            if (
                (not card_type_filter or _card_values(item).get('type') == card_type_filter)
                and int(_card_values(item).get('orbit') or 0) > 0
            )
        ] or [
            item for item in combat.get(pile_key, [])
            if not card_type_filter or _card_values(item).get('type') == card_type_filter
        ]
        if candidates:
            chosen = _rng(state, seed, 'orbit_upgrade_pile').choice(candidates)
            values = _card_values(chosen)
            # GB-408：抽牌堆里的牌不一定带 modifiers——旧写法先在右侧取
            # chosen['modifiers'] 再 setdefault，KeyError 直接炸掉整个
            # resolve_card_choice，选择窗关了又无法推进，玩家被卡死。
            modifiers = chosen.setdefault('modifiers', {})
            modifiers['orbit_bonus'] = int(modifiers.get('orbit_bonus') or 0) + bonus
            events.append({
                'type': 'orbit_pile_upgraded',
                'def_id': chosen.get('def_id'),
                'amount': bonus,
            })
        return
    if effect_type == 'orbit_pick_and_rotate':
        petals = _orbit(combat).get('petals') or []
        if petals:
            combat['pending_card_choice'] = {
                'kind': 'orbit_petal',
                'title': {'zh': '选择一个花瓣', 'en': 'Choose a petal'},
                'petals': [dict(petal, effects=None) for petal in petals],
            }
        return
    if effect_type == 'summon':
        _summon(
            state,
            str(effect.get('def_id') or ''),
            int(amount or 1),
            seed=seed,
            events=events,
        )
        return
    if effect_type == 'order':
        _order_summons(state, int(amount or 1), seed, events, depth=int(context.get('summon_depth') or 0))
        return
    if effect_type == 'random_damage':
        # 表15 轨道使：对随机敌人造成 XD（hits 为随机次数，逐次独立随机目标）。
        for _ in range(max(1, int(effect.get('hits') or 1))):
            living = _living_enemies(combat)
            if not living:
                break
            enemy = _rng(state, seed, 'orbit_random_damage').choice(living)
            _enemy_physical_damage(
                state,
                enemy,
                max(0, int(amount or 0)),
                1,
                events,
                _localized(values.get('name')),
            )
        return
    if effect_type == 'rotate_orbit':
        # 花瓣触发的旋转必须加深一层，否则花瓣→旋转→花瓣链上的 depth
        # 永不增长，防递归上限形同虚设（GB-399 糖棍死循环的共犯）。
        _rotate_orbit(state, max(0, int(amount or 1)), seed, events,
                      source=str(effect.get('source') or getattr(card, 'def_id', 'play') if isinstance(card, dict) else 'play'),
                      depth=int(context.get('orbit_depth') or 0) + (1 if context.get('orbit') else 0))
        return
    if effect_type == 'rotate_orbit_full':
        _rotate_orbit_full(state, seed, events,
                           source=str(values.get('name', {}).get('zh') if isinstance(values.get('name'), dict) else 'play'),
                           depth=int(context.get('orbit_depth') or 0) + (1 if context.get('orbit') else 0))
        return
    if effect_type == 'orbit_add_petal':
        template_id = str(effect.get('def_id') or '')
        template = STORY_CARDS.get(template_id)
        if template is not None:
            template_values = dict(template)
            template_values['name'] = template.get('name') or {'zh': template_id}
            _orbit_new_petal(
                state, combat, template_id, template_values,
                int(effect.get('durability') or 1), events,
                source=str(effect.get('source') or 'orbit_add_petal'),
                effects_override=template.get('orbit_effects') or template.get('effects'),
            )
        return
    if effect_type == 'double_elixir':
        before_elixir = int(combat.get('elixir') or 0)
        gained = max(0, before_elixir)
        if gained:
            _gain_elixir(state, gained, events)
        overload = max(0, int(effect.get('overload') or 0))
        if overload:
            combat['overload'] = int(combat.get('overload') or 0) + overload
            events.append({'type': 'overload_gained', 'amount': overload})
        return
    if effect_type == 'settle_poison':
        for target in targets:
            for _ in range(max(0, int(amount or 1))):
                if int(target.get('health') or 0) <= 0:
                    break
                _settle_enemy_poison(state, target, events)
        return
    if effect_type == 'consume_poison_damage':
        for target in targets:
            poison = max(0, int(target.get('poison') or 0))
            if poison > 0:
                target['poison'] = 0
                _enemy_physical_damage(
                    state, target, poison * max(1, int(amount or 1)), 1, events,
                    _localized(values.get('name')),
                )
        return
    if effect_type == 'random_status':
        status_key = str(effect.get('status') or 'poison')
        for _ in range(max(0, int(effect.get('hits') or 1))):
            living = _living_enemies(combat)
            if not living:
                break
            enemy = _rng(state, seed, f'orbit_random_status:{status_key}').choice(living)
            _apply_status(state, enemy, status_key, max(0, int(amount or 0)), events)
        return
    if effect_type == 'orbit_durability_all':
        for petal in _orbit(combat).get('petals') or []:
            petal['durability'] = int(petal.get('durability') or 0) + int(amount or 1)
        events.append({'type': 'orbit_durability_changed', 'amount': int(amount or 1)})
        return
    if effect_type == 'orbit_transform_all':
        # GB-399：变形后的花瓣只保留模板的 orbit_effects（花瓣被转到时的
        # 结算效果）。此前回退到整张打出效果——糖棍花瓣带着「变形+旋转」
        # 再触发自己，耐久每次被重置回满，旋转链无限递归直至 500。
        template_id = str(card.get('def_id') or '') if isinstance(card, dict) else ''
        template = STORY_CARDS.get(template_id) or {}
        petal_effects = values.get('orbit_effects') or template.get('orbit_effects')
        if not petal_effects and template:
            petal_effects = template.get('effects') or ()
        for petal in _orbit(combat).get('petals') or []:
            petal['def_id'] = str(template_id or petal.get('def_id') or '')
            petal['name'] = values.get('name') or petal.get('name')
            petal['effects'] = [copy.deepcopy(eff) for eff in (petal_effects or ())]
            petal['durability'] = max(1, int(effect.get('durability') or petal.get('durability') or 1))
        events.append({'type': 'orbit_transformed', 'def_id': template_id})
        return
    if effect_type == 'orbit_draw_per_petal':
        count = _orbit_count(combat) + max(0, int(effect.get('bonus') or 0))
        if count > 0:
            _draw_cards(state, count, seed, events, int(context.get('autoplay_depth') or 0))
        return
    if effect_type == 'discard_to_orbit':
        durability = max(1, int(effect.get('durability') or 1))
        # 表15 红标（蛋白石）：可限制只把某些类型的牌（攻击/技能）放入轨道。
        allowed_types = tuple(effect.get('card_types') or ())
        # 反馈：放上轨道的是弃牌堆里这些牌的「复制」，弃牌堆本身不该被摘走
        # ——此前会把牌从弃牌堆移除，玩家看到的是牌凭空消失、战后也找不回来。
        for item in list(combat.get('discard_pile') or []):
            item_values = _card_values(item)
            if allowed_types and item_values.get('type') not in allowed_types:
                continue
            _orbit_new_petal(
                state, combat, item.get('def_id'), item_values,
                durability, events,
                source=str(effect.get('source') or 'discard_to_orbit'),
                effects_override=(),
            )
        events.append({'type': 'orbit_from_discard', 'durability': durability})
        return
    if effect_type == 'shield_plus_orbit_count':
        # GB-407：表15 是「获得(5+轨道花瓣数)层护盾」——加法，不是乘法。
        _gain_shield(
            state,
            max(0, int(amount or 0)) + max(0, _orbit_count(combat)),
            events,
        )
        return
    if effect_type == 'delayed_shield_next_turn':
        combat['next_turn_shield'] = int(combat.get('next_turn_shield') or 0) + max(0, int(amount or 0))
        events.append({'type': 'next_turn_shield_queued', 'amount': max(0, int(amount or 0))})
        return
    if effect_type == 'date_palm_strike':
        bonus = 0
        orbit_vars = context.get('orbit_vars') if isinstance(context.get('orbit_vars'), dict) else {}
        if context.get('orbit'):
            bonus = int(orbit_vars.get('damage_bonus') or 0)
        living = _living_enemies(combat)
        if context.get('orbit'):
            # 花瓣触发：无玩家选择，随机敌方目标；
            # 广域打击（裂解附魔等）时改为命中全部存活敌人。
            if 'wide' in _card_tags(values):
                strike_targets = living
            else:
                strike_targets = (
                    [_rng(state, seed, 'date_palm_strike').choice(living)] if living else []
                )
        else:
            # 手动打出：用玩家选定的目标（表15 红标：对目标造成 XD）；
            # 广域时 targets 已由 _card_targets 展开为全部存活敌人。
            strike_targets = [
                target for target in targets
                if isinstance(target, dict) and int(target.get('health') or 0) > 0
            ] or living[:1]
        for enemy in strike_targets:
            if enemy is not None:
                _enemy_physical_damage(
                    state, enemy, max(0, int(amount or 0)) + bonus, 1, events,
                    _localized(values.get('name')),
                )
        if not context.get('orbit'):
            growth = max(0, int(effect.get('growth') or 0))
            if growth:
                combat.setdefault('orbit_date_palm_bonus', 0)
                combat['orbit_date_palm_bonus'] = int(combat.get('orbit_date_palm_bonus') or 0) + growth
                events.append({'type': 'orbit_petal_bonus', 'def_id': 'date_palm', 'amount': growth})
        return
    if effect_type == 'choose_effect':
        options = [
            {
                'id': str(option.get('id') or f'option{index}'),
                'label': option.get('label') or {'zh': str(option.get('id') or ''), 'en': str(option.get('id') or '')},
                'description': option.get('description') or {},
                'effects': list(option.get('effects') or ()),
            }
            for index, option in enumerate(effect.get('options') or ())
        ]
        if options:
            combat['pending_card_choice'] = {
                'kind': 'effect_choice',
                'title': effect.get('title') or {'zh': '抉择', 'en': 'Choose one'},
                'options': options,
                'source_card': {
                    'def_id': card.get('def_id'),
                    'instance_id': card.get('instance_id'),
                    'name': values.get('name'),
                    'type': values.get('type'),
                    'tags': list(values.get('tags') or ()),
                },
            }
        return
    if effect_type == 'refund_if_orbit_played':
        if int(combat.get('orbit_cards_played_this_turn') or 0) > 0:
            _gain_elixir(state, max(0, int(amount or 0)), events)
        return
    if effect_type == 'rotate_per_target_poison':
        _rotate_orbit(state, 1, seed, events, depth=int(context.get('orbit_depth') or 0))
        extra = 0
        for target in targets:
            extra += min(
                max(0, int(effect.get('limit') or 5)),
                int((max(0, int(target.get('poison') or 0))) // max(1, int(effect.get('per') or 5))),
            )
        if extra > 0:
            _rotate_orbit(state, extra, seed, events, depth=int(context.get('orbit_depth') or 0))
        return
    if effect_type in STORY_PLAYER_ATTACK_EFFECT_TYPES:
        for target in targets:
            segment = _player_attack_effect_segment(state, effect, target, context)
            if segment is None:
                continue
            hit_amount, hits = segment
            attack_values = copy.deepcopy(effect)
            attack_values['tags'] = tuple(_card_tags(values))
            _enemy_physical_damage(
                state,
                target,
                hit_amount,
                hits,
                events,
                _localized(values.get('name')),
                values=attack_values,
                attack_multiplier=context.get('attack_multiplier', 1),
                seed=seed,
            )
    elif effect_type == 'status':
        hits = max(1, int(effect.get('hits') or 1))
        for target in targets:
            for _ in range(hits):
                if isinstance(target, dict) and str(target.get('id') or '').startswith('enemy') and int(target.get('health') or 0) <= 0:
                    break
                _apply_status(state, target, str(effect.get('status') or ''), int(amount), events)
    elif effect_type == 'status_self':
        _apply_status(state, combat, str(effect.get('status') or ''), int(amount), events)
    elif effect_type == 'shield':
        _gain_shield(state, int(amount), events)
    elif effect_type == 'power':
        combat['power'] = int(combat.get('power') or 0) + int(amount)
        events.append({'type': 'status', 'target_id': 'player', 'status': 'power', 'amount': int(amount)})
    elif effect_type == 'first_use_power':
        used = combat.setdefault('card_use_counts', {}).get(card['def_id'], 0)
        if used == 0:
            combat['power'] = int(combat.get('power') or 0) + int(amount)
    elif effect_type == 'elixir':
        _gain_elixir(state, int(amount), events)
    elif effect_type == 'magic':
        _gain_magic(state, int(amount), events)
    elif effect_type == 'heal':
        _heal_player(state, int(amount), events, source=card.get('def_id') or 'card')
    elif effect_type == 'draw':
        _draw_cards(state, int(amount), seed, events, context.get('autoplay_depth', 0))
    elif effect_type == 'draw_selected':
        _draw_cards(
            state,
            max(0, int(context.get('selected_count') or 0) + int(amount or 0)),
            seed,
            events,
            context.get('autoplay_depth', 0),
            effect.get('filter'),
        )
    elif effect_type == 'draw_to_limit':
        _draw_cards(state, max(0, int(STORY_RULES['hand_limit']) - len(combat['hand'])), seed, events, context.get('autoplay_depth', 0))
    elif effect_type == 'draw_target_status':
        target = targets[0]
        _draw_cards(state, int(target.get(effect.get('status')) or 0), seed, events, context.get('autoplay_depth', 0))
    elif effect_type == 'shield_from_target_status':
        target = targets[0]
        _gain_shield(state, int(target.get(effect.get('status')) or 0) * int(amount), events)
    elif effect_type == 'choose_exile':
        selected = _selected_cards(combat, payload, card)
        context['selected_count'] = len(selected)
        for selected_card in selected:
            combat['hand'].remove(selected_card)
            combat['exile_pile'].append(selected_card)
            _notify_exiled(state, selected_card, events, seed)
    elif effect_type == 'active_discard':
        selected = _selected_cards(combat, payload, card)
        if not selected and effect.get('exact'):
            # 2026-10-24：固定张数的主动丢弃，剩余手牌不足/刚好等于丢弃数时不弹
            # 选择窗，直接丢弃全部剩余手牌（与 draw_then_discard 同口径）。
            # 2026-11-14：可选张数（exact=False）空选择就是「弃 0 张」，不兜底全弃。
            candidates = [
                item for item in combat['hand']
                if item is not card and 'sublime' not in _card_tags(_card_values(item))
            ]
            requested = max(1, int(amount or 1))
            if 0 < len(candidates) <= requested:
                selected = candidates
        discarded = _actively_discard_cards(
            state,
            selected,
            seed,
            events,
            source=card.get('def_id') or 'card',
        )
        context['selected_count'] = len(discarded)
    elif effect_type == 'random_active_discard':
        candidates = [
            item for item in combat['hand']
            if item is not card and 'sublime' not in _card_tags(_card_values(item))
        ]
        requested = max(0, int(amount))
        selected = _rng(state, seed, 'random_active_discard').sample(
            candidates,
            min(requested, len(candidates)),
        )
        discarded = _actively_discard_cards(
            state,
            selected,
            seed,
            events,
            source=card.get('def_id') or 'card',
        )
        context['selected_count'] = len(discarded)
    elif effect_type == 'active_discard_all':
        candidates = [
            item for item in list(combat['hand'])
            if item is not card
            and 'sublime' not in _card_tags(_card_values(item))
            and (
                effect.get('filter') != 'positive_e'
                or _card_has_positive_e_cost(item)
            )
        ]
        discarded = _actively_discard_cards(
            state,
            candidates,
            seed,
            events,
            source=card.get('def_id') or 'card',
        )
        context['selected_count'] = len(discarded)
    elif effect_type == 'shield_selected':
        _gain_shield(
            state,
            max(0, int(context.get('selected_count') or 0)) * int(amount),
            events,
        )
    elif effect_type == 'random_exile':
        candidates = [item for item in combat['hand'] if item is not card]
        for selected_card in _rng(state, seed, 'random_exile').sample(candidates, min(int(amount), len(candidates))):
            combat['hand'].remove(selected_card)
            combat['exile_pile'].append(selected_card)
            _notify_exiled(state, selected_card, events, seed)
    elif effect_type == 'exile_hand_for_shield':
        victims = [item for item in list(combat['hand']) if item is not card]
        for selected_card in victims:
            combat['hand'].remove(selected_card)
            combat['exile_pile'].append(selected_card)
            _notify_exiled(state, selected_card, events, seed)
        _gain_shield(state, len(victims) * int(amount), events)
    elif effect_type == 'copy_hand_card':
        selected = _selected_cards(combat, payload, card)
        if selected:
            copied = _new_card(
                state,
                selected[0]['def_id'],
                selected[0].get('upgraded'),
                selected[0].get('modifiers'),
            )
            if int(effect.get('swift') or 0) > 0:
                copied.setdefault('modifiers', {})['swift'] = int(effect['swift'])
            _put_in_hand(state, copied, events)
    elif effect_type == 'recover_exiled':
        selected = _selected_cards(
            combat,
            payload,
            card,
            key='selected_exile_ids',
            pile='exile_pile',
        )
        for selected_card in selected:
            combat['exile_pile'].remove(selected_card)
            modifiers = selected_card.setdefault('modifiers', {})
            modifiers['force_exile'] = True
            modifiers['force_void'] = True
            _put_in_hand(state, selected_card, events)
    elif effect_type == 'make_card_free':
        selected = _selected_cards(combat, payload, card)
        if selected:
            modifiers = selected[0].setdefault('modifiers', {})
            modifiers['free_play'] = True
            modifiers['force_exile'] = True
            events.append({
                'type': 'card_modified',
                'card_instance_id': selected[0]['instance_id'],
                'modifier': 'free_exile',
            })
    elif effect_type == 'next_attack_multiplier':
        combat['next_attack_multiplier'] = max(float(combat.get('next_attack_multiplier') or 1), float(amount))
    elif effect_type == 'next_skill_repeats':
        combat['next_skill_repeats'] = max(int(combat.get('next_skill_repeats') or 0), int(amount))
    elif effect_type == 'magic_spend_shield_turn':
        # 魔法口罩：本回合你每消耗1M，获得X层护盾。
        combat['magic_spend_shield_turn'] = max(
            int(combat.get('magic_spend_shield_turn') or 0),
            max(0, int(amount)),
        )
    elif effect_type == 'temporary_effect':
        script = str(effect.get('script') or '')
        if script == 'sewage':
            combat['sewage_active'] = True
            for hand_card in combat.get('hand', []):
                hand_card.setdefault('modifiers', {})['temporary_free_e'] = True
        elif script == 'disc':
            combat['disc_active'] = True
        elif script == 'orbit_cancer_poison':
            # 癌细胞（表15 轨道使）：使用后本回合每打一张牌，对目标施加X层中毒。
            combat['orbit_cancer_poison'] = max(0, int(amount or 0))
        elif script:
            combat[script] = True
    elif effect_type == 'temporary_cost_down':
        scope = effect.get('scope')
        for hand_card in combat['hand']:
            hand_values = _card_values(hand_card)
            if scope != 'all' and hand_values.get('type') != scope:
                continue
            modifiers = hand_card.setdefault('modifiers', {})
            amount = max(0, int(amount))
            modifiers['temporary_swift'] = int(modifiers.get('temporary_swift') or 0) + amount
            modifiers['swift'] = int(modifiers.get('swift') or 0) + amount
    elif effect_type == 'decaying_shield':
        delta = int(card.get('modifiers', {}).get('shield_value_delta') or 0)
        _gain_shield(state, max(0, int(amount) + delta), events)
        card.setdefault('modifiers', {})['shield_value_delta'] = delta - int(effect.get('decay') or 0)
    elif effect_type == 'delayed_copy':
        modifiers = card.get('modifiers') or {}
        # Preserve the instance's tags without carrying turn bonuses or consumed enchantments forward.
        tag_modifiers = {
            key: copy.deepcopy(modifiers[key])
            for key in ('extra_tags', 'remove_exile', 'force_exile', 'force_void', 'retain')
            if key in modifiers
        }
        combat.setdefault('delayed_copies', []).append({
            'def_id': card['def_id'],
            'upgraded': bool(card.get('upgraded')),
            'modifiers': tag_modifiers,
            'turns': 1,
        })
    elif effect_type == 'delayed_player_status':
        combat.setdefault('delayed_player_statuses', []).append({
            'status': str(effect.get('status') or ''),
            'amount': int(amount),
        })
    elif effect_type == 'draw_attack_power':
        drawn_ids = _draw_cards(
            state,
            int(amount),
            seed,
            events,
            context.get('autoplay_depth', 0),
        )
        by_id = {
            item['instance_id']: item
            for pile_name in ('hand', 'discard_pile')
            for item in combat.get(pile_name, [])
        }
        attacks = sum(
            1 for instance_id in drawn_ids
            if instance_id in by_id
            and _card_values(by_id[instance_id]).get('type') == 'thorn'
        )
        power = max(0, int(effect.get('power') or 0)) * (
            attacks if int(amount) > 1 else 1
        )
        if power:
            before = int(combat.get('temporary_power') or 0)
            combat['temporary_power'] = before + power
            events.append({
                'type': 'status',
                'target_id': 'player',
                'status': 'temporary_power',
                'amount': power,
                'before': before,
                'after': int(combat['temporary_power']),
                'source': card.get('def_id'),
            })
        if attacks and int(effect.get('elixir') or 0):
            _gain_elixir(state, int(effect['elixir']), events)
    elif effect_type == 'create_discard_copy':
        created = _copy_card_instance(state, card)
        combat['discard_pile'].append(created)
        events.append({
            'type': 'card_created',
            'card_instance_id': created['instance_id'],
            'def_id': created['def_id'],
            'destination': 'discard_pile',
        })
    elif effect_type == 'shield_with_power':
        _gain_shield(
            state,
            int(amount) + int(combat.get('power') or 0) + int(combat.get('temporary_power') or 0),
            events,
        )
    elif effect_type == 'permanent_damage_growth':
        _sync_persistent_card_modifier(state, card, 'damage_bonus', int(amount))
        events.append({
            'type': 'card_modified',
            'card_instance_id': card['instance_id'],
            'modifier': 'damage_bonus',
            'amount': int(amount),
            'permanent': True,
        })
    elif effect_type == 'permanent_swift':
        _sync_persistent_card_modifier(state, card, 'swift', int(amount))
        events.append({
            'type': 'card_modified',
            'card_instance_id': card['instance_id'],
            'modifier': 'swift',
            'amount': int(amount),
            'permanent': True,
        })
    elif effect_type == 'self_swift':
        modifiers = card.setdefault('modifiers', {})
        before = max(0, int(modifiers.get('swift') or 0))
        modifiers['swift'] = before + max(0, int(amount))
        events.append({
            'type': 'card_modified',
            'card_instance_id': card['instance_id'],
            'modifier': 'swift',
            'amount': max(0, int(amount)),
            'before': before,
            'after': int(modifiers['swift']),
        })
    elif effect_type == 'elixir_if_active_discard':
        if int(combat.get('active_discards_this_turn') or 0) > 0:
            _gain_elixir(state, int(amount), events)
    elif effect_type == 'random_damage_per_discards':
        hits = 1 + math.floor(
            int(combat.get('active_discards_this_turn') or 0)
            / max(1, int(effect.get('divisor') or 1))
        )
        attack_values = copy.deepcopy(effect)
        attack_values['tags'] = tuple(_card_tags(values))
        for _ in range(hits):
            living = _living_enemies(combat)
            if not living:
                break
            target = _rng(state, seed, 'maple_random_target').choice(living)
            _enemy_physical_damage(
                state,
                target,
                int(amount),
                1,
                events,
                _localized(values.get('name')),
                values=attack_values,
                attack_multiplier=context.get('attack_multiplier', 1),
                seed=seed,
            )
    elif effect_type == 'choose_random_generated':
        character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
        pool = list(story_shop_card_ids(character_id))
        count = min(max(1, int(amount)), len(pool))
        selected_ids = _rng(state, seed, 'assembler_options').sample(pool, count)
        options = [
            _new_card(
                state,
                card_id,
                bool(effect.get('upgraded') and STORY_CARDS[card_id].get('upgrade')),
            )
            for card_id in selected_ids
        ]
        combat['pending_card_choice'] = {
            'kind': 'generated_card',
            'title': {'zh': '选择1张牌', 'en': 'Choose 1 card'},
            'minimum': 1,
            'maximum': 1,
            'cards': options,
        }
    elif effect_type == 'inspect_draw_choose':
        count = min(max(0, int(amount)), len(combat.get('draw_pile', [])))
        options = [combat['draw_pile'].pop() for _ in range(count)]
        choose = min(max(0, int(effect.get('choose') or 0)), len(options))
        if options:
            combat['pending_card_choice'] = {
                'kind': 'inspect_draw',
                'title': {'zh': f'选择{choose}张牌加入手牌', 'en': f'Choose {choose} cards for your hand'},
                'minimum': choose,
                'maximum': choose,
                'cards': options,
            }
    elif effect_type == 'draw_then_discard':
        _draw_cards(
            state,
            int(amount),
            seed,
            events,
            context.get('autoplay_depth', 0),
        )
        candidates = [
            item for item in combat.get('hand', [])
            if 'sublime' not in _card_tags(_card_values(item))
        ]
        requested_discard = max(0, int(effect.get('discard') or 0))
        required = min(requested_discard, len(candidates))
        if required and len(candidates) <= requested_discard:
            _actively_discard_cards(
                state,
                candidates,
                seed,
                events,
                source=card.get('def_id') or 'card',
            )
            return
        if required:
            combat['pending_card_choice'] = {
                'kind': 'active_discard',
                'title': {'zh': f'主动丢弃{required}张牌', 'en': f'Actively discard {required} cards'},
                'minimum': required,
                'maximum': required,
                'cards': candidates,
                'source': card.get('def_id'),
            }
    elif effect_type == 'self_damage':
        # 刀/荆棘的自伤（2026-10-11 调整）：按「受到伤害」结算，
        # 可被护盾/魔法护盾等阻挡，区别于 lose_health 的直接失去生命。
        _player_raw_damage(
            state,
            max(0, int(amount)),
            events,
            card.get('def_id') or 'self_damage',
        )
    elif effect_type == 'lose_health':
        lost = max(0, int(amount))
        before = int(state['player'].get('health') or 0)
        # 自伤（如赎身钱「失去5H」）同样记为受到伤害，
        # 因此致命时也要走世界树之叶的自动保护，不能绕过。
        lost, _ = _enchantment_prevent_player_damage(
            state,
            lost,
            0,
            events,
            card.get('def_id') or 'lose_health',
        )
        state['player']['health'] = before - lost
        events.append({
            'type': 'player_damage',
            'amount': lost,
            'hits': 1,
            'hit_index': 1,
            'hit_count': 1,
            'history': [{'before': before, 'after': int(state['player']['health']), 'blocked': 0}],
            'before': before,
            'after': int(state['player']['health']),
            'source': card.get('def_id'),
            'health_loss': True,
        })
    elif effect_type == 'swap_piles_draw':
        combat['draw_pile'], combat['discard_pile'] = (
            combat.get('discard_pile', []),
            combat.get('draw_pile', []),
        )
        events.append({'type': 'piles_swapped'})
        _draw_cards(state, int(amount), seed, events, context.get('autoplay_depth', 0))
    elif effect_type == 'next_turn_draw':
        combat['next_turn_draw_delta'] = int(combat.get('next_turn_draw_delta') or 0) + int(amount)
    elif effect_type == 'immediate_extra_turn':
        combat['immediate_extra_turn'] = True
        combat.setdefault('pending_extra_turn_statuses', []).append({
            'status': 'broken',
            'amount': int(amount),
        })
    elif effect_type == 'discard_to_draw_top':
        selected = context.get('reserved_discard_cards') or []
        if selected:
            combat['draw_pile'].append(selected[0])
    elif effect_type == 'elixir_from_hand':
        _gain_elixir(state, math.ceil(len(combat['hand']) * float(amount)), events)
    elif effect_type == 'salt':
        combat.setdefault('salt_multipliers', []).append(int(amount))
    elif effect_type == 'shuffle_hand_redraw':
        shuffled = list(combat['hand'])
        combat['hand'] = []
        combat['draw_pile'].extend(shuffled)
        _rng(state, seed, 'shuffle_hand_redraw').shuffle(combat['draw_pile'])
        events.append({
            'type': 'hand_shuffled',
            'count': len(shuffled),
            'card_instance_ids': [item['instance_id'] for item in shuffled],
        })
        _draw_cards(
            state,
            len(shuffled) + max(0, int(amount)),
            seed,
            events,
            context.get('autoplay_depth', 0),
        )
    elif effect_type == 'electric_damage':
        for target in targets:
            _enemy_electric_damage(
                state,
                target,
                int(amount),
                max(1, int(effect.get('hits') or 1)),
                seed,
                events,
                _localized(values.get('name')),
            )
    elif effect_type == 'magic_x_electric_damage':
        x_magic = max(0, int(context.get('x_magic_cost') or 0))
        if x_magic:
            total = x_magic * max(0, int(amount))
            for target in targets:
                _enemy_electric_damage(
                    state,
                    target,
                    total,
                    1,
                    seed,
                    events,
                    _localized(values.get('name')),
                )
    elif effect_type == 'random_electric_damage':
        hit_count = max(1, int(effect.get('hits') or 1))
        living = _living_enemies(combat)
        for _ in range(hit_count):
            if not living:
                break
            target = _rng(
                state,
                seed,
                f'random_electric_damage:{card.get("def_id") or "card"}',
            ).choice(living)
            _enemy_electric_damage(
                state,
                target,
                int(amount),
                1,
                seed,
                events,
                _localized(values.get('name')),
            )
            living = _living_enemies(combat)
    elif effect_type == 'delayed_all_enemy_damage':
        combat.setdefault('delayed_all_enemy_damages', []).append({
            'amount': max(0, int(amount)),
        })
    elif effect_type == 'static_hold_double_trigger':
        for target in targets:
            if target is not combat and int(target.get('health') or 0) > 0:
                target['static_hold'] = 1
    elif effect_type == 'static_preserve_next':
        for target in targets:
            if target is not combat:
                target['static_preserve'] = max(
                    0,
                    int(target.get('static_preserve') or 0) + max(0, int(amount)),
                )
    elif effect_type == 'elemental_force_repeat':
        choice = str(payload.get('elemental_repeat_choice') or '').strip()
        if choice:
            _apply_elemental_repeat_choice(
                state,
                choice,
                seed,
                events,
                context,
                card,
            )
        elif not combat.get('pending_card_choice'):
            options = []
            option_labels = {
                'elixir': {'zh': '再次获得1E', 'en': 'Gain 1 E again'},
                'magic': {'zh': '再次获得1M', 'en': 'Gain 1 M again'},
                'draw': {'zh': '再抽1张牌', 'en': 'Draw 1 more card'},
                'power': {'zh': '再次获得1层力量', 'en': 'Gain 1 Power again'},
                'shield': {'zh': '再次获得3层护盾', 'en': 'Gain 3 Shield again'},
            }
            for option_id, labels in option_labels.items():
                option = {
                    'instance_id': option_id,
                    'def_id': option_id,
                    'label': labels,
                }
                options.append(option)
            combat['pending_card_choice'] = {
                'kind': 'elemental_repeat_choice',
                'operation_id': f'{card.get("instance_id")}:elemental_repeat',
                'title': {
                    'zh': '元素之力：选择再次触发的一项',
                    'en': 'Elemental Force: choose one effect to trigger again',
                },
                'minimum': 1,
                'maximum': 1,
                'cards': options,
                'payload_key': 'elemental_repeat_choice',
            }
    elif effect_type == 'magic_extra_hits':
        extra = _spend_magic(
            state,
            min(
                max(0, int(effect.get('max_extra') or 0)),
                max(0, int(combat.get('magic') or 0)),
            ),
            events,
            source=card.get('def_id') or 'card',
        )
        attack_values = copy.deepcopy(effect)
        attack_values['tags'] = tuple(_card_tags(values))
        for target in targets:
            _enemy_physical_damage(
                state,
                target,
                int(amount),
                1 + extra,
                events,
                _localized(values.get('name')),
                values=attack_values,
                attack_multiplier=context.get('attack_multiplier', 1),
                seed=seed,
            )
    elif effect_type == 'magic_spent_damage':
        attack_values = copy.deepcopy(effect)
        attack_values['tags'] = tuple(_card_tags(values))
        total_amount = int(amount) + max(0, int(combat.get('magic_spent_this_combat') or 0))
        for target in targets:
            _enemy_physical_damage(
                state,
                target,
                total_amount,
                1,
                events,
                _localized(values.get('name')),
                values=attack_values,
                attack_multiplier=context.get('attack_multiplier', 1),
                seed=seed,
            )
    elif effect_type == 'create_draw_top_copies':
        created = []
        for _ in range(max(0, int(amount))):
            modifiers = {'magic_swift': max(0, int(effect.get('magic_swift') or 0))}
            if effect.get('force_void'):
                modifiers['force_void'] = True
            copy_card = _new_card(
                state,
                card['def_id'],
                bool(effect.get('upgraded')),
                modifiers,
            )
            combat['draw_pile'].append(copy_card)
            created.append(copy_card['instance_id'])
        if created:
            events.append({
                'type': 'cards_created',
                'card_instance_ids': created,
                'def_id': card['def_id'],
                'destination': 'draw_pile',
            })
    elif effect_type == 'retrieve_from_piles':
        options = []
        for pile_name in ('draw_pile', 'discard_pile'):
            for source_card in combat.get(pile_name, []):
                option = copy.deepcopy(source_card)
                option['source_pile'] = pile_name
                options.append(option)
        if options:
            combat['pending_card_choice'] = {
                'kind': 'retrieve_from_piles',
                'title': {'zh': '选择1张牌加入手牌', 'en': 'Choose 1 card for your hand'},
                'minimum': 1,
                'maximum': 1,
                'cards': options,
            }
    elif effect_type == 'self_magic_swift':
        modifiers = card.setdefault('modifiers', {})
        before = max(0, int(modifiers.get('magic_swift') or 0))
        modifiers['magic_swift'] = before + max(0, int(amount))
        events.append({
            'type': 'card_modified',
            'card_instance_id': card['instance_id'],
            'modifier': 'magic_swift',
            'amount': max(0, int(amount)),
            'before': before,
            'after': int(modifiers['magic_swift']),
        })
    elif effect_type == 'magic_enemy_count':
        _gain_magic(state, int(amount) + len(_living_enemies(combat)), events)
    elif effect_type == 'conditional_magic':
        _gain_magic(
            state,
            int(effect.get('zero_amount') or 0)
            if int(combat.get('magic') or 0) <= 0
            else int(amount),
            events,
        )
    elif effect_type == 'generate_magic_cards':
        character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
        pool = [
            card_id for card_id in story_shop_card_ids(character_id)
            for definition in (STORY_CARDS[card_id],)
            if (
                definition.get('cost_m') in ('X', 'x')
                or int(definition.get('cost_m') or 0) > 0
            )
            and definition.get('type') not in ('curse', 'infect')
            and 'unplayable' not in set(definition.get('tags') or ())
        ]
        for _ in range(max(0, int(amount))):
            if not pool:
                break
            generated_id = _rng(state, seed, 'mage_balsam').choice(pool)
            generated = _new_card(
                state,
                generated_id,
                bool(effect.get('upgraded') and STORY_CARDS[generated_id].get('upgrade')),
                {'force_void': True, 'force_exile': True},
            )
            _put_in_hand(state, generated, events)
    elif effect_type == 'overload':
        before = max(0, int(combat.get('overload') or 0))
        combat['overload'] = before + max(0, int(amount))
        events.append({'type': 'status', 'target_id': 'player', 'status': 'overload', 'amount': int(amount)})
    elif effect_type == 'magic_overload':
        before = max(0, int(combat.get('magic_overload') or 0))
        combat['magic_overload'] = before + max(0, int(amount))
        events.append({'type': 'status', 'target_id': 'player', 'status': 'magic_overload', 'amount': int(amount)})
    elif effect_type == 'untargetable':
        before = max(0, int(combat.get('untargetable') or 0))
        combat['untargetable'] = before + max(0, int(amount))
        events.append({'type': 'status', 'target_id': 'player', 'status': 'untargetable', 'amount': int(amount)})
    elif effect_type == 'consume_magic_draw':
        attack_values = copy.deepcopy(effect)
        attack_values['tags'] = tuple(_card_tags(values))
        for target in targets:
            _enemy_physical_damage(
                state,
                target,
                int(amount),
                1,
                events,
                _localized(values.get('name')),
                values=attack_values,
                attack_multiplier=context.get('attack_multiplier', 1),
                seed=seed,
            )
        spent = _spend_magic(
            state,
            min(
                max(0, int(effect.get('max_magic') or 0)),
                max(0, int(combat.get('magic') or 0)),
            ),
            events,
            source=card.get('def_id') or 'card',
        )
        _draw_cards(state, spent, seed, events, context.get('autoplay_depth', 0))
    elif effect_type == 'shield_remaining_magic':
        _gain_shield(state, int(amount) + max(0, int(combat.get('magic') or 0)), events)
    elif effect_type == 'temporary_magic_heavy':
        for hand_card in combat.get('hand', []):
            modifiers = hand_card.setdefault('modifiers', {})
            modifiers['temporary_cost_m_delta'] = int(
                modifiers.get('temporary_cost_m_delta') or 0
            ) + max(0, int(amount))
    elif effect_type == 'temporary_swap_costs':
        combat['temporary_swap_costs'] = True
        for pile_name in ('hand', 'draw_pile', 'discard_pile', 'exile_pile'):
            for pile_card in combat.get(pile_name, []):
                pile_card.setdefault('modifiers', {})['temporary_swap_costs'] = True
    elif effect_type == 'turn_damage_multiplier':
        combat['turn_damage_multiplier'] = (
            float(combat.get('turn_damage_multiplier') or 1) * max(0, float(amount))
        )
    elif effect_type == 'discard_nonmagic_draw_magic':
        discarded = []
        for hand_card in list(combat.get('hand', [])):
            raw_m = _card_values(hand_card).get('cost_m')
            if raw_m in ('X', 'x') or int(raw_m or 0) > 0:
                continue
            combat['hand'].remove(hand_card)
            combat['discard_pile'].append(hand_card)
            discarded.append(hand_card['instance_id'])
        if discarded:
            events.append({
                'type': 'card_discarded',
                'count': len(discarded),
                'card_instance_ids': discarded,
                'reason': card.get('def_id'),
            })
        _draw_cards(
            state,
            len(discarded) + max(0, int(amount)),
            seed,
            events,
            context.get('autoplay_depth', 0),
            'positive_m',
        )
    elif effect_type == 'shield_damage_halved':
        combat['shield_damage_halved'] = True
    elif effect_type == 'draw_then_topdeck':
        _draw_cards(
            state,
            max(0, int(amount)),
            seed,
            events,
            context.get('autoplay_depth', 0),
        )
        candidates = [
            copy.deepcopy(item)
            for item in combat.get('hand', [])
            if 'sublime' not in _card_tags(_card_values(item))
        ]
        required = min(max(0, int(effect.get('choose') or 0)), len(candidates))
        if required:
            combat['pending_card_choice'] = {
                'kind': 'hand_to_draw_top',
                'title': {'zh': f'选择{required}张牌置于抽牌堆顶', 'en': f'Choose {required} cards for the draw pile'},
                'minimum': required,
                'maximum': required,
                'cards': candidates,
            }
    elif effect_type == 'multiply_shield':
        before = max(0, int(combat.get('shield') or 0))
        combat['shield'] = before * max(0, int(amount))
        events.append({
            'type': 'shield',
            'amount': int(combat['shield']) - before,
            'before': before,
            'after': int(combat['shield']),
            'source': card.get('def_id'),
        })
    elif effect_type == 'next_combat_magic':
        player = state['player']
        player['next_combat_magic_bonus'] = max(
            0,
            int(player.get('next_combat_magic_bonus') or 0) + int(amount),
        )
        events.append({'type': 'next_combat_magic', 'amount': int(amount)})
    elif effect_type == 'static':
        for target in targets:
            _apply_static(state, target, int(amount), events, source=card.get('def_id') or 'card')
    elif effect_type == 'multiply_static':
        for target in targets:
            before = max(0, int(target.get('static') or 0))
            target['static'] = before * max(0, int(amount))
            events.append({
                'type': 'status',
                'target_id': target['id'],
                'status': 'static',
                'amount': int(target['static']) - before,
                'before': before,
                'after': int(target['static']),
                'source': card.get('def_id'),
            })
    elif effect_type == 'equipment':
        pass


def _destination_for_card(values, card):
    modifiers = card.get('modifiers') or {}
    tags = _card_tags(values)
    if values.get('type') == 'root':
        return 'equipment'
    if modifiers.get('force_exile'):
        return 'exile_pile'
    # 2026-11-14：放逐优先于回转——自带放逐的牌（如竹子）被忠诚附魔书加上回转后
    # 仍应进放逐区，不能因为回转先判定就留在手牌里无限复用。
    if 'exile' in tags and not modifiers.get('remove_exile'):
        return 'exile_pile'
    if modifiers.get('enchantment_rebound') or 'rebound' in tags:
        return 'hand'
    if values.get('script') == 'return_draw_top':
        return 'draw_pile'
    return 'discard_pile'


def _targets_from_repeat_ids(combat, target_ids):
    targets = []
    for raw_target_id in target_ids or ():
        target_id = str(raw_target_id or '')
        if target_id == 'player':
            targets.append(combat)
            continue
        target = next(
            (
                enemy for enemy in combat.get('enemies', [])
                if str(enemy.get('id') or '') == target_id
            ),
            None,
        )
        if target is None:
            _fail('REPEAT_TARGET_MISSING', '待继续结算的目标已不存在')
        targets.append(target)
    return targets


def _resolve_card_effects_once(
        state, card, values, targets, payload, seed, events, base_context,
        repeat_index, validate_selections=True):
    combat = state['combat']
    # 反馈 #60/#165：重复结算是「这张牌已经打出过、选择也已经用过」的后续段，
    # 不能再按玩家的新出牌去校验一次选择，否则带主动丢弃类效果的攻击牌（护身符、
    # 火把等）在残暴/穿刺这类重复结算里会被判成「请选择1张牌」，整次出牌直接失败。
    if validate_selections:
        _validate_card_selections(combat, card, values, payload)
    context = dict(base_context or {})
    context.pop('selected_count', None)
    reserved_discard_cards = []
    if any(
        effect.get('type') == 'discard_to_draw_top'
        for effect in values.get('effects') or ()
    ):
        reserved_discard_cards = _selected_cards(
            combat,
            payload,
            card,
            key='selected_discard_ids',
            pile='discard_pile',
        )
        for selected_card in reserved_discard_cards:
            combat['discard_pile'].remove(selected_card)
    context['reserved_discard_cards'] = reserved_discard_cards
    direct_target_ids = {
        str(target.get('id') or 'player')
        for target in targets
    }
    instance_id = str(card.get('instance_id') or '')
    for effect_index, effect in enumerate(values.get('effects') or ()):
        effect_event_start = len(events)
        _resolve_effect(
            state,
            card,
            values,
            effect,
            targets,
            payload,
            seed,
            events,
            context,
        )
        effect_events = events[effect_event_start:]
        group_prefix = (
            f'card:{instance_id}:repeat:{repeat_index}:effect:{effect_index}'
        )
        for event in effect_events:
            event.setdefault('actor_id', 'player')
            event.setdefault('source_card_instance_id', instance_id)
            event.setdefault('source_definition_id', card.get('def_id'))
            event.setdefault('effect_index', effect_index)
            event.setdefault('repeat_index', repeat_index)
            event_targets = set(_story_event_target_ids(event))
            if (
                len(direct_target_ids) > 1
                and event_targets.intersection(direct_target_ids)
                and event.get('source') not in ('linked', 'reflection')
            ):
                hit_index = max(0, int(event.get('hit_index') or 0))
                event.setdefault(
                    'parallel_group',
                    f'{group_prefix}:hit:{hit_index}' if hit_index else group_prefix,
                )
    # 轨道卡打出后：效果结算完成，在其轨道末尾生成耐久为X的花瓣（表15）。
    if state.get('phase') == 'combat':
        orbit_value = values.get('orbit')
        # 分裂器等对牌堆卡加的轨道层数在此并入耐久；原无轨道的牌获得轨道
        # （表15「轨道层数+2」对任意被选牌生效，不只是已有轨道的牌）。
        orbit_bonus = 0
        if isinstance(card, dict):
            modifiers = card.get('modifiers') or {}
            try:
                orbit_bonus = int(modifiers.get('orbit_bonus') or 0)
            except (TypeError, ValueError):
                orbit_bonus = 0
        if orbit_value or orbit_bonus:
            petal = _orbit_new_petal(
                state,
                combat,
                card.get('def_id'),
                values,
                int(orbit_value or 0) + orbit_bonus,
                events,
                source='play',
            )
            # 海枣：此卡在轨道上的伤害永久+成长值（本场战斗累计）。
            if str(card.get('def_id')) == 'date_palm':
                petal['vars']['damage_bonus'] = int(combat.get('orbit_date_palm_bonus') or 0)
            elif str(card.get('def_id')) == 'magic_shard':
                petal['vars']['damage_bonus'] = 0
        if values.get('orbit') or values.get('orbit_effects'):
            combat['orbit_cards_played_this_turn'] = int(combat.get('orbit_cards_played_this_turn') or 0) + 1


def _enchantment_killed_enemy_ids(combat, context):
    before_health = context.get('enchantment_enemy_health_before') or {}
    return [
        enemy_id for enemy_id, before in before_health.items()
        if int(before or 0) > 0
        and any(
            str(enemy.get('id') or '') == str(enemy_id)
            and int(enemy.get('health') or 0) <= 0
            for enemy in combat.get('enemies', [])
        )
    ]


def _enchantment_schedule_retrieve(combat, card):
    options = []
    for pile_name in ('draw_pile', 'discard_pile'):
        for item in combat.get(pile_name, []):
            option = copy.deepcopy(item)
            option['source_pile'] = pile_name
            options.append(option)
    required_piles = {
        str(option.get('source_pile') or '') for option in options
    }
    if not required_piles:
        return False
    required = len(required_piles)
    combat['pending_card_choice'] = {
        'kind': 'enchantment_retrieve',
        'operation_id': f'{card.get("instance_id")}:enchantment:rapids',
        'title': {
            'zh': '激流：从每个非空牌堆各取1张牌',
            'en': 'Rapids: take 1 card from each non-empty pile',
        },
        'minimum': required,
        'maximum': required,
        'cards': options,
        'payload_key': 'selected_card_ids',
    }
    return True


def _apply_enchantment_post_card_use(
        state, card, target_ids, seed, events, context):
    """Resolve enchantments that trigger once after the complete card use."""
    combat = state['combat']
    if (
        _has_relic(state, 'brutal')
        and _card_values(card).get('type') == 'thorn'
        and _enchantment_killed_enemy_ids(combat, context)
    ):
        remaining = list(_living_enemies(combat))
        if remaining:
            target = _rng(
                state,
                seed,
                f'brutal:{card.get("instance_id")}',
            ).choice(remaining)
            events.append({
                'type': 'relic_repeat',
                'card_instance_id': card.get('instance_id'),
                'def_id': card.get('def_id'),
                'enemy_id': target.get('id'),
                'source': 'brutal',
            })
            _resolve_card_effects_once(
                state,
                card,
                _card_values(card),
                [target],
                {},
                seed,
                events,
                context,
                1,
                validate_selections=False,
            )
    modifiers = card.get('modifiers')
    if not isinstance(modifiers, dict):
        return False
    target_id_set = {str(item) for item in target_ids or ()}
    targets = [
        enemy for enemy in combat.get('enemies', [])
        if str(enemy.get('id') or '') in target_id_set
    ]
    if 'player' in target_id_set:
        targets.append(combat)
    source = card.get('def_id') or 'enchantment'

    electric = max(0, int(modifiers.get('enchantment_electric_damage') or 0))
    if electric:
        for target in list(targets):
            if int(target.get('health') or 0) > 0:
                _enemy_electric_damage(
                    state,
                    target,
                    electric,
                    1,
                    seed,
                    events,
                    source,
                )

    event_start = max(0, int(context.get('enchantment_event_start') or 0))
    fire_amount = max(0, int(modifiers.get('enchantment_fire_on_hit_once') or 0))
    if fire_amount:
        hit_event = next((
            event for event in events[event_start:]
            if event.get('type') == 'enemy_damage'
            and int(event.get('amount') or 0) > 0
            and str(event.get('source_card_instance_id') or '')
            == str(card.get('instance_id') or '')
        ), None)
        if hit_event:
            hit_target = next((
                enemy for enemy in combat.get('enemies', [])
                if str(enemy.get('id') or '') == str(hit_event.get('enemy_id') or '')
                and int(enemy.get('health') or 0) > 0
            ), None)
            if hit_target is not None:
                _apply_status(
                    state,
                    hit_target,
                    'fire',
                    fire_amount,
                    events,
                    source='flame_bonus',
                )
            modifiers.pop('enchantment_fire_on_hit_once', None)

    killed_ids = set(_enchantment_killed_enemy_ids(combat, context))
    if killed_ids and modifiers.get('enchantment_double_reward_on_kill'):
        combat['double_card_reward'] = True

    # Puncture repeats only cards that do not need a fresh auxiliary card
    # selection. The target is rerolled after every lethal repeat.
    if killed_ids and modifiers.get('enchantment_repeat_on_kill'):
        values = _card_values(card)
        selection = _repeated_card_selection_spec(combat, card, values)
        remaining = list(_living_enemies(combat))
        repeat_index = max(1, int(context.get('enchantment_puncture_repeats') or 0) + 1)
        repeat_limit = len(combat.get('enemies') or ())
        while remaining and repeat_index <= repeat_limit and not (
            selection and int(selection.get('maximum') or 0) > 0
        ):
            target = _rng(
                state,
                seed,
                f'enchantment_puncture:{card.get("instance_id")}:{repeat_index}',
            ).choice(remaining)
            before = int(target.get('health') or 0)
            _resolve_card_effects_once(
                state,
                card,
                values,
                [target],
                {},
                seed,
                events,
                context,
                repeat_index,
                validate_selections=False,
            )
            if electric and int(target.get('health') or 0) > 0:
                _enemy_electric_damage(state, target, electric, 1, seed, events, source)
            if before > 0 and int(target.get('health') or 0) <= 0:
                killed_ids.add(str(target.get('id') or ''))
                if modifiers.get('enchantment_double_reward_on_kill'):
                    combat['double_card_reward'] = True
                remaining = list(_living_enemies(combat))
                repeat_index += 1
                continue
            break

    living_targets = [
        target for target in targets
        if target is combat or int(target.get('health') or 0) > 0
    ]
    for target in living_targets:
        weak = max(0, int(modifiers.get('enchantment_weak_once') or 0))
        if weak:
            _apply_status(state, target, 'weak', weak, events, source='repel')
        impact = max(0, int(modifiers.get('enchantment_impact_once') or 0))
        if impact:
            _apply_status(state, target, 'weak', impact, events, source='impact')
            _apply_status(state, target, 'vulnerable', impact, events, source='impact')
        vulnerable = max(0, int(modifiers.get('enchantment_vulnerable_once') or 0))
        if vulnerable:
            _apply_status(state, target, 'vulnerable', vulnerable, events, source='wind_blast')

    if modifiers.get('enchantment_disc_once'):
        # 摔落缓冲：下一次使用时获得一层圆盘，
        # 等同圆盘卡的效果（本回合受到的物理伤害向下取整减半）。
        combat['disc_active'] = True
    player_effects = (
        ('enchantment_immunity_once', 'negative_status_immunity', 'fire_protection'),
        ('enchantment_power_once', 'power', 'strength'),
        ('enchantment_reflection_once', 'reflection', 'thorns'),
    )
    for modifier_key, status, effect_source in player_effects:
        amount = max(0, int(modifiers.get(modifier_key) or 0))
        if amount:
            _apply_status(state, combat, status, amount, events, source=effect_source)

    draw_to_full = bool(modifiers.get('enchantment_draw_to_full_once'))
    if draw_to_full:
        _draw_cards(
            state,
            max(0, int(STORY_RULES['hand_limit']) - len(combat.get('hand', []))),
            seed,
            events,
        )

    # 附魔书赋予的威力与卡牌威力同规则：打出后清除（永久的竹子类加成不受影响）。
    enchantment_power = max(0, int(modifiers.pop('enchantment_power', 0) or 0))
    if enchantment_power:
        remaining_power = int(modifiers.get('damage_bonus') or 0) - enchantment_power
        if remaining_power > 0:
            modifiers['damage_bonus'] = remaining_power
        else:
            modifiers.pop('damage_bonus', None)
    retrieve = bool(modifiers.get('enchantment_retrieve_once'))
    for key in (
        'enchantment_shield_bonus_once', 'enchantment_draw_to_full_once',
        'enchantment_disc_once', 'enchantment_immunity_once',
        'enchantment_repeat_once', 'enchantment_power_once',
        'enchantment_impact_once', 'enchantment_retrieve_once',
        'enchantment_reflection_once', 'enchantment_vulnerable_once',
        'enchantment_weak_once',
    ):
        modifiers.pop(key, None)
    enchantment_label_keys = (
        'shield_bonus_once', 'draw_to_full_once', 'disc_once',
        'fire_on_hit_once', 'immunity_once', 'repeat_on_kill',
        'weak_once', 'double_reward_on_kill', 'repeat_once',
        'power_once', 'impact_once', 'retrieve_once', 'damage_bonus',
        'reflection_once', 'vulnerable_once',
    )
    labels = modifiers.get('enchantment_labels')
    if isinstance(labels, dict):
        for label_key in enchantment_label_keys:
            labels.pop(label_key, None)
        if not labels:
            modifiers.pop('enchantment_labels', None)
    if not modifiers:
        card.pop('modifiers', None)
    return retrieve


def _finalize_played_card(
        state, card, values, seed, events, base_context,
        sewage_was_active):
    combat = state['combat']
    instance_id = str(card.get('instance_id') or '')
    if (
        values.get('script') == 'light_sprout'
        and 'exile' not in _card_tags(values)
        and not (card.get('modifiers') or {}).get('force_exile')
    ):
        generated = _new_card(
            state,
            card['def_id'],
            card.get('upgraded'),
            {'generated': True, 'force_exile': True},
        )
        draw_pile = combat['draw_pile']
        insert_at = _rng(state, seed, 'light_sprout').randrange(len(draw_pile) + 1)
        draw_pile.insert(insert_at, generated)
        events.append({
            'type': 'card_created',
            'card_instance_id': generated['instance_id'],
            'def_id': generated['def_id'],
            'destination': 'draw_pile',
            'actor_id': 'player',
            'source_card_instance_id': instance_id,
            'source_definition_id': card['def_id'],
        })

    destination_event_start = len(events)
    destination = _destination_for_card(values, card)
    if destination == 'equipment':
        card['turns_equipped'] = 0
        combat['equipment'].append(card)
        events.append({
            'type': 'equipment_added',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
        })
    else:
        if destination == 'hand':
            _put_in_hand(state, card, events)
        else:
            combat[destination].append(card)
        if destination == 'exile_pile':
            _notify_exiled(state, card, events, seed)
    for event in events[destination_event_start:]:
        event.setdefault('actor_id', 'player')
        event.setdefault('source_card_instance_id', instance_id)
        event.setdefault('source_definition_id', card['def_id'])
    combat['cards_played_this_turn'] = int(combat.get('cards_played_this_turn') or 0) + 1
    # 癌细胞（表15 轨道使）：本回合每打出一张牌，对随机存活敌人施加X层中毒。
    cancer_poison = int(combat.get('orbit_cancer_poison') or 0)
    if cancer_poison > 0 and state.get('phase') == 'combat':
        living = _living_enemies(combat)
        if living:
            enemy = _rng(state, seed, 'orbit_cancer_poison').choice(living)
            _apply_status(state, enemy, 'poison', cancer_poison, events, source='cancer_cell')
    counts = combat.setdefault('card_use_counts', {})
    counts[card['def_id']] = int(counts.get(card['def_id']) or 0) + 1
    if values.get('type') == 'thorn' and int(combat.get('bleed') or 0) > 0:
        bleed = int(combat['bleed'])
        _player_raw_damage(state, bleed, events, 'bleed')
        combat['bleed'] = math.floor(bleed / 2)
        events.append({
            'type': 'status_decay',
            'target_id': 'player',
            'status': 'bleed',
            'before': bleed,
            'after': int(combat['bleed']),
        })
    if values.get('script') == 'factory_waste':
        for target in _living_enemies(combat):
            if target.get('def_id') != 'reconstructor_enemy':
                continue
            target['received_factory_waste'] = True
            target['missed_factory_waste_last_turn'] = False
            before_fragment = int(target.get('fragment') or 0)
            target['fragment'] = before_fragment + 1
            before_power = int(target.get('power') or 0)
            target['power'] = before_power + 1
            if int(target['fragment']) >= 5:
                target['move_index'] = 4
            else:
                target['move_index'] = _rng(
                    state,
                    seed,
                    f'reconstructor_fragment:{target["id"]}',
                ).randrange(3)
            events.extend((
                {
                    'type': 'status',
                    'target_id': target['id'],
                    'status': 'fragment',
                    'amount': 1,
                    'before': before_fragment,
                    'after': int(target['fragment']),
                    'source': 'factory_waste',
                },
                {
                    'type': 'enemy_gain',
                    'enemy_id': target['id'],
                    'effect_kind': 'power',
                    'amount': 1,
                    'before': before_power,
                    'after': int(target['power']),
                    'source': 'factory_waste',
                },
                {
                    'type': 'enemy_intent_changed',
                    'enemy_id': target['id'],
                    'reason': 'reconstruction',
                },
            ))
    if int(combat.get('broken') or 0) > 0:
        _player_raw_damage(state, int(combat['broken']), events, 'broken')
    if sewage_was_active and state.get('phase') == 'combat':
        discard_candidates = [
            item for item in combat.get('hand', [])
            if 'sublime' not in _card_tags(_card_values(item))
        ]
        if discard_candidates:
            discarded = _rng(state, seed, 'sewage_active_discard').choice(
                discard_candidates
            )
            _actively_discard_cards(
                state,
                [discarded],
                seed,
                events,
                source='sewage',
            )
    retrieve = _apply_enchantment_post_card_use(
        state,
        card,
        base_context.get('enchantment_target_ids') or (),
        seed,
        events,
        base_context,
    )
    if _check_combat_end(state, seed, events):
        return
    if retrieve and _enchantment_schedule_retrieve(combat, card):
        return
    if combat.pop('immediate_extra_turn', False):
        _prepare_player_turn_end(state, seed, events, reason='immediate_extra_turn')
        if _check_combat_end(state, seed, events):
            return
        _turn_boundary(state, seed, events, extra=True)


def _continue_repeated_card_play(
        state, card, target_ids, base_payload, repeat_index, repeat_count,
        base_context, sewage_was_active, seed, events):
    combat = state['combat']
    repeat_index = max(0, int(repeat_index or 0))
    repeat_count = max(repeat_index, int(repeat_count or 0))
    pending = combat.get('pending_card_choice')
    if isinstance(pending, dict):
        pending['after_choice_repeat'] = {
            'card': copy.deepcopy(card),
            'target_ids': list(target_ids or ()),
            'payload': copy.deepcopy(base_payload or {}),
            'repeat_index': repeat_index,
            'repeat_count': repeat_count,
            'context': copy.deepcopy(base_context or {}),
            'sewage_was_active': bool(sewage_was_active),
        }
        return
    while repeat_index < repeat_count:
        values = _card_values(card)
        selection = _repeated_card_selection_spec(combat, card, values)
        if selection and not selection.get('possible'):
            break
        if selection and int(selection.get('maximum') or 0) > 0:
            card_name_zh = _localized(values.get('name'), 'zh')
            card_name_en = _localized(values.get('name'), 'en')
            combat['pending_card_choice'] = {
                'kind': 'repeat_card_play',
                'operation_id': f'{card.get("instance_id")}:repeat:{repeat_index}',
                'title': {
                    'zh': f'再次结算{card_name_zh}',
                    'en': f'Resolve {card_name_en} again',
                },
                'minimum': int(selection.get('minimum') or 0),
                'maximum': int(selection.get('maximum') or 0),
                'cards': copy.deepcopy(selection.get('cards') or []),
                'payload_key': str(selection.get('payload_key') or ''),
                'continuation': {
                    'card': copy.deepcopy(card),
                    'target_ids': list(target_ids or ()),
                    'payload': copy.deepcopy(base_payload or {}),
                    'repeat_index': repeat_index,
                    'repeat_count': repeat_count,
                    'context': copy.deepcopy(base_context or {}),
                    'sewage_was_active': bool(sewage_was_active),
                },
            }
            return
        repeat_payload = copy.deepcopy(base_payload or {})
        if selection and selection.get('payload_key'):
            repeat_payload[str(selection['payload_key'])] = []
        targets = _targets_from_repeat_ids(combat, target_ids)
        _resolve_card_effects_once(
            state,
            card,
            values,
            targets,
            repeat_payload,
            seed,
            events,
            base_context,
            repeat_index,
            validate_selections=False,
        )
        repeat_index += 1
        pending = combat.get('pending_card_choice')
        if isinstance(pending, dict):
            pending['after_choice_repeat'] = {
                'card': copy.deepcopy(card),
                'target_ids': list(target_ids or ()),
                'payload': copy.deepcopy(base_payload or {}),
                'repeat_index': repeat_index,
                'repeat_count': repeat_count,
                'context': copy.deepcopy(base_context or {}),
                'sewage_was_active': bool(sewage_was_active),
            }
            return
    _finalize_played_card(
        state,
        card,
        _card_values(card),
        seed,
        events,
        base_context,
        sewage_was_active,
    )


def _resume_repeated_card_play(state, continuation, payload, seed, events):
    card = continuation.get('card')
    if not isinstance(card, dict) or not card.get('instance_id'):
        _fail('INVALID_CARD_REPEAT', '待继续结算的卡牌数据无效')
    combat = state['combat']
    repeat_index = max(0, int(continuation.get('repeat_index') or 0))
    repeat_count = max(repeat_index + 1, int(continuation.get('repeat_count') or 0))
    target_ids = list(continuation.get('target_ids') or ())
    base_context = copy.deepcopy(continuation.get('context') or {})
    values = _card_values(card)
    targets = _targets_from_repeat_ids(combat, target_ids)
    _resolve_card_effects_once(
        state,
        card,
        values,
        targets,
        payload,
        seed,
        events,
        base_context,
        repeat_index,
        validate_selections=False,
    )
    _continue_repeated_card_play(
        state,
        card,
        target_ids,
        continuation.get('payload') or {},
        repeat_index + 1,
        repeat_count,
        base_context,
        bool(continuation.get('sewage_was_active')),
        seed,
        events,
    )


def _card_has_favorite(card) -> bool:
    """钟爱（Favorite）标记：按“键是否存在”判断，兼容旧存档里的 0（反馈 #131/#132）。"""
    modifiers = card.get('modifiers') if isinstance(card, dict) else None
    return isinstance(modifiers, dict) and 'favorite' in modifiers


def _play_card(state, payload, seed, events, autoplay_depth=0):
    combat_gate = state.get('combat') or {}
    if (
        _seat_count(state) > 1
        and combat_gate.get('turn') == 'player'
        and int(combat_gate.get('mounted_seat') or 0) in (combat_gate.get('ready_seats') or [])
    ):
        _fail('SEAT_ALREADY_READY', '本回合已就绪，等待其他玩家')
    if state.get('phase') != 'combat':
        _fail('NOT_IN_COMBAT', '当前不在战斗中')
    combat = state['combat']
    if combat.get('turn') != 'player':
        _fail('NOT_PLAYER_TURN', '当前不是玩家回合')
    instance_id = str(payload.get('card_instance_id') or '')
    card = next((item for item in combat['hand'] if item['instance_id'] == instance_id), None)
    if not card:
        _fail('CARD_NOT_IN_HAND', '这张牌不在手牌中')
    values = _card_values(card)
    if not _is_card_playable(state, card, automatic=bool(payload.get('automatic'))):
        _fail('CARD_NOT_PLAYABLE', '当前无法打出这张牌')
    sewage_was_active = bool(combat.get('sewage_active'))
    _validate_card_selections(combat, card, values, payload)
    if int(combat.get('cards_played_this_turn') or 0) == 1:
        for enemy in _living_enemies(combat):
            miracle = max(0, int(enemy.get('miracle') or 0))
            # Workbook 12（蝉）：若自身已有闪避则不触发奇迹（不消耗次数）。
            if (
                'miracle' in STORY_ENEMIES[enemy['def_id']].get('traits', ())
                and miracle
                and int(enemy.get('evade') or 0) <= 0
            ):
                enemy['miracle'] = miracle - 1
                events.append({
                    'type': 'enemy_gain',
                    'enemy_id': enemy['id'],
                    'effect_kind': 'miracle',
                    'amount': -1,
                    'before': miracle,
                    'after': int(enemy['miracle']),
                    'source': 'miracle',
                })
                _apply_status(state, enemy, 'evade', 1, events, source='miracle')
    targets = _card_targets(combat, values, payload)
    modifiers = card.get('modifiers') if isinstance(card.get('modifiers'), dict) else {}
    if modifiers.get('enchantment_armor_break'):
        for target in targets:
            if target is combat:
                continue
            before_shield = max(0, int(target.get('shield') or 0))
            if before_shield:
                target['shield'] = 0
                events.append({
                    'type': 'status_cleared',
                    'target_id': target.get('id'),
                    'status': 'shield',
                    'before': before_shield,
                    'source': 'armor_break',
                    'source_card_instance_id': instance_id,
                    'source_definition_id': card.get('def_id'),
                })
    cost_e = values.get('cost_e')
    x_cost = int(combat.get('elixir') or 0) if cost_e == 'X' else int(cost_e or 0)
    # GB-395（胡萝卜）：本回合使用过轨道卡时可免费打出——是费用为 0，
    # 不是"先付后退"；0E 时也必须能打出。
    if values.get('free_if_orbit_played') and cost_e != 'X':
        if int(combat.get('orbit_cards_played_this_turn') or 0) > 0:
            x_cost = 0
    raw_cost_m = values.get('cost_m')
    if raw_cost_m in ('X', 'x'):
        x_magic_cost = _spend_magic(
            state,
            max(0, int(combat.get('magic') or 0)),
            events,
            source=card.get('def_id') or 'card',
        )
        cost_m = x_magic_cost
    else:
        x_magic_cost = 0
        cost_m = int(raw_cost_m or 0)
    if int(modifiers.get('enchantment_health_cost') or 0) > 0:
        # 经验修补（2026-10-22 修正口径）：所有花费由生命抵扣，每点花费1H，
        # E/M 不再消耗。X 费用按结算时的全部剩余资源量计入。
        if raw_cost_m in ('X', 'x'):
            health_cost = x_cost + x_magic_cost
        else:
            health_cost = x_cost + cost_m
        health_before = int(state['player'].get('health') or 0)
        state['player']['health'] = health_before - health_cost
        events.append({
            'type': 'player_health_paid',
            'amount': health_cost,
            'before': health_before,
            'after': int(state['player']['health']),
            'source': 'experience_patch',
            'source_card_instance_id': instance_id,
            'source_definition_id': card.get('def_id'),
        })
    else:
        _spend_elixir(state, x_cost, events, source=card.get('def_id') or 'card')
        if raw_cost_m not in ('X', 'x'):
            _spend_magic(state, cost_m, events, source=card.get('def_id') or 'card')
    is_infect_play = bool((card.get('modifiers') or {}).get('infect'))
    if is_infect_play:
        hand_index = combat['hand'].index(card)
        for neighbor_index in (hand_index - 1, hand_index + 1):
            if 0 <= neighbor_index < len(combat['hand']):
                neighbor = combat['hand'][neighbor_index]
                copied = copy.deepcopy(card)
                copied['instance_id'] = neighbor['instance_id']
                combat['hand'][neighbor_index] = copied
                events.append({
                    'type': 'card_transformed',
                    'card_instance_id': copied['instance_id'],
                    'from_def_id': neighbor.get('def_id') or '',
                    'to_def_id': card.get('def_id') or '',
                    'source': 'infect',
                })
    # 反馈 #131/#132：钟爱原来写的是 ``modifiers['favorite'] = 0``，而这里是真值判断，
    # 0 恒为假 → 费用 -1 和「手中有钟爱时打出别的牌受 2D」两条都不触发。改成按
    # “键是否存在”判断，顺带兼容旧存档里的 0。
    if not _card_has_favorite(card):
        favorite_count = sum(
            1
            for hand_card in combat.get('hand', [])
            if _card_has_favorite(hand_card)
        )
        if favorite_count:
            _player_raw_damage(
                state,
                2 * favorite_count,
                events,
                'favorite',
            )
    combat['hand'].remove(card)
    if _card_has_favorite(card):
        card.setdefault('modifiers', {})
        card['modifiers']['cost_e_delta'] = int(
            card['modifiers'].get('cost_e_delta') or 0
        ) - 1
        events.append({
            'type': 'card_cost_reduced',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'amount': 1,
            'source': 'favorite',
        })
    events.append({
        'type': 'card_played',
        'card_instance_id': instance_id,
        'def_id': card['def_id'],
        'target_ids': [target.get('id', 'player') for target in targets],
        'automatic': bool(payload.get('automatic')),
        'actor_id': 'player',
        'source_card_instance_id': instance_id,
        'source_definition_id': card['def_id'],
    })
    if cost_m > 0:
        for equipment, effect in list(_equipment_effects(combat, 'electric_on_m_card')):
            living = _living_enemies(combat)
            if not living:
                break
            target = _rng(
                state,
                seed,
                f'electric_on_m_card:{equipment.get("instance_id") or equipment.get("def_id")}',
            ).choice(living)
            _enemy_electric_damage(
                state,
                target,
                max(0, int(effect.get('amount') or 0)),
                1,
                seed,
                events,
                equipment.get('def_id') or 'mage_blueberry',
            )
    charge = max(0, int((card.get('modifiers') or {}).get('charge') or 0))
    if charge:
        _player_raw_damage(state, charge, events, 'charge')
        # 反馈 #327：打出结算电荷伤害后清零层数——旧实现只伤不清，牌进
        # 弃牌堆后抽回再打又触发一次，电荷「永远无法减少」。
        card.setdefault('modifiers', {})['charge'] = 0
    is_attack = values.get('type') == 'thorn'
    is_skill = values.get('type') == 'bloom'
    attack_multiplier = float(combat.get('next_attack_multiplier') or 1) if is_attack else 1
    if is_attack:
        combat['next_attack_multiplier'] = 1
        if _has_relic(state, 'blitz') and not combat.get('blitz_used'):
            combat['blitz_used'] = True
            attack_multiplier *= 2 * _relic_count(state, 'blitz')
            events.append({
                'type': 'attack_multiplier',
                'multiplier': 2 * _relic_count(state, 'blitz'),
                'source': 'blitz',
            })
        if _has_relic(state, 'sword_strategy'):
            _gain_shield(
                state,
                _relic_amount(state, 'sword_strategy'),
                events,
                source='sword_strategy',
            )
    if is_skill:
        for enemy in _living_enemies_with_trait(combat, 'endurance_shell'):
            _gain_shield(
                state,
                int(enemy.get('endurance_shell') or 0),
                events,
                source='endurance_shell',
                enemy=enemy,
            )
    consumes_skill_repeats = is_skill and card.get('def_id') != 'fission'
    repeats = 1 + (
        int(combat.get('next_skill_repeats') or 0)
        if consumes_skill_repeats
        else 0
    )
    repeats += max(0, int(modifiers.get('enchantment_repeat_once') or 0))
    if consumes_skill_repeats:
        combat['next_skill_repeats'] = 0
    context = {
        'x_cost': x_cost,
        'x_magic_cost': x_magic_cost,
        'attack_multiplier': attack_multiplier,
        'autoplay_depth': autoplay_depth,
        'enchantment_event_start': len(events),
        'enchantment_target_ids': [target.get('id', 'player') for target in targets],
        'enchantment_enemy_health_before': {
            str(target.get('id') or ''): int(target.get('health') or 0)
            for target in targets
            if target is not combat
        },
    }
    _resolve_card_effects_once(
        state,
        card,
        values,
        targets,
        payload,
        seed,
        events,
        context,
        0,
    )
    _continue_repeated_card_play(
        state,
        card,
        [target.get('id', 'player') for target in targets],
        _repeated_card_base_payload(payload),
        1,
        repeats,
        context,
        sewage_was_active,
        seed,
        events,
    )


def _enemy_intent(state, enemy):
    definition = STORY_ENEMIES[enemy['def_id']]
    if int(enemy.get('stun') or 0) > 0:
        # 眩晕是一种行动（图鉴口径）：被眩晕的敌人下一次行动显示为眩晕，
        # 不再预告原招式（否则"跳过了但意图仍是攻击"看起来像眩晕无效）。
        return {
            'move_index': -1,
            'name': {'zh': '眩晕', 'en': 'Stunned'},
            'entries': [],
            'summary': '',
        }
    # 多席位：意图附带本轮受害席（与敌方结算同一把纯哈希锁）。
    if (
        definition.get('script') == 'brick_pile'
        and bool(enemy.get('cover_enemy'))
    ):
        return {
            'move_index': -1,
            'name': {'zh': '掩护', 'en': 'Cover'},
            'entries': [],
            'summary': '',
        }
    if definition.get('script') == 'mechanical_flower':
        track = enemy.get('mechanical_track') or []
        if not track:
            return {
                'move_index': 0,
                'name': definition['moves'][0]['name'],
                'entries': [],
                'summary': '',
            }
        card = track[0]
        values = _card_values(card)
        damage, shield, can_draw = _mechanical_track_base_totals(card)
        recycled = damage + shield < 10 and not can_draw
        card_name = values.get('name') or card.get('def_id')
        label = {
            'zh': (
                f'回收{_localized(card_name, "zh")}'
                if recycled
                else f'触发{_localized(card_name, "zh")}'
            ),
            'en': (
                f'Recycle {_localized(card_name, "en")}'
                if recycled
                else f'Resolve {_localized(card_name, "en")}'
            ),
        }
        return {
            'move_index': 0,
            'name': definition['moves'][0]['name'],
            'entries': [{
                'kind': 'card',
                'effect_type': 'mechanical_track',
                'card_id': card.get('def_id'),
                'card': copy.deepcopy(card),
                'amount': 1,
                'target': 'player',
                'label': label,
                'recycled': recycled,
            }],
            'summary': label['zh'],
        }
    move = _next_enemy_move(state, enemy)
    move_index = definition['moves'].index(move)
    parts = []
    entries = []
    for effect in move['effects']:
        effect_type = effect['type']
        amount = _effect_amount(state, effect)
        hits = _effect_hits(state, effect)
        if effect_type == 'damage':
            value = _enemy_physical_hit_amount(state, enemy, amount)
            summary = _damage_summary([value] * hits)
            entries.append({
                'kind': 'attack',
                'amount': value,
                'hits': hits,
                'target': 'player',
                'summary': summary,
            })
            parts.append(summary)
        elif effect_type == 'damage_from_shield':
            divisor = max(1, int(effect.get('divisor') or 1))
            value = _enemy_physical_hit_amount(
                state,
                enemy,
                amount + math.floor(int(enemy.get('shield') or 0) / divisor),
            )
            entries.append({'kind': 'attack', 'amount': value, 'hits': 1, 'target': 'player'})
            parts.append(f'{value}D')
        elif effect_type == 'damage_from_player_status':
            value = _enemy_physical_hit_amount(
                state,
                enemy,
                amount + max(0, int(state['combat'].get(str(effect.get('status') or '')) or 0)),
            )
            entries.append({'kind': 'attack', 'amount': value, 'hits': 1, 'target': 'player'})
            parts.append(f'{value}D')
        elif effect_type == 'consume_status_damage':
            divisor_key = 'lunatic_divisor' if _difficulty(state) == 'lunatic' else 'divisor'
            divisor = max(1, int(effect.get(divisor_key) or effect.get('divisor') or 1))
            value = _enemy_physical_hit_amount(
                state,
                enemy,
                math.floor(max(0, int(enemy.get(str(effect.get('status') or '')) or 0)) / divisor),
            )
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'attack',
                'amount': value,
                'hits': 1,
                'target': 'player',
                'details': {
                    'zh': f'清除自身{_story_term_name(status)}',
                    'en': f'Clear own {_story_term_name(status, "en")}',
                },
            })
            parts.append(f'{value}D')
        elif effect_type == 'consume_magic_damage':
            value = _enemy_physical_hit_amount(
                state,
                enemy,
                amount + max(0, int(enemy.get('magic') or 0)) * max(0, int(effect.get('multiplier') or 0)),
            )
            entries.append({
                'kind': 'attack',
                'amount': value,
                'hits': 1,
                'target': 'player',
                'details': {'zh': '消耗全部M', 'en': 'Spend all M'},
            })
            parts.append(f'{value}D并消耗全部M')
        elif effect_type == 'self_damage':
            entries.append({
                'kind': 'self_damage',
                'amount': amount,
                'hits': hits,
                'target': 'self',
            })
            parts.append(f'自己受到{amount}D')
        elif effect_type == 'gain_power':
            entries.append({'kind': 'buff', 'stat': 'power', 'amount': amount, 'target': 'self'})
            parts.append(f'获得{amount}层力量')
        elif effect_type == 'gain_shield':
            entries.append({'kind': 'defend', 'stat': 'shield', 'amount': amount, 'target': 'self'})
            parts.append(f'获得{amount}层护盾')
        elif effect_type == 'gain_status':
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'status',
                'status': status,
                'amount': amount,
                'target': 'self',
            })
            parts.append(f'获得{amount}层{_story_term_name(status)}')
        elif effect_type == 'player_status':
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'status',
                'status': status,
                'amount': amount,
                'target': 'player',
            })
            parts.append(f'施加{amount}层{_story_term_name(status)}')
        elif effect_type == 'summon_to_ant_count':
            entries.append({
                'kind': 'special',
                'effect_type': effect_type,
                'amount': amount,
                'label': {
                    'zh': f'补充蚂蚁至{amount}只',
                    'en': f'Fill the ant group to {amount}',
                },
                'target': 'self',
            })
            parts.append(f'补充蚂蚁至{amount}只')
        elif effect_type == 'summon_wreckage':
            wreckage_definition = STORY_ENEMIES.get('wreckage') or {}
            entries.append({
                'kind': 'summon',
                'enemy_id': 'wreckage',
                'enemy_name': wreckage_definition.get('name') or '残骸',
                'amount': amount,
                'target': 'self',
                'details': {
                    'zh': '死后依次召唤螃蟹、睡莲与海胆',
                    'en': 'Their deaths summon Crab, Lily Pad, and Urchin in order',
                },
            })
            parts.append(f'召唤{amount}个残骸，死后依次召唤螃蟹、睡莲与海胆')
        elif effect_type == 'summon':
            summoned_id = str(effect.get('enemy_id') or '')
            summoned_definition = STORY_ENEMIES.get(summoned_id) or {}
            summoned_name = _localized(summoned_definition.get('name')) or summoned_id
            summoned_count = amount or 1
            entries.append({
                'kind': 'summon',
                'enemy_id': summoned_id,
                'enemy_name': summoned_definition.get('name') or summoned_name,
                'amount': summoned_count,
                'target': 'self',
            })
            parts.append(f'召唤{summoned_count}只{summoned_name}')
        elif effect_type in ('allies_power', 'allies_shield', 'allies_heal'):
            stats = {'allies_power': 'power', 'allies_shield': 'shield', 'allies_heal': 'health'}
            entry_kind = 'heal' if effect_type == 'allies_heal' else (
                'defend' if effect_type == 'allies_shield' else 'buff'
            )
            entries.append({
                'kind': entry_kind,
                'stat': stats[effect_type],
                'amount': amount,
                'target': 'all_enemies',
            })
            parts.append(f"全体生物+{amount}{_story_term_name(stats[effect_type])}")
        elif effect_type == 'allies_status':
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'status',
                'status': status,
                'amount': amount,
                'target': 'all_enemies',
            })
            parts.append(f'全体生物获得{amount}层{_story_term_name(status)}')
        elif effect_type == 'named_allies_power':
            named_id = str(effect.get('enemy_id') or '')
            named_definition = STORY_ENEMIES.get(named_id) or {}
            entries.append({
                'kind': 'buff',
                'stat': 'power',
                'amount': amount,
                'target': 'named_enemy',
                'enemy_id': named_id,
                'enemy_name': named_definition.get('name') or named_id,
            })
            parts.append(f'{_localized(named_definition.get("name")) or "指定生物"}获得{amount}层力量')
        elif effect_type == 'heal_named_ally_percent':
            named_id = str(effect.get('enemy_id') or '')
            named_definition = STORY_ENEMIES.get(named_id) or {}
            entries.append({
                'kind': 'heal',
                'amount': amount,
                'target': 'named_enemy',
                'enemy_id': named_id,
                'enemy_name': named_definition.get('name') or named_id,
                'percent': True,
            })
            parts.append(f'{_localized(named_definition.get("name")) or "指定生物"}回复{amount}%H')
        elif effect_type in ('lowest_ally_shield', 'adjacent_shield'):
            entries.append({
                'kind': 'defend',
                'stat': 'shield',
                'amount': amount,
                'target': effect_type,
            })
            parts.append(f'生物获得{amount}层护盾')
        elif effect_type == 'self_heal':
            entries.append({'kind': 'heal', 'stat': 'health', 'amount': amount, 'target': 'self'})
            parts.append(f'回复{amount}H')
        elif effect_type == 'add_draw_card':
            entries.append({
                'kind': 'card',
                'card_id': effect.get('card_id'),
                'amount': amount or 1,
                'target': 'player',
            })
            parts.append('向抽牌堆加入牌')
        elif effect_type == 'consume_allies':
            entries.append({'kind': 'consume', 'target': 'all_enemies'})
            parts.append('吞噬生物')
        elif effect_type in {
            'gain_charged', 'gain_charging', 'gain_frenzy', 'gain_hidden',
            'gain_sturdy',
        }:
            status = {
                'gain_charged': 'charged',
                'gain_charging': 'charging',
                'gain_frenzy': 'frenzy',
                'gain_hidden': 'hidden',
                'gain_sturdy': 'sturdy',
            }[effect_type]
            entries.append({'kind': 'status', 'status': status, 'amount': amount, 'target': 'self'})
            parts.append(f'获得{amount}层{_story_term_name(status)}')
        elif effect_type == 'clear_status':
            status = str(effect.get('status') or '')
            entries.append({'kind': 'clear_status', 'status': status, 'target': 'self'})
            parts.append(f'清除{_story_term_name(status)}')
        elif effect_type == 'delayed_hand_charge':
            entries.append({'kind': 'card', 'effect_type': effect_type, 'amount': amount, 'target': 'player'})
            parts.append(f'下回合使所有手牌获得{amount}层电荷')
        elif effect_type == 'all_cards_charge':
            entries.append({
                'kind': 'card',
                'effect_type': effect_type,
                'amount': amount,
                'target': 'player',
            })
            parts.append(f'使所有牌获得{amount}层电荷')
        elif effect_type == 'halve_player_status':
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'consume_status',
                'status': status,
                'amount': math.ceil(max(0, int(state['combat'].get(status) or 0)) / 2),
                'target': 'player',
            })
            parts.append(f'清除一半{_story_term_name(status)}')
        elif effect_type == 'delayed_player_status':
            status = str(effect.get('status') or '')
            entries.append({'kind': 'status', 'status': status, 'amount': amount, 'target': 'player', 'delayed': True})
            parts.append(f'下回合施加{amount}层{_story_term_name(status)}')
        elif effect_type == 'gain_magic':
            entries.append({
                'kind': 'resource',
                'resource': 'magic',
                'amount': amount,
                'target': 'self',
            })
            parts.append(f'获得{amount}M')
        elif effect_type == 'disable_magic_shield':
            entries.append({
                'kind': 'special',
                'effect_type': effect_type,
                'amount': amount,
                'target': 'self',
                'label': {
                    'zh': '下回合魔力护盾失效',
                    'en': 'Magic Shield is disabled next turn',
                },
            })
            parts.append('下回合魔力护盾失效')
        elif effect_type == 'consume_status':
            status = str(effect.get('status') or '')
            entries.append({
                'kind': 'consume_status',
                'status': status,
                'amount': amount,
                'target': 'self',
            })
            parts.append(f'消耗{amount}层{_story_term_name(status)}')
        elif effect_type == 'heal_to_full':
            entries.append({'kind': 'heal', 'target': 'self', 'full': True})
            parts.append('回复至满H')
        elif effect_type == 'lose_max_health_percent':
            entries.append({'kind': 'special', 'effect_type': effect_type, 'amount': amount, 'target': 'self'})
            parts.append(f'H上限-{amount}%')
        elif effect_type == 'consume_pearls_damage':
            entries.append({'kind': 'attack', 'amount': amount, 'target': 'player', 'conditional': 'pearls'})
            parts.append(f'每颗珍珠额外造成{amount}D')
        elif effect_type == 'stun_if_player_shield':
            entries.append({'kind': 'status', 'status': 'stun', 'amount': 1, 'target': 'player', 'conditional': 'shield'})
            parts.append('若玩家仍有护盾则施加1层眩晕')
        elif effect_type == 'self_kill':
            entries.append({'kind': 'self_damage', 'target': 'self', 'lethal': True})
            parts.append('自身死亡')
        else:
            label = {
                'zh': '执行特殊行动',
                'en': 'Perform a special action',
            }
            entries.append({
                'kind': 'special',
                'effect_type': effect_type,
                'amount': amount,
                'label': label,
            })
            parts.append(label['zh'])
    return {
        'move_index': move_index,
        'name': move['name'],
        'entries': entries,
        'summary': '；'.join(parts),
        # 多席位：本轮受害席（纯哈希锁，与敌方结算一致；单人 None）。
        'target_seat': None,
        # 合作（2026-10-12）：敌方攻击同时命中全部存活席，意图展示全员目标。
        'target_all': _seat_count(state) > 1,
    }


def _card_damage_prediction(state, card, enemy, values=None):
    if not enemy:
        return None
    values = values or _card_values(card)
    if values.get('type') != 'thorn':
        return None
    combat = state['combat']
    predicted = []
    cost_e = values.get('cost_e')
    context = {
        'attack_multiplier': float(combat.get('next_attack_multiplier') or 1),
        'x_cost': (
            int(combat.get('elixir') or 0)
            if cost_e == 'X'
            else int(cost_e or 0)
        ),
    }
    simulated_enemy = copy.deepcopy(enemy)
    shield = int(simulated_enemy.get('shield') or 0)
    modifiers = card.get('modifiers') or {}
    if modifiers.get('enchantment_armor_break'):
        shield = 0
    dodge = max(0, int(simulated_enemy.get('evade') or 0))
    precise = 'precise' in _card_tags(values)
    for effect in values.get('effects') or ():
        segment = _player_attack_effect_segment(state, effect, enemy, context)
        if segment is None:
            continue
        base_amount, hits = segment
        # 力量加在每一段；卡牌威力只加首段（与实际结算同口径，2026-10-13）。
        power_bonus = _player_power_bonus(state, effect)
        enchant_bonus = max(0, int(effect.get('enchantment_damage_bonus') or 0))
        first_value = _player_attack_hit_amount(
            state,
            simulated_enemy,
            base_amount,
            effect,
            attack_multiplier=context.get('attack_multiplier', 1),
            power_bonus=power_bonus + enchant_bonus,
        )
        raw_value = _player_attack_hit_amount(
            state,
            simulated_enemy,
            base_amount,
            effect,
            attack_multiplier=context.get('attack_multiplier', 1),
            power_bonus=power_bonus,
        )
        for hit_index in range(max(0, hits)):
            hit_value = first_value if hit_index == 0 else raw_value
            if dodge > 0:
                dodge -= 1
                if precise:
                    hit_value = int(math.ceil(hit_value / 2))
                else:
                    predicted.append(0)
                    continue
            value = _enemy_special_damage_amount(simulated_enemy, hit_value, consume=True)
            blocked = min(shield, max(0, value))
            shield -= blocked
            predicted.append(max(0, value) - blocked)
    electric = max(0, int(modifiers.get('enchantment_electric_damage') or 0))
    static = max(0, int(simulated_enemy.get('static') or 0))
    if electric and static:
        value = math.floor(
            electric * float(combat.get('turn_damage_multiplier') or 1)
        ) + static
        if _has_relic(state, 'frenzy_relic'):
            value = math.floor(value * _relic_multiplier(state, 'frenzy_relic'))
        blocked = min(shield, max(0, value))
        shield -= blocked
        predicted.append(max(0, value) - blocked)
    if not predicted:
        return None
    return {'total': sum(predicted), 'hits': predicted, 'summary': _damage_summary(predicted)}


def _refresh_combat_projections(state):
    combat = state.get('combat')
    if not isinstance(combat, dict):
        return
    living = _living_enemies(combat)
    hand = combat.get('hand', [])
    # 只在本次投影内复用卡牌解析结果。动作结算已结束，手牌在投影期间不会
    # 变化；不跨动作缓存，避免 modifiers 或升级变化后读到旧值。
    values_by_instance = {
        str(card.get('instance_id') or ''): _card_values(card)
        for card in hand
        if card.get('instance_id') is not None
    }

    def projection_values(card):
        cached = values_by_instance.get(str(card.get('instance_id') or ''))
        return cached if cached is not None else _card_values(card)

    predictions = {}
    # 反馈 #120：失明期间不向客户端下发手牌伤害预测。只把卡面 prediction 关掉的话，
    # activeRun.state / F12 仍能直接读到这些数值，所以必须在引擎侧跳过。
    if not bool(combat.get('blind_active')):
        for card in hand:
            by_target = {}
            values = projection_values(card)
            targets = _selectable_enemy_targets(combat, values) if values.get('target') == 'enemy' else living
            for enemy in targets:
                prediction = _card_damage_prediction(state, card, enemy, values=values)
                if prediction:
                    by_target[enemy['id']] = prediction
            if by_target:
                first = next(iter(by_target.values()))
                predictions[card['instance_id']] = {**first, 'by_target': by_target}
    combat['damage_predictions'] = predictions
    combat['playable_card_ids'] = [
        card['instance_id']
        for card in hand
        if _is_card_playable(state, card, value_resolver=projection_values)
    ]
    for enemy in combat.get('enemies', []):
        if int(enemy.get('health') or 0) > 0:
            enemy['intent'] = _enemy_intent(state, enemy)


def _encounter_specs(state, room_type, seed, category_override=None, exclude_boss_def_ids=None):
    biome = str(state.get('biome') or 'garden')
    groups = STORY_ENCOUNTERS.get(biome) or STORY_ENCOUNTERS['garden']
    if category_override:
        category = str(category_override)
    elif room_type == 'boss':
        category = 'boss'
    elif room_type == 'elite':
        category = 'elite'
    elif int(state.get('stage_normal_battles') or 0) < 3:
        category = 'simple'
    else:
        category = 'hard'
    pool = list(groups.get(category) or ())
    if not pool:
        _fail('EMPTY_ENCOUNTER_POOL', '当前区域没有可用的战斗配置')
    if category == 'boss' and exclude_boss_def_ids:
        excluded = {str(item) for item in exclude_boss_def_ids}
        available_bosses = []
        for encounter in pool:
            first = encounter[0] if isinstance(encounter, (tuple, list)) else encounter
            first = first if isinstance(first, dict) else {'def_id': first}
            if str(first.get('def_id') or '') not in excluded:
                available_bosses.append(encounter)
        if available_bosses:
            pool = available_bosses
    rng = _rng(state, seed, f'encounter:{category}')
    if category == 'elite':
        history = state.setdefault('encounter_history', {}).setdefault('elite', {})
        seen = {
            int(item) for item in history.get(biome, [])
            if isinstance(item, int) or str(item).isdigit()
        }
        available = [index for index in range(len(pool)) if index not in seen]
        if not available:
            seen.clear()
            available = list(range(len(pool)))
        selected_index = rng.choice(available)
        seen.add(selected_index)
        history[biome] = sorted(seen)
        encounter = pool[selected_index]
    elif category in ('simple', 'hard'):
        # 怪池系统（表格14《爬塔玩法设计》R29）：简单怪池 = 从该群系简单怪里
        # 随机取 3 条；遭遇优先从简单池抽、抽过的不重复；简单池抽完转困难池；
        # 困难池抽完重新开始。简单/困难各自独立记账（旧实现会把困难池进度一起
        # 重置）。丛林简单怪恰好 3 条，所以前三场普通战斗必然各遇到一条
        # （含萤火虫）——这是设计；反馈 #68 的真实问题是精英「灌木」只会召
        # 萤火虫（见 _next_enemy_move 的 bush 分支）。
        pool_key = f'{biome}:{state.get("stage") or 1}'
        pools = state.setdefault('monster_pool', {}).setdefault(pool_key, {})
        active = str(pools.get('active') or 'simple')
        if active == 'simple':
            simple_group = list(groups.get('simple') or ())
            if not simple_group:
                pools['active'] = 'hard'
                active = 'hard'
            else:
                simple_pool = pools.get('simple')
                if not isinstance(simple_pool, list) or not simple_pool:
                    simple_pool = [
                        simple_group[index]
                        for index in rng.sample(
                            range(len(simple_group)), min(3, len(simple_group)),
                        )
                    ]
                    pools['simple'] = copy.deepcopy(simple_pool)
                    pools['simple_used'] = []
                used = [
                    int(item) for item in (pools.get('simple_used') or [])
                    if str(item).isdigit()
                ]
                available = [
                    index for index in range(len(simple_pool)) if index not in used
                ]
                if available:
                    selected_index = rng.choice(available)
                    pools['simple_used'] = sorted(used + [selected_index])
                    encounter = simple_pool[selected_index]
                else:
                    # 简单池抽完：转入困难池，保留困难池已有进度。
                    pools['active'] = 'hard'
                    pools.setdefault('hard_used', [])
                    active = 'hard'
        if active == 'hard':
            hard_pool = list(groups.get('hard') or pool)
            used = [
                int(item) for item in (pools.get('hard_used') or [])
                if str(item).isdigit()
            ]
            available = [index for index in range(len(hard_pool)) if index not in used]
            if not available:
                pools['hard_used'] = []
                available = list(range(len(hard_pool)))
            selected_index = rng.choice(available)
            pools['hard_used'] = sorted(used + [selected_index])
            encounter = hard_pool[selected_index]
    else:
        encounter = rng.choice(pool)
    return [spec if isinstance(spec, dict) else {'def_id': spec} for spec in encounter]


def _prepare_boss_node_encounters(state, seed):
    """Freeze every visible Boss node to the encounter it will actually run."""
    story_map = state.get('map') or {}
    chosen_bosses = []
    for floor in story_map.get('floors') or ():
        for node in floor.get('nodes') or ():
            if str(node.get('type') or '') != 'boss':
                continue
            specs = node.get('encounter_specs')
            if not isinstance(specs, list) or not specs:
                specs = _encounter_specs(
                    state,
                    'boss',
                    seed,
                    exclude_boss_def_ids=chosen_bosses if _difficulty(state) == 'lunatic' else None,
                )
                node['encounter_specs'] = copy.deepcopy(specs)
            first = specs[0] if isinstance(specs[0], dict) else {'def_id': specs[0]}
            boss_def_id = str(first.get('def_id') or '')
            if boss_def_id in STORY_ENEMIES:
                node['boss_def_id'] = boss_def_id
                chosen_bosses.append(boss_def_id)


def _initialize_mechanical_track(state, enemy, events):
    if isinstance(enemy.get('mechanical_track'), list):
        return
    track = []
    for card_id in ('mjolnir', 'cogwheel', 'bone'):
        card = _new_card(state, card_id)
        card['track_persistent'] = True
        track.append(card)
    enemy['mechanical_track'] = track
    events.append({
        'type': 'mechanical_track_initialized',
        'enemy_id': enemy['id'],
        'card_ids': [card['def_id'] for card in track],
    })


def _resolve_enemy_entrance(state, enemy, events):
    script = STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
    if script == 'mechanical_flower':
        _initialize_mechanical_track(state, enemy, events)
    obstacle = max(0, int(enemy.get('obstacle') or 0))
    if obstacle:
        _apply_status(
            state,
            state['combat'],
            'blockade',
            obstacle,
            events,
            source=enemy.get('def_id'),
        )


def _machine_learning_turn_start(state, seed, events):
    combat = state.get('combat') or {}
    flowers = _mechanical_flowers(combat)
    if not flowers:
        return
    hand = list(combat.get('hand') or ())
    if not hand:
        return
    selected = _rng(state, seed, 'machine_learning_hand').sample(
        hand,
        min(2, len(hand)),
    )
    for card in selected:
        _apply_machine_learning_void(
            state,
            card,
            events,
            'machine_learning_turn_start',
        )


def _start_combat(state, node, seed, events, encounter_override=None):
    specs = encounter_override or _encounter_specs(state, node['type'], seed)
    enemies = []
    for index, spec in enumerate(specs):
        enemies.append(_build_enemy(state, spec['def_id'], index + 1, spec))
    health_multiplier = max(1, int(node.get('enemy_health_multiplier') or 1))
    if health_multiplier > 1:
        for enemy in enemies:
            enemy['max_health'] = max(1, int(enemy['max_health']) * health_multiplier)
            enemy['health'] = int(enemy['max_health'])
    next_battle_weak = max(0, int(state.pop('next_battle_weak', 0) or 0))
    state['combat'] = {
        'round': 1,
        'turn': 'player',
        'turn_kind': 'normal',
        'reward_room_type': str(node.get('type') or 'combat'),
        'enemies': enemies,
        'next_battle_reward_multiplier': max(
            1,
            int(state.pop('next_battle_reward_multiplier', 1) or 1),
        ),
        'seat_states': {},
        'mounted_seat': 0,
    }
    state['phase'] = 'combat'
    # 第一遍：各席位扁平字段初始化（牌堆/资源/状态/子系统）。
    for seat in range(_seat_count(state)):
        _mount_seat(state, seat)
        combat = state['combat']
        combat.update(_initial_seat_combat_fields(state, seed, seat, next_battle_weak))
    # 共享：敌人入场效果与开局脚本（须先于各席遗物/抽牌效果）。
    _mount_seat(state, 0)
    for enemy in enemies:
        _resolve_enemy_entrance(state, enemy, events)
    if any(enemy.get('def_id') == 'termite_mound' for enemy in enemies):
        for enemy in enemies:
            if int(enemy.get('psionic_connection') or 0) <= 0:
                continue
            enemy['psionic_connection'] = 0
            enemy['psionic_sustain'] = 1
            original_max = max(1, int(enemy.get('max_health') or 1))
            enemy['max_health'] = max(1, original_max // 2)
            enemy['health'] = min(int(enemy.get('health') or enemy['max_health']), enemy['max_health'])
    for enemy in enemies:
        if enemy.get('def_id') == 'reconstructor_enemy':
            enemy['move_index'] = _rng(
                state,
                seed,
                f'reconstructor_start:{enemy["id"]}',
            ).randrange(3)
    # 第二遍：各席位遗物/规则效果与首回合抽牌（开场闪电等对敌效果在此）。
    for seat in range(_seat_count(state)):
        _mount_seat(state, seat)
        _apply_combat_start_seat_effects(state, seed, events)
    _mount_seat(state, 0)
    _refresh_combat_projections(state)
    _sync_mounted_seat(state)
    events.append({'type': 'combat_start', 'enemy_ids': [enemy['def_id'] for enemy in enemies]})


def _initial_seat_combat_fields(state, seed, seat, next_battle_weak=0):
    """构建某席位的战斗初始扁平字段（牌堆、资源、状态、子系统）。"""
    player = state['player']
    draw_pile = copy.deepcopy(player['deck'])
    if _has_relic(state, 'steady'):
        primary_bonus = _relic_amount(state, 'steady')
        for card in draw_pile:
            if _is_story_primary_card(card):
                card.setdefault('modifiers', {})['primary_bonus'] = primary_bonus
    shuffle_namespace = 'combat_start' if seat == 0 else f'combat_start:seat:{seat}'
    _rng(state, seed, shuffle_namespace).shuffle(draw_pile)
    innate_cards = [card for card in draw_pile if _card_has_tag(card, 'innate')]
    if innate_cards:
        draw_pile = [card for card in draw_pile if not _card_has_tag(card, 'innate')]
        draw_pile.extend(innate_cards)
    return {
        'elixir': int(player['max_elixir']),
        'magic': story_combat_starting_magic(player),
        'shield': 0,
        'power': 0,
        'temporary_power': 0,
        'endurance': 0,
        'weak': next_battle_weak,
        'vulnerable': 0,
        'fragile': 0,
        'poison': 0,
        'evade': 0,
        'stun': 0,
        'reflection': 0,
        'regeneration': 0,
        'disc': 0,
        'negative_status_immunity': 0,
        'invincible': 0,
        'sturdy': 0,
        'broken': 0,
        'blind': 0,
        'blockade': 0,
        'attack_blocked': 0,
        'blind_active': False,
        'draw_pile': draw_pile,
        'hand': [],
        'discard_pile': [],
        'exile_pile': [],
        'equipment': [],
        'cards_played_this_turn': 0,
        'cards_drawn_this_combat': 0,
        'active_discards_this_turn': 0,
        'active_discards_this_combat': 0,
        'card_play_limit': None,
        'next_attack_multiplier': 1,
        'next_skill_repeats': 0,
        'salt_multipliers': [],
        'delayed_copies': [],
        'starting_health': int(player['health']),
        'damage_taken': 0,
        'damage_taken_this_turn': 0,
        'damage_taken_last_turn': 0,
        'magic_spent_this_turn': 0,
        'magic_spent_this_combat': 0,
        'overload': 0,
        'magic_overload': 0,
        'untargetable': 0,
        'turn_damage_multiplier': 1,
        'shield_damage_halved': False,
        'temporary_swap_costs': False,
        'first_damage_taken': False,
        'blade_used': False,
        'blitz_used': False,
        'mine_discard_total': 0,
        'opening_redraw_pending': _has_relic(state, 'cooldown'),
        'delayed_hand_charge': 0,
        'delayed_player_statuses': [],
        'delayed_all_enemy_damages': [],
        'next_turn_draw_delta': 0,
        'sewage_active': False,
        'draw_phase_complete': False,
        # 轨道系统（表15 / 轨道使）：petals 有序（新花瓣排末尾）、pointer 指向
        # 下一次旋转会被转到的花瓣；旋转触发花瓣效果并使耐久-1，耐久归零消失。
        'orbit': {
            'petals': [],
            'pointer': 0,
            'rotations_this_turn': 0,
            'rotations_this_combat': 0,
            'serial': 0,
        },
        'orbit_cards_played_this_turn': 0,
        'orbit_poison_applies': 0,
        'next_turn_shield': 0,
        'summons': [],
        'summon_serial': 0,
    }


def _apply_combat_start_seat_effects(state, seed, events):
    """战斗开始时挂载席位的遗物/规则效果与首回合抽牌。须在挂载该席后调用。"""
    combat = state['combat']
    next_battle_weak = int(combat.get('weak') or 0)
    if next_battle_weak:
        events.append({
            'type': 'status',
            'target_id': 'player',
            'status': 'weak',
            'amount': next_battle_weak,
            'before': 0,
            'after': next_battle_weak,
            'source': 'next_battle',
        })
    combat['elixir'] = _turn_elixir_baseline(state, combat)
    if _has_relic(state, 'magic_source'):
        _gain_magic(state, _relic_amount(state, 'magic_source'), events)
    if _has_relic(state, 'easy_godhood'):
        combat['elixir'] += _relic_amount(state, 'easy_godhood')
    if _has_relic(state, 'first_strike'):
        combat['elixir'] += _relic_amount(state, 'first_strike')
    if _has_relic(state, 'ruthless'):
        combat['power'] += _relic_amount(state, 'ruthless')
    if _has_relic(state, 'firm_defense'):
        combat['endurance'] += _relic_amount(state, 'firm_defense')
    if _has_relic(state, 'rigid'):
        combat['blockade'] += 5 * _relic_count(state, 'rigid')
    if _has_relic(state, 'many_cards'):
        groups = len(state['player'].get('deck', [])) // max(1, int(STORY_RELICS['many_cards']['amount']))
        if groups > 0:
            combat['power'] += groups
            combat['endurance'] += groups
            events.append({
                'type': 'relic_combat_start',
                'relic_id': 'many_cards',
                'amount': groups,
            })
    if _has_relic(state, 'dizzy_relic'):
        _apply_status(
            state,
            combat,
            'blind',
            _relic_count(state, 'dizzy_relic'),
            events,
            source='dizzy_relic',
        )
    if _has_relic(state, 'uranium'):
        _apply_status(
            state,
            combat,
            'poison',
            4 * _relic_count(state, 'uranium'),
            events,
            source='uranium',
        )
        _player_raw_damage(state, int(combat['poison']), events, 'poison')
        combat['poison'] = math.floor(int(combat['poison']) / 2)
    if _has_relic(state, 'pollen_relic'):
        _apply_status(
            state,
            combat,
            'broken',
            _relic_count(state, 'pollen_relic'),
            events,
            source='pollen_relic',
        )
    if _has_relic(state, 'easy_peace'):
        _heal_player(
            state,
            _relic_amount(state, 'easy_peace'),
            events,
            source='easy_peace',
        )
    _activate_player_blind(combat, events)
    for enemy in combat['enemies']:
        if _has_relic(state, 'opening_lightning'):
            event_offset = len(events)
            _enemy_raw_damage(
                state,
                enemy,
                _relic_amount(state, 'opening_lightning'),
                events,
                'opening_lightning',
                player_caused=True,
            )
            for event in events[event_offset:]:
                if event.get('type') == 'enemy_damage':
                    event['parallel_group'] = 'opening_lightning'
    draw_count = int(STORY_RULES['draw_per_turn']) + int(state['player'].get('opening_draw_bonus') or 0)
    if _has_relic(state, 'prepared'):
        draw_count += _relic_amount(state, 'prepared')
    if _has_relic(state, 'first_strike'):
        draw_count += _relic_amount(state, 'first_strike')
    if _has_relic(state, 'grab_every_card'):
        draw_count += _relic_count(state, 'grab_every_card')
    if _has_relic(state, 'support'):
        draw_count -= _relic_count(state, 'support')
    if _has_relic(state, 'easy_tiger'):
        draw_count += _relic_amount(state, 'easy_tiger')
    if _has_relic(state, 'training'):
        draw_count += _relic_count(state, 'training')
    if _has_relic(state, 'support'):
        _gain_shield(
            state,
            _relic_amount(state, 'support'),
            events,
            source='support',
        )
    if _has_relic(state, 'dandelion_blessing'):
        _gain_shield(
            state,
            _relic_amount(state, 'dandelion_blessing'),
            events,
        )
    _draw_cards(state, draw_count, seed, events)
    _machine_learning_turn_start(state, seed, events)
    combat['draw_phase_complete'] = True


def _next_enemy_move(state, enemy):
    definition = STORY_ENEMIES[enemy['def_id']]
    moves = definition['moves']
    if definition.get('script') == 'mechanical_rat':
        return moves[0 if int(enemy.get('hidden') or 0) > 0 else 1]
    forced_move_index = enemy.get('forced_move_index')
    if forced_move_index is not None:
        return moves[int(forced_move_index) % len(moves)]
    if definition.get('script') == 'shiny_ladybug' and enemy.get('yggdrasil_enraged'):
        return moves[2]
    if definition.get('script') == 'worm' and enemy.get('worm_digest_pending'):
        return moves[3]
    order = (
        definition.get('lunatic_move_order')
        if _difficulty(state) == 'lunatic'
        else definition.get('move_order')
    ) or definition.get('move_order')
    if order:
        step = max(0, int(enemy.get('move_step') or 0))
        move_index = int(order[step % len(order)]) % len(moves)
    else:
        move_index = int(enemy.get('move_index') or 0) % len(moves)
    if definition.get('script') == 'worker_ant' and len(_living_enemies(state['combat'])) <= 1:
        move_index = 2
    elif definition.get('script') == 'worker_ant':
        move_index %= 2
    if definition.get('script') == 'garden_rock' and move_index > 0:
        move_index = 1
    if definition.get('script') == 'ant_queen':
        ant_ids = {'soldier_ant', 'young_ant', 'worker_ant', 'ant_queen'}
        ant_count = sum(
            1 for item in _living_enemies(state['combat'])
            if item['def_id'] in ant_ids
        )
        if (
            int(enemy['health']) < math.ceil(int(enemy['max_health']) * 0.4)
            and not enemy.get('nourished')
        ):
            move_index = 3
        elif move_index == 2 and (enemy.get('nourished') or ant_count >= 4):
            move_index = 0
    elif definition.get('script') == 'hive' and move_index == 2 and int(enemy.get('frenzy') or 0) >= 2:
        move_index = 0
    elif definition.get('script') == 'fossil':
        move_index = 1 if (
            enemy.get('fossil_awaken_pending')
            or int(enemy.get('fossil_slumbers') or 0) >= 3
        ) else 0
    elif definition.get('script') == 'starfish':
        threshold = math.ceil(int(enemy.get('max_health') or 1) * 0.30)
        if (
            int(enemy.get('health') or 0) <= threshold
            and int(enemy.get('regenerations') or 0) > 0
            and int(enemy.get('starfish_last_move') or -1) != 2
        ):
            move_index = 2
    elif definition.get('script') == 'desert_centipede' and len(_living_enemies(state['combat'])) <= 1:
        move_index = 3
    elif definition.get('script') == 'termite_worker':
        move_index = 2 if len(_living_enemies(state['combat'])) <= 1 else move_index % 2
    elif definition.get('script') == 'jungle_fly':
        move_index = 0 if len(_living_enemies(state['combat'])) > 1 else 1
    elif definition.get('script') == 'pumpkin':
        move_index = 0 if int(enemy.get('shield') or 0) > 0 else 1
    elif definition.get('script') == 'spider_cave':
        move_index = (
            0
            if int(enemy.get('shield') or 0) > 0
            and int(enemy.get('spider_web_uses') or 0) < 3
            else 1
        )
    elif definition.get('script') == 'bush':
        spawned = sum(
            item.get('def_id') in {'jungle_firefly', 'jungle_fly', 'leafbug'}
            for item in _living_enemies(state['combat'])
        )
        planned_summons = {0: 1, 1: 2, 2: 0}.get(move_index, 0)
        # 表格14 R60：1-2-3 循环，召唤物上限 3。上限判定用"超过 3 才改招"：
        # 用 >=3 时，吸引（一次召 2 只）只要场上有 1 只召唤物就会被顶成养分，
        # 实战里玩家永远只能见到抖落召出的萤火虫（反馈 #68
        # "灌木丛每回合一定刷出萤火虫"）。允许刚好凑满 3 只后，1→抖落(1 只)、
        # 2→吸引(共 3 只)、3→养分 的循环才按设计走。
        if move_index in (0, 1) and spawned + planned_summons > 3:
            move_index = 2
    elif definition.get('script') == 'stickbug':
        living_sticks = sum(
            item.get('def_id') == 'stick'
            for item in _living_enemies(state['combat'])
        )
        if not enemy.get('sticks_launched') or (
            int(enemy.get('move_index') or 0) == 2 and living_sticks < 2
        ):
            move_index = 0
    elif definition.get('script') == 'evil_centipede':
        lost_segments = max(
            0,
            int(enemy.get('segment_origin') or 0) - int(enemy.get('segments') or 0),
        )
        move_index = min(2, lost_segments)
    elif definition.get('script') == 'uranium_barrel':
        has_ally = len(_living_enemies(state['combat'])) > 1
        move_index = 1 if has_ally and int(enemy.get('last_move_index') or -1) != 1 else 0
    elif definition.get('script') == 'reconstructor_enemy':
        if int(enemy.get('fragment') or 0) >= 5:
            move_index = 4
        elif (
            enemy.get('missed_factory_waste_last_turn')
            and int(enemy.get('last_move_index') or -1) != 3
        ):
            move_index = 3
        else:
            move_index = min(2, int(enemy.get('move_index') or 0))
    elif definition.get('script') == 'mechanical_wasp':
        missiles = [
            item for item in _living_enemies(state['combat'])
            if item.get('def_id') == 'mechanical_missile'
        ]
        if not enemy.get('missile_summoned'):
            move_index = 0
        elif not missiles:
            move_index = 3
        elif int(missiles[0].get('health') or 0) * 2 > int(missiles[0].get('max_health') or 1):
            move_index = 1
        else:
            move_index = 2
    elif definition.get('script') == 'mechanical_missile':
        move_index = 0 if any(
            item.get('def_id') == 'mechanical_wasp'
            for item in _living_enemies(state['combat'])
        ) else 1
    return moves[move_index]


def _advance_enemy_move(state, enemy, move_index, seed):
    definition = STORY_ENEMIES[enemy['def_id']]
    moves = definition['moves']
    script = definition.get('script')
    if enemy.pop('forced_move_index', None) is not None:
        enemy['move_index'] = 0
        enemy['move_step'] = 0
        return
    if script == 'shiny_ladybug' and enemy.get('yggdrasil_enraged'):
        enemy['move_index'] = 2
        return
    if script == 'worm' and move_index == 3:
        enemy['worm_digest_pending'] = False
        enemy['move_index'] = 0
        enemy['move_step'] = 0
        return
    if script == 'fossil':
        if move_index == 0:
            enemy['fossil_slumbers'] = int(enemy.get('fossil_slumbers') or 0) + 1
        else:
            enemy['fossil_slumbers'] = 0
            enemy['fossil_awaken_pending'] = False
        return
    if script == 'starfish' and move_index == 2:
        enemy['regenerations'] = max(0, int(enemy.get('regenerations') or 0) - 1)
        enemy['starfish_last_move'] = move_index
        return
    if script == 'starfish':
        enemy['starfish_last_move'] = move_index
    if script == 'garden_rock':
        enemy['move_index'] = 1
        return
    if script == 'worker_ant':
        enemy['move_index'] = 2 if len(_living_enemies(state['combat'])) <= 1 else (move_index + 1) % 2
        return
    if script == 'termite_worker':
        enemy['move_index'] = 2 if len(_living_enemies(state['combat'])) <= 1 else (move_index + 1) % 2
        return
    if script == 'mechanical_crab':
        beam_initial = (
            STORY_ENEMIES['mechanical_crab'].get('lunatic_initial')
            if _difficulty(state) == 'lunatic'
            else STORY_ENEMIES['mechanical_crab'].get('initial')
        ) or {}
        if not isinstance(beam_initial, dict):
            beam_initial = {}
        reset_beam = int(beam_initial.get('super_beam') or 5)
        enemy['super_beam'] = reset_beam if move_index == 3 else max(
            1,
            int(enemy.get('super_beam') or reset_beam) - 1,
        )
        enemy['move_step'] = int(enemy.get('move_step') or 0) + 1
        return
    if script == 'spider_cave':
        if move_index == 0:
            enemy['spider_web_uses'] = int(enemy.get('spider_web_uses') or 0) + 1
        enemy['last_move_index'] = move_index
        return
    if script == 'bush':
        enemy['last_move_index'] = move_index
        enemy['move_step'] = int(enemy.get('move_step') or 0) + 1
        return
    if script in ('jungle_fly', 'pumpkin', 'evil_centipede', 'uranium_barrel', 'mechanical_missile'):
        enemy['last_move_index'] = move_index
        return
    if script == 'stickbug':
        enemy['sticks_launched'] = True
        enemy['move_index'] = 1 if move_index == 0 else (2 if move_index == 1 else 1)
        return
    if script == 'reconstructor_enemy':
        enemy['last_move_index'] = move_index
        enemy['move_index'] = _rng(
            state,
            seed,
            f'reconstructor_move:{enemy["id"]}',
        ).randrange(3)
        return
    if script == 'mechanical_wasp':
        if move_index == 0:
            enemy['missile_summoned'] = True
        return
    if script == 'ant_queen' and move_index == 3:
        return
    if script == 'random_intent':
        choices = [index for index in range(len(moves)) if index != move_index]
        if choices:
            enemy['move_index'] = _rng(state, seed, f'enemy_move:{enemy["id"]}').choice(choices)
        return
    order = (
        definition.get('lunatic_move_order')
        if _difficulty(state) == 'lunatic'
        else definition.get('move_order')
    ) or definition.get('move_order')
    if order:
        step = int(enemy.get('move_step') or 0) + 1
        if script == 'hive' and int(enemy.get('frenzy') or 0) >= 2:
            while int(order[step % len(order)]) == 2:
                step += 1
        enemy['move_step'] = step
        return
    enemy['move_index'] = (move_index + 1) % len(moves)


def _summon_enemy(
    state,
    enemy_id,
    events,
    move_index=0,
    wither=0,
    actor_id=None,
    source_definition_id=None,
    **initial,
):
    combat = state['combat']
    serial = int(combat.get('next_enemy_serial') or (len(combat['enemies']) + 1))
    combat['next_enemy_serial'] = serial + 1
    spec = {'move_index': int(move_index), 'wither': int(wither), **initial}
    enemy = _build_enemy(state, enemy_id, serial, spec)
    combat['enemies'].append(enemy)
    events.append({
        'type': 'enemy_summoned',
        'enemy_id': enemy['id'],
        'def_id': enemy_id,
        'enemy': copy.deepcopy(enemy),
        'actor_id': actor_id,
        'target_id': enemy['id'],
        'source_definition_id': source_definition_id,
    })
    _resolve_enemy_entrance(state, enemy, events)
    return enemy


def _resolve_enemy_effect(state, enemy, effect, move, seed, events):
    combat = state['combat']
    effect_type = effect['type']
    amount = _effect_amount(state, effect)
    if effect_type == 'damage':
        _player_damage(
            state,
            amount,
            _effect_hits(state, effect),
            events,
            _localized(move['name']),
            enemy,
        )
        if int(enemy.get('charging') or 0) > 0:
            before = int(enemy['charging'])
            enemy['charging'] = 0
            events.append({
                'type': 'status_cleared',
                'target_id': enemy['id'],
                'status': 'charging',
                'before': before,
                'source': 'attack',
            })
    elif effect_type == 'self_damage':
        _enemy_raw_damage(state, enemy, amount, events, 'self_damage')
    elif effect_type == 'gain_power':
        before = int(enemy.get('power') or 0)
        enemy['power'] = before + amount
        events.append({
            'type': 'enemy_gain',
            'enemy_id': enemy['id'],
            'effect_kind': 'power',
            'amount': amount,
            'before': before,
            'after': int(enemy['power']),
        })
    elif effect_type == 'gain_shield':
        _gain_shield(state, amount, events, source='enemy', enemy=enemy)
    elif effect_type == 'gain_status':
        status = str(effect.get('status') or '')
        if effect.get('immediate') and status:
            # 表格14 R49-R51：决意＝「这回合无敌 XX D 击杀自己」。无敌必须在本
            # 动作内立刻生效——delayed 队列要等回合结束才应用，而决意随后就自毁。
            _apply_status(state, enemy, status, amount, events, source=enemy.get('def_id') or 'enemy')
        else:
            combat.setdefault('delayed_enemy_statuses', []).append({
                'target_id': enemy['id'],
                'status': status,
                'amount': amount,
                'source': enemy['def_id'],
            })
    elif effect_type == 'allies_status':
        for ally in _living_enemies(combat):
            combat.setdefault('delayed_enemy_statuses', []).append({
                'target_id': ally['id'],
                'status': str(effect.get('status') or ''),
                'amount': amount,
                'source': enemy['def_id'],
            })
    elif effect_type == 'clear_status':
        status = str(effect.get('status') or '')
        before = int(enemy.get(status) or 0)
        enemy[status] = 0
        if before:
            events.append({
                'type': 'status_cleared',
                'target_id': enemy['id'],
                'status': status,
                'before': before,
                'source': enemy['def_id'],
            })
    elif effect_type in {
        'gain_charged', 'gain_charging', 'gain_frenzy', 'gain_hidden',
        'gain_sturdy',
    }:
        status = {
            'gain_charged': 'charged',
            'gain_charging': 'charging',
            'gain_frenzy': 'frenzy',
            'gain_hidden': 'hidden',
            'gain_sturdy': 'sturdy',
        }[effect_type]
        combat.setdefault('delayed_enemy_statuses', []).append({
            'target_id': enemy['id'],
            'status': status,
            'amount': amount,
            'source': enemy['def_id'],
        })
    elif effect_type == 'player_status':
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                combat.setdefault('delayed_player_statuses', []).append({
                    'status': str(effect.get('status') or ''),
                    'amount': amount,
                    'source': enemy['def_id'],
                })
    elif effect_type == 'allies_power':
        for ally in _living_enemies(combat):
            before = int(ally.get('power') or 0)
            ally['power'] = before + amount
            events.append({
                'type': 'enemy_gain',
                'enemy_id': ally['id'],
                'effect_kind': 'power',
                'amount': amount,
                'before': before,
                'after': int(ally['power']),
            })
    elif effect_type == 'allies_shield':
        for ally in _living_enemies(combat):
            _gain_shield(state, amount, events, source='enemy', enemy=ally)
    elif effect_type == 'allies_heal':
        for ally in _living_enemies(combat):
            before = int(ally['health'])
            ally['health'] = min(int(ally['max_health']), before + amount)
            events.append({
                'type': 'enemy_heal',
                'enemy_id': ally['id'],
                'amount': int(ally['health']) - before,
                'before': before,
                'after': int(ally['health']),
            })
    elif effect_type == 'lowest_ally_shield':
        living = _living_enemies(combat)
        if living:
            ally = min(living, key=lambda item: (int(item['health']), item['id']))
            _gain_shield(state, amount, events, source='enemy', enemy=ally)
    elif effect_type == 'named_allies_power':
        for ally in _living_enemies(combat):
            if ally.get('def_id') != effect.get('enemy_id'):
                continue
            before = int(ally.get('power') or 0)
            ally['power'] = before + amount
            events.append({
                'type': 'enemy_gain',
                'enemy_id': ally['id'],
                'effect_kind': 'power',
                'amount': amount,
                'before': before,
                'after': int(ally['power']),
                'source': enemy['def_id'],
            })
    elif effect_type == 'heal_named_ally_percent':
        for ally in _living_enemies(combat):
            if ally.get('def_id') != effect.get('enemy_id'):
                continue
            before = int(ally.get('health') or 0)
            healing = math.ceil(int(ally.get('max_health') or 1) * amount / 100)
            ally['health'] = min(int(ally.get('max_health') or 1), before + healing)
            events.append({
                'type': 'enemy_heal',
                'enemy_id': ally['id'],
                'amount': int(ally['health']) - before,
                'before': before,
                'after': int(ally['health']),
                'source': enemy['def_id'],
            })
    elif effect_type == 'adjacent_shield':
        index = combat['enemies'].index(enemy)
        for ally_index in (index - 1, index, index + 1):
            if 0 <= ally_index < len(combat['enemies']):
                ally = combat['enemies'][ally_index]
                if int(ally.get('health') or 0) > 0:
                    _gain_shield(state, amount, events, source='enemy', enemy=ally)
    elif effect_type == 'add_draw_card':
        created_ids = []
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                for _ in range(amount):
                    card = _new_card(state, effect.get('card_id'))
                    combat['draw_pile'].append(card)
                    created_ids.append(card['instance_id'])
                _rng(state, seed, 'enemy_add_draw').shuffle(combat['draw_pile'])
        if created_ids:
            events.append({
                'type': 'enemy_card_added',
                'enemy_id': enemy['id'],
                'actor_id': enemy['id'],
                'target_id': 'player',
                'card_id': effect.get('card_id'),
                'card_instance_ids': created_ids,
                'count': len(created_ids),
                'destination': 'draw_pile',
            })
    elif effect_type == 'self_heal':
        before = int(enemy['health'])
        enemy['health'] = min(int(enemy['max_health']), before + amount)
        events.append({
            'type': 'enemy_heal',
            'enemy_id': enemy['id'],
            'amount': int(enemy['health']) - before,
            'before': before,
            'after': int(enemy['health']),
        })
    elif effect_type == 'damage_from_shield':
        divisor = max(1, int(effect.get('divisor') or 1))
        _player_damage(
            state,
            amount + math.floor(int(enemy.get('shield') or 0) / divisor),
            1,
            events,
            _localized(move['name']),
            enemy,
        )
    elif effect_type == 'damage_from_player_status':
        _player_damage(
            state,
            amount + max(0, int(combat.get(str(effect.get('status') or '')) or 0)),
            1,
            events,
            _localized(move['name']),
            enemy,
        )
    elif effect_type == 'consume_status_damage':
        status = str(effect.get('status') or '')
        before = max(0, int(enemy.get(status) or 0))
        divisor_key = 'lunatic_divisor' if _difficulty(state) == 'lunatic' else 'divisor'
        divisor = max(1, int(effect.get(divisor_key) or effect.get('divisor') or 1))
        enemy[status] = 0
        if before:
            events.append({
                'type': 'status_cleared',
                'target_id': enemy['id'],
                'status': status,
                'before': before,
                'source': enemy['def_id'],
            })
        _player_damage(
            state,
            math.floor(before / divisor),
            1,
            events,
            _localized(move['name']),
            enemy,
        )
    elif effect_type == 'consume_status':
        status = str(effect.get('status') or '')
        before = max(0, int(enemy.get(status) or 0))
        enemy[status] = max(0, before - amount)
        events.append({
            'type': 'status_decay',
            'target_id': enemy['id'],
            'status': status,
            'before': before,
            'after': int(enemy[status]),
            'source': enemy['def_id'],
        })
    elif effect_type == 'gain_magic':
        before = max(0, int(enemy.get('magic') or 0))
        enemy['magic'] = before + amount
        events.append({
            'type': 'enemy_gain',
            'enemy_id': enemy['id'],
            'effect_kind': 'magic',
            'amount': amount,
            'before': before,
            'after': int(enemy['magic']),
            'source': enemy['def_id'],
        })
    elif effect_type == 'consume_magic_damage':
        before_magic = max(0, int(enemy.get('magic') or 0))
        enemy['magic'] = 0
        events.append({
            'type': 'enemy_gain',
            'enemy_id': enemy['id'],
            'effect_kind': 'magic',
            'amount': -before_magic,
            'before': before_magic,
            'after': 0,
            'source': enemy['def_id'],
        })
        _player_damage(
            state,
            amount + before_magic * max(0, int(effect.get('multiplier') or 0)),
            1,
            events,
            _localized(move['name']),
            enemy,
        )
    elif effect_type == 'disable_magic_shield':
        enemy['magic_shield_disabled'] = max(
            int(enemy.get('magic_shield_disabled') or 0),
            amount,
        )
        events.append({
            'type': 'status',
            'target_id': enemy['id'],
            'status': 'magic_shield_disabled',
            'amount': amount,
            'source': enemy['def_id'],
        })
    elif effect_type == 'summon':
        for _ in range(amount):
            frenzy = (
                max(0, int(enemy.get('frenzy') or 0))
                if enemy.get('def_id') == 'hive'
                else 0
            )
            summon_initial = {}
            if enemy.get('def_id') == 'hive':
                summon_initial = {
                    'shield': 20 if frenzy >= 1 else 0,
                    'power': 10 if frenzy >= 2 else 0,
                }
            health_percent = max(0, int(effect.get('health_percent') or 0))
            if health_percent:
                summon_definition = STORY_ENEMIES.get(effect.get('enemy_id')) or {}
                summon_initial['health'] = max(
                    1,
                    math.ceil(
                        _enemy_base_health(state, summon_definition)
                        * health_percent
                        / 100
                    ),
                )
            _summon_enemy(
                state,
                effect.get('enemy_id'),
                events,
                effect.get('move_index', 0),
                (
                    4
                    if enemy.get('def_id') == 'spider_cave'
                    else effect.get('wither', 0)
                ),
                actor_id=enemy['id'],
                source_definition_id=enemy['def_id'],
                **summon_initial,
            )
    elif effect_type == 'summon_to_ant_count':
        ant_ids = {'soldier_ant', 'young_ant', 'worker_ant', 'ant_queen'}
        count = sum(1 for item in _living_enemies(combat) if item['def_id'] in ant_ids)
        for _ in range(max(0, amount - count)):
            _summon_enemy(
                state,
                effect.get('enemy_id'),
                events,
                actor_id=enemy['id'],
                source_definition_id=enemy['def_id'],
            )
    elif effect_type == 'consume_allies':
        victims = [item for item in _living_enemies(combat) if item is not enemy]
        power_per_victim = max(1, amount)
        for victim in victims:
            victim_health_before = int(victim['health'])
            victim['health'] = 0
            enemy['power'] = int(enemy.get('power') or 0) + power_per_victim
            before = int(enemy['health'])
            enemy['health'] = min(int(enemy['max_health']), before + int(victim['max_health']))
            events.append({
                'type': 'enemy_consumed',
                'enemy_id': enemy['id'],
                'victim_id': victim['id'],
                'victim_health_before': victim_health_before,
                'before': before,
                'after': int(enemy['health']),
            })
        enemy['nourished'] = True
    elif effect_type == 'delayed_hand_charge':
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                combat['delayed_hand_charge'] = int(combat.get('delayed_hand_charge') or 0) + amount
        events.append({'type': 'effect_delayed', 'effect_kind': 'hand_charge', 'amount': amount})
    elif effect_type == 'all_cards_charge':
        charged_ids = []
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                for pile_name in (
                    'hand', 'draw_pile', 'discard_pile', 'exile_pile', 'equipment',
                ):
                    for card in combat.get(pile_name, []):
                        modifiers = card.setdefault('modifiers', {})
                        modifiers['charge'] = max(0, int(modifiers.get('charge') or 0)) + amount
                        charged_ids.append(card['instance_id'])
        events.append({
            'type': 'all_cards_charged',
            'amount': amount,
            'card_instance_ids': charged_ids,
            'source': enemy['def_id'],
        })
    elif effect_type == 'halve_player_status':
        status = str(effect.get('status') or '')
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                before = max(0, int(combat.get(status) or 0))
                combat[status] = math.floor(before / 2)
                events.append({
                    'type': 'status_decay',
                    'target_id': 'player',
                    'status': status,
                    'before': before,
                    'after': int(combat[status]),
                    'source': enemy['def_id'],
                })
    elif effect_type == 'delayed_player_status':
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                combat.setdefault('delayed_player_statuses', []).append({
                    'status': str(effect.get('status') or ''),
                    'amount': amount,
                    'source': enemy['def_id'],
                })
        events.append({
            'type': 'effect_delayed',
            'effect_kind': 'player_status',
            'status': str(effect.get('status') or ''),
            'amount': amount,
        })
    elif effect_type == 'heal_to_full':
        before = int(enemy.get('health') or 0)
        enemy['health'] = int(enemy.get('max_health') or before)
        events.append({
            'type': 'enemy_heal',
            'enemy_id': enemy['id'],
            'amount': int(enemy['health']) - before,
            'before': before,
            'after': int(enemy['health']),
        })
    elif effect_type == 'lose_max_health_percent':
        before_max = int(enemy.get('max_health') or 1)
        after_max = max(1, math.floor(before_max * (100 - max(0, amount)) / 100))
        enemy['max_health'] = after_max
        enemy['health'] = min(int(enemy.get('health') or 0), after_max)
        events.append({
            'type': 'enemy_max_health',
            'enemy_id': enemy['id'],
            'amount': after_max - before_max,
            'before': before_max,
            'after': after_max,
        })
    elif effect_type == 'stun_if_player_shield':
        has_shield = False
        for target_seat in _enemy_player_target_seats(state):
            with (_seat_scope(state, target_seat) if target_seat is not None else nullcontext()):
                if int(combat.get('shield') or 0) > 0:
                    has_shield = True
                    break
        if has_shield:
            _apply_status(state, combat, 'stun', 1, events, source=enemy['def_id'])
            enemy['worm_digest_pending'] = True
    elif effect_type == 'consume_pearls_damage':
        pearls = [
            item for item in _living_enemies(combat)
            if item.get('def_id') == 'ocean_pearl'
        ]
        for pearl in pearls:
            victim_health_before = int(pearl.get('health') or 0)
            pearl['health'] = 0
            pearl['death_reason'] = 'consumed'
            events.append({
                'type': 'enemy_consumed',
                'enemy_id': enemy['id'],
                'victim_id': pearl['id'],
                'victim_health_before': victim_health_before,
            })
            _player_damage(state, amount, 1, events, _localized(move['name']), enemy)
    elif effect_type == 'summon_wreckage':
        summon_ids = ('crab', 'lily_pad', 'urchin')
        for index in range(max(0, amount)):
            _summon_enemy(
                state,
                'wreckage',
                events,
                actor_id=enemy['id'],
                source_definition_id=enemy['def_id'],
                death_summon=summon_ids[index % len(summon_ids)],
            )
    elif effect_type == 'self_kill':
        enemy['death_reason'] = str(effect.get('reason') or 'self_kill')
        if effect.get('trigger_survival'):
            before = max(1, int(enemy.get('health') or 1))
            _apply_enemy_lethal_rules(state, enemy, before, before, events)
            if int(enemy.get('health') or 0) > 0:
                return
        enemy['health'] = 0
        events.append({
            'type': 'enemy_self_destruct',
            'enemy_id': enemy['id'],
            'reason': enemy['death_reason'],
        })


def _enemy_move_target_ids(combat, enemy, move):
    targets = []
    effect_types = {
        str(effect.get('type') or '')
        for effect in move.get('effects') or ()
    }
    if effect_types.intersection({
        'damage', 'player_status', 'add_draw_card', 'delayed_hand_charge',
        'delayed_player_status', 'stun_if_player_shield',
        'consume_pearls_damage', 'damage_from_shield',
        'damage_from_player_status', 'consume_status_damage',
        'consume_magic_damage', 'all_cards_charge', 'halve_player_status',
    }):
        targets.append('player')
    if effect_types.intersection({
        'self_damage',
        'gain_power',
        'gain_shield',
        'gain_status',
        'self_heal',
        'consume_allies',
        'clear_status',
        'gain_charged',
        'gain_charging',
        'gain_frenzy',
        'gain_hidden',
        'gain_sturdy',
        'heal_to_full',
        'lose_max_health_percent',
        'self_kill',
        'summon_wreckage',
        'gain_magic', 'consume_magic_damage', 'disable_magic_shield',
        'consume_status',
    }):
        targets.append(str(enemy['id']))
    if effect_types.intersection({
        'allies_power',
        'allies_shield',
        'allies_heal',
        'lowest_ally_shield',
        'adjacent_shield',
        'allies_status', 'named_allies_power', 'heal_named_ally_percent',
    }):
        targets.extend(str(ally['id']) for ally in _living_enemies(combat))
    return list(dict.fromkeys(targets))


def _prepare_enemy_turn_defenses(combat):
    """Expire defenses from the previous enemy turn before new actions resolve."""
    for enemy in combat['enemies']:
        if int(enemy.get('health') or 0) <= 0:
            continue
        sturdy = max(0, int(enemy.get('sturdy') or 0))
        if sturdy:
            enemy['sturdy'] = sturdy - 1
        else:
            enemy['shield'] = 0


_MECHANICAL_TRACK_DRAW_EFFECTS = frozenset({
    'draw', 'draw_attack_power', 'draw_selected', 'draw_target_status',
    'draw_then_discard', 'draw_to_limit', 'inspect_draw_choose',
    'swap_piles_draw',
})


def _mechanical_track_base_totals(card):
    values = _card_values(card)
    damage = 0
    shield = 0
    can_draw = False
    for effect in values.get('effects') or ():
        effect_type = str(effect.get('type') or '')
        amount = max(0, int(effect.get('amount') or 0))
        if effect_type in STORY_PLAYER_ATTACK_EFFECT_TYPES:
            damage += amount * max(1, int(effect.get('hits') or 1))
        elif effect_type in {
            'shield', 'decaying_shield', 'shield_with_power',
        }:
            shield += amount
        if effect_type in _MECHANICAL_TRACK_DRAW_EFFECTS:
            can_draw = True
    return damage, shield, can_draw


def _mechanical_track_draw_rotations(state, effect):
    effect_type = str(effect.get('type') or '')
    if effect_type not in _MECHANICAL_TRACK_DRAW_EFFECTS:
        return 0
    amount = max(0, int(effect.get('amount') or 0))
    if effect_type == 'draw_to_limit':
        amount = max(
            0,
            int(STORY_RULES['hand_limit'])
            - len(state['combat'].get('hand') or ()),
        )
    elif effect_type == 'draw_target_status':
        status = str(effect.get('status') or '')
        amount = max(0, int(state['combat'].get(status) or 0))
    return max(0, amount - 1)


def _mechanical_track_gain_power(enemy, amount, events, source):
    amount = int(amount)
    if not amount:
        return
    before = int(enemy.get('power') or 0)
    enemy['power'] = max(0, before + amount)
    events.append({
        'type': 'enemy_gain',
        'enemy_id': enemy['id'],
        'effect_kind': 'power',
        'amount': int(enemy['power']) - before,
        'before': before,
        'after': int(enemy['power']),
        'source': source,
    })


def _mechanical_track_attack_segment(state, enemy, effect):
    combat = state['combat']
    effect_type = str(effect.get('type') or '')
    amount = max(0, int(effect.get('amount') or 0))
    if effect_type == 'damage':
        return amount, max(1, int(effect.get('hits') or 1))
    if effect_type == 'damage_from_shield':
        return (
            int(enemy.get('shield') or 0) * amount
            + int(effect.get('bonus') or 0),
            1,
        )
    if effect_type == 'damage_per_status':
        return amount, max(0, int(effect.get('base_hits') or 0) + _status_count(combat))
    if effect_type == 'damage_per_active_discard':
        return amount + int(combat.get('active_discards_this_combat') or 0), 1
    if effect_type == 'damage_per_elixir':
        return amount, max(0, int(enemy.get('track_elixir') or 0))
    return None


def _resolve_mechanical_track_card(state, enemy, card, seed, events):
    values = _card_values(card)
    card_name = _localized(values.get('name'))
    repeats = 1
    if values.get('type') == 'bloom' and card.get('def_id') != 'fission':
        repeats += max(0, int(enemy.pop('track_skill_repeats', 0) or 0))
    extra_rotations = 0
    for _ in range(repeats):
        for effect in values.get('effects') or ():
            effect_type = str(effect.get('type') or '')
            rotations = _mechanical_track_draw_rotations(state, effect)
            if rotations:
                extra_rotations += rotations
                continue
            attack = _mechanical_track_attack_segment(state, enemy, effect)
            if attack is not None:
                amount, hits = attack
                multiplier = float(enemy.pop('track_attack_multiplier', 1) or 1)
                _player_damage(
                    state,
                    math.floor(amount * multiplier),
                    hits,
                    events,
                    card_name,
                    enemy,
                )
                continue
            amount = int(effect.get('amount') or 0)
            if effect_type in {'shield', 'decaying_shield'}:
                _gain_shield(state, amount, events, source=card['def_id'], enemy=enemy)
            elif effect_type == 'shield_with_power':
                _gain_shield(
                    state,
                    amount + int(enemy.get('power') or 0),
                    events,
                    source=card['def_id'],
                    enemy=enemy,
                )
            elif effect_type == 'shield_from_target_status':
                status = str(effect.get('status') or '')
                _gain_shield(
                    state,
                    max(0, int(state['combat'].get(status) or 0)) * amount,
                    events,
                    source=card['def_id'],
                    enemy=enemy,
                )
            elif effect_type == 'power':
                _mechanical_track_gain_power(enemy, amount, events, card['def_id'])
            elif effect_type == 'status':
                # 机械轨道是敌方在执行这张牌：对玩家施加的负面状态来源记为
                # 该敌人（否则「药丸」的 source in STORY_ENEMIES 免疫判定
                # 会漏过——如机械花通过玩家的毒刺给玩家上毒）。
                _apply_status(
                    state,
                    state['combat'],
                    str(effect.get('status') or ''),
                    amount,
                    events,
                    source=enemy['def_id'] if enemy.get('def_id') in STORY_ENEMIES else card['def_id'],
                )
            elif effect_type == 'status_self':
                _apply_status(
                    state,
                    enemy,
                    str(effect.get('status') or ''),
                    amount,
                    events,
                    source=card['def_id'],
                )
            elif effect_type == 'elixir':
                _mechanical_track_gain_power(enemy, amount, events, card['def_id'])
            elif effect_type == 'elixir_if_active_discard':
                if int(state['combat'].get('active_discards_this_turn') or 0) > 0:
                    _mechanical_track_gain_power(enemy, amount, events, card['def_id'])
            elif effect_type == 'lose_health':
                _enemy_raw_damage(state, enemy, amount, events, card['def_id'])
            elif effect_type == 'next_attack_multiplier':
                enemy['track_attack_multiplier'] = max(
                    float(enemy.get('track_attack_multiplier') or 1),
                    float(amount or 1),
                )
            elif effect_type == 'next_skill_repeats':
                enemy['track_skill_repeats'] = max(
                    int(enemy.get('track_skill_repeats') or 0),
                    amount,
                )
            elif effect_type == 'create_discard_copy':
                copied = _copy_card_instance(state, card)
                copied['track_persistent'] = False
                enemy.setdefault('mechanical_track', []).append(copied)
                events.append({
                    'type': 'mechanical_track_card_created',
                    'enemy_id': enemy['id'],
                    'card_instance_id': copied['instance_id'],
                    'def_id': copied['def_id'],
                })
    return extra_rotations


def _mechanical_flower_turn(state, enemy, seed, events):
    _initialize_mechanical_track(state, enemy, events)
    track = enemy.setdefault('mechanical_track', [])
    pending_rotations = 2
    resolved = 0
    while track and pending_rotations > 0 and resolved < 64:
        pending_rotations -= 1
        resolved += 1
        card = track.pop(0)
        values = _card_values(card)
        damage, shield, can_draw = _mechanical_track_base_totals(card)
        recycled = damage + shield < 10 and not can_draw
        events.append({
            'type': 'enemy_action',
            'enemy_id': enemy['id'],
            'move_index': 0,
            'actor_id': enemy['id'],
            'target_ids': ['player'],
            'source_definition_id': enemy['def_id'],
            'source_card_instance_id': card['instance_id'],
            'track_card': copy.deepcopy(card),
            'presentation': {'motion': 'gain' if recycled else 'attack'},
        })
        if recycled:
            _mechanical_track_gain_power(enemy, 1, events, 'recycling')
            pending_rotations += 1
            events.append({
                'type': 'mechanical_track_recycled',
                'enemy_id': enemy['id'],
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
            })
        else:
            pending_rotations += _resolve_mechanical_track_card(
                state,
                enemy,
                card,
                seed,
                events,
            )
            if card.get('track_persistent'):
                track.append(card)
        if int(state['player'].get('health') or 0) <= 0:
            break
    if pending_rotations > 0:
        events.append({
            'type': 'mechanical_track_limited',
            'enemy_id': enemy['id'],
            'remaining': pending_rotations,
        })


def _finish_enemy_turn_effects(state, enemy, seed, events):
    """Resolve effects that decay when this creature's own turn ends."""
    disc = max(0, int(enemy.get('disc') or 0))
    if disc:
        enemy['disc'] = disc - 1
        events.append({
            'type': 'status_decay',
            'target_id': enemy['id'],
            'status': 'disc',
            'before': disc,
            'after': int(enemy['disc']),
        })
    # GS-279：灯泡在其拥有者的回合结束时-1（灯泡是怪物标签，从怪物
    # 技能施加；之前引擎只加不衰减，永续锁定目标规则）
    bulb = max(0, int(enemy.get('bulb') or 0))
    if bulb:
        enemy['bulb'] = bulb - 1
        events.append({
            'type': 'status_decay',
            'target_id': enemy['id'],
            'status': 'bulb',
            'before': bulb,
            'after': int(enemy['bulb']),
        })
    if STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script') == 'mechanical_rat':
        covers = [
            item for item in _living_enemies(state['combat'])
            if STORY_ENEMIES.get(item.get('def_id'), {}).get('script')
            == 'brick_pile'
            and bool(item.get('cover_enemy'))
        ]
        if covers:
            cover = _rng(state, seed, f'mechanical_rat_cover:{enemy["id"]}').choice(covers)
            before = max(0, int(enemy.get('hidden') or 0))
            enemy['hidden'] = max(1, before)
            enemy['hidden_cover_id'] = cover['id']
            enemy['hidden_fresh'] = True
            events.append({
                'type': 'enemy_hidden_in_cover',
                'enemy_id': enemy['id'],
                'cover_enemy_id': cover['id'],
                'before': before,
                'after': int(enemy['hidden']),
            })


def _living_seats(state):
    return [
        seat for seat in range(_seat_count(state))
        if int(state['players'][seat].get('health') or 0) > 0
    ]


def _enemy_player_target_seats(state):
    """敌方"以玩家为目标"的效果结算席位：合作=全部存活席（同时攻击两席，
    2026-10-12 设计），单人=[None]=当前挂载席（单人语义零改动）。"""
    if _seat_count(state) > 1:
        return _living_seats(state) or [None]
    return [None]


def _enemy_turn(state, seed, events):
    combat = state['combat']
    combat['turn'] = 'enemy'
    _prepare_enemy_turn_defenses(combat)
    # 中毒结算（2026-10-11 调整）：从“下个玩家回合开始时”提前到“敌人行动前”。
    # 结算口径不变（伤害→无滞留则减半→剧毒追加；剧毒转化敌人改为回血）。
    for enemy in combat['enemies']:
        if int(enemy.get('health') or 0) <= 0:
            continue
        poison = max(0, int(enemy.get('poison') or 0))
        if not poison:
            continue
        if 'toxic_conversion' in STORY_ENEMIES[enemy['def_id']].get('traits', ()):
            before = int(enemy.get('health') or 0)
            enemy['health'] = min(int(enemy.get('max_health') or before), before + poison)
            events.append({
                'type': 'enemy_heal',
                'enemy_id': enemy['id'],
                'amount': int(enemy['health']) - before,
                'before': before,
                'after': int(enemy['health']),
                'source': 'toxic_conversion',
            })
        else:
            _enemy_raw_damage(
                state,
                enemy,
                poison,
                events,
                'poison',
                player_caused=True,
            )
        if int(enemy.get('stagnation') or 0) <= 0:
            enemy['poison'] = math.floor(poison / 2)
        enemy['poison'] = int(enemy.get('poison') or 0) + max(
            0,
            int(enemy.get('toxic_poison') or 0),
        )
    if state.get('phase') != 'combat':
        _check_combat_end(state, seed, events)
        return
    action_order = list(combat['enemies'])
    for enemy in action_order:
        if int(enemy.get('health') or 0) <= 0:
            continue
        definition = STORY_ENEMIES[enemy['def_id']]
        if definition.get('script') == 'reconstructor_enemy':
            received_waste = bool(enemy.pop('received_factory_waste', False))
            turns_processed = max(0, int(enemy.get('reconstructor_turns_processed') or 0))
            has_previous_player_turn = turns_processed > 0 or int(combat.get('round') or 1) > 1
            enemy['missed_factory_waste_last_turn'] = bool(
                has_previous_player_turn and not received_waste
            )
            enemy['reconstructor_turns_processed'] = turns_processed + 1
            _put_in_hand(state, _new_card(state, 'factory_waste'), events)
        if definition.get('script') == 'garden_rock':
            rockfall = int(enemy.get('rockfall') or 0)
            if rockfall > 0:
                _player_damage(state, rockfall, 1, events, '落石', enemy)
            enemy['rockfall'] = rockfall + 2
            events.append({
                'type': 'enemy_gain',
                'enemy_id': enemy['id'],
                'effect_kind': 'rockfall',
                'amount': 2,
                'before': rockfall,
                'after': int(enemy['rockfall']),
            })
        if int(enemy.get('stun') or 0) > 0:
            enemy['stun'] = max(0, int(enemy['stun']) - 1)
            events.append({'type': 'enemy_skipped', 'enemy_id': enemy['id'], 'reason': 'stun'})
            if enemy.get('yggdrasil_revive_pending'):
                before = int(enemy.get('health') or 0)
                enemy['health'] = int(enemy.get('max_health') or 1)
                enemy['yggdrasil_revive_pending'] = False
                enemy['yggdrasil_enraged'] = True
                events.append({
                    'type': 'enemy_revived',
                    'enemy_id': enemy['id'],
                    'amount': int(enemy['health']) - before,
                    'before': before,
                    'after': int(enemy['health']),
                    'source': 'yggdrasil_power',
                })
            if (
                enemy.get('psionic_sustain_revive_pending')
                and int(enemy.get('stun') or 0) <= 0
                and any(
                    item.get('def_id') == 'termite_mound'
                    for item in _living_enemies(combat)
                )
            ):
                before = int(enemy.get('health') or 0)
                enemy['health'] = int(enemy.get('max_health') or 1)
                enemy['psionic_sustain_revive_pending'] = False
                events.append({
                    'type': 'enemy_revived',
                    'enemy_id': enemy['id'],
                    'amount': int(enemy['health']) - before,
                    'before': before,
                    'after': int(enemy['health']),
                    'source': 'psionic_sustain',
                })
                # 表格14 R64：灵能绑定复活时，该生物获得「狂暴层力量」——
                # 层数取自灵能源泉持有者（白蚁丘）累计的狂暴。
                rage = max(
                    (
                        max(0, int(mound.get('frenzy') or 0))
                        for mound in _living_enemies(combat)
                        if mound.get('def_id') == 'termite_mound'
                    ),
                    default=0,
                )
                if rage:
                    power_before = max(0, int(enemy.get('power') or 0))
                    enemy['power'] = power_before + rage
                    events.append({
                        'type': 'enemy_gain',
                        'enemy_id': enemy['id'],
                        'effect_kind': 'power',
                        'amount': rage,
                        'before': power_before,
                        'after': int(enemy['power']),
                        'source': 'psionic_sustain',
                    })
            _finish_enemy_turn_effects(state, enemy, seed, events)
            if _check_combat_end(state, seed, events):
                return
            continue
        if (
            definition.get('script') == 'brick_pile'
            and bool(enemy.get('cover_enemy'))
        ):
            _finish_enemy_turn_effects(state, enemy, seed, events)
            continue
        if definition.get('script') == 'mechanical_flower':
            _mechanical_flower_turn(state, enemy, seed, events)
            _finish_enemy_turn_effects(state, enemy, seed, events)
            if _check_combat_end(state, seed, events):
                return
            continue
        move = _next_enemy_move(state, enemy)
        move_index = definition['moves'].index(move)
        has_attack = any(
            effect.get('type') in {
                'damage', 'damage_from_shield', 'damage_from_player_status',
                'consume_status_damage', 'consume_magic_damage',
            }
            for effect in move.get('effects') or ()
        )
        events.append({
            'type': 'enemy_action',
            'enemy_id': enemy['id'],
            'move_index': move_index,
            'actor_id': enemy['id'],
            'target_ids': _enemy_move_target_ids(combat, enemy, move),
            'source_definition_id': enemy['def_id'],
            'presentation': {
                'motion': 'attack' if has_attack else 'gain',
            },
        })
        for effect_index, effect in enumerate(move['effects']):
            effect_event_start = len(events)
            _resolve_enemy_effect(state, enemy, effect, move, seed, events)
            effect_events = events[effect_event_start:]
            effect_target_ids = {
                target_id
                for event in effect_events
                for target_id in _story_event_target_ids(event)
            }
            group_prefix = (
                f'enemy:{enemy["id"]}:move:{move_index}:effect:{effect_index}'
            )
            for event in effect_events:
                event.setdefault('actor_id', enemy['id'])
                event.setdefault('source_definition_id', enemy['def_id'])
                event.setdefault('effect_index', effect_index)
                if len(effect_target_ids) > 1:
                    hit_index = max(0, int(event.get('hit_index') or 0))
                    event.setdefault(
                        'parallel_group',
                        f'{group_prefix}:hit:{hit_index}' if hit_index else group_prefix,
                    )
        _advance_enemy_move(state, enemy, move_index, seed)
        _finish_enemy_turn_effects(state, enemy, seed, events)
        if (
            definition.get('script') == 'bandage_beetle'
            and enemy.pop('bandage_invincible_pending', False)
        ):
            enemy['invincible'] = 0
        if definition.get('script') == 'shiny_ladybug' and enemy.get('yggdrasil_enraged'):
            enemy['invincible'] = 0
        if _check_combat_end(state, seed, events):
            return
    _check_combat_end(state, seed, events)
    if state.get('phase') != 'combat':
        return
    if _seat_count(state) > 1:
        _previous_mount = int(combat.get('mounted_seat') or 0)
        _first_boundary_seat = True
        for seat in _living_seats(state):
            _mount_seat(state, seat)
            _turn_boundary(state, seed, events, advance_round=_first_boundary_seat)
            _first_boundary_seat = False
        _mount_seat(state, _previous_mount)
    else:
        _turn_boundary(state, seed, events)


def _discard_hand_at_turn_end(state, seed, events):
    combat = state['combat']
    retained = []
    for card in list(combat['hand']):
        values = _card_values(card)
        tags = _card_tags(values)
        modifiers = card.get('modifiers') or {}
        script = values.get('script')
        if script == 'startled':
            _apply_status(state, combat, 'vulnerable', 1, events, source='startled')
        elif script == 'unrelenting':
            before_weak = max(0, int(combat.get('weak') or 0))
            _apply_status(state, combat, 'weak', 1, events, source='unrelenting')
            if max(0, int(combat.get('weak') or 0)) > before_weak:
                # 无情获得的虚弱要在玩家的下一回合生效，而不是在
                # 下一次回合开始时就被衰减掉。
                combat['weak_skip_next_decay'] = True
        elif script == 'corruption':
            _player_raw_damage(state, 3, events, 'corruption')
        elif script == 'factory_waste':
            _player_raw_damage(state, 8, events, 'factory_waste')
        if modifiers.get('force_void') or (
            'void' in tags and not modifiers.get('remove_exile')
        ):
            combat['exile_pile'].append(card)
            _notify_exiled(state, card, events, seed)
        elif 'retain' in tags or modifiers.get('retain'):
            retained.append(card)
        else:
            combat['discard_pile'].append(card)
    combat['hand'] = retained


def _clear_temporary_card_modifiers(combat):
    for pile_name in ('hand', 'draw_pile', 'discard_pile', 'exile_pile'):
        for card in combat.get(pile_name, []):
            modifiers = card.get('modifiers')
            if not isinstance(modifiers, dict):
                continue
            if modifiers.pop('temporary_cost', None):
                modifiers.pop('cost_e_delta', None)
            modifiers.pop('temporary_free_e', None)
            modifiers.pop('temporary_cost_m_delta', None)
            modifiers.pop('temporary_swap_costs', None)
            temporary_swift = max(0, int(modifiers.pop('temporary_swift', 0) or 0))
            if temporary_swift:
                remaining = int(modifiers.get('swift') or 0) - temporary_swift
                if remaining > 0:
                    modifiers['swift'] = remaining
                else:
                    modifiers.pop('swift', None)
            temporary_heavy = max(0, int(modifiers.pop('temporary_heavy', 0) or 0))
            if temporary_heavy:
                remaining = int(modifiers.get('cost_e_delta') or 0) - temporary_heavy
                if remaining:
                    modifiers['cost_e_delta'] = remaining
                else:
                    modifiers.pop('cost_e_delta', None)
            if not modifiers:
                card.pop('modifiers', None)


def _run_turn_start_equipment(state, seed, events):
    combat = state['combat']
    for equipment, effect in list(_equipment_effects(combat)):
        script = effect.get('script')
        amount = int(effect.get('amount') or 0)
        if script == 'start_shield':
            _gain_shield(state, amount, events)
        elif script == 'start_power':
            combat['power'] = int(combat.get('power') or 0) + amount
        elif script == 'turn_elixir':
            _gain_elixir(state, amount, events)
        elif script == 'magic_regeneration':
            _gain_magic(state, amount, events)
        elif script == 'magic_recovery':
            remaining = max(
                0,
                int(equipment.get('magic_recovery_turns', effect.get('amount') or 0)),
            )
            if remaining:
                _gain_magic(state, max(0, int(effect.get('power') or 1)), events)
                equipment['magic_recovery_turns'] = remaining - 1
        elif script == 'turn_draw':
            _draw_cards(state, amount, seed, events)
        elif script == 'support':
            _gain_shield(state, amount, events)
        elif script == 'start_random_bloom':
            character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
            pool = [
                card_id for card_id in story_shop_card_ids(character_id)
                for definition in (STORY_CARDS[card_id],)
                if definition.get('type') == 'bloom'
                and 'unplayable' not in set(definition.get('tags') or ())
            ]
            if pool:
                card_id = _rng(state, seed, 'magic_assembler_bloom').choice(pool)
                generated = _new_card(
                    state,
                    card_id,
                    bool(effect.get('upgraded') and STORY_CARDS[card_id].get('upgrade')),
                )
                modifiers = generated.setdefault('modifiers', {})
                modifiers['force_exile'] = True
                modifiers['force_void'] = True
                modifiers['temporary_swift'] = int(modifiers.get('temporary_swift') or 0) + 1
                modifiers['swift'] = int(modifiers.get('swift') or 0) + 1
                _put_in_hand(state, generated, events)
                events.append({
                    'type': 'equipment_triggered',
                    'card_instance_id': equipment.get('instance_id'),
                    'def_id': equipment.get('def_id'),
                    'generated_def_id': card_id,
                })


def _activate_player_blind(combat, events):
    stacks = max(0, int(combat.get('blind') or 0))
    combat['blind_active'] = stacks > 0
    if not stacks:
        return
    combat['blind'] = stacks - 1
    events.append({
        'type': 'status_decay',
        'target_id': 'player',
        'status': 'blind',
        'before': stacks,
        'after': int(combat['blind']),
    })


def _settle_enemy_round_boundary(state, events):
    combat = state['combat']
    for enemy in combat['enemies']:
        enemy['temporary_power'] = 0
        for status in _TURN_START_DECAY_STATUSES:
            enemy[status] = max(0, int(enemy.get(status) or 0) - 1)
        if int(enemy.get('wither') or 0) > 0:
            enemy['wither'] -= 1
            if enemy['wither'] <= 0:
                enemy['health'] = 0
                events.append({'type': 'enemy_withered', 'enemy_id': enemy['id']})
        # 中毒已改为敌人行动前结算（_enemy_turn 开头），此处不再重复结算。
        if int(enemy.get('fire') or 0) > 0 and int(enemy.get('health') or 0) > 0:
            _enemy_raw_damage(
                state,
                enemy,
                int(enemy['fire']),
                events,
                'fire',
                player_caused=True,
            )
        enemy['stagnation'] = max(0, int(enemy.get('stagnation') or 0) - 1)
        if _difficulty(state) != 'lunatic':
            enemy['electric_web'] = max(0, int(enemy.get('electric_web') or 0) - 1)
        if int(enemy.get('health') or 0) <= 0:
            continue
        enemy['evade'] = max(0, int(enemy.get('evade') or 0) - 1)
        if not enemy.pop('hidden_fresh', False):
            enemy['hidden'] = max(0, int(enemy.get('hidden') or 0) - 1)
        turn_shield = max(0, int(enemy.get('turn_shield') or 0))
        if turn_shield:
            _gain_shield(state, turn_shield, events, source='turn_shield', enemy=enemy)
        regeneration = max(0, int(enemy.get('regeneration') or 0))
        if regeneration:
            before = int(enemy.get('health') or 0)
            enemy['health'] = min(int(enemy.get('max_health') or before), before + regeneration)
            healed = int(enemy['health']) - before
            if healed:
                events.append({
                    'type': 'enemy_heal',
                    'enemy_id': enemy['id'],
                    'amount': healed,
                    'before': before,
                    'after': int(enemy['health']),
                    'source': 'regeneration',
                })
    for delayed in combat.pop('delayed_enemy_statuses', []):
        target = next(
            (
                enemy for enemy in combat.get('enemies', [])
                if enemy.get('id') == delayed.get('target_id')
                and int(enemy.get('health') or 0) > 0
            ),
            None,
        )
        if target is not None:
            _apply_status(
                state,
                target,
                delayed.get('status'),
                int(delayed.get('amount') or 0),
                events,
                source=str(delayed.get('source') or 'enemy'),
            )
    shelter_sources = [
        enemy for enemy in _living_enemies(combat)
        if int(enemy.get('shelter') or 0) > 0
        and int(enemy.get('damage_taken_round') or 0) <= 0
    ]
    for source_enemy in shelter_sources:
        shelter = int(source_enemy.get('shelter') or 0)
        for ally in _living_enemies(combat):
            _gain_shield(state, shelter, events, source='shelter', enemy=ally)
    for enemy in combat['enemies']:
        enemy['damage_taken_round'] = 0


def _turn_boundary(state, seed, events, extra=False, advance_round=True):
    combat = state['combat']
    combat['damage_taken_last_turn'] = max(0, int(combat.get('damage_taken_this_turn') or 0))
    combat['damage_taken_this_turn'] = 0
    combat['magic_spent_this_turn'] = 0
    if int(combat.get('untargetable') or 0) > 0:
        combat['untargetable'] = max(0, int(combat['untargetable']) - 1)
    combat['blind_active'] = False
    combat['temporary_power'] = 0
    combat['disc_active'] = False
    combat['magic_spend_shield_turn'] = 0
    combat['cannot_draw'] = False
    combat['next_attack_multiplier'] = 1
    combat['next_skill_repeats'] = 0
    combat['turn_damage_multiplier'] = 1
    combat['shield_damage_halved'] = False
    combat['temporary_swap_costs'] = False
    _clear_temporary_card_modifiers(combat)
    combat['sewage_active'] = False
    skip_player_weak_decay = combat.pop('weak_skip_next_decay', False)
    for status in _TURN_START_DECAY_STATUSES:
        if skip_player_weak_decay and status == 'weak':
            continue
        combat[status] = max(0, int(combat.get(status) or 0) - 1)
    if not extra:
        if _has_relic(state, 'dizzy_relic'):
            _apply_status(
                state,
                combat,
                'blind',
                _relic_count(state, 'dizzy_relic'),
                events,
                source='dizzy_relic',
            )
        if _has_relic(state, 'uranium'):
            _apply_status(
                state,
                combat,
                'poison',
                4 * _relic_count(state, 'uranium'),
                events,
                source='uranium',
            )
        if _has_relic(state, 'pollen_relic'):
            _apply_status(
                state,
                combat,
                'broken',
                _relic_count(state, 'pollen_relic'),
                events,
                source='pollen_relic',
            )
        if _has_relic(state, 'cognitive_bias'):
            combat['cognitive_bias_loss'] = (
                int(combat.get('cognitive_bias_loss') or 0)
                + _relic_count(state, 'cognitive_bias')
            )
        _settle_enemy_round_boundary(state, events)
    combat['evade'] = max(0, int(combat.get('evade') or 0) - 1)
    if int(combat.get('entangle') or 0) > 0:
        _player_raw_damage(state, int(combat['entangle']), events, 'entangle')
    poison = max(0, int(combat.get('poison') or 0))
    if poison:
        _player_raw_damage(state, poison, events, 'poison')
        if int(combat.get('stagnation') or 0) <= 0:
            combat['poison'] = math.floor(poison / 2)
        combat['poison'] = int(combat.get('poison') or 0) + max(
            0,
            int(combat.get('toxic_poison') or 0),
        )
    if int(combat.get('fire') or 0) > 0:
        _player_raw_damage(state, int(combat['fire']), events, 'fire')
    combat['stagnation'] = max(0, int(combat.get('stagnation') or 0) - 1)
    for delayed in combat.get('delayed_player_statuses', []):
        _apply_status(
            state,
            combat,
            delayed.get('status'),
            int(delayed.get('amount') or 0),
            events,
            source=str(delayed.get('source') or 'delayed'),
        )
    combat['delayed_player_statuses'] = []
    for delayed in list(combat.get('delayed_all_enemy_damages', [])):
        amount = max(0, int(delayed.get('amount') or 0))
        if amount:
            for enemy in _living_enemies(combat):
                _enemy_physical_damage(
                    state,
                    enemy,
                    amount,
                    1,
                    events,
                    'daisy',
                    seed=seed,
                )
    combat['delayed_all_enemy_damages'] = []
    for enemy in _living_enemies(combat):
        if int(enemy.get('static_hold') or 0) > 0:
            enemy['static_hold'] = 0
            stacks = max(0, int(enemy.get('static') or 0))
            if stacks:
                enemy['static'] = stacks * 2
                _trigger_enemy_static_once(
                    state,
                    enemy,
                    seed,
                    events,
                    source='magic_fractal_lightning',
                )
    for delayed in list(combat.get('delayed_copies', [])):
        delayed['turns'] = int(delayed.get('turns') or 0) - 1
        if delayed['turns'] <= 0:
            copied = _new_card(
                state, delayed['def_id'], delayed.get('upgraded'), modifiers=delayed.get('modifiers'),
            )
            _put_in_hand(state, copied, events)
            combat['delayed_copies'].remove(delayed)
    _check_combat_end(state, seed, events)
    if state.get('phase') != 'combat':
        return
    combat['round'] = int(combat.get('round') or 1) + (0 if (extra or not advance_round) else 1)
    combat['turn'] = 'player'
    combat['turn_kind'] = 'extra' if extra else 'normal'
    combat['cards_played_this_turn'] = 0
    combat['active_discards_this_turn'] = 0
    # 轨道：回合开始的每回合计数重置。
    orbit_state = _orbit(combat)
    orbit_state['rotations_this_turn'] = 0
    combat['orbit_cards_played_this_turn'] = 0
    for equipment, effect in list(_equipment_effects(combat, 'orbit_start_rotate')):
        if state.get('phase') == 'combat':
            _rotate_orbit(
                state,
                max(1, int(effect.get('amount') or 1)),
                seed,
                events,
                source=f"equipment:{equipment.get('def_id') or 'orbit_start_rotate'}",
            )
    # 魔法树枝（表15 召唤师）：回合开始时若有，则耗费1M召唤沙尘暴（升级+号令1）。
    for equipment, effect in list(_equipment_effects(combat, 'summon_each_turn')):
        if state.get('phase') != 'combat':
            break
        cost_m = max(0, int(effect.get('cost_m') or 1))
        if int(combat.get('magic') or 0) >= cost_m:
            if cost_m:
                combat['magic'] = int(combat.get('magic') or 0) - cost_m
                combat['magic_spent_this_turn'] = int(combat.get('magic_spent_this_turn') or 0) + cost_m
                events.append({'type': 'magic_spent', 'amount': cost_m, 'source': equipment.get('def_id') or 'summon_each_turn'})
            _summon(state, str(effect.get('def_id') or 'sandstorm'), 1, seed=seed, events=events)
            if int(effect.get('order') or 0) > 0:
                _order_summons(state, int(effect['order']), seed, events)
    # 第三只眼天赋（表15 召唤师）：每回合开始可耗费1E触发首个召唤物的牺牲效果。
    first_summon = str(combat.get('first_summon_def_id') or '')
    if (
        _has_relic(state, 'third_eye_summon')
        and first_summon
        and int(combat.get('elixir') or 0) >= 1
        and any(s.get('def_id') == first_summon for s in _summons(combat))
    ):
        combat['elixir'] = int(combat.get('elixir') or 0) - 1
        events.append({'type': 'elixir_spent', 'amount': 1, 'source': 'third_eye_summon'})
        _resolve_summon_effects(state, {'def_id': first_summon}, 'sacrifice', seed, events)
    combat['card_play_limit'] = combat.pop('next_extra_play_limit', None) if extra else None
    sturdy = max(0, int(combat.get('sturdy') or 0))
    if sturdy:
        combat['sturdy'] = sturdy - 1
    else:
        combat['shield'] = 0
    # 泡泡炸弹类「下回合开始时获得的护盾」必须在护盾清零之后入账，
    # 否则一进回合就被清空，玩家永远看不到这层盾（GB-402）。
    next_turn_shield = int(combat.pop('next_turn_shield', 0) or 0)
    if next_turn_shield > 0:
        _gain_shield(state, next_turn_shield, events)
    # Restore the per-turn baseline, then add explicitly retained E.
    retained_elixir = int(combat.get('elixir') or 0) if _has_relic(state, 'easy_godhood') else 0
    retained_elixir = max(retained_elixir, int(combat.pop('retained_elixir', 0) or 0))
    combat['elixir'] = retained_elixir
    combat['draw_phase_complete'] = False
    regeneration = max(0, int(combat.get('regeneration') or 0))
    if regeneration:
        _heal_player(state, regeneration, events, source='regeneration')
    _gain_elixir(state, _turn_elixir_baseline(state, combat), events)
    overload = max(0, int(combat.get('overload') or 0))
    if overload:
        deducted = min(overload, max(0, int(combat.get('elixir') or 0)))
        combat['elixir'] = max(0, int(combat.get('elixir') or 0) - deducted)
        combat['overload'] = 0
        events.append({'type': 'overload_settled', 'amount': deducted})
    if _has_relic(state, 'magic_source'):
        _gain_magic(state, _relic_amount(state, 'magic_source'), events)
    if _has_relic(state, 'easy_peace'):
        _heal_player(
            state,
            _relic_amount(state, 'easy_peace'),
            events,
            source='easy_peace',
        )
    if _has_relic(state, 'accumulate') and int(combat['round']) == 2:
        combat['temporary_power'] += _relic_amount(state, 'accumulate')
    if _has_relic(state, 'revenge') and int(combat.get('damage_taken_last_turn') or 0) > 0:
        combat['temporary_power'] += _relic_amount(state, 'revenge') * _relic_count(state, 'revenge')
        events.append({'type': 'temporary_power_gained', 'amount': _relic_amount(state, 'revenge') * _relic_count(state, 'revenge'), 'source': 'revenge'})
    if _has_relic(state, 'support'):
        _gain_shield(state, _relic_amount(state, 'support'), events)
    pending_magic = max(0, int(combat.pop('next_turn_magic_bonus', 0) or 0))
    if pending_magic:
        _gain_magic(state, pending_magic, events)
    _run_turn_start_equipment(state, seed, events)
    magic_overload = max(0, int(combat.get('magic_overload') or 0))
    if magic_overload:
        deducted = min(magic_overload, max(0, int(combat.get('magic') or 0)))
        combat['magic'] = max(0, int(combat.get('magic') or 0) - deducted)
        combat['magic_overload'] = 0
        events.append({'type': 'magic_overload_settled', 'amount': deducted})
    for equipment in combat.get('equipment', []):
        equipment['turns_equipped'] = int(equipment.get('turns_equipped') or 0) + 1
    _activate_player_blind(combat, events)
    for pending_status in combat.pop('pending_extra_turn_statuses', []):
        _apply_status(
            state,
            combat,
            str(pending_status.get('status') or ''),
            int(pending_status.get('amount') or 0),
            events,
            source='extra_turn',
        )
    _play_ready_cards_in_hand(state, seed, events)
    if state.get('phase') != 'combat':
        return
    turn_draw = int(STORY_RULES['draw_per_turn'])
    if _has_relic(state, 'grab_every_card'):
        turn_draw += _relic_count(state, 'grab_every_card')
    if _has_relic(state, 'easy_tiger'):
        turn_draw += _relic_amount(state, 'easy_tiger')
    turn_draw += int(combat.pop('next_turn_draw_delta', 0) or 0)
    _draw_cards(state, turn_draw, seed, events)
    if state.get('phase') != 'combat' or state.get('combat') is not combat:
        return
    # A draw-triggered orbit can kill the last enemy without playing another card.
    if orbit_state['rotations_this_turn'] and _check_combat_end(state, seed, events):
        return
    if _has_relic(state, 'nimble') and combat.get('turn_kind') != 'extra':
        count = min(_relic_amount(state, 'nimble'), len(combat.get('hand', [])))
        if count:
            rng = _rng(state, seed, 'nimble_hand_swift')
            for hand_card in rng.sample(list(combat['hand']), count):
                modifiers = hand_card.setdefault('modifiers', {})
                modifiers['temporary_swift'] = int(
                    hand_card.get('modifiers', {}).get('temporary_swift') or 0
                ) + _relic_count(state, 'nimble')
                modifiers['swift'] = int(modifiers.get('swift') or 0) + _relic_count(state, 'nimble')
                events.append({
                    'type': 'card_temporary_swift',
                    'card_instance_id': hand_card['instance_id'],
                    'amount': _relic_count(state, 'nimble'),
                    'source': 'nimble',
                })
    _machine_learning_turn_start(state, seed, events)
    combat['draw_phase_complete'] = True
    if _has_relic(state, 'web_relic'):
        combat['cannot_draw'] = True
    delayed_charge = max(0, int(combat.get('delayed_hand_charge') or 0))
    if delayed_charge:
        for hand_card in combat.get('hand', []):
            hand_card.setdefault('modifiers', {})['charge'] = int(
                hand_card.get('modifiers', {}).get('charge') or 0
            ) + delayed_charge
        combat['delayed_hand_charge'] = 0
        events.append({
            'type': 'hand_charged',
            'amount': delayed_charge,
            'source': 'delayed',
        })
    if int(combat.get('stun') or 0) > 0:
        combat['stun'] = max(0, int(combat['stun']) - 1)
        events.append({'type': 'player_skipped', 'reason': 'stun'})
        _discard_hand_at_turn_end(state, seed, events)
        _enemy_turn(state, seed, events)


def _prepare_player_turn_end(state, seed, events, reason=None):
    combat = state['combat']
    combat['blind_active'] = False
    # 轨道（表15 天赋表）：回合结束不自动旋转；环绕轨道天赋与魔法齿轮的
    # 回合结束旋转统一移到弃牌之后（2026-10-11 调整，见函数收尾处）。
    combat.pop('orbit_cancer_poison', None)
    # 召唤（表15）：每个召唤物的被动效果在回合结束自动触发一次；
    # 奇迹之春天赋：回合结束可选择一个召唤物再触发一次其被动。
    if state.get('phase') == 'combat' and _summons(combat):
        _summons_turn_end_passives(state, seed, events)
        if _has_relic(state, 'miracle_spring') and state.get('phase') == 'combat' and _summons(combat):
            combat['pending_card_choice'] = {
                'kind': 'summon_pick',
                'title': {'zh': '奇迹之春：选择一个召唤物，再次触发其被动', 'en': 'Miracle Spring: pick a summon to repeat its passive'},
                'summons': [dict(summon) for summon in _summons(combat)],
            }
    if int(combat.get('invincible') or 0) > 0:
        before_invincible = int(combat['invincible'])
        combat['invincible'] = max(0, before_invincible - 1)
        events.append({
            'type': 'status_decay',
            'target_id': 'player',
            'status': 'invincible',
            'before': before_invincible,
            'after': int(combat['invincible']),
        })
    for equipment, effect in list(_equipment_effects(combat, 'end_electric_all')):
        for enemy in list(_living_enemies(combat)):
            _enemy_electric_damage(
                state,
                enemy,
                max(0, int(effect.get('amount') or 0)),
                1,
                seed,
                events,
                equipment.get('def_id') or 'mage_iodine',
            )
    if int(combat.get('magic') or 0) > 0:
        combat['next_turn_magic_bonus'] = int(combat.get('next_turn_magic_bonus') or 0) + sum(
            max(0, int(effect.get('amount') or 0))
            for _, effect in _equipment_effects(combat, 'delayed_magic')
        )
    retain_limits = [
        max(0, int(effect.get('amount') or 0))
        for _, effect in _equipment_effects(combat, 'retain_elixir')
    ]
    if retain_limits:
        combat['retained_elixir'] = min(
            int(combat.get('elixir') or 0),
            max(retain_limits),
        )
    for status in _TURN_END_DECAY_STATUSES:
        combat[status] = max(0, int(combat.get(status) or 0) - 1)
    for enemy in combat.get('enemies', []):
        enemy['magic_shield_disabled'] = 0
    if int(combat.get('broken') or 0) > 0:
        combat['broken'] = 0
        events.append({'type': 'status_cleared', 'target_id': 'player', 'status': 'broken'})
    _discard_hand_at_turn_end(state, seed, events)
    # 回合结束旋转（2026-10-11 调整：统一在失去所有费用和卡牌之后执行）：
    # 环绕轨道天赋 1 次 → 魔法齿轮装备 N 次。
    if state.get('phase') == 'combat' and (combat.get('orbit', {}).get('petals') or []):
        if _has_relic(state, 'orbital_surround'):
            _rotate_orbit(state, 1, seed, events, source='orbital_surround')
    for equipment, effect in list(_equipment_effects(combat, 'orbit_end_rotate')):
        if state.get('phase') == 'combat':
            _rotate_orbit(
                state,
                max(1, int(effect.get('amount') or 1)),
                seed,
                events,
                source=f"equipment:{equipment.get('def_id') or 'orbit_end_rotate'}",
            )
    event = {'type': 'turn_ended', 'turn_kind': combat.get('turn_kind')}
    if reason:
        event['reason'] = reason
    events.append(event)


def _end_turn(state, seed, events, payload=None):
    payload = payload if isinstance(payload, dict) else {}
    if state.get('phase') != 'combat' or state.get('combat', {}).get('turn') != 'player':
        _fail('END_TURN_NOT_ALLOWED', '当前不能结束回合')
    combat = state['combat']
    if combat.get('opening_redraw_pending'):
        _fail('OPENING_REDRAW_PENDING', '请先处理冷却效果')
    if combat.get('pending_card_choice'):
        _fail('CARD_CHOICE_PENDING', '请先处理待选择的卡牌')
    if _seat_count(state) > 1:
        seat = int(combat.get('mounted_seat') or 0)
        ready = set(combat.get('ready_seats') or [])
        if payload.get('cancel_ready'):
            ready.discard(seat)
            combat['ready_seats'] = sorted(ready)
            events.append({'type': 'combat_seat_ready', 'seat': seat, 'ready': False})
            return
        ready.add(seat)
        combat['ready_seats'] = sorted(ready)
        living = _living_seats(state)
        if not living or not set(living) <= ready:
            # 还有存活席位未就绪：等待（不结算回合结束）。
            events.append({'type': 'combat_seat_ready', 'seat': seat, 'ready': True})
            return
        combat['ready_seats'] = []
        events.append({'type': 'combat_seat_ready', 'seat': seat, 'ready': True, 'all_ready': True})
    if _seat_count(state) > 1:
        # 多席位：逐席结算回合结束（弃牌、装备、轨道旋转等各席独立）。
        _previous_mount = int(combat.get('mounted_seat') or 0)
        for seat in _living_seats(state):
            _mount_seat(state, seat)
            _prepare_player_turn_end(state, seed, events)
        _mount_seat(state, _previous_mount)
    else:
        _prepare_player_turn_end(state, seed, events)
    if combat.get('turn_kind') == 'normal':
        extra_limits = [
            int(effect.get('amount') or 1)
            for _, effect in _equipment_effects(combat, 'soul_splitter')
        ]
        if extra_limits:
            combat['extra_turn_limits'] = extra_limits
    extra_limits = combat.get('extra_turn_limits') or []
    if extra_limits:
        combat['next_extra_play_limit'] = int(extra_limits.pop(0))
        combat['extra_turn_limits'] = extra_limits
        _turn_boundary(state, seed, events, extra=True)
    else:
        _enemy_turn(state, seed, events)


def _reward_rarity(state, room_type, rng):
    if room_type == 'boss':
        state['rare_card_pity_offset'] = float(STORY_RULES['rare_card_pity_initial'])
        return 'ultra'
    value = rng.random()
    if _difficulty(state) in ('hard', 'lunatic'):
        if room_type == 'elite':
            common_chance, rare_chance, ultra_chance = 0.53, 0.40, 0.07
        else:
            common_chance, rare_chance, ultra_chance = 0.77, 0.20, 0.03
    elif room_type == 'elite':
        common_chance, rare_chance, ultra_chance = 0.40, 0.50, 0.10
    else:
        common_chance, rare_chance, ultra_chance = 0.70, 0.25, 0.05
    pity = float(state.get('rare_card_pity_offset', STORY_RULES['rare_card_pity_initial']))
    adjusted_ultra = min(1.0 - rare_chance, max(0.0, ultra_chance + pity))
    if value < adjusted_ultra:
        result = 'ultra'
        state['rare_card_pity_offset'] = float(STORY_RULES['rare_card_pity_initial'])
        return result
    result = 'rare' if value < adjusted_ultra + rare_chance else 'common'
    increment = 0.005 if _difficulty(state) == 'lunatic' else 0.01
    state['rare_card_pity_offset'] = min(
        float(STORY_RULES['rare_card_pity_cap']),
        pity + increment,
    )
    return result


def _reward_choices(state, seed, room_type='combat', count=3):
    if _has_relic(state, 'foresight'):
        count += _relic_count(state, 'foresight')
    rng = _rng(state, seed, f'card_reward:{room_type}')
    choices = []
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    eligible_ids = [
        card_id for card_id in story_reward_card_ids(character_id)
        if not (
            _has_relic(state, 'coward_defense')
            and STORY_CARDS[card_id].get('type') == 'bloom'
        )
    ]
    used_card_ids = set()
    for _ in range(count):
        rarity = _reward_rarity(state, room_type, rng)
        pool = [
            card_id for card_id in eligible_ids
            if STORY_CARDS[card_id]['rarity'] == rarity
            and card_id not in used_card_ids
        ]
        if not pool:
            pool = [
                card_id for card_id in eligible_ids
                if card_id not in used_card_ids
            ]
        if not pool:
            break
        card_id = rng.choice(pool)
        used_card_ids.add(card_id)
        upgraded_chance = {1: 0, 2: 0.25, 3: 0.5, 4: 1}.get(int(state.get('stage') or 1), 0)
        if _difficulty(state) in ('hard', 'lunatic'):
            upgraded_chance *= 0.5
        choices.append({'card_id': card_id, 'upgraded': rng.random() < upgraded_chance})
    return choices


def _natural_relic_pool(state, rarity=None, for_shop=False):
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    pool = [
        relic_id
        for relic_id, relic in STORY_RELICS.items()
        if relic.get('rarity') != 'special'
        and (rarity is None or relic.get('rarity') == rarity)
        and not (for_shop and relic.get('shop_excluded'))
        # 表15：召唤师限定天赋不进其他角色的天赋池。
        and not (relic.get('character_id') and relic.get('character_id') != character_id)
    ]
    # 普通天赋每个旅程只能获得一次；全部获取后返回空池，由调用方给安慰奖励。
    # 可重复获取的是特殊天赋（首领/Boss 与指定事件池），不走普通天赋池。
    unowned = [
        relic_id for relic_id in pool
        if not _has_relic(state, relic_id)
    ]
    return unowned


def _random_relic(state, seed):
    pool = _natural_relic_pool(state)
    if not pool:
        return 'consolation'
    rng = _rng(state, seed, 'relic_reward')
    roll = rng.random()
    rarity = 'common' if roll < 0.50 else ('rare' if roll < 0.83 else 'ultra')
    rarity_pool = [item for item in pool if STORY_RELICS[item].get('rarity') == rarity]
    return rng.choice(rarity_pool or pool)


def _boss_relic_choices(state, seed, count=3):
    # 表格14 R59「BOSS仅限1层」：单层 BOSS 天赋（传染）一旦拥有就彻底出池，
    # 连「全部已持有回退全池」的兜底分支也不会重新发到它。
    owned_single_layer = {
        relic_id for relic_id in STORY_SINGLE_LAYER_RELIC_IDS
        if _has_relic(state, relic_id)
    }
    pool = [
        relic_id for relic_id in STORY_BOSS_RELIC_IDS
        if relic_id not in owned_single_layer
        if not (
            relic_id == 'peaceful_mind'
            and _has_relic(state, 'grab_every_card')
        )
    ]
    # Boss 天赋 3 选 1 不出现已持有的天赋；全部已持有时回退全池。
    unowned = [
        relic_id for relic_id in pool
        if not _has_relic(state, relic_id)
    ]
    pool = unowned or pool
    _rng(state, seed, 'boss_relic_choices').shuffle(pool)
    choices = pool[:max(0, int(count))]
    return choices or ['consolation']


def _queue_deck_operation(state, kind, source, count, candidate_ids, minimum=None):
    candidate_ids = list(dict.fromkeys(str(item) for item in candidate_ids if item))
    count = min(max(0, int(count or 0)), len(candidate_ids))
    if count <= 0:
        return None
    minimum = count if minimum is None else min(count, max(0, int(minimum)))
    serial = int(state.get('deck_operation_serial') or 0) + 1
    state['deck_operation_serial'] = serial
    operation = {
        'id': f'story-deck-operation-{serial:04d}',
        'kind': str(kind),
        'source': str(source or ''),
        'count': count,
        'minimum': minimum,
        'maximum': count,
        'candidate_ids': candidate_ids,
    }
    state.setdefault('pending_deck_operations', []).append(operation)
    return operation


def _queue_relic_operation(state, relic_id):
    player = state['player']
    relic = STORY_RELICS[relic_id]
    script = str(relic.get('script') or '')
    amount = max(0, int(relic.get('amount') or 0))
    if script == 'gain_upgrade':
        candidates = [
            card['instance_id'] for card in player['deck']
            if _card_is_upgradable(card)
        ]
        return _queue_deck_operation(state, 'upgrade', relic_id, amount, candidates)
    if script == 'gain_remove':
        if _has_relic(state, 'grab_every_card'):
            return None
        return _queue_deck_operation(
            state,
            'remove',
            relic_id,
            amount,
            [
                card['instance_id'] for card in player['deck']
                if not _card_has_tag(card, 'eternal')
            ],
            minimum=0,
        )
    if script == 'enchant_starter':
        # 2026-10-26改版：附魔一张初始牌——按角色映射
        # （护身符→附魔护身符 / 魔法基本→附魔魔法基本 / 更快→附魔更快）。
        candidates = [
            card['instance_id'] for card in player['deck']
            if card.get('def_id') in _PERFECTION_ENCHANT_MAP
        ]
        return _queue_deck_operation(state, 'enchant_amulet', relic_id, amount, candidates)
    if script in {'make_wide', 'grant_innate', 'favorite_card', 'infect_card'}:
        if script == 'make_wide':
            candidates = [
                card['instance_id'] for card in player['deck']
                if not _card_has_tag(card, 'eternal')
                and _card_values(card).get('type') == 'thorn'
            ]
        else:
            candidates = [
                card['instance_id'] for card in player['deck']
                if not _card_has_tag(card, 'eternal')
            ]
        return _queue_deck_operation(
            state,
            str(script),
            relic_id,
            max(1, int(relic.get('amount') or 1)),
            candidates,
        )
    return None


def _gain_relic(state, relic_id, seed, events):
    if not relic_id or relic_id not in STORY_RELICS:
        return
    player = state['player']
    # 表格14 R59：传染是「BOSS仅限1层」——重复获得不叠加、也不重放获得效果。
    if relic_id in STORY_SINGLE_LAYER_RELIC_IDS and _has_relic(state, relic_id):
        return
    relic = STORY_RELICS[relic_id]
    player['relics'].append(relic_id)
    script = relic.get('script')
    raw_amount = relic.get('amount') or 0
    amount = int(raw_amount)
    if script == 'gain_gold':
        player['gold'] += amount
    elif script == 'gain_max_health':
        player['max_health'] += amount
        player['health'] += amount
    elif script == 'gain_max_health_only':
        player['max_health'] += amount
        player['health'] += amount
    elif script == 'primary_multiplier':
        multiplier = max(1.0, float(raw_amount))
        for card in player['deck']:
            if _is_story_primary_card(card):
                modifiers = card.setdefault('modifiers', {})
                modifiers['primary_multiplier'] = max(
                    1.0,
                    float(modifiers.get('primary_multiplier') or 1),
                ) * multiplier
    operation = _queue_relic_operation(state, relic_id)
    events.append({'type': 'relic_gained', 'relic_id': relic_id})
    if operation:
        events.append({
            'type': 'deck_operation_required',
            'operation_id': operation['id'],
            'operation_kind': operation['kind'],
            'source': relic_id,
            'count': operation['count'],
        })


def _new_reward(gold, cards, relic, room_type, enchantment_book=None):
    gold = max(0, int(gold or 0))
    cards = list(cards or [])
    relics = (
        [str(item) for item in relic if item]
        if isinstance(relic, (list, tuple))
        else ([str(relic)] if relic else [])
    )
    return {
        'gold': gold,
        'cards': cards,
        'relic': relics[0] if len(relics) == 1 else None,
        'relics': relics,
        'room_type': room_type,
        'enchantment_book': (
            str(enchantment_book) if enchantment_book else None
        ),
        'claims': {
            'gold': gold <= 0,
            'card': not cards,
            'relic': not bool(relics),
            'enchantment_book': not bool(enchantment_book),
        },
        'selected_card_id': None,
        'selected_relic_id': None,
        'selected_enchantment_book_id': None,
        'card_skipped': False,
    }


def _reward_claims(reward):
    claims = reward.get('claims')
    if not isinstance(claims, dict):
        # Runs created before layered rewards already received their gold.
        claims = {
            'gold': True,
            'card': not bool(reward.get('cards')),
            'relic': not bool(reward.get('relic')),
            'enchantment_book': not bool(reward.get('enchantment_book')),
        }
        reward['claims'] = claims
    claims['gold'] = bool(claims.get('gold')) or int(reward.get('gold') or 0) <= 0
    claims['card'] = bool(claims.get('card')) or not bool(reward.get('cards'))
    claims['relic'] = bool(claims.get('relic')) or not bool(
        reward.get('relics') or reward.get('relic')
    )
    claims['enchantment_book'] = bool(claims.get('enchantment_book')) or not bool(
        reward.get('enchantment_book')
    )
    return claims


def _new_chest_room(state, seed, namespace='chest'):
    gold = _rng(state, seed, f'{namespace}_gold').randint(40, 60)
    relic = _random_relic(state, seed)
    return {
        'type': 'chest',
        'options': ['claim_gold', 'claim_relic', 'leave'],
        'gold': gold,
        'relic': relic,
        'claims': {
            'gold': gold <= 0,
            'relic': not bool(relic),
        },
    }


def _chest_claims(room):
    claims = room.get('claims')
    if not isinstance(claims, dict):
        claims = {'gold': False, 'relic': False}
        room['claims'] = claims
    claims['gold'] = bool(claims.get('gold')) or int(room.get('gold') or 0) <= 0
    claims['relic'] = bool(claims.get('relic')) or not bool(room.get('relic'))
    # Keep the legacy aggregate claim action valid for already-open clients.
    room['options'] = ['claim_gold', 'claim_relic', 'leave', 'claim']
    return claims


def _finish_combat(state, seed, events):
    # 多席位（合作）：胜利时倒地席复活到 ceil(20% 最大生命)。
    if _seat_count(state) > 1:
        for seat in range(_seat_count(state)):
            player = state['players'][seat]
            if int(player.get('health') or 0) > 0:
                continue
            revived = max(1, math.ceil(int(player.get('max_health') or 1) * 0.2))
            player['health'] = revived
            state.get('flags', {}).pop(f'coop_seat_downed_{seat}', None)
            events.append({
                'type': 'seat_revived',
                'seat': seat,
                'amount': revived,
                'after': revived,
            })
    from story_mode import STORY_STAGES

    # 反馈 #173：战斗结束后已经进入奖励/结算，失明不该继续遮住牌库查看。
    state['combat']['blind_active'] = False
    node = _node_lookup(state)[state['current_node_id']]
    event_resolution = state['combat'].get('event_resolution')
    if event_resolution == 'fight_help_spider':
        _upgrade_random_cards(state, 2, seed, events, 'creature_help_spider')
        _gain_deck_card(state, 'startled', events, source=event_resolution)
        events.append({'type': 'combat_victory', 'gold': 0, 'source': event_resolution})
        _complete_current_node(state, events, seed)
        return
    if event_resolution == 'fight_help_yoba':
        _gain_relic(state, 'support', seed, events)
        _gain_deck_card(state, 'injury', events, source=event_resolution)
        _gain_deck_card(state, 'fatigued', events, source=event_resolution)
        events.append({'type': 'combat_victory', 'gold': 0, 'source': event_resolution})
        _complete_current_node(state, events, seed)
        return
    if event_resolution == 'fight_both':
        cards = _reward_choices(state, seed, 'elite')
        for choice in cards:
            choice['upgraded'] = True
        state['reward'] = _new_reward(
            100,
            cards,
            _random_relic(state, seed),
            'event',
        )
        state['phase'] = 'reward'
        events.append({'type': 'combat_victory', 'gold': 100, 'source': event_resolution})
        return
    room_type = state['combat'].get('reward_room_type') or node['type']
    is_standard_final_stage = (
        state.get('journey_mode') != 'boss_rush'
        and int(state.get('stage') or 1) >= len(STORY_STAGES)
    )
    if (
        room_type == 'boss'
        and is_standard_final_stage
        and _difficulty(state) == 'lunatic'
        and int(node.get('floor') or 0) < int(state.get('map', {}).get('floor_count') or 16)
    ):
        events.append({'type': 'combat_victory', 'gold': 0, 'source': 'lunatic_gate_boss'})
        _complete_current_node(state, events, seed)
        return
    if (
        room_type == 'boss'
        and is_standard_final_stage
        and int(node.get('floor') or 0) >= int(state.get('map', {}).get('floor_count') or 16)
    ):
        events.append({'type': 'combat_victory', 'gold': 0, 'source': 'final_boss'})
        _complete_current_node(state, events, seed)
        return
    if room_type == 'avoid_elite':
        events.append({
            'type': 'combat_victory',
            'gold': 0,
            'source': 'avoid_elite',
        })
        _complete_current_node(state, events, seed)
        return
    if state.get('journey_mode') == 'boss_rush' and room_type == 'boss':
        state['reward'] = _new_boss_rush_elite_reward(state, seed)
        state['phase'] = 'reward'
        events.append({
            'type': 'combat_victory',
            'gold': int(state['reward'].get('gold') or 0),
            'source': 'boss_rush_boss',
        })
        return
    rng = _rng(state, seed, 'combat_reward')
    if room_type == 'boss':
        gold = rng.randint(100, 120)
    elif room_type == 'elite':
        gold = rng.randint(25, 35)
    else:
        gold = rng.randint(10, 20)
        state['normal_battles'] = int(state.get('normal_battles') or 0) + 1
        state['stage_normal_battles'] = int(state.get('stage_normal_battles') or 0) + 1
    if _difficulty(state) in ('hard', 'lunatic'):
        gold = math.floor(gold * 0.75)
    for _, effect in _equipment_effects(state['combat'], 'victory_gold'):
        gold += int(effect.get('amount') or 0)
    if (
        room_type == 'combat'
        and _has_relic(state, 'indomitable')
        and int(state['combat'].get('damage_taken') or 0) > int(STORY_RELICS['indomitable']['amount'])
    ):
        _upgrade_random_cards(
            state,
            _relic_count(state, 'indomitable'),
            seed,
            events,
            'indomitable',
        )
    relic = (
        _boss_relic_choices(state, seed)
        if room_type == 'boss'
        else (_random_relic(state, seed) if room_type == 'elite' else None)
    )
    state['reward'] = _new_reward(
        gold,
        _reward_choices(state, seed, room_type),
        relic,
        room_type,
        _combat_enchantment_book_drop(state, seed, room_type),
    )
    reward_multiplier = max(
        1,
        int(state['combat'].get('next_battle_reward_multiplier') or 1),
    )
    if reward_multiplier > 1:
        state['combat']['next_battle_reward_multiplier'] = 1
        state['reward']['gold'] = int(state['reward']['gold'] or 0) * reward_multiplier
        state['reward']['claims']['gold'] = int(state['reward']['gold'] or 0) <= 0
        if state['reward'].get('cards'):
            state['reward'].update({
                'source': 'secret_passage',
                'round_index': 1,
                'round_total': max(2, reward_multiplier),
            })
    if state['combat'].get('double_card_reward') and state['reward'].get('cards'):
        state['reward'].update({
            'source': 'snatch',
            'round_index': 1,
            'round_total': 2,
        })
    state['phase'] = 'reward'
    events.append({'type': 'combat_victory', 'gold': gold})


def _enemy_defeat_context(events, enemy_id):
    enemy_id = str(enemy_id)
    for event in reversed(events):
        event_type = str(event.get('type') or '')
        if (
            event_type == 'enemy_damage'
            and str(event.get('enemy_id') or '') == enemy_id
        ):
            return event
        if (
            event_type == 'enemy_consumed'
            and str(event.get('victim_id') or '') == enemy_id
        ):
            return {
                'source': 'consumed',
                'actor_id': event.get('actor_id') or event.get('enemy_id'),
                'source_definition_id': event.get('source_definition_id'),
                'before': event.get('victim_health_before'),
                'after': 0,
            }
    return {}


def _emit_enemy_defeat(state, enemy, events, parallel_group=None):
    if enemy.get('defeat_event_emitted'):
        return
    context = _enemy_defeat_context(events, enemy['id'])
    enemy['defeat_event_emitted'] = True
    events.append({
        'type': 'enemy_defeated',
        'enemy_id': enemy['id'],
        'def_id': enemy['def_id'],
        'actor_id': context.get('actor_id'),
        'target_id': enemy['id'],
        'source': context.get('source'),
        'before': context.get('before'),
        'after': 0,
        'source_card_instance_id': context.get('source_card_instance_id'),
        'source_definition_id': context.get('source_definition_id'),
        'parallel_group': parallel_group,
    })
    state_ctx = state.get('player', {})
    if _has_relic(state, 'kill_flow'):
        actor = context.get('actor_id')
        source = str(context.get('source') or '')
        if actor == 'player' and source and 'kill' not in source:
            reward = _relic_amount(state, 'kill_flow')
            _gain_elixir(state, reward, events)
            _gain_magic(state, reward, events)


def _resolve_termite_mound_death(state, mound, seed, events):
    """表格14 R64：白蚁丘死亡后，所有可以行动的敌方「意图改为使用特殊技能」——
    即把意图改写成决意（最后一个招式），仍在回合结束时（敌方回合）结算，
    不再像旧版那样在死亡瞬间立刻打出。
    """
    combat = state['combat']
    another_mound_lives = any(
        item.get('def_id') == 'termite_mound'
        for item in _living_enemies(combat)
    )
    for termite in list(_living_enemies(combat)):
        if not str(termite.get('def_id') or '').startswith('termite_'):
            continue
        if int(termite.get('stun') or 0) > 0:
            events.append({
                'type': 'enemy_skipped',
                'enemy_id': termite['id'],
                'reason': 'stun',
                'source_trigger': 'psionic_fountain',
            })
            continue
        if not another_mound_lives:
            termite['psionic_sustain'] = 0
            termite['psionic_sustain_revive_pending'] = False
        definition = STORY_ENEMIES[termite['def_id']]
        resolve_index = len(definition['moves']) - 1
        termite['forced_move_index'] = resolve_index
        events.append({
            'type': 'enemy_intent_changed',
            'enemy_id': termite['id'],
            'actor_id': termite['id'],
            'move_index': resolve_index,
            'source_definition_id': termite['def_id'],
            'source': 'psionic_fountain',
        })


def _gain_nest_instinct_rage(state, defeated, events):
    """表格14 R64 护巢本能：所有敌方死亡时，存活的白蚁丘增加1层狂暴。"""
    combat = state.get('combat') or {}
    for mound in _living_enemies_with_trait(combat, 'nest_instinct'):
        before = max(0, int(mound.get('frenzy') or 0))
        mound['frenzy'] = before + 1
        events.append({
            'type': 'enemy_gain',
            'enemy_id': mound['id'],
            'effect_kind': 'frenzy',
            'amount': 1,
            'before': before,
            'after': int(mound['frenzy']),
            'source': 'nest_instinct',
            'source_enemy_id': defeated.get('id'),
        })


def _resolve_enemy_death_hooks(state, seed, events):
    combat = state.get('combat') or {}
    while True:
        defeated = [
            enemy
            for enemy in list(combat.get('enemies', []))
            if int(enemy.get('health') or 0) <= 0
        ]
        pending = [enemy for enemy in defeated if not enemy.get('death_hook_resolved')]
        if not pending:
            break
        newly_defeated = [enemy for enemy in pending if not enemy.get('defeat_event_emitted')]
        defeat_group = f'enemy-defeat:{len(events)}' if len(newly_defeated) > 1 else None
        for enemy in newly_defeated:
            _emit_enemy_defeat(state, enemy, events, defeat_group)
            _gain_nest_instinct_rage(state, enemy, events)
            poison = max(0, int(enemy.get('poison') or 0))
            if poison:
                for mushroom in _living_enemies_with_trait(combat, 'toxic_conversion'):
                    _apply_status(
                        state,
                        mushroom,
                        'poison',
                        poison,
                        events,
                        source='toxic_conversion',
                    )
            proliferation_sources = [
                ally for ally in _living_enemies(combat)
                if 'proliferation' in STORY_ENEMIES[ally['def_id']].get('traits', ())
            ]
            for source_enemy in proliferation_sources:
                amount = max(0, int(source_enemy.get('proliferation') or 0))
                for ally in _living_enemies(combat):
                    before = int(ally.get('health') or 0)
                    ally['health'] = min(int(ally.get('max_health') or before), before + amount)
                    events.append({
                        'type': 'enemy_heal',
                        'enemy_id': ally['id'],
                        'amount': int(ally['health']) - before,
                        'before': before,
                        'after': int(ally['health']),
                        'source': source_enemy['id'],
                    })
                    _gain_shield(state, amount, events, source='proliferation', enemy=ally)
                    _apply_status(state, ally, 'sturdy', 1, events, source='proliferation')
        for enemy in pending:
            if enemy.get('death_hook_resolved'):
                continue
            enemy['death_hook_resolved'] = True
            script = STORY_ENEMIES[enemy['def_id']].get('script')
            obstacle = max(0, int(enemy.get('obstacle') or 0))
            if obstacle:
                before = max(0, int(combat.get('blockade') or 0))
                combat['blockade'] = max(0, before - obstacle)
                events.append({
                    'type': 'status_decay',
                    'target_id': 'player',
                    'status': 'blockade',
                    'before': before,
                    'after': int(combat['blockade']),
                    'source': 'obstacle',
                })
            toxic_pressure = max(0, int(enemy.get('toxic_pressure') or 0))
            if toxic_pressure:
                _apply_status(
                    state,
                    combat,
                    'toxic_poison',
                    toxic_pressure,
                    events,
                    source=enemy.get('def_id'),
                )
            pressure = max(0, int(enemy.get('pressure') or 0))
            if pressure:
                _player_damage(
                    state,
                    pressure,
                    1,
                    events,
                    'pressure:%s' % enemy.get('def_id'),
                )
            if script == 'spider_cave':
                summoned = _summon_enemy(
                    state,
                    'spider_yoba',
                    events,
                    actor_id=enemy['id'],
                    source_definition_id=enemy['def_id'],
                    power=max(0, int(enemy.get('frenzy') or 0)),
                    stun=1 if _difficulty(state) == 'lunatic' else 0,
                )
                events.append({
                    'type': 'enemy_death_trigger',
                    'enemy_id': enemy['id'],
                    'script': 'spider_cave',
                    'summoned_id': summoned['id'],
                })
            elif script == 'evil_centipede' and int(enemy.get('segments') or 0) > 0:
                remaining = int(enemy['segments']) - 1
                summoned = _summon_enemy(
                    state,
                    'evil_centipede',
                    events,
                    actor_id=enemy['id'],
                    source_definition_id=enemy['def_id'],
                    segments=remaining,
                    segment_origin=max(
                        int(enemy.get('segment_origin') or 0),
                        int(enemy.get('segments') or 0),
                    ),
                )
                events.append({
                    'type': 'enemy_death_trigger',
                    'enemy_id': enemy['id'],
                    'script': 'evil_centipede',
                    'summoned_id': summoned['id'],
                    'segments': remaining,
                })
            elif script == 'termite_mound':
                _resolve_termite_mound_death(state, enemy, seed, events)
            elif script == 'hive':
                frenzy = max(0, int(enemy.get('frenzy') or 0))
                _summon_enemy(
                    state,
                    'wasp',
                    events,
                    move_index=1,
                    wither=4,
                    actor_id=enemy['id'],
                    source_definition_id=enemy['def_id'],
                    shield=20 if frenzy >= 1 else 0,
                    power=10 if frenzy >= 2 else 0,
                )
                events.append({
                    'type': 'enemy_death_trigger',
                    'enemy_id': enemy['id'],
                    'script': 'hive',
                })
            elif script == 'wreckage':
                summon_id = str(enemy.get('death_summon') or '')
                if summon_id:
                    summoned = _summon_enemy(
                        state,
                        summon_id,
                        events,
                        actor_id=enemy['id'],
                        source_definition_id=enemy['def_id'],
                    )
                    if (
                        'brittle' in STORY_ENEMIES[enemy['def_id']].get('traits', ())
                        and str(enemy.get('death_reason') or '') != 'burst'
                    ):
                        summoned['max_health'] = max(1, math.ceil(int(summoned['max_health']) / 2))
                        summoned['health'] = int(summoned['max_health'])
                        summoned['stun'] = max(1, int(summoned.get('stun') or 0))
                    events.append({
                        'type': 'enemy_death_trigger',
                        'enemy_id': enemy['id'],
                        'script': 'wreckage',
                        'summoned_id': summoned['id'],
                    })


def _check_combat_end(state, seed, events):
    combat = state.get('combat')
    if not combat:
        return False
    _resolve_enemy_death_hooks(state, seed, events)
    # 反馈 #111：掩体已经倒下（例如被毒伤带走）时，兜底清掉机械鼠的隐藏。
    _reveal_rats_without_living_cover(state, events)
    if _resolve_player_death(state, events):
        return True
    threats = [
        enemy for enemy in _living_enemies(combat)
        if not (
            STORY_ENEMIES.get(enemy.get('def_id'), {}).get('script')
            == 'brick_pile'
            and bool(enemy.get('cover_enemy'))
        )
    ]
    if not threats:
        _finish_combat(state, seed, events)
        return True
    return False


def _unlock_from_node(state, node_id):
    nodes = _node_lookup(state)
    for target_id in _outgoing_node_ids(state, node_id):
        if target_id in nodes:
            nodes[target_id]['status'] = 'available'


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


def _archive_current_map(state):
    """换幕时归档当前地图（旅程历史显示全段路线用，2026-10-14）。"""
    story_map = state.get('map')
    if not isinstance(story_map, dict) or not story_map.get('floors'):
        return
    state.setdefault('past_maps', []).append({
        'stage': int(state.get('stage') or 1),
        'biome': str(state.get('biome') or ''),
        'map': copy.deepcopy(story_map),
    })


def _enter_stage(state, stage, biome):
    """换幕：先按「旧幕」归档当前地图，再把 state 切到新幕。

    2026-11-10 修复：此前先写 ``state['stage'] = 新幕`` 再归档，归档出来的
    地图全被标成新幕号，旅程历史里第 1 幕显示成第 2 幕、第 2 幕显示成第 3 幕。
    归档必须发生在覆盖 stage/biome 之前。
    """
    _archive_current_map(state)
    state['stage'] = stage
    state['biome'] = biome


def _complete_current_node(state, events, seed=None):
    from story_mode import STORY_STAGES
    _route_log_completed(state)

    nodes = _node_lookup(state)
    node = nodes[state['current_node_id']]
    node['status'] = 'completed'
    for relic_id in state.get('player', {}).get('relics', []):
        relic = STORY_RELICS.get(relic_id) or {}
        amount = max(0, int(relic.get('amount') or 0))
        if relic.get('script') == 'floor_heal':
            _heal_player(state, amount, events, source=relic_id)
        elif relic.get('script') == 'floor_max_health':
            state['player']['max_health'] = int(state['player'].get('max_health') or 1) + amount
            state['player']['health'] = int(state['player'].get('health') or 0) + amount
            events.append({
                'type': 'max_health',
                'amount': amount,
                'source': relic_id,
            })
    for equipment in (state.get('combat') or {}).get('equipment', []):
        equipment.pop('turns_equipped', None)
    state['combat'] = None
    state['reward'] = None
    state.pop('recovery_checkpoint', None)
    state.pop('floor_entry_checkpoint', None)
    state['player']['elixir'] = int(state['player']['max_elixir'])
    events.append({'type': 'node_completed', 'node_id': node['id']})
    if int(node['floor']) >= int(state.get('map', {}).get('floor_count') or 16):
        if state.get('journey_mode') == 'boss_rush':
            current_stage = int(state.get('stage') or 1)
            if current_stage >= len(STORY_STAGES):
                state['phase'] = 'complete'
                state['completed'] = True
                state['room'] = None
                events.append({
                    'type': 'journey_completed',
                    'ending': 'boss_rush',
                    'stage': current_stage,
                })
            else:
                next_stage = current_stage + 1
                stage_cycle = STORY_STAGES[next_stage - 1]
                state['phase'] = 'stage_choice'
                state['room'] = {
                    'type': 'stage_choice',
                    'stage': next_stage,
                    'biomes': list(stage_cycle['biomes']),
                    'boss_rush': True,
                }
        elif int(state.get('stage') or 1) < len(STORY_STAGES):
            next_stage = int(state.get('stage') or 1) + 1
            next_biomes = list(STORY_STAGES[next_stage - 1]['biomes'])
            if len(next_biomes) == 1:
                # 2026-10-24：单群系阶段（二/三层）不再经过中转选择界面，
                # Boss奖励选完直接进入下一层地图。
                _advance_to_stage(state, next_stage, next_biomes[0], False, seed, events)
            else:
                state['phase'] = 'stage_choice'
                state['room'] = {
                    'type': 'stage_choice',
                    'stage': next_stage,
                    'biomes': next_biomes,
                }
        else:
            state['phase'] = 'room'
            state['completed'] = False
            # GS-280：伤害数字在生成房间时就算出来填进文案（结局事件无
            # 中间状态变化，生成与结算时得分一致），不再写"等同于战果"
            ending_damage = _mysterious_person_damage(state)
            state['room'] = _story_event_room(
                'mysterious_person',
                {'zh': '神秘人物', 'en': 'Mysterious Person'},
                {
                    'zh': '你看到了一朵腐化的花花。',
                    'en': 'You see a corrupted flower.',
                },
                {'zh': '神秘人物', 'en': 'Mysterious Person'},
                '!',
                [
                    _event_option(
                        'mysterious_battle',
                        '战斗！',
                        'Fight!',
                        f'你倾尽全力对这朵腐化的花花造成了{ending_damage}点伤害，它依旧屹立不倒，你被杀死了。',
                        f'You deal {ending_damage} damage to the corrupted flower. It remains standing and kills you.',
                    ),
                ],
                ending_event=True,
            )
    else:
        _unlock_from_node(state, node['id'])
        state['phase'] = 'map'
        state['room'] = None


def _complete_blessing_node(state, events, seed):
    nodes = _node_lookup(state)
    node = nodes[state['current_node_id']]
    node['status'] = 'completed'
    state['reward'] = None
    state.pop('recovery_checkpoint', None)
    state.pop('floor_entry_checkpoint', None)
    events.append({'type': 'node_completed', 'node_id': node['id']})
    _unlock_from_node(state, node['id'])
    state['phase'] = 'map'
    state['room'] = None


def _record_blessing(player, blessing_id):
    history = player.get('blessings')
    if not isinstance(history, list):
        previous = str(player.get('blessing') or '')
        history = [previous] if previous else []
        player['blessings'] = history
    history.append(blessing_id)
    player['blessing'] = blessing_id


def _new_blessing_card_reward(state, seed, round_index, round_total):
    return _new_sequential_card_reward(
        state,
        seed,
        'blessing',
        round_index,
        round_total,
        'blessing',
    )


def _new_sequential_card_reward(
    state,
    seed,
    source,
    round_index,
    round_total,
    room_type='event',
):
    reward = _new_reward(
        0,
        _reward_choices(state, seed, room_type),
        None,
        room_type,
    )
    reward.update({
        'source': str(source),
        'round_index': int(round_index),
        'round_total': int(round_total),
    })
    return reward


def _new_boss_rush_elite_reward(state, seed, round_index=1, round_total=2):
    rng = _rng(state, seed, 'boss_rush_elite_gold')
    gold = rng.randint(25, 35)
    if _difficulty(state) in ('hard', 'lunatic'):
        gold = math.floor(gold * 0.75)
    for _, effect in _equipment_effects(state.get('combat') or {}, 'victory_gold'):
        gold += int(effect.get('amount') or 0)
    reward = _new_reward(
        gold,
        _reward_choices(state, seed, 'elite'),
        _random_relic(state, seed),
        'elite',
        _combat_enchantment_book_drop(state, seed, 'elite'),
    )
    reward.update({
        'source': 'boss_rush_boss_elite',
        'round_index': max(1, int(round_index)),
        'round_total': max(1, int(round_total)),
    })
    return reward


def _roll_blessing_options(state, seed, namespace):
    options = [
        blessing_id for blessing_id in STORY_BLESSINGS
        if not (
            blessing_id == 'remove_card'
            and _has_relic(state, 'grab_every_card')
        )
    ]
    _rng(state, seed, f'blessings:{namespace}').shuffle(options)
    return options[:min(3, len(options))]


def _prepare_blessing(state, seed, namespace):
    state['blessing_options'] = _roll_blessing_options(state, seed, namespace)
    state['phase'] = 'blessing'
    state['room'] = None
    state['reward'] = None


def _prepare_easy_relic_choice(state, seed):
    options = list(STORY_EASY_RELIC_IDS)
    _rng(state, seed, 'easy_relic_options').shuffle(options)
    state['easy_relic_options'] = options[:3]
    state['phase'] = 'easy_relic'
    state['room'] = None
    state['reward'] = None


def _activate_boss_rush_map(state, seed, events):
    first = state['map']['floors'][0]['nodes'][0]
    first['status'] = 'available'
    state['current_floor'] = int(first['floor'])
    state['current_node_id'] = first['id']
    state['phase'] = 'map'
    state['room'] = None
    state['reward'] = None


def _prepare_boss_rush_start(state, seed):
    state['reward'] = _new_sequential_card_reward(
        state,
        seed,
        'boss_rush_start_cards',
        1,
        10,
        'combat',
    )
    state['phase'] = 'reward'
    state['room'] = None


def _start_journey(state, payload, seed, events):
    from story_mode import generate_boss_rush_map, generate_story_map

    if state.get('phase') != 'journey_setup':
        _fail('JOURNEY_ALREADY_STARTED', '旅程已经开始')
    room = state.get('room') or {}
    biome = str(payload.get('biome') or '')
    difficulty = str(payload.get('difficulty') or '')
    journey_mode = str(payload.get('mode') or 'standard')
    if not biome:
        biomes = list(room.get('biomes') or [])
        if not biomes:
            _fail('INVALID_BIOME', '当前没有可用的起始区域')
        biome = _rng(state, seed, 'start_journey_biome').choice(biomes)
    if biome not in room.get('biomes', []):
        _fail('INVALID_BIOME', '无法选择该区域')
    if difficulty not in room.get('difficulties', []):
        _fail('INVALID_DIFFICULTY', '无法选择该难度')
    if journey_mode not in room.get('modes', ['standard']):
        _fail('INVALID_JOURNEY_MODE', '无法选择该旅程模式')
    state['stage'] = 1
    state['biome'] = biome
    state['difficulty'] = difficulty
    state['journey_mode'] = journey_mode
    state['normal_battles'] = 0
    state['stage_normal_battles'] = 0
    state['map'] = (
        generate_boss_rush_map(seed, 1, biome, difficulty)
        if journey_mode == 'boss_rush'
        else generate_story_map(seed, 1, biome, difficulty)
    )
    _prepare_boss_node_encounters(state, seed)
    first = state['map']['floors'][0]['nodes'][0]
    state['current_floor'] = int(first['floor'])
    state['current_node_id'] = first['id']
    if difficulty in ('hard', 'lunatic') and not any(
        card.get('def_id') == 'corruption'
        for card in state['player'].get('deck', [])
    ):
        _gain_deck_card(state, 'corruption', events, source='difficulty')
    if journey_mode == 'boss_rush':
        # Boss Rush 从零构筑：只保留角色初始卡组里的「特色卡」（非基本/玫瑰），
        # 卡组其余部分由 10 轮选牌重建。普通的花花=护身符（原行为不变）；
        # 2026-10-14 修复：此前所有角色一律被换成护身符——轨道使的轨道玻璃/
        # 更快、魔法师的专属卡等全部丢失。
        signature = [
            card for card in state['player'].get('deck', [])
            if card.get('def_id') not in ('basic', 'rose')
        ]
        if not signature:
            signature = [_new_card(state, 'amulet')]
        state['player']['deck'] = signature
        first['status'] = 'locked'
    if difficulty == 'easy':
        _prepare_easy_relic_choice(state, seed)
    elif journey_mode == 'boss_rush':
        _prepare_boss_rush_start(state, seed)
    else:
        _prepare_blessing(state, seed, 'stage:1')
    events.append({
        'type': 'journey_started',
        'stage': 1,
        'biome': biome,
        'difficulty': difficulty,
        'mode': journey_mode,
    })


def _choose_easy_relic(state, payload, seed, events):
    if state.get('phase') != 'easy_relic':
        _fail('NO_EASY_RELIC_CHOICE', '当前不在简单难度天赋选择阶段')
    relic_id = str(payload.get('relic_id') or '')
    offered = state.get('easy_relic_options')
    if relic_id not in STORY_EASY_RELIC_IDS or relic_id not in (offered or []):
        _fail('EASY_RELIC_NOT_OFFERED', '该天赋不在本次选项中')
    _gain_relic(state, relic_id, seed, events)
    state.pop('easy_relic_options', None)
    if state.get('journey_mode') == 'boss_rush':
        _prepare_boss_rush_start(state, seed)
    else:
        _prepare_blessing(state, seed, 'stage:1')
    events.append({'type': 'easy_relic_chosen', 'relic_id': relic_id})


def _choose_blessing(state, payload, seed, events):
    if state.get('phase') != 'blessing':
        _fail('NO_BLESSING_CHOICE', '当前不在赐福选择阶段')
    blessing_id = str(payload.get('blessing_id') or '')
    blessing = STORY_BLESSINGS.get(blessing_id)
    if not blessing:
        _fail('INVALID_BLESSING', '不存在该赐福')
    offered = state.get('blessing_options')
    if isinstance(offered, list) and offered and blessing_id not in offered:
        _fail('BLESSING_NOT_OFFERED', '该赐福不在本次选项中')
    player = state['player']
    script = str(blessing.get('script') or '')
    amount = max(0, int(blessing.get('amount') or 0))

    if script in ('transform_card', 'remove_card'):
        card = _deck_card(player, payload)
        if script == 'remove_card':
            if _has_relic(state, 'grab_every_card'):
                _fail('CARD_REMOVAL_DISABLED', '见牌就抓使你无法删除牌')
            _ensure_card_removable(card)
            player['deck'].remove(card)
            events.append({
                'type': 'card_removed',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'source': 'blessing',
            })
        else:
            if _card_has_tag(card, 'eternal'):
                _fail('ETERNAL_CARD_LOCKED', '永恒牌无法变化')
            character_id = str(player.get('character_id') or 'common_flower')
            pool = [
                card_id
                for card_id in story_reward_card_ids(character_id)
                if card_id != card.get('def_id')
            ]
            if not pool:
                _fail('NO_TRANSFORM_CARD', '当前没有可变化为的牌')
            previous_def_id = card['def_id']
            previous_upgraded = bool(card.get('upgraded'))
            new_def_id = _rng(state, seed, 'blessing_transform').choice(pool)
            card['def_id'] = new_def_id
            card['upgraded'] = bool(
                _has_relic(state, 'easy_study')
                and STORY_CARDS[new_def_id].get('upgrade')
            )
            card.pop('modifiers', None)
            events.append({
                'type': 'card_transformed',
                'card_instance_id': card['instance_id'],
                'from_def_id': previous_def_id,
                'from_upgraded': previous_upgraded,
                'to_def_id': card['def_id'],
                'to_upgraded': bool(card.get('upgraded')),
                'source': 'blessing',
            })
    elif script == 'gain_max_health':
        player['max_health'] = int(player.get('max_health') or 0) + amount
        player['health'] = int(player.get('health') or 0) + amount
    elif script == 'gain_random_ultra_card':
        character_id = str(player.get('character_id') or 'common_flower')
        pool = [
            card_id
            for card_id in story_reward_card_ids(character_id)
            if STORY_CARDS[card_id].get('rarity') == 'ultra'
        ]
        if not pool:
            _fail('NO_ULTRA_CARD', '当前没有可获得的究级牌')
        card_id = _rng(state, seed, 'blessing_ultra_card').choice(pool)
        _gain_deck_card(state, card_id, events, source='blessing')
    elif script == 'gain_gold':
        player['gold'] = int(player.get('gold') or 0) + amount
    elif script == 'gain_relic_and_fatigue':
        _gain_relic(state, _random_relic(state, seed), seed, events)
        _gain_deck_card(state, 'fatigued', events, source='blessing')
    elif script == 'card_rewards':
        _record_blessing(player, blessing_id)
        state['reward'] = _new_blessing_card_reward(state, seed, 1, amount)
        state['phase'] = 'reward'
        events.append({'type': 'blessing_chosen', 'blessing_id': blessing_id})
        return
    elif script == 'wealth_and_basics':
        player['gold'] = int(player.get('gold') or 0) + amount
        _gain_deck_card(state, 'basic', events, source='blessing')
        _gain_deck_card(state, 'rose', events, source='blessing')
    else:
        _fail('INVALID_BLESSING_SCRIPT', '该赐福尚未实现')

    _record_blessing(player, blessing_id)
    state.pop('blessing_options', None)
    _complete_blessing_node(state, events, seed)
    events.append({'type': 'blessing_chosen', 'blessing_id': blessing_id})


def _shop_price(state, base, rng, neutral=False):
    value = int(round(base * rng.uniform(0.9, 1.1)))
    if neutral:
        value = math.ceil(value * 1.2)
    if _difficulty(state) in ('hard', 'lunatic'):
        value = math.ceil(value * 1.1)
    value = _stacked_percentage_reduction(
        value,
        STORY_RELICS['bargaining']['amount'],
        _relic_count(state, 'bargaining'),
    )
    return max(1, value)


def _make_shop(state, seed):
    rng = _rng(state, seed, 'shop')
    cards = []
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    primary_owner = 'primary' if character_id == 'common_flower' else character_id
    slots = (
        ('common', primary_owner, 2, 50),
        ('rare', primary_owner, 2, 75),
        ('ultra', primary_owner, 1, 150),
        ('rare', 'neutral', 1, 75),
        ('ultra', 'neutral', 1, 150),
    )
    for rarity, owner, count, base in slots:
        pool = [
            card_id for card_id in story_shop_card_ids(character_id)
            if STORY_CARDS[card_id]['rarity'] == rarity and STORY_CARDS[card_id]['owner'] == owner
            and not (
                _has_relic(state, 'coward_defense')
                and STORY_CARDS[card_id].get('type') == 'bloom'
            )
        ]
        rng.shuffle(pool)
        for card_id in pool[:count]:
            cards.append({
                'id': f'shop-card-{len(cards)}',
                'card_id': card_id,
                'price': _shop_price(state, base, rng, neutral=owner == 'neutral'),
                'rarity': rarity,
                'owner': owner,
                'base_price': base,
                'sold': False,
            })
    relics = []
    for rarity, base in (('common', 175), ('rare', 225), ('ultra', 275)):
        pool = _natural_relic_pool(state, rarity=rarity, for_shop=True)
        if pool:
            relics.append({
                'id': f'shop-relic-{len(relics)}',
                'relic_id': rng.choice(pool),
                'price': _shop_price(state, base, rng),
                'rarity': rarity,
                'base_price': base,
                'sold': False,
            })
    if not relics and not _natural_relic_pool(state, for_shop=True):
        relics.append({
            'id': 'shop-relic-0',
            'relic_id': 'consolation',
            'price': _shop_price(state, 175, rng),
            'rarity': 'special',
            'base_price': 175,
            'sold': False,
        })
    enchantment_books = []
    for rarity, base in (('common', 45), ('rare', 70), ('ultra', 130)):
        book_id = _random_enchantment_book(
            state,
            seed,
            f'shop_enchantment_book:{rarity}',
            rarity,
        )
        if book_id:
            enchantment_books.append({
                'id': f'shop-enchantment-book-{rarity}',
                'book_id': book_id,
                'price': _shop_price(state, base, rng),
                'rarity': rarity,
                'base_price': base,
                'sold': False,
            })
    options = [
        'buy_card', 'buy_relic', 'buy_enchantment_book',
        'upgrade_card', 'leave',
    ]
    if not _has_relic(state, 'grab_every_card'):
        options.insert(2, 'remove_card')
    if _has_relic(state, 'shop_refresh'):
        options.insert(0, 'refresh')
    return {
        'type': 'shop',
        'options': options,
        'cards': cards,
        'relics': relics,
        'enchantment_books': enchantment_books,
        'remove_price': max(1, _stacked_percentage_reduction(
            75 + 25 * int(state.get('shop_removals') or 0),
            STORY_RELICS['bargaining']['amount'],
            _relic_count(state, 'bargaining'),
        )),
        'upgrade_price': max(1, _stacked_percentage_reduction(
            50 + 25 * int(state.get('shop_upgrades') or 0),
            STORY_RELICS['bargaining']['amount'],
            _relic_count(state, 'bargaining'),
        )),
        'service_used': False,
        'refresh_price': 25 if _has_relic(state, 'shop_refresh') else None,
    }


def _event_option(
    option_id,
    zh,
    en,
    description_zh='',
    description_en='',
    *,
    requires_confirmation=False,
    selection=None,
    cost_gold=0,
    candidate_ids=None,
):
    option = {
        'id': option_id,
        'label': {'zh': zh, 'en': en},
        'description': {
            'zh': description_zh,
            'en': description_en or description_zh,
        },
    }
    if requires_confirmation:
        option['requires_confirmation'] = True
    if selection:
        option['selection'] = str(selection)
    if int(cost_gold or 0) > 0:
        option['cost_gold'] = int(cost_gold)
    if candidate_ids is not None:
        option['candidate_ids'] = [str(item) for item in candidate_ids]
    return option


def _story_event_room(
    event_id,
    title,
    body,
    speaker,
    scene_mark,
    choices,
    **extra,
):
    choices = list(choices or [])
    room = {
        'type': 'event',
        'event_id': event_id,
        'title': title,
        'description': body,
        'scene': {
            'id': event_id,
            'kind': 'symbol',
            'mark': scene_mark,
        },
        'speaker': speaker,
        'body': body,
        'stage_id': 'intro',
        'history': [],
        'choices': choices,
        # Kept during the transition so older clients and saved runs continue
        # to understand the same event room.
        'options': choices,
    }
    room.update(extra)
    return room


def _record_event_progress(room, choice_id, result, stage_id=None):
    history = room.setdefault('history', [])
    history.append({
        'stage_id': str(room.get('stage_id') or 'intro'),
        'choice_id': str(choice_id or ''),
        'result': copy.deepcopy(result),
    })
    if len(history) > 12:
        del history[:-12]
    if stage_id:
        room['stage_id'] = str(stage_id)
    room['last_result'] = copy.deepcopy(result)
    room['body'] = copy.deepcopy(result)


def _choose_story_event_id(state, seed, event_ids):
    event_ids = list(dict.fromkeys(str(item) for item in event_ids if item))
    if not event_ids:
        _fail('EMPTY_EVENT_POOL', '当前没有可用事件')
    history = state.setdefault('encounter_history', {})
    seen = {
        str(item) for item in history.get('event', [])
        if str(item)
    }
    available = [event_id for event_id in event_ids if event_id not in seen]
    if not available:
        seen.difference_update(
            event_id for event_id in event_ids
            if str(event_id) != 'bank'
        )
        available = list(event_ids)
        if 'bank' in seen:
            available = [event_id for event_id in available if event_id != 'bank']
        if not available:
            _fail('EMPTY_EVENT_POOL', '当前没有可用事件')
    event_id = _rng(state, seed, 'story_event').choice(available)
    seen.add(event_id)
    history['event'] = sorted(seen)
    return event_id


def _new_event_eligible(state, event_id):
    definition = events12.STORY_EVENTS_12.get(str(event_id))
    if not definition:
        return False
    stage = int(state.get('stage') or 1)
    stage_range = definition.get('stage')
    if stage_range and not (int(stage_range[0]) <= stage <= int(stage_range[1])):
        return False
    if definition.get('requires_gold') is not None and int(state.get('player', {}).get('gold') or 0) < int(definition['requires_gold']):
        if not (
            event_id == 'bank'
            and int(state.get('event_bank') or 0) > 0
        ):
            return False
    health_requirement = definition.get('requires_health_gt')
    if (
        health_requirement is not None
        and int(state.get('player', {}).get('health') or 0)
        <= int(health_requirement)
    ):
        return False
    if definition.get('requires_books') is not None and len(state.get('player', {}).get('enchantment_books') or []) < int(definition['requires_books']):
        return False
    if definition.get('requires_upgraded') is not None:
        upgraded = sum(
            1 for card in state.get('player', {}).get('deck', [])
            if bool(card.get('upgraded')) or int(card.get('upgrade_level') or 0) > 0
        )
        if upgraded < int(definition['requires_upgraded']):
            return False
    return True


def _new_event_room(event_id):
    definition = events12.STORY_EVENTS_12[str(event_id)]
    choices = []
    for option in definition.get('options') or ():
        choice = {
            'id': str(option.get('id') or ''),
            'label': copy.deepcopy(option.get('label') or {}),
        }
        if option.get('description'):
            choice['description'] = copy.deepcopy(option.get('description') or {})
        if option.get('needs_confirmation'):
            choice['requires_confirmation'] = True
        if option.get('selection'):
            choice['selection'] = str(option['selection'])
        choices.append(choice)
    title = copy.deepcopy(definition['title'])
    body = copy.deepcopy(definition.get('body') or definition['title'])
    speaker = copy.deepcopy(definition.get('speaker') or definition['title'])
    return _story_event_room(
        event_id,
        title,
        body,
        speaker,
        str(definition.get('scene_mark') or '?'),
        choices,
    )


def _make_story_event(state, seed):
    event_ids = [
        'mystery_lottery',
        'occultist',
        'ant_tools',
        'auction',
        'hive_visit',
        'adventure_master',
        'dandelion_seed_event',
        'farm',
    ]
    deck = list(state.get('player', {}).get('deck', []))
    if deck and int(state.get('player', {}).get('gold') or 0) >= 50:
        event_ids.append('card_trader')
    if str(state.get('biome') or '') == 'garden':
        event_ids.append('creature_struggle')
    for new_event_id in events12.STORY_EVENTS_12:
        if _new_event_eligible(state, new_event_id):
            event_ids.append(new_event_id)
    event_ids.extend(
        event_id
        for event_id, definition in STORY_EVENTS.items()
        if 'solo' in tuple(definition.get('modes') or ())
        and str(state.get('biome') or '') in tuple(definition.get('biomes') or ())
    )
    event_id = _choose_story_event_id(state, seed, event_ids)
    if event_id in events12.STORY_EVENTS_12:
        room = _new_event_room(event_id)
        if event_id == 'bank':
            deposit = max(0, int(state.get('event_bank') or 0))
            room['body'] = {
                'zh': f'你遇到一座银行。客户，你目前的存款是{deposit}G。',
                'en': f'You find a bank. Valued customer, your current deposit is {deposit} G.',
            }
            room['description'] = copy.deepcopy(room['body'])
        return room
    if event_id in STORY_EVENTS:
        definition = STORY_EVENTS[event_id]
        choices = []
        for option in definition.get('options') or ():
            choice = {
                'id': str(option.get('id') or ''),
                'label': copy.deepcopy(option.get('label') or {}),
                'description': copy.deepcopy(option.get('description') or {}),
            }
            if option.get('requires_confirmation'):
                choice['requires_confirmation'] = True
            choices.append(choice)
        return _story_event_room(
            event_id,
            copy.deepcopy(definition['title']),
            copy.deepcopy(definition['description']),
            copy.deepcopy(definition['speaker']),
            str(definition.get('portrait') or '?'),
            choices,
        )
    if event_id == 'creature_struggle':
        return _story_event_room(
            event_id,
            {'zh': '生物争斗', 'en': 'Creature Struggle'},
            {
                'zh': '你发现了一只蜘蛛和蜘蛛尤巴在争斗。选择帮助一方、同时迎战，或假装无事发生。',
                'en': 'You find a Spider and Yoba Spider fighting. Help one side, take on both, or walk past.',
            },
            {'zh': '争斗中的生物', 'en': 'Fighting Creatures'},
            '!',
            [
                _event_option('fight_help_spider', '帮助蜘蛛', 'Help the Spider', '与半血蜘蛛尤巴战斗，胜利后随机升级2张牌并获得1张[[card:startled]]。'),
                _event_option('fight_help_yoba', '帮助蜘蛛尤巴', 'Help Yoba Spider', '与两只蜘蛛战斗，胜利后学习[[talent:support]]并获得1张[[card:injury]]与1张[[card:fatigued]]。'),
                _event_option('fight_both', '这样才对', 'Fight Both', '同时挑战蜘蛛与满血蜘蛛尤巴，胜利后获得更好的奖励。'),
                _event_option(
                    'fight_leave',
                    '假装无事发生',
                    'Walk Past',
                    '获得1张[[card:unrelenting]]。',
                    'Gain 1 [[card:unrelenting]].',
                    requires_confirmation=True,
                ),
            ],
        )
    if event_id == 'mystery_lottery':
        return _story_event_room(
            event_id,
            {'zh': '神秘抽奖机', 'en': 'Mysterious Lottery'},
            {
                'zh': '你看到一台结构精巧的抽奖机，上面写着“50G一次”。',
                'en': 'A finely built lottery machine reads “50 G per try.”',
            },
            {'zh': '神秘抽奖机', 'en': 'Mysterious Lottery Machine'},
            '?',
            [
                _event_option(
                    'lottery_inspect',
                    '观察机器构造',
                    'Inspect the Machine',
                    '升级自己1张牌。',
                    'Upgrade one of your cards.',
                    selection='upgrade',
                ),
                _event_option(
                    'lottery_draw',
                    '花费50G抽奖',
                    'Pay 50 G',
                    '最多尝试4次。',
                    requires_confirmation=True,
                ),
                _event_option('leave', '离开', 'Leave'),
            ],
            attempts=0,
        )
    if event_id == 'occultist':
        return _story_event_room(
            event_id,
            {'zh': '邪术师', 'en': 'Occultist'},
            {
                'zh': '你遇见了一个奇怪的花花，它似乎掌控了某种黑暗的力量。',
                'en': 'You meet a strange flower that seems to command a dark power.',
            },
            {'zh': '邪术师', 'en': 'Occultist'},
            '*',
            [
                _event_option(
                    'occult_life',
                    '祈求更多生命',
                    'Ask for More Life',
                    '获得[[talent:world_tree_leaf]]，失去30%最大生命值。',
                    'Gain [[talent:world_tree_leaf]] and lose 30% of your maximum H.',
                    requires_confirmation=True,
                ),
                _event_option(
                    'occult_power',
                    '祈求更大力量',
                    'Ask for More Power',
                    '获得[[card:mark]]，并将1张[[card:startled]]加入牌组。',
                    'Gain [[card:mark]] and add 1 [[card:startled]] to your deck.',
                    requires_confirmation=True,
                ),
                _event_option(
                    'occult_flee',
                    '被吓到并逃跑',
                    'Flee',
                    '受到8D。',
                    'Take 8 D.',
                    requires_confirmation=True,
                ),
            ],
        )
    if event_id == 'auction':
        choices = [
            _event_option(
                'auction_honey',
                '竞拍蜂蜜',
                'Bid on Honey',
                '花费10G，升级1张牌。',
                'Pay 10 G to upgrade a card.',
                selection='upgrade',
                cost_gold=10,
            ),
            _event_option(
                'auction_liquid',
                '竞拍黑色液体',
                'Bid on Black Liquid',
                '花费50G，删除1张牌。',
                'Pay 50 G to remove a card.',
                selection='remove',
                cost_gold=50,
            ),
            _event_option(
                'auction_steal',
                '趁乱抢劫',
                'Steal Amid the Chaos',
                '失去14H，获得109G。',
                'Lose 14 H and gain 109 G.',
                requires_confirmation=True,
            ),
        ]
        if _has_relic(state, 'grab_every_card'):
            choices = [choice for choice in choices if choice['id'] != 'auction_liquid']
        return _story_event_room(
            event_id,
            {'zh': '拍卖会', 'en': 'Auction'},
            {
                'zh': '一场临时拍卖正在热闹地进行。',
                'en': 'A lively impromptu auction is underway.',
            },
            {'zh': '拍卖师', 'en': 'Auctioneer'},
            'G',
            choices,
        )
    if event_id == 'hive_visit':
        return _story_event_room(
            event_id,
            {'zh': '蜂巢', 'en': 'Hive'},
            {
                'zh': '甜蜜的香气从蜂巢深处飘来。',
                'en': 'A sweet scent drifts from deep inside the hive.',
            },
            {'zh': '蜂巢', 'en': 'Hive'},
            '*',
            [
                _event_option(
                    'hive_honey',
                    '饮用蜂蜜',
                    'Drink Honey',
                    '升级1张牌。',
                    'Upgrade a card.',
                    selection='upgrade',
                ),
                _event_option('hive_pollen', '吃下花粉', 'Eat Pollen', '回复40%最大H。', 'Recover 40% of maximum H.'),
                _event_option(
                    'hive_explore',
                    '深入探险',
                    'Explore Deeper',
                    '获得1张[[card:fatigued]]和164G。',
                    'Gain 1 [[card:fatigued]] and 164 G.',
                    requires_confirmation=True,
                ),
            ],
        )
    if event_id == 'adventure_master':
        return _story_event_room(
            event_id,
            {'zh': '冒险大师', 'en': 'Adventure Master'},
            {
                'zh': '一位经验丰富的冒险者愿意指导你。',
                'en': 'An experienced adventurer offers to guide you.',
            },
            {'zh': '冒险大师', 'en': 'Adventure Master'},
            '+',
            [
                _event_option('adventure_learn', '学习技艺', 'Learn Techniques', '依次获得2次卡牌奖励。', 'Receive two card rewards in sequence.'),
                _event_option('adventure_refine', '精进技艺', 'Refine Techniques', '随机升级2张牌。', 'Upgrade two random cards.'),
                _event_option('adventure_rest', '休息', 'Rest', '回复50%最大H。', 'Recover 50% of maximum H.'),
            ],
        )
    if event_id == 'dandelion_seed_event':
        return _story_event_room(
            event_id,
            {'zh': '蒲公英种子', 'en': 'Dandelion Seed'},
            {
                'zh': '一颗蒲公英种子落在你的面前。',
                'en': 'A dandelion seed settles before you.',
            },
            {'zh': '蒲公英种子', 'en': 'Dandelion Seed'},
            '*',
            [
                _event_option('dandelion_eat', '吃下', 'Eat It', '随机升级1张牌。', 'Upgrade a random card.'),
                _event_option(
                    'dandelion_take',
                    '带走',
                    'Take It',
                    '获得1张[[card:dandelion_seed]]。',
                    'Gain 1 [[card:dandelion_seed]].',
                ),
            ],
        )
    if event_id == 'farm':
        return _story_event_room(
            event_id,
            {'zh': '废弃农场', 'en': 'Abandoned Farm'},
            {
                'zh': '荒废的田地让你想起过去，也可能藏着有用之物。',
                'en': 'The abandoned fields stir old memories and may hide something useful.',
            },
            {'zh': '废弃农场', 'en': 'Abandoned Farm'},
            '+',
            [
                _event_option(
                    'farm_reminisce',
                    '回忆',
                    'Reminisce',
                    '获得1张[[card:fatigued]]和1项随机天赋。',
                    'Gain 1 [[card:fatigued]] and a random talent.',
                    requires_confirmation=True,
                ),
                _event_option('farm_search', '搜刮', 'Search', '获得53G。', 'Gain 53 G.'),
            ],
        )
    if event_id == 'card_trader':
        candidates = [
            card for card in state['player'].get('deck', [])
            if not _card_has_tag(card, 'eternal')
        ]
        _rng(state, seed, 'card_trader_candidates').shuffle(candidates)
        candidate_ids = [card['instance_id'] for card in candidates[:3]]
        choices = []
        if candidate_ids:
            choices.append(_event_option(
                'trade_card',
                '交换卡牌',
                'Trade a Card',
                '从展示的牌中选择1张，随机变化为另一张牌；基础牌需支付50G。',
                'Choose one offered card and transform it into another random card. Primary cards cost 50 G.',
                selection='trade',
                candidate_ids=candidate_ids,
            ))
        return _story_event_room(
            event_id,
            {'zh': '卡牌交换商', 'en': 'Card Trader'},
            {
                'zh': '商人从你的牌组中挑出了3张牌。选择其中1张，将其随机交换为另一张牌；基础牌需支付50G加工费。',
                'en': 'The trader selected 3 cards from your deck. Choose 1 to exchange for another random card. Primary cards cost a 50 G processing fee.',
            },
            {'zh': '卡牌交换商', 'en': 'Card Trader'},
            '?',
            choices,
            trade_candidates=candidate_ids,
        )
    return _story_event_room(
        'ant_tools',
        {'zh': '应对蚂蚁的方法', 'en': 'Handling Ants'},
        {
            'zh': '一位花花正在推销应对蚂蚁的工具。',
            'en': 'A flower is selling tools for dealing with ants.',
        },
        {'zh': '工具商', 'en': 'Tool Merchant'},
        '+',
        [
            _event_option(
                'event_buy',
                '花费35G升级随机卡牌',
                'Pay 35 G to Upgrade',
                requires_confirmation=True,
            ),
            _event_option(
                'event_help',
                '帮忙推销',
                'Help Sell',
                '获得80G与1张[[card:unrelenting]]。',
                'Gain 80 G and 1 [[card:unrelenting]].',
                requires_confirmation=True,
            ),
            _event_option('leave', '离开', 'Leave'),
        ],
    )


def _enter_event_node(state, node, seed, events):
    streak = max(0, int(state.get('event_miss_streak') or 0))
    multiplier = min(5, streak + 1)
    roll = _rng(state, seed, 'event_room_type').random()
    conversions = [
        ('combat', 0.10 * multiplier),
        ('shop', 0.05 * multiplier),
        ('chest', 0.02 * multiplier),
    ]
    cursor = 0.0
    converted = None
    for room_type, probability in conversions:
        cursor += probability
        if roll < cursor:
            converted = room_type
            break
    if converted in ('combat', 'elite'):
        state['event_miss_streak'] = 0
        if _has_relic(state, 'blessing_rest'):
            options = ['heal', 'upgrade', 'leave']
            if _has_relic(state, 'greedy'):
                options.append('gold')
            if _has_relic(state, 'training'):
                options.append('train')
            state['room'] = {'type': 'rest', 'options': options}
            state['phase'] = 'room'
            events.append({
                'type': 'room_entered',
                'room_type': 'rest',
                'source': 'blessing_rest',
            })
            return
        if converted == 'elite' and _has_relic(state, 'avoid_elite'):
            encounter = _encounter_specs(
                state,
                'combat',
                seed,
                category_override='hard',
            )
            _start_combat(
                state,
                {'type': 'combat'},
                seed,
                events,
                encounter_override=encounter,
            )
            state['combat']['reward_room_type'] = 'avoid_elite'
        else:
            _start_combat(state, {'type': converted}, seed, events)
            state['combat']['reward_room_type'] = converted
        events.append({'type': 'event_converted', 'room_type': converted})
        return
    if converted == 'shop':
        state['event_miss_streak'] = 0
        if _has_relic(state, 'frugal'):
            events.append({'type': 'room_skipped', 'room_type': 'shop', 'source': 'frugal'})
            _complete_current_node(state, events, seed)
            return
        state['room'] = _make_shop(state, seed)
    elif converted == 'chest':
        state['event_miss_streak'] = 0
        state['room'] = _new_chest_room(state, seed, 'event_chest')
    else:
        state['event_miss_streak'] = streak + 1
        state['room'] = _make_story_event(state, seed)
    state['phase'] = 'room'
    events.append({
        'type': 'room_entered',
        'room_type': state['room']['type'],
        'source': 'event',
    })


def _enter_node(state, payload, seed, events):
    if state.get('phase') != 'map':
        _fail('NOT_ON_MAP', '当前不能选择路线')
    node_id = str(payload.get('node_id') or '')
    nodes = _node_lookup(state)
    node = nodes.get(node_id)
    if not node or node.get('status') != 'available':
        _fail('NODE_NOT_AVAILABLE', '该房间目前不可到达')
    for item in nodes.values():
        if item.get('status') == 'available':
            item['status'] = 'locked'
    node['status'] = 'current'
    state['current_node_id'] = node_id
    state['current_floor'] = int(node['floor'])
    if node['type'] == 'blessing':
        _prepare_blessing(state, seed, f'boss_rush:{state.get("stage", 1)}')
        events.append({'type': 'room_entered', 'room_type': 'blessing'})
        return
    if node['type'] == 'elite' and _has_relic(state, 'avoid_elite'):
        encounter = _encounter_specs(
            state,
            'combat',
            seed,
            category_override='hard',
        )
        _start_combat(
            state,
            {'type': 'combat'},
            seed,
            events,
            encounter_override=encounter,
        )
        state['combat']['reward_room_type'] = 'avoid_elite'
        events.append({'type': 'elite_avoided', 'node_id': node_id})
        return
    if node['type'] in ('combat', 'elite', 'boss'):
        _start_combat(
            state,
            node,
            seed,
            events,
            encounter_override=(
                copy.deepcopy(node.get('encounter_specs'))
                if node['type'] == 'boss'
                and isinstance(node.get('encounter_specs'), list)
                and node.get('encounter_specs')
                else None
            ),
        )
        return
    if node['type'] == 'event':
        _enter_event_node(state, node, seed, events)
        return
    if node['type'] == 'rest':
        options = ['heal', 'upgrade', 'leave']
        if _has_relic(state, 'greedy'):
            options.append('gold')
        if _has_relic(state, 'training'):
            options.append('train')
        if (
            not _has_relic(state, 'dandelion_blessing')
            and any(card.get('def_id') == 'dandelion_seed' for card in state['player']['deck'])
        ):
            options.append('plant_dandelion')
        room = {'type': 'rest', 'options': options}
    elif node['type'] == 'chest':
        room = _new_chest_room(state, seed, 'chest')
    elif node['type'] == 'shop':
        if _has_relic(state, 'frugal'):
            events.append({'type': 'room_skipped', 'room_type': 'shop', 'source': 'frugal'})
            _complete_current_node(state, events, seed)
            return
        room = _make_shop(state, seed)
    else:
        room = _make_story_event(state, seed)
    state['room'] = room
    state['phase'] = 'room'
    events.append({'type': 'room_entered', 'room_type': node['type']})


def _advance_to_stage(state, stage, biome, boss_rush, seed, events):
    """阶段推进的共用结算体（治疗→换图→进入地图相位）。

    2026-10-24：一二层Boss打完且奖励选完后，单群系阶段（二三层各只有一个
    群系）不再经过 stage_choice 中转界面，直接调用本助手进入下一层地图。
    """
    from story_mode import generate_boss_rush_map, generate_story_map

    player = state['player']
    if _difficulty(state) in ('hard', 'lunatic'):
        target_health = math.ceil(int(player.get('max_health') or 1) * 0.8)
        _heal_player(
            state,
            max(0, target_health - int(player.get('health') or 0)),
            events,
            source='stage_transition',
        )
    else:
        _heal_player(
            state,
            int(player.get('max_health') or 1),
            events,
            source='stage_transition',
        )
    _enter_stage(state, stage, biome)
    state['stage_normal_battles'] = 0
    if boss_rush:
        state['map'] = generate_boss_rush_map(
            seed,
            stage,
            biome,
            _difficulty(state),
        )
        _prepare_boss_node_encounters(state, seed)
        _activate_boss_rush_map(state, seed, events)
    else:
        state['map'] = generate_story_map(seed, stage, biome, _difficulty(state))
        _prepare_boss_node_encounters(state, seed)
        first_floor = state['map']['floors'][0]
        first = first_floor['nodes'][0]
        state['current_floor'] = 1
        state['current_node_id'] = first['id']
        if stage == 1:
            _prepare_blessing(state, seed, f'stage:{stage}')
        else:
            # GS-276：后续阶段不再赐福，首层 5 房全部开放任选其一进入
            for node in first_floor['nodes']:
                node['status'] = 'available'
            state['phase'] = 'map'
            state['room'] = None
    events.append({
        'type': 'stage_started',
        'stage': stage,
        'biome': biome,
        'mode': 'boss_rush' if boss_rush else 'standard',
    })


def _resolve_stage_choice(state, payload, seed, events):
    room = state.get('room') or {}
    if state.get('phase') != 'stage_choice':
        _fail('INVALID_STAGE_CHOICE', '无法选择该区域')
    biome = str(payload.get('biome') or '')
    if not biome:
        biomes = list(room.get('biomes') or [])
        if not biomes:
            _fail('INVALID_STAGE_CHOICE', '当前没有可用的区域')
        biome = _rng(state, seed, 'stage_choice_biome').choice(biomes)
    if biome not in room.get('biomes', []):
        _fail('INVALID_STAGE_CHOICE', '无法选择该区域')
    boss_rush = bool(
        room.get('boss_rush')
        or state.get('journey_mode') == 'boss_rush'
    )
    _advance_to_stage(state, int(room['stage']), biome, boss_rush, seed, events)


def _restock_shop_item(state, item, seed, events, item_type):
    if not _has_relic(state, 'circulation'):
        return
    rng = _rng(state, seed, f'shop_restock:{item_type}')
    if item_type == 'card':
        rarity = item.get('rarity')
        owner = item.get('owner')
        character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
        pool = [
            card_id for card_id in story_shop_card_ids(character_id)
            if STORY_CARDS[card_id]['rarity'] == rarity
            and STORY_CARDS[card_id]['owner'] == owner
            and not (
                _has_relic(state, 'coward_defense')
                and STORY_CARDS[card_id].get('type') == 'bloom'
            )
        ]
        if not pool:
            return
        item['card_id'] = rng.choice(pool)
        item['price'] = _shop_price(
            state,
            int(item.get('base_price') or 50),
            rng,
            neutral=owner == 'neutral',
        )
    else:
        rarity = item.get('rarity')
        pool = _natural_relic_pool(state, rarity=rarity, for_shop=True)
        if not pool:
            if _natural_relic_pool(state, for_shop=True):
                return
            item['relic_id'] = 'consolation'
            item['rarity'] = 'special'
        else:
            item['relic_id'] = rng.choice(pool)
        item['price'] = _shop_price(
            state,
            int(item.get('base_price') or 175),
            rng,
        )
    item['sold'] = False
    events.append({
        'type': 'shop_restocked',
        'item_id': item['id'],
        'item_type': item_type,
    })


def _apply_new_bargaining_stack_to_shop(room):
    discount = STORY_RELICS['bargaining']['amount']
    for collection in ('cards', 'relics', 'enchantment_books'):
        for item in room.get(collection) or []:
            if item.get('sold'):
                continue
            item['price'] = max(1, _stacked_percentage_reduction(
                item.get('price'),
                discount,
                1,
            ))
    if not room.get('service_used'):
        for price_key in ('remove_price', 'upgrade_price'):
            room[price_key] = max(1, _stacked_percentage_reduction(
                room.get(price_key),
                discount,
                1,
            ))


def _upgrade_cards(state, cards, seed, events, namespace, apply_fast_learning=True):
    upgraded = []
    seen = set()
    for card in cards:
        instance_id = str(card.get('instance_id') or '')
        if (
            not instance_id
            or instance_id in seen
            or not _card_is_upgradable(card)
        ):
            continue
        seen.add(instance_id)
        upgrade = STORY_CARDS[card['def_id']].get('upgrade') or {}
        _infinite = bool(upgrade.get('infinite') or upgrade.get('infinite_formula'))
        if _infinite:
            card['upgrade_level'] = max(
                int(card.get('upgrade_level') or 0),
                1 if card.get('upgraded') else 0,
            ) + 1
        card['upgraded'] = True
        upgraded.append(card)
        event = {
            'type': 'card_upgraded',
            'card_instance_id': instance_id,
            'source': namespace,
        }
        if _infinite:
            event['upgrade_level'] = int(card['upgrade_level'])
        events.append(event)

    if apply_fast_learning and upgraded and _has_relic(state, 'fast_learning'):
        candidates = [
            card for card in state['player']['deck']
            if _card_is_upgradable(card)
            and card['instance_id'] not in seen
        ]
        _rng(state, seed, f'fast_learning:{namespace}').shuffle(candidates)
        extra_count = len(upgraded) * _relic_count(state, 'fast_learning')
        for card in candidates[:extra_count]:
            upgrade = STORY_CARDS[card['def_id']].get('upgrade') or {}
            _infinite = bool(upgrade.get('infinite') or upgrade.get('infinite_formula'))
            if _infinite:
                card['upgrade_level'] = max(
                    int(card.get('upgrade_level') or 0),
                    1 if card.get('upgraded') else 0,
                ) + 1
            card['upgraded'] = True
            event = {
                'type': 'card_upgraded',
                'card_instance_id': card['instance_id'],
                'source': 'fast_learning',
                'trigger_source': namespace,
            }
            if _infinite:
                event['upgrade_level'] = int(card['upgrade_level'])
            events.append(event)
    return len(upgraded)


def _upgrade_random_cards(state, count, seed, events, namespace):
    candidates = [
        card for card in state['player']['deck']
        if _card_is_upgradable(card)
    ]
    _rng(state, seed, namespace).shuffle(candidates)
    return _upgrade_cards(
        state,
        candidates[:max(0, int(count))],
        seed,
        events,
        namespace,
    )


# 致臻化境（2026-10-26改版）：初始牌→附魔版映射（全角色通用）。
_PERFECTION_ENCHANT_MAP = {
    'amulet': 'enchanted_amulet',
    'mage_basic': 'enchanted_magic_basic',
    'faster': 'enchanted_faster',
}

def _resolve_deck_operation(state, payload, seed, events):
    operations = state.get('pending_deck_operations')
    if not isinstance(operations, list) or not operations:
        _fail('NO_DECK_OPERATION', '当前没有待处理的牌组操作')
    operation = operations[0]
    selected_ids = payload.get('selected_card_ids')
    if not isinstance(selected_ids, list):
        selected_ids = []
    selected_ids = [str(item) for item in selected_ids]
    if len(selected_ids) != len(set(selected_ids)):
        _fail('DUPLICATE_DECK_SELECTION', '不能重复选择同一张牌')
    maximum = max(0, int(operation.get('maximum', operation.get('count')) or 0))
    minimum = min(maximum, max(0, int(operation.get('minimum', maximum) or 0)))
    if len(selected_ids) < minimum or len(selected_ids) > maximum:
        if minimum == maximum:
            _fail('INVALID_DECK_SELECTION_COUNT', f'请选择{maximum}张牌')
        _fail('INVALID_DECK_SELECTION_COUNT', f'请选择至多{maximum}张牌')
    allowed = set(str(item) for item in operation.get('candidate_ids') or [])
    if any(instance_id not in allowed for instance_id in selected_ids):
        _fail('INVALID_DECK_SELECTION', '所选牌不属于本次可选范围')
    player = state['player']
    by_id = {
        str(card.get('instance_id') or ''): card
        for card in player.get('deck', [])
    }
    selected = [by_id.get(instance_id) for instance_id in selected_ids]
    if any(card is None for card in selected):
        _fail('INVALID_DECK_SELECTION', '所选牌已不在牌组中')

    kind = str(operation.get('kind') or '')
    source = str(operation.get('source') or kind)
    if kind == 'upgrade':
        if any(not _card_is_upgradable(card) for card in selected):
            _fail('CARD_NOT_UPGRADABLE', '请选择可升级的牌')
        _upgrade_cards(state, selected, seed, events, source)
    elif kind == 'remove':
        if _has_relic(state, 'grab_every_card'):
            _fail('CARD_REMOVAL_DISABLED', '见牌就抓使你无法删除牌')
        for card in selected:
            _ensure_card_removable(card)
            player['deck'].remove(card)
            events.append({
                'type': 'card_removed',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'source': source,
            })
    elif kind == 'enchant_amulet':
        for card in selected:
            previous_def = str(card.get('def_id') or '')
            enchanted_def = _PERFECTION_ENCHANT_MAP.get(previous_def)
            if not enchanted_def:
                _fail('INVALID_ENCHANT_TARGET', '致臻化境只能选择初始牌（护身符/魔法基本/更快）')
            # 反馈 #183：转化是「同一张牌换定义」，牌上的修饰（例如 [钟爱]、附魔）
            # 必须保留——之前这里把 modifiers 整段丢掉，钟爱标记会凭空消失。
            # 2026-11-15：升级状态与牌上已有的标签同样跟着牌走——升级过的初始牌
            # 附魔之后仍是升级版；【永恒】等标签不能因为附魔版定义没写就消失。
            previous_tags = tuple(_card_tags(_card_values(card)))
            card['def_id'] = enchanted_def
            dropped_tags = [
                tag for tag in previous_tags
                if tag not in _card_tags(_card_values(card))
            ]
            if dropped_tags:
                modifiers = card.setdefault('modifiers', {})
                extra_tags = list(modifiers.get('extra_tags') or ())
                for tag in dropped_tags:
                    if tag not in extra_tags:
                        extra_tags.append(tag)
                modifiers['extra_tags'] = extra_tags
            events.append({
                'type': 'card_transformed',
                'card_instance_id': card['instance_id'],
                'from_def_id': previous_def,
                'to_def_id': enchanted_def,
                'source': source,
            })
    elif kind in {'make_wide', 'grant_innate', 'favorite_card', 'infect_card'}:
        if kind == 'make_wide' and any(
            _card_values(card).get('type') != 'thorn'
            for card in selected
        ):
            _fail('INVALID_DECK_SELECTION', '裂解只能选择攻击牌')
        for card in selected:
            modifiers = card.setdefault('modifiers', {})
            if kind == 'make_wide':
                extra_tags = list(modifiers.get('extra_tags') or ())
                if 'wide' not in extra_tags:
                    extra_tags.append('wide')
                modifiers['extra_tags'] = extra_tags
            elif kind == 'grant_innate':
                extra_tags = list(modifiers.get('extra_tags') or ())
                if 'innate' not in extra_tags:
                    extra_tags.append('innate')
                modifiers['extra_tags'] = extra_tags
            elif kind == 'favorite_card':
                # 反馈 #131/#132：这里原来是 0，而判定是真值判断，导致钟爱完全没效果。
                modifiers['favorite'] = True
            elif kind == 'infect_card':
                modifiers['infect'] = True
            events.append({
                'type': 'card_tag_granted',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'tag': kind,
                'source': source,
            })
    elif kind == 'titan_forge':
        if len(selected) != 2:
            _fail('INVALID_FORGE_SELECTION', '泰坦锻造需要选择2张牌')
        forge_values = [_card_values(card) for card in selected]
        if any(
            str(values.get('type') or '') in ('curse', 'infect')
            or values.get('rarity') == 'unique'
            or 'generated' in card
            or _card_has_tag(card, 'eternal')
            for card, values in zip(selected, forge_values)
        ):
            _fail('INVALID_FORGE_SELECTION', '泰坦锻造不能选择诅咒、永恒或唯一卡')
        if len({str(values.get('type') or '') for values in forge_values}) != 1:
            _fail('INVALID_FORGE_TYPE', '泰坦锻造只能聚合同种类型的牌')
        _forge_story_cards(state, selected[0], selected[1], events, source)
    else:
        _fail('INVALID_DECK_OPERATION', '未知牌组操作')

    operations.pop(0)
    if not operations:
        state.pop('pending_deck_operations', None)
    events.append({
        'type': 'deck_operation_resolved',
        'operation_id': operation.get('id'),
        'operation_kind': kind,
        'source': source,
        'count': len(selected),
    })
    room = state.get('room')
    if (
        state.get('phase') == 'room'
        and isinstance(room, dict)
        and room.pop('complete_when_deck_operation_resolved', False)
    ):
        _complete_current_node(state, events, seed)


def _room_option_ids(room):
    options = room.get('choices')
    if not isinstance(options, list):
        options = room.get('options', [])
    return {
        str(option.get('id') if isinstance(option, dict) else option)
        for option in options
    }


def _resolve_authored_story_event(state, event_id, option_id, events):
    definition = STORY_EVENTS.get(str(event_id))
    option = next(
        (
            candidate
            for candidate in (definition or {}).get('options') or ()
            if str(candidate.get('id') or '') == str(option_id)
        ),
        None,
    )
    if not isinstance(option, dict):
        _fail('INVALID_ROOM_OPTION', '故事事件选项已经失效')
    player = state['player']
    for effect in option.get('effects') or ():
        effect_type = str(effect.get('type') or '')
        amount = max(0, int(effect.get('amount') or 0))
        if effect_type == 'heal':
            _heal_player(state, amount, events, source=str(event_id))
        elif effect_type == 'gold':
            player['gold'] = int(player.get('gold') or 0) + amount
            events.append({
                'type': 'gold_gained',
                'amount': amount,
                'source': str(event_id),
            })
        elif effect_type == 'health_loss':
            before = int(player.get('health') or 0)
            after = before - amount
            if effect.get('nonlethal'):
                after = max(1, after)
            player['health'] = after
            events.append({
                'type': 'player_health_lost',
                'amount': max(0, before - after),
                'source': str(event_id),
            })
        else:
            _fail('UNSUPPORTED_EVENT_EFFECT', '故事事件包含未接入的效果')


def _event_random_card(state, seed, event_id, rarity=None, card_type=None):
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    pool = [
        card_id for card_id in story_reward_card_ids(character_id)
        if (rarity is None or STORY_CARDS[card_id].get('rarity') == rarity)
        and (card_type is None or STORY_CARDS[card_id].get('type') == card_type)
    ]
    if not pool:
        _fail('NO_EVENT_CARD', '当前没有可获得的卡牌')
    return _rng(state, seed, f'event12:{event_id}').choice(pool)


def _event_player_health_loss(state, amount, events, source):
    """Lose player health from an event, allowing normal lethal resolution."""
    player = state['player']
    amount = max(0, int(amount))
    before = int(player.get('health') or 0)
    player['health'] = before - amount
    if amount:
        events.append({
            'type': 'player_health_lost',
            'amount': amount,
            'before': before,
            'after': int(player['health']),
            'source': str(source or 'event'),
        })
    return int(player['health'])


def _giftpack_offer_ids(state, seed, event_id):
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    reward_ids = list(story_reward_card_ids(character_id))
    offers = []
    for rarity, count in (('common', 2), ('rare', 2), ('ultra', 1)):
        pool = [
            card_id for card_id in reward_ids
            if STORY_CARDS[card_id].get('rarity') == rarity
        ]
        if len(pool) < count:
            _fail('NO_GIFTPACK_CARD', '当前没有足够的大礼包卡牌可以展示')
        chosen = _rng(
            state,
            seed,
            f'giftpack:{event_id}:{rarity}',
        ).sample(pool, count)
        offers.extend(chosen)
    return offers


def _resolve_new_event_12(state, event_id, option_id, payload, seed, events):
    hint = events12.event_12_action_hint(event_id, option_id)
    player = state['player']
    if hint == 'leave':
        return
    room = state.get('room') or {}
    if event_id == 'card_machine' and option_id.startswith('machine_'):
        if option_id.startswith('machine_type_'):
            card_type = {
                'machine_type_root': 'root',
                'machine_type_thorn': 'thorn',
                'machine_type_bloom': 'bloom',
            }.get(option_id, '')
            room['machine_type'] = card_type
            rarity_choices = []
            for rarity_id, rarity_name, extra_cost in (
                ('machine_rarity_common', 'common', 0),
                ('machine_rarity_rare', 'rare', 25),
                ('machine_rarity_ultra', 'ultra', 75),
            ):
                if card_type == 'root' and rarity_id == 'machine_rarity_common':
                    continue
                rarity_label = {
                    'common': {'zh': '普通', 'en': 'Common'},
                    'rare': {'zh': '稀有', 'en': 'Rare'},
                    'ultra': {'zh': '究极', 'en': 'Ultra'},
                }[rarity_name]
                rarity_base_cost = 25 if card_type == 'root' else 0
                rarity_total_cost = rarity_base_cost + extra_cost
                rarity_choices.append({
                    'id': rarity_id,
                    'label': {
                        'zh': f'制作{rarity_label["zh"]}牌',
                        'en': f'Make a {rarity_label["en"]} Card',
                    },
                    'description': {
                        'zh': f'总费用{rarity_total_cost}G，随后从3张牌中选择1张',
                        'en': f'Costs {rarity_total_cost} G total; then pick 1 of 3 cards',
                    },
                    'cost_gold': extra_cost,
                })
            rarity_choices.append({
                'id': 'leave',
                'label': {'zh': '离开', 'en': 'Leave'},
            })
            room['choices'] = rarity_choices
            room['options'] = rarity_choices
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': '已选择制作机类型，请选择稀有度。',
                'en': 'Card type chosen; now choose a rarity.',
            })
            return
        if option_id.startswith('machine_rarity_'):
            card_type = str(room.get('machine_type') or '')
            rarity = {
                'machine_rarity_common': 'common',
                'machine_rarity_rare': 'rare',
                'machine_rarity_ultra': 'ultra',
            }.get(option_id, '')
            if not card_type or not rarity:
                _fail('INVALID_MACHINE_STAGE', '卡牌制作机阶段无效')
            extra_cost = {'common': 0, 'rare': 25, 'ultra': 75}[rarity]
            base_cost = 25 if card_type == 'root' else 0
            _pay_gold(player, base_cost + extra_cost)
            offers = []
            seen_offers = set()
            for _ in range(3):
                card_id = _event_random_card(
                    state,
                    seed,
                    event_id,
                    rarity=rarity,
                    card_type=card_type,
                )
                if card_id in seen_offers:
                    for _ in range(50):
                        card_id = _event_random_card(
                            state,
                            seed,
                            event_id,
                            rarity=rarity,
                            card_type=card_type,
                        )
                        if card_id not in seen_offers:
                            break
                seen_offers.add(card_id)
                offers.append(card_id)
            room['machine_offers'] = offers
            offer_choices = []
            for index, card_id in enumerate(offers):
                definition = STORY_CARDS[card_id]
                offer_choices.append({
                    'id': f'machine_offer_{index}',
                    'label': {
                        'zh': _localized(definition["name"], 'zh'),
                        'en': _localized(definition["name"], 'en'),
                    },
                    'description': {
                        'zh': '选择并免费获得这张卡牌',
                        'en': 'Choose and gain this card',
                    },
                })
            room['choices'] = offer_choices
            room['options'] = offer_choices
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': '制作完成，请在3张牌中选择1张。',
                'en': 'Crafted! Choose one of the three cards.',
            })
            return
        if option_id.startswith('machine_offer_'):
            offers = room.get('machine_offers') or []
            index = int(option_id.rsplit('_', 1)[-1])
            if index < 0 or index >= len(offers):
                _fail('INVALID_MACHINE_OFFER', '卡牌制作机候选无效')
            _gain_deck_card(state, offers[index], events, source=event_id)
            return
    if event_id == 'talent_lottery' and hint == 'talent_draw':
        _pay_gold(player, 100)
        relic_id = _random_relic(state, seed)
        room['talent_offer'] = relic_id
        relic_token = f'[[talent:{relic_id}]]'
        room['choices'] = [
            {
                'id': 'accept_talent',
                'label': {
                    'zh': '就是这个了',
                    'en': 'Take This One',
                },
                'description': {
                    'zh': f'获得天赋{relic_token}',
                    'en': f'Gain the {relic_token} talent',
                },
            },
            {
                'id': 'refresh_talent',
                'label': {'zh': '刷新', 'en': 'Refresh'},
                'description': {
                    'zh': '花费40G，重新抽取一个随机天赋',
                    'en': 'Pay 40 G and draw another random talent',
                },
                'cost_gold': 40,
            },
            {
                'id': 'leave',
                'label': {'zh': '离开', 'en': 'Leave'},
            },
        ]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'抽到了一个天赋：{relic_token}。',
            'en': f'You drew a talent: {relic_token}.',
        })
        return
    if event_id == 'talent_lottery' and option_id == 'accept_talent':
        relic_id = str(room.get('talent_offer') or '')
        if not relic_id:
            _fail('INVALID_TALENT_OFFER', '当前没有可领取的天赋')
        _gain_relic(state, relic_id, seed, events)
        return
    if event_id == 'talent_lottery' and option_id == 'refresh_talent':
        _pay_gold(player, 40)
        relic_id = _random_relic(state, seed)
        previous = str(room.get('talent_offer') or '')
        for _ in range(30):
            if relic_id != previous:
                break
            relic_id = _random_relic(state, seed)
        room['talent_offer'] = relic_id
        relic_token = f'[[talent:{relic_id}]]'
        room['choices'][0]['label'] = {
            'zh': '就是这个了',
            'en': 'Take This One',
        }
        room['choices'][0]['description'] = {
            'zh': f'获得天赋{relic_token}',
            'en': f'Gain the {relic_token} talent',
        }
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'刷新出的天赋：{relic_token}。',
            'en': f'New talent drawn: {relic_token}.',
        })
        return
    if event_id == 'library' and hint == 'lose_book_remove_card':
        room = state.get('room') or {}
        books = list(player.get('enchantment_books') or [])
        if not books:
            _fail('NO_ENCHANTMENT_BOOK', '当前没有任何附魔书可以失去')
        choices = []
        for index, book in enumerate(books):
            book_id = str(book.get('book_id') or '')
            definition = STORY_ENCHANTMENT_BOOKS.get(book_id) or {}
            book_name = _localized(definition.get('name')) or book_id
            choices.append({
                'id': f'library_book_{index}',
                'label': {
                    'zh': book_name,
                    'en': book_name,
                },
                'description': {
                    'zh': '失去这本附魔书',
                    'en': 'Lose this enchantment book',
                },
            })
        choices.append({
            'id': 'leave',
            'label': {'zh': '离开', 'en': 'Leave'},
        })
        room['choices'] = choices
        room['options'] = choices
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': '选择一本要失去的附魔书。',
            'en': 'Choose an enchantment book to lose.',
        })
        return
    if event_id == 'library' and option_id.startswith('library_book_'):
        room = state.get('room') or {}
        books = list(player.get('enchantment_books') or [])
        index = int(option_id.rsplit('_', 1)[-1])
        if index < 0 or index >= len(books):
            _fail('INVALID_LIBRARY_BOOK', '图书馆附魔书选项无效')
        room['library_book_instance_id'] = str(books[index].get('instance_id') or '')
        room['choices'] = [
            {
                'id': 'library_remove_card',
                'label': {'zh': '删除一张牌', 'en': 'Remove a card'},
                'selection': 'remove',
            },
        ]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': '现在选择要从牌组中删除的牌。',
            'en': 'Now choose a card to remove from your deck.',
        })
        return
    if event_id == 'library' and option_id == 'library_remove_card':
        room = state.get('room') or {}
        book_instance_id = str(room.get('library_book_instance_id') or '')
        if not book_instance_id:
            _fail('INVALID_LIBRARY_STAGE', '请先选择要失去的附魔书')
        card = _deck_card(player, payload)
        _ensure_card_removable(card)
        player['deck'].remove(card)
        _remove_enchantment_book(state, book_instance_id, events, reason=event_id)
        events.append({
            'type': 'card_removed',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'source': event_id,
        })
        return
    if event_id == 'crusher_machine' and option_id == 'decompose_self':
        # 2026-10-24：删除的3张牌由玩家自选（事件文本无「随机」），
        # 沿用图书馆两段式：先结算失去30%最大生命值，再逐张自选删除。
        room = state.get('room') or {}
        before_max = int(player.get('max_health') or 1)
        loss = max(1, math.ceil(before_max * 0.3))
        player['max_health'] = max(1, before_max - loss)
        player['health'] = min(int(player.get('health') or 0), player['max_health'])
        removable = [
            card for card in player.get('deck', [])
            if not _card_has_tag(card, 'eternal')
        ]
        if not removable:
            _fail('NO_REMOVABLE_CARDS', '牌组中没有可以删除的牌')
        remaining = min(3, len(removable))
        room['crusher_remaining'] = remaining
        room['choices'] = [{
            'id': 'crusher_remove_card',
            'label': {'zh': '删除一张牌', 'en': 'Remove a Card'},
            'selection': 'remove',
        }]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'失去{loss}点最大生命值。选择要删除的牌（还需{remaining}张）。',
            'en': f'Lost {loss} maximum H. Choose cards to remove ({remaining} more).',
        })
        return
    if event_id == 'crusher_machine' and option_id == 'crusher_remove_card':
        room = state.get('room') or {}
        remaining = max(0, int(room.get('crusher_remaining') or 0))
        if remaining <= 0:
            _fail('INVALID_CRUSHER_STAGE', '裂解机已停止运转')
        card = _deck_card(player, payload)
        _ensure_card_removable(card)
        player['deck'].remove(card)
        events.append({
            'type': 'card_removed',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'source': event_id,
        })
        remaining -= 1
        if remaining > 0 and any(
            not _card_has_tag(item, 'eternal') for item in player.get('deck', [])
        ):
            room['crusher_remaining'] = remaining
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': f'还需选择{remaining}张要删除的牌。',
                'en': f'Choose {remaining} more card(s) to remove.',
            })
        else:
            room.pop('crusher_remaining', None)
        return
    if event_id == 'enchanter' and option_id == 'enchant':
        # 2026-10-24：升级的牌由玩家自选（每失去一本附魔书升级一张，无「随机」）。
        room = state.get('room') or {}
        books = list(player.get('enchantment_books') or [])
        if not books:
            _fail('NO_ENCHANTMENT_BOOK', '当前没有任何附魔书可以失去')
        for book in books:
            _remove_enchantment_book(state, book['instance_id'], events, reason=event_id)
        remaining = len(books)
        room['enchanter_remaining'] = remaining
        room['choices'] = [{
            'id': 'enchanter_upgrade_card',
            'label': {'zh': '升级一张牌', 'en': 'Upgrade a Card'},
            'selection': 'upgrade',
        }]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'失去了{remaining}本附魔书。选择要升级的牌（还需{remaining}张）。',
            'en': f'Lost {remaining} enchantment book(s). Choose cards to upgrade ({remaining} more).',
        })
        return
    if event_id == 'enchanter' and option_id == 'enchanter_upgrade_card':
        room = state.get('room') or {}
        remaining = max(0, int(room.get('enchanter_remaining') or 0))
        if remaining <= 0:
            _fail('INVALID_ENCHANTER_STAGE', '附魔师已没有剩余的强化次数')
        card = _deck_card(player, payload)
        if not _card_is_upgradable(card):
            _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
        _upgrade_cards(state, [card], seed, events, event_id)
        remaining -= 1
        if remaining > 0 and any(
            _card_is_upgradable(item) for item in player.get('deck', [])
        ):
            room['enchanter_remaining'] = remaining
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': f'还需选择{remaining}张要升级的牌。',
                'en': f'Choose {remaining} more card(s) to upgrade.',
            })
        else:
            room.pop('enchanter_remaining', None)
        return
    if event_id == 'herald' and option_id == 'resist':
        # 2026-10-24：变化的2张牌由玩家自选（无「随机」）；完成后才获得疲倦。
        room = state.get('room') or {}
        candidates = [
            card for card in player.get('deck', [])
            if not _card_has_tag(card, 'eternal')
        ]
        if not candidates:
            _fail('NO_TRANSFORM_CARD', '当前没有可变化为的牌')
        remaining = min(2, len(candidates))
        room['herald_remaining'] = remaining
        room['choices'] = [{
            'id': 'herald_transform_card',
            'label': {'zh': '变化一张牌', 'en': 'Transform a Card'},
            'selection': 'transform',
            'candidate_ids': [card['instance_id'] for card in candidates],
        }]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'选择要变化的牌（还需{remaining}张），完成后获得1张[[card:fatigued]]。',
            'en': f'Choose cards to transform ({remaining} more); gain 1 [[card:fatigued]] afterwards.',
        })
        return
    if event_id == 'herald' and option_id == 'herald_transform_card':
        room = state.get('room') or {}
        remaining = max(0, int(room.get('herald_remaining') or 0))
        if remaining <= 0:
            _fail('INVALID_HERALD_STAGE', '传令官的视线已经移开')
        card = _deck_card(player, payload)
        if _card_has_tag(card, 'eternal'):
            _fail('ETERNAL_CARD_LOCKED', '永恒牌无法变化')
        _transform_card_same_type(state, card, seed, events, event_id)
        remaining -= 1
        if remaining > 0 and any(
            not _card_has_tag(item, 'eternal') for item in player.get('deck', [])
        ):
            room['herald_remaining'] = remaining
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': f'还需选择{remaining}张要变化的牌。',
                'en': f'Choose {remaining} more card(s) to transform.',
            })
        else:
            room.pop('herald_remaining', None)
            _gain_deck_card(state, 'fatigued', events, source=event_id)
        return
    rng = _rng(state, seed, f'event12:{event_id}:{option_id}')
    if hint == 'copy_card_many':
        if payload.get('card_instance_id'):
            card = _deck_card(player, payload)
        else:
            card = rng.choice(list(player.get('deck', [])) or [_new_card(state, 'basic')])
        for _ in range(4):
            _gain_modified_deck_card(
                state,
                card,
                events,
                source=event_id,
            )
        _gain_deck_card(state, 'rose', events, source=event_id)
        _gain_deck_card(state, 'rose', events, source=event_id)
        _gain_deck_card(state, 'basic', events, source=event_id)
        _gain_deck_card(state, 'basic', events, source=event_id)
    elif hint == 'gain_enchantment_books':
        amount = 2 if event_id == 'library' else 1
        for _ in range(amount):
            if event_id == 'enchanter':
                pool = [
                    book_id
                    for book_id, definition in STORY_ENCHANTMENT_BOOKS.items()
                    if definition.get('rarity') == 'rare'
                ]
            else:
                pool = list(STORY_ENCHANTMENT_BOOKS)
            book_id = rng.choice(pool)
            _gain_enchantment_book(state, book_id, events, source=event_id)
    elif hint == 'upgrade_random_cards':
        count = {'herald': 0, 'strange_anvil': 1, 'titan': 3, 'library': 1, 'enchanter': 1}.get(event_id, 1)
        selected_card = None
        if event_id == 'library' and payload.get('card_instance_id'):
            selected_card = _deck_card(player, payload)
            if not _card_is_upgradable(selected_card):
                _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
        if selected_card is not None:
            _upgrade_cards(state, [selected_card], seed, events, event_id)
            return
        if count:
            _upgrade_random_cards(state, count, seed, events, event_id)
    elif hint == 'lose_book_remove_card':
        books = list(player.get('enchantment_books') or [])
        if books:
            _remove_enchantment_book(state, rng.choice(books)['instance_id'], events, reason=event_id)
        card = _deck_card(player, payload)
        _ensure_card_removable(card)
        player['deck'].remove(card)
        events.append({
            'type': 'card_removed',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'source': event_id,
        })
    elif hint == 'midas_touch':
        room = state.get('room') or {}
        touches = max(0, int(room.get('midas_touches') or 0))
        loss = 1 if touches == 0 else (5 if touches == 1 else 10)
        player['max_health'] = max(1, int(player['max_health']) - loss)
        player['health'] = min(int(player.get('health') or 0), player['max_health'])
        player['gold'] = int(player.get('gold') or 0) + 60
        room['midas_touches'] = touches + 1
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': f'触碰金币：最大生命值-{loss}，获得60G（第{touches + 1}次）。',
            'en': f'Touched the coin: -{loss} maximum H and +60 G (touch {touches + 1}).',
        })
    elif hint == 'health_loss_6':
        _event_player_health_loss(state, 6, events, event_id)
    elif hint == 'heal_16':
        _heal_player(state, 16, events, source=event_id)
    elif hint == 'heal_29':
        _heal_player(state, 29, events, source=event_id)
    elif hint == 'corruption_and_gold':
        _gain_deck_card(state, 'corruption', events, source=event_id)
        player['gold'] = int(player.get('gold') or 0) + 273
    elif hint == 'gain_training':
        _gain_relic(state, 'training', seed, events)
    elif hint == 'full_heal_max_health_loss':
        _heal_player(state, int(player.get('max_health') or 1), events, source=event_id)
        player['max_health'] = max(1, int(player['max_health']) - 10)
        player['health'] = min(int(player.get('health') or 0), player['max_health'])
    elif hint == 'transform_all_by_type':
        for card in list(player.get('deck', [])):
            if _card_has_tag(card, 'eternal'):
                continue
            _transform_card_same_type(state, card, seed, events, event_id)
    elif hint == 'anvil_upgrade':
        card = _deck_card(player, payload)
        if not _card_is_upgradable(card):
            _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
        room = state.get('room') or {}
        attempts = max(0, int(room.get('anvil_attempts') or 0))
        room['anvil_attempts'] = attempts + 1
        chance = max(0.0, 0.8 - 0.2 * attempts)
        if rng.random() < chance:
            _upgrade_cards(state, [card], seed, events, event_id)
            room['keep_open'] = True
            _record_event_progress(room, option_id, {
                'zh': f'铁砧成功强化了选择的花瓣（第{attempts + 1}次，成功率{int(chance * 100)}%）。',
                'en': f'The anvil upgraded the chosen petal (attempt {attempts + 1}, {int(chance * 100)}% chance).',
            })
        else:
            _ensure_card_removable(card)
            player['deck'].remove(card)
            _event_player_health_loss(state, 16, events, event_id)
            events.append({
                'type': 'card_removed',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'source': event_id,
            })
            _record_event_progress(room, option_id, {
                'zh': '铁砧爆炸：选择的花瓣被销毁，你受到16D。',
                'en': 'The anvil exploded: the chosen petal was destroyed and you took 16 D.',
            })
    elif hint == 'heal_20_30':
        _heal_player(state, rng.randint(20, 30), events, source=event_id)
        room = state.get('room') or {}
        room['choices'] = [
            {
                'id': 'pay_leave',
                'label': {'zh': '交钱离开', 'en': 'Pay and Leave'},
                'description': {
                    'zh': '失去30G',
                    'en': 'Lose 30 G',
                },
            },
            {
                'id': 'refuse',
                'label': {
                    'zh': '拒不付钱',
                    'en': 'Refuse to Pay',
                },
                'description': {
                    'zh': '离开此处，下场战斗开始时获得1层虚弱',
                    'en': 'Leave; your next battle starts with 1 Weak',
                },
            },
        ]
        room['options'] = room['choices']
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': '你吃下了烤虫子，老板开始向你收费……',
            'en': 'You ate the roasted bug and the owner asks for payment...',
        })
    elif hint == 'gold_40_60':
        player['gold'] = int(player.get('gold') or 0) + rng.randint(40, 60)
    elif hint == 'pay_30_leave':
        if int(player.get('gold') or 0) < 30:
            _fail('NOT_ENOUGH_GOLD', '金币不足')
        player['gold'] -= 30
    elif hint == 'refuse_pay_weak':
        state.setdefault('next_battle_weak', 1)
    elif hint == 'forge_two_cards':
        room = state.get('room') or {}
        counts = {}
        candidates = []
        for card in player.get('deck', []):
            values = _card_values(card)
            card_type = str(values.get('type') or '')
            if (
                card_type in ('curse', 'infect')
                or values.get('rarity') == 'unique'
                or 'generated' in card
                or _card_has_tag(card, 'eternal')
            ):
                continue
            counts[card_type] = counts.get(card_type, 0) + 1
            candidates.append(card)
        forge_type = max(
            (card_type for card_type, count in counts.items() if count >= 2),
            key=lambda card_type: counts[card_type],
            default='',
        )
        if not forge_type:
            _fail('NO_FORGE_PAIR', '牌组中没有两张相同类型的牌可以聚合')
        candidate_ids = [card['instance_id'] for card in candidates]
        operation = _queue_deck_operation(
            state,
            'titan_forge',
            event_id,
            2,
            candidate_ids,
        )
        if operation is None:
            _fail('NO_FORGE_PAIR', '牌组中没有两张相同类型的牌可以聚合')
        room['complete_when_deck_operation_resolved'] = True
        room['keep_open'] = True
    elif hint == 'random_ultra_card':
        _gain_deck_card(state, _event_random_card(state, seed, event_id, rarity='ultra'), events, source=event_id)
    elif hint == 'lose_16_gain_relic':
        _event_player_health_loss(state, 16, events, event_id)
        _gain_relic(state, _random_relic(state, seed), seed, events)
    elif hint == 'heal_and_random_card':
        _heal_player(state, 15, events, source=event_id)
        _gain_deck_card(state, _event_random_card(state, seed, event_id), events, source=event_id)
    elif hint == 'health_loss_and_remove':
        if payload.get('card_instance_id'):
            card = _deck_card(player, payload)
            _ensure_card_removable(card)
            player['deck'].remove(card)
            events.append({
                'type': 'card_removed',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'source': event_id,
            })
        else:
            _remove_random_deck_cards(state, 1, events, source=event_id, rng=rng)
        _event_player_health_loss(state, 8, events, event_id)
    elif hint in {'make_equipment', 'make_attack', 'make_skill', 'make_rare', 'make_ultra'}:
        price = {'make_equipment': 25, 'make_attack': 25, 'make_skill': 25, 'make_rare': 50, 'make_ultra': 75}[hint]
        if int(player.get('gold') or 0) < price:
            _fail('NOT_ENOUGH_GOLD', '金币不足')
        player['gold'] -= price
        card_type = {'make_equipment': 'root', 'make_attack': 'thorn', 'make_skill': 'bloom'}.get(hint)
        rarity = 'ultra' if hint == 'make_ultra' else ('rare' if hint == 'make_rare' else None)
        _gain_deck_card(state, _event_random_card(state, seed, event_id, rarity=rarity, card_type=card_type), events, source=event_id)
    elif hint == 'secret_passage_reward':
        state['next_battle_reward_multiplier'] = 2
        state['next_battle_weak'] = 99
    elif event_id == 'card_giftpack' and option_id == 'buy_confirm':
        offers = room.get('giftpack_offers')
        if not isinstance(offers, list) or len(offers) != 5:
            _fail('INVALID_GIFTPACK', '大礼包尚未生成')
        _pay_gold(player, 50)
        for card_id in offers:
            _gain_deck_card(state, card_id, events, source=event_id)
    elif hint == 'buy_giftpack':
        if int(player.get('gold') or 0) < 50:
            _fail('NOT_ENOUGH_GOLD', '金币不足')
        offers = _giftpack_offer_ids(state, seed, event_id)
        room['giftpack_offers'] = offers
        room['giftpack_charges'] = False
        room['choices'] = [
            {
                'id': 'buy_confirm',
                'label': {'zh': '确认买下大礼包', 'en': 'Confirm Purchase'},
                'description': {
                    'zh': '花费50G，获得展示的5张牌',
                    'en': 'Pay 50 G and gain the 5 displayed cards',
                },
                'requires_confirmation': True,
            },
            {
                'id': 'leave',
                'label': {'zh': '离开', 'en': 'Leave'},
            },
        ]
        room['options'] = list(room['choices'])
        room['keep_open'] = True
        _record_event_progress(room, option_id, {
            'zh': '商人展示了大礼包中的5张牌，确认后支付50G。',
            'en': 'The merchant displays the 5 pack cards; confirm to pay 50 G.',
        })
    elif hint == 'buy_random_relic':
        if int(player.get('gold') or 0) < 150:
            _fail('NOT_ENOUGH_GOLD', '金币不足')
        player['gold'] -= 150
        _gain_relic(state, _random_relic(state, seed), seed, events)
    elif hint == 'scale_toward_player':
        for card in player.get('deck', []):
            card['upgraded'] = False
            card['upgrade_level'] = 0
        player['max_health'] = int(player.get('max_health') or 1) * 2
        player['health'] = int(player.get('health') or 0) + int(player.get('max_health') or 1) // 2
        _gain_deck_card(state, 'fatigued', events, source=event_id)
    elif hint == 'scale_toward_cards':
        for card in list(player.get('deck', [])):
            if _card_is_upgradable(card):
                _upgrade_cards(state, [card], seed, events, event_id)
        player['max_health'] = max(1, math.ceil(int(player.get('max_health') or 1) / 2))
        player['health'] = min(int(player.get('health') or 0), player['max_health'])
    elif hint == 'scale_balance':
        upgraded_cards = [
            card for card in player.get('deck', [])
            if card.get('upgraded') or int(card.get('upgrade_level') or 0) > 0
        ]
        if upgraded_cards:
            target = _rng(state, seed, f'scale_balance:{event_id}').choice(upgraded_cards)
            target['upgraded'] = False
            target['upgrade_level'] = 0
        _heal_player(state, 20, events, source=event_id)
    elif hint == 'bank_deposit':
        gold = int(player.get('gold') or 0)
        deposit = gold // 2
        if deposit <= 0:
            return
        player['gold'] = gold - deposit
        state['event_bank'] = int(state.get('event_bank') or 0) + deposit * 2
    elif hint == 'bank_withdraw':
        amount = int(state.get('event_bank') or 0)
        if amount:
            player['gold'] = int(player.get('gold') or 0) + amount
            state['event_bank'] = 0
    elif hint == 'refuse' or not hint:
        return


def _transform_card_same_type(state, card, seed, events, source):
    if card is None:
        return
    card_type = _card_values(card).get('type')
    character_id = str(state.get('player', {}).get('character_id') or 'common_flower')
    pool = [
        card_id for card_id in story_reward_card_ids(character_id)
        if STORY_CARDS[card_id].get('type') == card_type
        and card_id != card.get('def_id')
    ]
    if not pool:
        return
    previous = card['def_id']
    card['def_id'] = _rng(state, seed, f'transform:{source}').choice(pool)
    card.pop('generated', None)
    card['upgraded'] = False
    card.pop('upgrade_level', None)
    card.pop('modifiers', None)
    events.append({
        'type': 'card_transformed',
        'card_instance_id': card['instance_id'],
        'from_def_id': previous,
        'to_def_id': card['def_id'],
        'source': source,
    })


def _remove_random_deck_cards(state, count, events, source, rng=None):
    player = state['player']
    removable = [card for card in player.get('deck', []) if not _card_has_tag(card, 'eternal')]
    count = max(0, int(count))
    chosen = (
        rng.sample(removable, min(count, len(removable)))
        if rng is not None
        else removable[:count]
    )
    for card in chosen:
        player['deck'].remove(card)
        events.append({
            'type': 'card_removed',
            'card_instance_id': card['instance_id'],
            'def_id': card['def_id'],
            'source': source,
        })


def _resolve_room(state, payload, seed, events):
    if state.get('phase') == 'stage_choice':
        _resolve_stage_choice(state, payload, seed, events)
        return
    if state.get('phase') != 'room' or not state.get('room'):
        _fail('NO_ROOM_CHOICE', '当前没有房间选项')
    room = state['room']
    if room.get('type') == 'chest':
        _chest_claims(room)
    option = str(payload.get('option') or '')
    player = state['player']
    if option not in _room_option_ids(room):
        _fail('INVALID_ROOM_OPTION', '无效的房间选项')
    complete = True
    if room['type'] == 'rest' and option == 'leave':
        events.append({'type': 'room_left', 'room_type': 'rest'})
    elif room['type'] == 'rest' and option == 'heal':
        _heal_player(state, math.ceil(int(player['max_health']) * 0.3), events, source='rest')
    elif room['type'] == 'rest' and option == 'upgrade':
        card = _deck_card(player, payload)
        if not _card_is_upgradable(card):
            _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
        _upgrade_cards(state, [card], seed, events, 'rest')
    elif room['type'] == 'rest' and option == 'gold':
        player['gold'] += _relic_amount(state, 'greedy')
    elif room['type'] == 'rest' and option == 'train':
        amount = _relic_amount(state, 'training')
        player['max_health'] = max(1, int(player['max_health']) - amount)
        player['health'] = min(int(player['health']), int(player['max_health']))
        events.append({
            'type': 'max_health_lost',
            'amount': amount,
            'source': 'training',
        })
    elif room['type'] == 'rest' and option == 'plant_dandelion':
        seed_card = next(
            (
                card
                for card in player['deck']
                if card.get('def_id') == 'dandelion_seed'
            ),
            None,
        )
        if seed_card is None or _has_relic(state, 'dandelion_blessing'):
            _fail('DANDELION_SEED_UNAVAILABLE', '当前没有可种植的蒲公英种子')
        player['deck'].remove(seed_card)
        events.append({
            'type': 'card_removed',
            'card_instance_id': seed_card['instance_id'],
            'def_id': seed_card['def_id'],
            'source': 'plant_dandelion',
        })
        _gain_relic(state, 'dandelion_blessing', seed, events)
    elif room['type'] == 'chest':
        claims = _chest_claims(room)
        if option == 'leave':
            events.append({
                'type': 'room_left',
                'room_type': 'chest',
                'skipped_gold': not claims['gold'],
                'skipped_relic': not claims['relic'],
            })
        elif option in ('claim', 'claim_gold'):
            if claims['gold']:
                _fail('CHEST_REWARD_ALREADY_CLAIMED', '宝箱金币已经领取')
            amount = max(0, int(room.get('gold') or 0))
            player['gold'] += amount
            claims['gold'] = True
            events.append({'type': 'chest_claimed', 'reward_type': 'gold', 'amount': amount})
            if option == 'claim' and not claims['relic']:
                relic_id = room.get('relic')
                _gain_relic(state, relic_id, seed, events)
                claims['relic'] = True
                events.append({'type': 'chest_claimed', 'reward_type': 'relic', 'relic_id': relic_id})
        elif option == 'claim_relic':
            if claims['relic']:
                _fail('CHEST_REWARD_ALREADY_CLAIMED', '宝箱天赋已经领取')
            relic_id = room.get('relic')
            _gain_relic(state, relic_id, seed, events)
            claims['relic'] = True
            events.append({'type': 'chest_claimed', 'reward_type': 'relic', 'relic_id': relic_id})
        complete = option == 'leave' or all(claims.values())
    elif room['type'] == 'event':
        event_id = room.get('event_id')
        if event_id in events12.STORY_EVENTS_12:
            _resolve_new_event_12(state, event_id, option, payload, seed, events)
        elif event_id in STORY_EVENTS:
            _resolve_authored_story_event(state, event_id, option, events)
        elif event_id == 'mysterious_person' and option == 'mysterious_battle':
            state['phase'] = 'complete'
            state['completed'] = True
            state['room'] = None
            state['reward'] = None
            # 设计 2026-09-26：伤害改为本次旅程得分（与通关奖励同一公式）。
            damage = _mysterious_person_damage(state)
            events.append({
                'type': 'journey_completed',
                'ending': 'mysterious_person',
                'damage': damage,
            })
            complete = False
        elif option in ('fight_help_spider', 'fight_help_yoba', 'fight_both'):
            encounters = {
                'fight_help_spider': [
                    {'def_id': 'spider_yoba', 'health': math.ceil(STORY_ENEMIES['spider_yoba']['max_health'] / 2)},
                ],
                'fight_help_yoba': [
                    {'def_id': 'spider'},
                    {'def_id': 'spider', 'move_index': 1},
                ],
                'fight_both': [
                    {'def_id': 'spider'},
                    {'def_id': 'spider_yoba'},
                ],
            }
            _start_combat(
                state,
                {'type': 'combat'},
                seed,
                events,
                encounter_override=encounters[option],
            )
            state['combat']['event_resolution'] = option
            complete = False
        elif option == 'fight_leave':
            _gain_deck_card(state, 'unrelenting', events, source='creature_struggle')
        elif option == 'lottery_inspect':
            card = _deck_card(player, payload)
            if not _card_is_upgradable(card):
                _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
            _upgrade_cards(state, [card], seed, events, 'lottery_inspect')
        elif option == 'lottery_draw':
            if int(room.get('attempts') or 0) >= 4:
                _fail('LOTTERY_FINISHED', '抽奖机已经无法继续使用')
            _pay_gold(player, 50)
            roll = _rng(state, seed, 'lottery_result').randint(1, 100)
            if roll <= 5:
                character_id = str(player.get('character_id') or 'common_flower')
                pool = [
                    card_id for card_id in story_reward_card_ids(character_id)
                    if STORY_CARDS[card_id]['rarity'] == 'rare'
                ]
                card_id = _rng(state, seed, 'lottery_card').choice(pool)
                _gain_deck_card(state, card_id, events, source='lottery')
                result = {
                    'zh': f'获得了[[card:{card_id}]]。',
                    'en': f'You won [[card:{card_id}]].',
                }
            elif roll <= 20:
                _heal_player(state, 20, events, source='lottery')
                result = {'zh': '回复20H。', 'en': 'Recovered 20 H.'}
            elif roll <= 35:
                player['max_health'] += 5
                player['health'] += 5
                result = {'zh': '最大H+5，并回复5H。', 'en': 'Gained 5 maximum H and recovered 5 H.'}
            elif roll <= 50:
                _upgrade_random_cards(state, 1, seed, events, 'lottery_book')
                result = {'zh': '随机升级了1张牌。', 'en': 'Upgraded a random card.'}
            else:
                player['health'] -= 1
                result = {'zh': '没有中奖，失去1H。', 'en': 'No prize. Lost 1 H.'}
            room['attempts'] = int(room.get('attempts') or 0) + 1
            _record_event_progress(
                room,
                option,
                result,
                stage_id=f'attempt_{room["attempts"]}',
            )
            complete = room['attempts'] >= 4
            if complete:
                player['health'] -= 5
                player['gold'] += 100
                events.append({'type': 'lottery_exploded', 'damage': 5, 'gold': 100})
            elif int(player.get('health') or 0) <= 0:
                _resolve_player_death(state, events)
                complete = False
        elif option == 'occult_life':
            _gain_relic(state, 'world_tree_leaf', seed, events)
            player['max_health'] = max(1, math.floor(int(player['max_health']) * 0.7))
            player['health'] = min(int(player['health']), int(player['max_health']))
        elif option == 'occult_power':
            _gain_deck_card(state, 'mark', events, source='occultist')
            _gain_deck_card(state, 'startled', events, source='occultist')
        elif option == 'occult_flee':
            before = int(player.get('health') or 0)
            player['health'] = before - 8
            events.append({
                'type': 'player_health_lost',
                'amount': 8,
                'before': before,
                'after': int(player['health']),
                'source': 'occult_flee',
            })
        elif option == 'auction_honey':
            card = _deck_card(player, payload)
            if not _card_is_upgradable(card):
                _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
            _pay_gold(player, 10)
            _upgrade_cards(state, [card], seed, events, 'auction_honey')
        elif option == 'auction_liquid':
            if _has_relic(state, 'grab_every_card'):
                _fail('CARD_REMOVAL_DISABLED', '见牌就抓使你无法删除牌')
            card = _deck_card(player, payload)
            _ensure_card_removable(card)
            _pay_gold(player, 50)
            player['deck'].remove(card)
            events.append({
                'type': 'card_removed',
                'card_instance_id': card['instance_id'],
                'def_id': card['def_id'],
                'source': 'auction_liquid',
            })
        elif option == 'auction_steal':
            player['health'] = int(player.get('health') or 0) - 14
            player['gold'] = int(player.get('gold') or 0) + 109
            events.append({'type': 'player_health_lost', 'amount': 14, 'source': 'auction_steal'})
            events.append({'type': 'gold_gained', 'amount': 109, 'source': 'auction_steal'})
        elif option == 'hive_honey':
            card = _deck_card(player, payload)
            if not _card_is_upgradable(card):
                _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
            _upgrade_cards(state, [card], seed, events, 'hive_honey')
        elif option == 'hive_pollen':
            _heal_player(
                state,
                math.ceil(int(player.get('max_health') or 0) * 0.4),
                events,
                source='hive_pollen',
            )
        elif option == 'hive_explore':
            _gain_deck_card(state, 'fatigued', events, source='hive_explore')
            player['gold'] = int(player.get('gold') or 0) + 164
        elif option == 'adventure_learn':
            state['reward'] = _new_sequential_card_reward(
                state,
                seed,
                'adventure_master',
                1,
                2,
                'event',
            )
            state['phase'] = 'reward'
            events.append({
                'type': 'event_card_reward_started',
                'source': 'adventure_master',
                'round_index': 1,
                'round_total': 2,
            })
            complete = False
        elif option == 'adventure_refine':
            _upgrade_random_cards(state, 2, seed, events, 'adventure_refine')
        elif option == 'adventure_rest':
            _heal_player(
                state,
                math.ceil(int(player.get('max_health') or 0) * 0.5),
                events,
                source='adventure_rest',
            )
        elif option == 'dandelion_eat':
            _upgrade_random_cards(state, 1, seed, events, 'dandelion_eat')
        elif option == 'dandelion_take':
            _gain_deck_card(state, 'dandelion_seed', events, source='dandelion_seed_event')
        elif option == 'farm_reminisce':
            _gain_deck_card(state, 'fatigued', events, source='farm')
            _gain_relic(state, _random_relic(state, seed), seed, events)
        elif option == 'farm_search':
            player['gold'] = int(player.get('gold') or 0) + 53
        elif option == 'trade_card':
            card = _deck_card(player, payload)
            if _card_has_tag(card, 'eternal'):
                _fail('ETERNAL_CARD_LOCKED', '永恒牌无法交换或变化')
            candidate_ids = {
                str(item) for item in room.get('trade_candidates', [])
            }
            if str(card.get('instance_id') or '') not in candidate_ids:
                _fail('INVALID_TRADE_CARD', '该牌不在商人本次展示的选项中')
            if _is_story_primary_card(card):
                _pay_gold(player, 50)
            character_id = str(player.get('character_id') or 'common_flower')
            pool = [
                card_id for card_id in story_reward_card_ids(character_id)
                if card_id != card.get('def_id')
            ]
            if not pool:
                _fail('NO_TRANSFORM_CARD', '当前没有可变化为的牌')
            previous_def_id = card['def_id']
            previous_upgraded = bool(card.get('upgraded'))
            card['def_id'] = _rng(state, seed, 'card_trader_result').choice(pool)
            card['upgraded'] = False
            card.pop('modifiers', None)
            events.append({
                'type': 'card_transformed',
                'card_instance_id': card['instance_id'],
                'from_def_id': previous_def_id,
                'from_upgraded': previous_upgraded,
                'to_def_id': card['def_id'],
                'to_upgraded': False,
                'source': 'card_trader',
            })
            result = {
                'zh': f'[[card:{previous_def_id}]]交换为了[[card:{card["def_id"]}]]。',
                'en': f'[[card:{previous_def_id}]] was exchanged for [[card:{card["def_id"]}]].',
            }
            _record_event_progress(room, option, result, stage_id='result')
            room['choices'] = [
                _event_option('trade_continue', '继续前进', 'Continue'),
            ]
            room['options'] = list(room['choices'])
            complete = False
        elif option == 'trade_continue':
            pass
        elif option == 'event_buy':
            if player['gold'] < 35:
                _fail('NOT_ENOUGH_GOLD', '金币不足')
            player['gold'] -= 35
            _upgrade_random_cards(state, 1, seed, events, 'event_upgrade')
        elif option == 'event_help':
            _gain_deck_card(state, 'unrelenting', events, source=event_id)
            player['gold'] += 80
        elif option == 'leave':
            pass
    elif room['type'] == 'shop':
        complete = option == 'leave'
        if option == 'buy_card':
            item = next((item for item in room['cards'] if item['id'] == payload.get('item_id') and not item.get('sold')), None)
            if not item:
                _fail('INVALID_SHOP_CARD', '商店中没有这张牌')
            _pay_gold(player, item['price'])
            _gain_deck_card(state, item['card_id'], events, source='shop')
            item['sold'] = True
            _restock_shop_item(state, item, seed, events, 'card')
        elif option == 'buy_relic':
            item = next((item for item in room['relics'] if item['id'] == payload.get('item_id') and not item.get('sold')), None)
            if not item:
                _fail('INVALID_SHOP_RELIC', '商店中没有该遗物')
            _pay_gold(player, item['price'])
            purchased_relic_id = item['relic_id']
            _gain_relic(state, purchased_relic_id, seed, events)
            item['sold'] = True
            if purchased_relic_id == 'bargaining':
                _apply_new_bargaining_stack_to_shop(room)
            _restock_shop_item(state, item, seed, events, 'relic')
        elif option == 'buy_enchantment_book':
            item = next((
                item for item in room.get('enchantment_books', [])
                if item['id'] == payload.get('item_id') and not item.get('sold')
            ), None)
            if not item:
                _fail('INVALID_SHOP_ENCHANTMENT_BOOK', '商店中没有该附魔书')
            replacement_id = str(payload.get('replace_book_instance_id') or '')
            if (
                len(player.get('enchantment_books') or [])
                >= _enchantment_slot_limit(state)
                and _book_instance(state, replacement_id) is None
            ):
                _fail('ENCHANTMENT_BOOK_SLOTS_FULL', '附魔书槽已满，请选择要丢弃的附魔书')
            _pay_gold(player, item['price'])
            _gain_enchantment_book(
                state,
                item['book_id'],
                events,
                source='shop',
                replace_instance_id=replacement_id,
            )
            item['sold'] = True
        elif option in ('remove_card', 'upgrade_card'):
            if room.get('service_used'):
                _fail('SHOP_SERVICE_ALREADY_USED', '本店的牌组服务已经使用')
            price_key = 'remove_price' if option == 'remove_card' else 'upgrade_price'
            if option == 'remove_card' and _has_relic(state, 'grab_every_card'):
                _fail('CARD_REMOVAL_DISABLED', '见牌就抓使你无法删除牌')
            _pay_gold(player, int(room[price_key]))
            card = _deck_card(player, payload)
            if option == 'remove_card':
                _ensure_card_removable(card)
                player['deck'].remove(card)
                state['shop_removals'] = int(state.get('shop_removals') or 0) + 1
            else:
                if not _card_is_upgradable(card):
                    _fail('CARD_NOT_UPGRADABLE', '请选择一张可升级的牌')
                _upgrade_cards(state, [card], seed, events, 'shop')
                state['shop_upgrades'] = int(state.get('shop_upgrades') or 0) + 1
            room[price_key] += 25
            room['service_used'] = True
        elif option == 'refresh':
            price = max(0, int(room.get('refresh_price') or 25))
            _pay_gold(player, price)
            refreshed = _make_shop(state, seed)
            refreshed['refresh_price'] = price + 25
            state['room'] = refreshed
            room = refreshed
            events.append({
                'type': 'shop_refreshed',
                'price': price,
                'next_price': price + 25,
            })
            complete = False
    if state.get('room') is not None and state['room'].pop('keep_open', False):
        complete = False
    if int(player.get('health') or 0) <= 0:
        _resolve_player_death(state, events)
        if state.get('phase') == 'game_over':
            return
    if complete:
        _complete_current_node(state, events, seed)


def _deck_card(player, payload):
    instance_id = str(payload.get('card_instance_id') or '')
    card = next((item for item in player['deck'] if item['instance_id'] == instance_id), None)
    if not card:
        _fail('INVALID_DECK_CARD', '请选择卡组中的牌')
    return card


def _pay_gold(player, price):
    if int(player.get('gold') or 0) < int(price):
        _fail('NOT_ENOUGH_GOLD', '金币不足')
    player['gold'] -= int(price)


def _choose_reward(state, payload, seed, events):
    if state.get('phase') != 'reward' or not state.get('reward'):
        _fail('NO_REWARD', '当前没有待领取奖励')
    reward = state['reward']
    claims = _reward_claims(reward)
    reward_type = str(payload.get('reward_type') or '').strip().lower()

    def claim_gold():
        if claims['gold']:
            _fail('REWARD_ALREADY_CLAIMED', '该金币奖励已经领取')
        amount = max(0, int(reward.get('gold') or 0))
        state['player']['gold'] += amount
        claims['gold'] = True
        events.append({'type': 'reward_claimed', 'reward_type': 'gold', 'amount': amount})

    def claim_card():
        if claims['card']:
            _fail('REWARD_ALREADY_CLAIMED', '该卡牌奖励已经处理')
        card_id = str(payload.get('card_id') or '')
        if card_id:
            choice = next(
                (
                    item for item in reward.get('cards', [])
                    if (item.get('card_id') if isinstance(item, dict) else item) == card_id
                ),
                None,
            )
            if choice is None:
                _fail('INVALID_REWARD_CARD', '奖励中没有这张牌')
            upgraded = bool(choice.get('upgraded')) if isinstance(choice, dict) else False
            _gain_deck_card(state, card_id, events, upgraded, source='reward')
            reward['selected_card_id'] = card_id
        else:
            if str(reward.get('source') or '') == 'boss_rush_start_cards':
                _fail('CARD_REWARD_REQUIRED', 'Boss Rush 的起始牌奖励必须选择')
            if _has_relic(state, 'grab_every_card'):
                _fail('CARD_REWARD_REQUIRED', '见牌就抓使你无法跳过卡牌奖励')
            reward['card_skipped'] = True
        claims['card'] = True
        events.append({
            'type': 'reward_claimed',
            'reward_type': 'card',
            'card_id': card_id or None,
            'skipped': not bool(card_id),
        })

    def claim_relic():
        if claims['relic']:
            _fail('REWARD_ALREADY_CLAIMED', '该天赋奖励已经领取')
        available = list(reward.get('relics') or [])
        if not available and reward.get('relic'):
            available = [reward['relic']]
        relic_id = str(payload.get('relic_id') or '')
        if not relic_id and available and (len(available) == 1 or not reward_type):
            relic_id = str(available[0])
        if relic_id not in available:
            _fail('INVALID_REWARD_RELIC', '请选择本次奖励中的天赋')
        _gain_relic(state, relic_id, seed, events)
        reward['selected_relic_id'] = relic_id
        claims['relic'] = True
        events.append({
            'type': 'reward_claimed',
            'reward_type': 'relic',
            'relic_id': relic_id,
        })

    def claim_enchantment_book():
        if claims['enchantment_book']:
            _fail('REWARD_ALREADY_CLAIMED', '该附魔书奖励已经处理')
        available = str(reward.get('enchantment_book') or '')
        book_id = str(payload.get('book_id') or '')
        if book_id:
            if book_id != available:
                _fail('INVALID_REWARD_ENCHANTMENT_BOOK', '奖励中没有该附魔书')
            gained = _gain_enchantment_book(
                state,
                book_id,
                events,
                source='reward',
                replace_instance_id=str(
                    payload.get('replace_book_instance_id') or ''
                ),
            )
            reward['selected_enchantment_book_id'] = book_id
            reward['selected_enchantment_book_instance_id'] = gained['instance_id']
        claims['enchantment_book'] = True
        events.append({
            'type': 'reward_claimed',
            'reward_type': 'enchantment_book',
            'book_id': book_id or None,
            'skipped': not bool(book_id),
        })

    def finish_reward():
        source = str(reward.get('source') or '')
        if source:
            round_index = max(1, int(reward.get('round_index') or 1))
            round_total = max(round_index, int(reward.get('round_total') or 1))
            if source == 'boss_rush_boss_elite' and round_index < round_total:
                state['reward'] = _new_boss_rush_elite_reward(
                    state,
                    seed,
                    round_index + 1,
                    round_total,
                )
                events.append({
                    'type': 'boss_rush_elite_reward_started',
                    'round_index': round_index + 1,
                    'round_total': round_total,
                })
            elif round_index < round_total:
                state['reward'] = _new_sequential_card_reward(
                    state,
                    seed,
                    source,
                    round_index + 1,
                    round_total,
                    str(reward.get('room_type') or 'event'),
                )
                events.append({
                    'type': (
                        'blessing_card_reward_started'
                        if source == 'blessing'
                        else 'sequential_card_reward_started'
                    ),
                    'source': source,
                    'round_index': round_index + 1,
                    'round_total': round_total,
                })
            elif source == 'blessing':
                state.pop('blessing_options', None)
                _complete_blessing_node(state, events, seed)
            elif source == 'boss_rush_start_cards':
                state['reward'] = _new_reward(
                    0,
                    [],
                    _random_relic(state, seed),
                    'boss_rush',
                )
                state['reward'].update({
                    'source': 'boss_rush_start_relic',
                    'round_index': 1,
                    'round_total': 1,
                })
                events.append({'type': 'boss_rush_start_relic_reward'})
            elif source == 'boss_rush_start_relic':
                _activate_boss_rush_map(state, seed, events)
            elif source == 'boss_rush_boss_elite':
                _complete_current_node(state, events, seed)
            else:
                _complete_current_node(state, events, seed)
        else:
            _complete_current_node(state, events, seed)

    if not reward_type:
        # Compatibility for old clients and existing engine callers.
        if not claims['gold']:
            claim_gold()
        if not claims['card']:
            claim_card()
        if not claims['relic']:
            claim_relic()
        if not claims['enchantment_book']:
            claim_enchantment_book()
        _complete_current_node(state, events, seed)
        return
    if reward_type == 'gold':
        claim_gold()
    elif reward_type == 'card':
        claim_card()
        if str(reward.get('source') or '') == 'boss_rush_start_cards':
            finish_reward()
    elif reward_type == 'relic':
        claim_relic()
    elif reward_type == 'enchantment_book':
        claim_enchantment_book()
    elif reward_type == 'continue':
        if not all(claims.values()):
            _fail('REWARD_INCOMPLETE', '请先处理全部奖励')
        finish_reward()
    elif reward_type == 'leave':
        if (
            str(reward.get('source') or '') == 'boss_rush_start_cards'
            and not claims['card']
        ):
            _fail('CARD_REWARD_REQUIRED', 'Boss Rush 的起始牌奖励必须选择')
        if _has_relic(state, 'grab_every_card') and not claims['card']:
            _fail('CARD_REWARD_REQUIRED', '见牌就抓使你无法跳过卡牌奖励')
        skipped = [key for key, claimed in claims.items() if not claimed]
        for key in skipped:
            claims[key] = True
        if 'card' in skipped:
            reward['card_skipped'] = True
        events.append({'type': 'reward_left', 'skipped': skipped})
        if (
            str(reward.get('source') or '')
            and str(reward.get('source') or '') != 'boss_rush_boss_elite'
            and int(reward.get('round_index') or 1)
            < int(reward.get('round_total') or 1)
        ):
            reward['round_index'] = int(reward.get('round_total') or 1)
        finish_reward()
    else:
        _fail('INVALID_REWARD_TYPE', '不存在该奖励类型')


def _dev_integer(payload, key, maximum):
    if key not in payload or payload.get(key) in (None, ''):
        return None
    try:
        value = int(payload.get(key))
    except (TypeError, ValueError):
        _fail('INVALID_DEV_VALUE', f'{key} must be an integer')
    if value < 0 or value > maximum:
        _fail('INVALID_DEV_VALUE', f'{key} is outside the allowed range')
    return value



def _dev_give_card(state, payload, events):
    """建议 #334 训练场：给卡组添加任意一张卡（仅开发模式）。

    payload: { card_id: str, upgraded: bool, count: int, to_hand: bool }
    to_hand 且处于战斗中时直接加入手牌（并登记为可打）；否则进卡组。
    """
    card_id = str(payload.get('card_id') or '').strip()
    if not card_id or card_id not in STORY_CARDS:
        _fail('UNKNOWN_CARD', f'未知卡牌: {card_id}')
    count = max(1, min(10, int(payload.get('count') or 1)))
    upgraded = bool(payload.get('upgraded'))
    combat = state.get('combat') if state.get('phase') == 'combat' else None
    to_hand = bool(payload.get('to_hand')) and isinstance(combat, dict)
    for _ in range(count):
        card = _new_card(state, card_id, upgraded=upgraded)
        if to_hand:
            combat['hand'].append(card)
            playable = combat.setdefault('playable_card_ids', [])
            if card['instance_id'] not in playable:
                playable.append(card['instance_id'])
        else:
            state['player']['deck'].append(card)
        events.append({
            'type': 'card_gained',
            'card_id': card_id,
            'upgraded': upgraded,
            'source': 'training',
            'to_hand': to_hand,
        })


def _dev_spawn_boss(state, payload, seed, events):
    """建议 #334 训练场：直接进入与指定 boss 的战斗（仅开发模式）。

    payload: { enemy_id: str } — STORY_ENEMIES 里的任意 boss id
    """
    enemy_id = str(payload.get('enemy_id') or '').strip()
    if enemy_id not in STORY_ENEMIES:
        _fail('UNKNOWN_ENEMY', f'未知生物: {enemy_id}')
    # 复用 _start_combat（带完整的战斗状态初始化、手牌抽取）
    node = {'type': 'training', 'enemy_health_multiplier': 1}
    _start_combat(state, node, seed, events, encounter_override=[{'def_id': enemy_id}])
    events.append({'type': 'training_combat_start', 'enemy_id': enemy_id})


def _dev_set_values(state, payload, events):
    limits = {
        'health': 999999,
        'elixir': 2147483647,
        'magic': 2147483647,
        'gold': 999999999,
    }
    values = {
        key: _dev_integer(payload, key, maximum)
        for key, maximum in limits.items()
    }
    values = {key: value for key, value in values.items() if value is not None}
    if not values:
        _fail('NO_DEV_VALUES', '没有需要修改的数值')
    player = state['player']
    for key in ('health', 'elixir', 'magic', 'gold'):
        if key in values:
            player[key] = values[key]
    combat = state.get('combat')
    if isinstance(combat, dict):
        for key in ('elixir', 'magic'):
            if key in values:
                combat[key] = values[key]
    events.append({'type': 'dev_values_set', 'values': values})


def _dev_jump_node(state, payload, seed, events):
    node_id = str(payload.get('node_id') or '').strip()
    nodes = _node_lookup(state)
    target = nodes.get(node_id)
    if not target:
        _fail('UNKNOWN_DEV_NODE', '不存在该关卡')
    if int(target.get('floor') or 0) <= 1 or target.get('type') == 'blessing':
        _fail('DEV_BLESSING_JUMP_UNSUPPORTED', '第一层请使用重置地图')
    target_floor = int(target['floor'])
    for node in nodes.values():
        node_floor = int(node.get('floor') or 0)
        node['status'] = 'completed' if node_floor < target_floor else 'locked'
    state['phase'] = 'map'
    state['completed'] = False
    state['current_floor'] = target_floor
    state['current_node_id'] = node_id
    state['combat'] = None
    state['room'] = None
    state['reward'] = None
    target['status'] = 'available'
    events.append({'type': 'dev_node_jump', 'node_id': node_id, 'floor': target_floor, 'room_type': target.get('type')})
    _enter_node(state, {'node_id': node_id}, seed, events)


def build_story_admin_jump_state(
    source_state,
    seed,
    *,
    stage=None,
    floor=None,
    node_id='',
    node_index=0,
    biome='',
):
    """Build a legal solo state at a requested stage/floor for admin tooling."""

    from story_mode import STORY_STAGES, generate_boss_rush_map, generate_story_map

    state = copy.deepcopy(source_state or {})
    _normalize_legacy_story_state(state)
    journey_mode = str(state.get('journey_mode') or 'standard')
    target_stage = int(stage if stage is not None else state.get('stage') or 1)
    if target_stage < 1 or target_stage > len(STORY_STAGES):
        _fail('INVALID_DEV_STAGE', f'阶段必须在 1-{len(STORY_STAGES)} 之间')
    allowed_biomes = tuple(STORY_STAGES[target_stage - 1]['biomes'])
    target_biome = str(biome or '').strip() or (
        str(state.get('biome') or '') if target_stage == int(state.get('stage') or 1) else ''
    )
    if target_biome not in allowed_biomes:
        target_biome = allowed_biomes[0]
    difficulty = _difficulty(state)
    story_map = (
        generate_boss_rush_map(seed, target_stage, target_biome, difficulty)
        if journey_mode == 'boss_rush'
        else generate_story_map(seed, target_stage, target_biome, difficulty)
    )
    state['stage'] = target_stage
    state['biome'] = target_biome
    state['map'] = story_map
    state['stage_normal_battles'] = 0
    state['completed'] = False
    state['combat'] = None
    state['room'] = None
    state['reward'] = None
    for key in (
        'pending_deck_operations', 'blessing_options', 'easy_relic_options',
        'recovery_checkpoint', 'floor_entry_checkpoint',
    ):
        state.pop(key, None)
    _prepare_boss_node_encounters(state, seed)

    floors = list(story_map.get('floors') or [])
    if not floors:
        _fail('INVALID_DEV_MAP', '目标阶段没有可用地图')
    if node_id and floor is None:
        target_floor_data = next(
            (
                floor_data for floor_data in floors
                if any(
                    str(item.get('id') or '') == str(node_id)
                    for item in floor_data.get('nodes') or []
                )
            ),
            None,
        )
        if target_floor_data is None:
            _fail('UNKNOWN_DEV_NODE', '目标阶段不存在该房间')
    elif floor is None:
        target_floor_data = floors[0]
    else:
        requested_floor = int(floor)
        target_floor_data = next(
            (item for item in floors if int(item.get('floor') or 0) == requested_floor),
            None,
        )
        if target_floor_data is None and journey_mode == 'boss_rush' and 1 <= requested_floor <= len(floors):
            target_floor_data = floors[requested_floor - 1]
        if target_floor_data is None:
            available = ','.join(str(item.get('floor')) for item in floors)
            _fail('INVALID_DEV_FLOOR', f'目标阶段可用层数：{available}')
    target_nodes = list(target_floor_data.get('nodes') or [])
    if not target_nodes:
        _fail('INVALID_DEV_FLOOR', '目标层没有房间')
    if node_id:
        target = next(
            (item for item in target_nodes if str(item.get('id') or '') == str(node_id)),
            None,
        )
        if target is None:
            _fail('UNKNOWN_DEV_NODE', '目标层不存在该房间')
    else:
        try:
            target = target_nodes[int(node_index)]
        except (IndexError, TypeError, ValueError):
            _fail('INVALID_DEV_NODE_INDEX', f'房间序号必须在 0-{len(target_nodes) - 1} 之间')

    target_floor = int(target['floor'])
    for item in (node for floor_data in floors for node in floor_data.get('nodes') or []):
        item_floor = int(item.get('floor') or 0)
        item['status'] = 'completed' if item_floor < target_floor else 'locked'
    state['current_floor'] = target_floor
    state['current_node_id'] = target['id']

    if target.get('type') == 'blessing':
        target['status'] = 'current'
        _prepare_blessing(state, seed, f'admin-stage:{target_stage}')
        events = _StoryEventList(state)
        events.append({
            'type': 'dev_stage_jump',
            'stage': target_stage,
            'floor': target_floor,
            'node_id': target['id'],
        })
        events.capture_pending()
        finalized = _finalize_story_events(state, events)
        state['last_events'] = finalized[-40:]
        return state, finalized

    state['phase'] = 'map'
    target['status'] = 'available'
    jumped, events = apply_story_action(
        state,
        'dev_jump_node',
        {'node_id': target['id']},
        seed,
    )
    return jumped, events


def _story_event_target_ids(event):
    targets = event.get('target_ids')
    if isinstance(targets, (list, tuple)):
        return [str(target) for target in targets if target not in (None, '')]
    if event.get('target_id') not in (None, ''):
        return [str(event['target_id'])]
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


def _story_event_actor_id(event):
    if event.get('actor_id') not in (None, ''):
        return str(event['actor_id'])
    event_type = str(event.get('type') or '')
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


def _story_event_presentation(event):
    presentation = event.get('presentation')
    result = dict(presentation) if isinstance(presentation, dict) else {}
    event_type = str(event.get('type') or '')
    defaults = {
        'card_played': {'motion': 'card'},
        'player_damage': {'motion': 'hit', 'float': 'damage'},
        'enemy_damage': {'motion': 'hit', 'float': 'damage'},
        'enemy_gain': {'motion': 'gain', 'float': 'gain'},
        'enemy_heal': {'motion': 'recover', 'float': 'heal'},
        'enemy_summoned': {'motion': 'summon'},
        'enemy_withered': {'motion': 'status', 'float': 'status'},
        'enemy_defeated': {'motion': 'defeat'},
        'heal': {'motion': 'recover', 'float': 'heal'},
        'shield': {'motion': 'gain', 'float': 'shield'},
        'status': {'motion': 'status', 'float': 'status'},
        'draw': {'motion': 'draw'},
        'card_created': {'motion': 'insert'},
        'cards_created': {'motion': 'insert'},
        'enemy_card_added': {'motion': 'insert'},
        'card_discarded': {'motion': 'discard'},
        'card_exiled': {'motion': 'exile'},
        'equipment_added': {'motion': 'equipment'},
    }
    if event_type == 'enemy_damage' and bool(event.get('lethal')):
        defaults['enemy_damage'] = {'motion': 'none', 'float': 'none'}
    for key, value in defaults.get(event_type, {}).items():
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
    from collections import OrderedDict as _OD
    card_names = _OD()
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
        actor_id = _story_event_actor_id(event)
        event.setdefault('actor_id', actor_id)
        event.setdefault('target_ids', _story_event_target_ids(event))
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
        event['presentation'] = _story_event_presentation(event)
        finalized.append(event)
    state['presentation_event_counter'] = counter
    return finalized


def apply_story_action(source_state, action_type, payload, seed):
    state = copy.deepcopy(source_state or {})
    _normalize_legacy_story_state(state)
    payload = payload if isinstance(payload, dict) else {}
    events = _StoryEventList(state)
    action_type = str(action_type or '').strip().lower()
    # 开发人员模式按“旅程”开启：只有开始新旅程时勾选了开发模式的存档
    # 才能执行 dev_* 操作；普通旅程即使账号有权限也不接受。
    if action_type.startswith('dev_') and not state.get('dev_mode'):
        _fail('DEV_TOOLS_DISABLED', '未找到此功能')
    previous_phase = str(state.get('phase') or '')
    pending_operations = state.get('pending_deck_operations')
    if (
        isinstance(pending_operations, list)
        and pending_operations
        and action_type not in (
            'resolve_deck_operation',
            'discard_enchantment_book',
            'dev_set_values',
            'dev_give_card',
            'restart_floor',
            'surrender',
        )
    ):
        _fail('DECK_OPERATION_PENDING', '请先处理待选择的牌组操作')
    pending_card_choice = (state.get('combat') or {}).get('pending_card_choice')
    if (
        isinstance(pending_card_choice, dict)
        and action_type not in (
            'resolve_card_choice',
            'discard_enchantment_book',
            'dev_set_values',
            'dev_give_card',
            'dev_spawn_boss',
            'restart_floor',
            'surrender',
        )
    ):
        _fail('CARD_CHOICE_PENDING', '请先处理待选择的卡牌')
    handlers = {
        'start_journey': lambda: _start_journey(state, payload, seed, events),
        'choose_easy_relic': lambda: _choose_easy_relic(state, payload, seed, events),
        'choose_blessing': lambda: _choose_blessing(state, payload, seed, events),
        'enter_node': lambda: _enter_node(state, payload, seed, events),
        'resume_node': lambda: _restore_recovery_checkpoint(state, events),
        'restart_floor': lambda: _restore_floor_entry_checkpoint(state, events),
        'opening_redraw': lambda: _resolve_opening_redraw(state, payload, seed, events),
        'resolve_card_choice': lambda: _resolve_pending_card_choice(state, payload, seed, events),
        'play_card': lambda: _play_card(state, payload, seed, events),
        'end_turn': lambda: _end_turn(state, seed, events, payload),
        'choose_reward': lambda: _choose_reward(state, payload, seed, events),
        'resolve_room': lambda: _resolve_room(state, payload, seed, events),
        'choose_stage': lambda: _resolve_stage_choice(state, payload, seed, events),
        'resolve_deck_operation': lambda: _resolve_deck_operation(state, payload, seed, events),
        'use_enchantment_book': lambda: _use_enchantment_book(state, payload, seed, events),
        'discard_enchantment_book': lambda: _discard_enchantment_book(state, payload, events),
        'surrender': lambda: _surrender_run(state, events),
        'dev_set_values': lambda: _dev_set_values(state, payload, events),
        'dev_give_card': lambda: _dev_give_card(state, payload, events),
        'dev_spawn_boss': lambda: _dev_spawn_boss(state, payload, seed, events),
        'dev_jump_node': lambda: _dev_jump_node(state, payload, seed, events),
    }
    handler = handlers.get(action_type)
    if not handler:
        _fail('UNKNOWN_ACTION', '未知故事操作')
    handler()
    if action_type == 'enter_node':
        _route_log_entered(state)
    # A checkpoint restored by this action can itself come from an older run.
    _normalize_legacy_story_state(state)
    _refresh_combat_projections(state)
    # 反馈 #363：卡组变化日志只记旅程级变化。战斗内的获取/放逐（虚无放逐、
    # 魔法球等临时入手牌）是战斗机制，写进去会把 20 条上限刷爆，真正有用
    # 的卡组变化被挤掉。
    _extract_deck_log(state, events, combat_scoped=str(state.get('phase') or '') == 'combat')
    phase = str(state.get('phase') or '')
    if action_type in ('enter_node', 'dev_jump_node') and phase in ('combat', 'room', 'reward'):
        _capture_floor_entry_checkpoint(state)
    if phase in ('combat', 'room', 'reward'):
        checkpoint_kind = None
        if action_type in ('enter_node', 'dev_jump_node'):
            checkpoint_kind = f'{phase}_entry'
        elif previous_phase != phase:
            checkpoint_kind = f'{phase}_entry'
        elif phase == 'combat' and action_type != 'resume_node':
            # Every accepted combat action leaves a complete, server-authoritative
            # state. Refresh recovery must resume here instead of rewinding the
            # whole encounter and losing piles such as the exile pile.
            checkpoint_kind = 'combat_progress'
        elif action_type == 'resolve_room' and phase == 'room':
            checkpoint_kind = 'room_progress'
        elif action_type == 'choose_reward' and phase == 'reward':
            checkpoint_kind = 'reward_progress'
        elif action_type == 'resolve_deck_operation' and phase in ('room', 'reward'):
            checkpoint_kind = f'{phase}_progress'
        if checkpoint_kind:
            _capture_recovery_checkpoint(state, checkpoint_kind)
    else:
        state.pop('recovery_checkpoint', None)
    events.capture_pending()
    events = _finalize_story_events(state, events)
    state['last_events'] = events[-40:]
    return state, events
