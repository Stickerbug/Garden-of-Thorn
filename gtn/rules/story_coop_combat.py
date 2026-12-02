"""Validate historical cooperative combat states and their action receipts."""

from copy import deepcopy
import re

from gtn.rules.story_coop import validate_story_state_v10


COOP_COMBAT_HERO_TURN = 'heroes'
COOP_COMBAT_ENEMY_TURN = 'enemies'
COOP_COMBAT_ENDED = 'ended'

_COMBAT_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{1,96}$')
_ACTION_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{8,128}$')
_ACTION_TYPE_RE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_REQUEST_FINGERPRINT_RE = re.compile(r'^[0-9a-f]{64}$')
_ACTION_RECEIPT_FIELDS = frozenset({
    'action_id',
    'actor_user_id',
    'actor_seat',
    'action_type',
    'combat_id',
    'combat_round',
    'action_sequence',
    'request_fingerprint',
})


class CoopCombatError(ValueError):
    """Stable pure-engine failure suitable for transport error mapping."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def _fail(code, message):
    raise CoopCombatError(code, message)


def _strict_int(value, *, code, label, minimum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(code, f'{label}必须是整数')
    if minimum is not None and value < minimum:
        _fail(code, f'{label}不能小于 {minimum}')
    return value


def _normalize_combat_id(value):
    combat_id = str(value or '').strip()
    if not _COMBAT_ID_RE.fullmatch(combat_id):
        _fail('INVALID_COMBAT_ID', '协作战斗标识无效')
    return combat_id


def _living_seats(state):
    return [
        int(member['seat'])
        for member in state['party']['members']
        if int(state['players'][str(member['seat'])].get('health') or 0) > 0
    ]


def _living_enemies(state):
    return [
        enemy
        for enemy in state['combat']['enemies']
        if int(enemy.get('health') or 0) > 0
    ]


def _validate_seat_state(seat_key, seat_state):
    if not isinstance(seat_state, dict):
        _fail('INVALID_SEAT_STATES', f'席位 {seat_key} 的战斗状态无效')
    for field, label in (('elixir', '灵药'), ('magic', '魔法'), ('shield', '护盾')):
        _strict_int(
            seat_state.get(field),
            code='INVALID_SEAT_STATES',
            label=f'席位 {seat_key} 的{label}',
            minimum=0,
        )
    if not isinstance(seat_state.get('statuses'), dict):
        _fail('INVALID_SEAT_STATES', f'席位 {seat_key} 的状态集无效')
    for zone in ('hand', 'draw_pile', 'discard_pile', 'exile_pile', 'equipment'):
        if not isinstance(seat_state.get(zone), list):
            _fail('INVALID_SEAT_STATES', f'席位 {seat_key} 的 {zone} 区域无效')


def _normalize_intent(intent):
    if intent is None:
        intent = {'kind': 'idle'}
    if not isinstance(intent, dict):
        _fail('INVALID_ENEMY_INTENT', '敌人意图无效')
    normalized = deepcopy(intent)
    kind = str(normalized.get('kind') or 'idle').strip().lower()
    if kind not in {'attack', 'attack_all', 'idle'}:
        _fail('UNSUPPORTED_ENEMY_INTENT', f'暂不支持敌人意图 {kind}')
    normalized['kind'] = kind
    if kind in {'attack', 'attack_all'}:
        amount = normalized.get('amount', 0)
        hits = normalized.get('hits', 1)
        _strict_int(amount, code='INVALID_ENEMY_INTENT', label='敌人伤害', minimum=0)
        _strict_int(hits, code='INVALID_ENEMY_INTENT', label='敌人攻击次数', minimum=1)
        normalized['amount'] = amount
        normalized['hits'] = hits
    if kind != 'attack':
        normalized.pop('target_seat', None)
    return normalized


def _validate_action_receipts(state):
    coordination = state['coordination']
    receipts = coordination.get('action_receipts')
    if not isinstance(receipts, dict):
        _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执无效')
    current_sequence = coordination.get('action_sequence')
    member_seats = {
        member['user_id']: member['seat']
        for member in state['party']['members']
    }
    seen_sequences = set()
    for receipt_key, receipt in receipts.items():
        if (
            not isinstance(receipt_key, str)
            or not isinstance(receipt, dict)
            or set(receipt) != _ACTION_RECEIPT_FIELDS
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执结构无效')
        action_id = receipt['action_id']
        actor_user_id = receipt['actor_user_id']
        actor_seat = receipt['actor_seat']
        action_type = receipt['action_type']
        combat_id = receipt['combat_id']
        combat_round = receipt['combat_round']
        action_sequence = receipt['action_sequence']
        request_fingerprint = receipt['request_fingerprint']
        if not isinstance(action_id, str) or not _ACTION_ID_RE.fullmatch(action_id):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执标识无效')
        if isinstance(actor_user_id, bool) or not isinstance(actor_user_id, int):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执账号无效')
        if isinstance(actor_seat, bool) or not isinstance(actor_seat, int):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执席位无效')
        if member_seats.get(actor_user_id) != actor_seat:
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执行动者与队伍不一致')
        if receipt_key != f'{actor_user_id}:{action_id}':
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执键无效')
        if (
            not isinstance(action_type, str)
            or not _ACTION_TYPE_RE.fullmatch(action_type)
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执类型无效')
        if (
            not isinstance(combat_id, str)
            or not _COMBAT_ID_RE.fullmatch(combat_id)
            or combat_id != combat_id.strip()
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执战斗标识无效')
        if (
            isinstance(combat_round, bool)
            or not isinstance(combat_round, int)
            or combat_round < 1
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执回合无效')
        if (
            isinstance(action_sequence, bool)
            or not isinstance(action_sequence, int)
            or action_sequence < 1
            or action_sequence > current_sequence
            or action_sequence in seen_sequences
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执序号无效')
        seen_sequences.add(action_sequence)
        if (
            not isinstance(request_fingerprint, str)
            or not _REQUEST_FINGERPRINT_RE.fullmatch(request_fingerprint)
        ):
            _fail('INVALID_ACTION_RECEIPTS', '协作战斗动作回执指纹无效')


def validate_coop_combat_state(state):
    """Validate multiplayer combat invariants on a persisted transaction state."""

    validate_story_state_v10(state, expected_mode='coop')
    combat = state.get('combat')
    if not isinstance(combat, dict):
        _fail('INVALID_COMBAT_STATE', '协作战斗状态无效')
    stored_combat_id = combat.get('id')
    normalized_combat_id = _normalize_combat_id(stored_combat_id)
    if stored_combat_id != normalized_combat_id:
        _fail('INVALID_COMBAT_ID', '协作战斗标识必须以规范字符串存储')
    round_number = combat.get('round')
    _strict_int(round_number, code='INVALID_COMBAT_ROUND', label='战斗回合', minimum=1)
    turn = str(combat.get('turn') or '')
    if turn not in {COOP_COMBAT_HERO_TURN, COOP_COMBAT_ENEMY_TURN, COOP_COMBAT_ENDED}:
        _fail('INVALID_COMBAT_TURN', '协作战斗阶段无效')
    outcome = combat.get('outcome')
    if outcome not in {None, 'victory', 'defeat'}:
        _fail('INVALID_COMBAT_OUTCOME', '协作战斗结果无效')
    if (turn == COOP_COMBAT_ENDED) != (outcome is not None):
        _fail('INVALID_COMBAT_OUTCOME', '协作战斗结束状态与结果不一致')
    phase = state.get('phase')
    if outcome is None and phase != 'combat':
        _fail('INVALID_COMBAT_PHASE', '进行中的协作战斗必须处于 combat 阶段')
    if outcome == 'victory' and phase != 'combat':
        _fail('INVALID_COMBAT_PHASE', '已胜利的头部战斗状态必须保留 combat 阶段')
    if outcome == 'defeat' and phase != 'game_over':
        _fail('INVALID_COMBAT_PHASE', '已失败的协作战斗必须处于 game_over 阶段')
    player_keys = set(state['players'])
    seat_states = combat.get('seat_states')
    if not isinstance(seat_states, dict) or set(seat_states) != player_keys:
        _fail('INVALID_SEAT_STATES', '战斗席位私有区与队伍席位不一致')
    for seat_key, player in state['players'].items():
        max_health = player.get('max_health')
        health = player.get('health')
        _strict_int(max_health, code='INVALID_PLAYER_HEALTH', label='玩家最大生命', minimum=1)
        _strict_int(health, code='INVALID_PLAYER_HEALTH', label='玩家生命', minimum=0)
        if health > max_health:
            _fail('INVALID_PLAYER_HEALTH', '玩家生命无效')
        _validate_seat_state(seat_key, seat_states[seat_key])
    enemies = combat.get('enemies')
    if not isinstance(enemies, list) or not enemies:
        _fail('INVALID_ENEMIES', '协作战斗敌人列表无效')
    enemy_ids = []
    for enemy in enemies:
        if not isinstance(enemy, dict):
            _fail('INVALID_ENEMY', '敌人状态无效')
        enemy_id = enemy.get('id')
        if not isinstance(enemy_id, str) or not _COMBAT_ID_RE.fullmatch(enemy_id):
            _fail('INVALID_ENEMY_ID', '敌人标识无效')
        enemy_ids.append(enemy_id)
        max_health = enemy.get('max_health')
        health = enemy.get('health')
        _strict_int(max_health, code='INVALID_ENEMY_HEALTH', label='敌人最大生命', minimum=1)
        _strict_int(health, code='INVALID_ENEMY_HEALTH', label='敌人生命', minimum=0)
        if health > max_health:
            _fail('INVALID_ENEMY_HEALTH', '敌人生命不能超过最大生命')
        for field, label in (
            ('shield', '敌人护盾'),
            ('power', '敌人力量'),
            ('move_index', '敌人行动序号'),
            ('static', '敌人静电'),
        ):
            if field in enemy:
                _strict_int(
                    enemy.get(field),
                    code='INVALID_ENEMY_STATE',
                    label=label,
                    minimum=0,
                )
        stored_intent = enemy.get('intent')
        intent = _normalize_intent(stored_intent)
        if stored_intent != intent:
            _fail('INVALID_ENEMY_INTENT', '敌人意图必须以规范结构存储')
        if intent.get('kind') == 'attack':
            target = intent.get('target_seat')
            if isinstance(target, bool) or not isinstance(target, int) or str(target) not in player_keys:
                _fail('INVALID_ENEMY_TARGET', '单体攻击必须锁定有效席位')
    if len(set(enemy_ids)) != len(enemy_ids):
        _fail('INVALID_ENEMY_ID', '敌人标识不能重复')
    _validate_action_receipts(state)
    coordination = state['coordination']
    ready = coordination.get('combat_ready_seats', [])
    living = _living_seats(state)
    if any(seat not in living for seat in ready):
        _fail('INVALID_COMBAT_READY_STATE', '倒地席位不能处于战斗准备状态')
    ready_round = coordination.get('combat_ready_round')
    if turn == COOP_COMBAT_HERO_TURN and ready_round != round_number:
        _fail('INVALID_COMBAT_READY_STATE', '战斗准备状态不属于当前回合')
    if turn == COOP_COMBAT_ENDED and (ready or ready_round is not None):
        _fail('INVALID_COMBAT_READY_STATE', '已结束战斗不能保留准备状态')
    living_seats = _living_seats(state)
    living_enemies = _living_enemies(state)
    if outcome is None and (not living_seats or not living_enemies):
        _fail('INVALID_COMBAT_OUTCOME', '进行中的战斗必须同时存在存活成员与敌人')
    if outcome == 'victory' and (not living_seats or living_enemies):
        _fail('INVALID_COMBAT_OUTCOME', '协作战斗胜利状态无效')
    if outcome == 'defeat' and living_seats:
        _fail('INVALID_COMBAT_OUTCOME', '协作战斗失败状态无效')
    return True
