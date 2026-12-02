"""Validate saved runs from the retired cooperative story modes."""

from copy import deepcopy
import hashlib
import json
import math
import re

from gtn.content.story.story_content import (
    STORY_ENCHANTMENT_BOOKS,
    STORY_RULES,
)
from gtn.content.story_coop_content import (
    COOP_CHEST_RELIC_IDS,
    COOP_CONTENT_FINGERPRINT,
    COOP_OPENING_BLESSING_IDS,
    COOP_REWARD_CARD_IDS,
    COOP_SHOP_CARD_IDS,
    COOP_SHOP_RELIC_IDS,
    COOP_STORY_CONTENT,
    COOP_SUPPORTED_CARD_IDS,
    COOP_SUPPORTED_RELIC_IDS,
    CoopStoryContentError,
    validate_compiled_coop_event_definition,
)
from gtn.rules.story_mode import STORY_CONTENT_VERSION, STORY_RULES_VERSION, generate_story_map
from gtn.rules.story_coop import validate_story_state_v10
from gtn.rules.story_coop_combat import (
    CoopCombatError,
    validate_coop_combat_state,
)


COOP_INTRO_COMBAT_ID = 'garden-intro-001'
COOP_INTRO_ENCOUNTER_ID = 'garden_soldier_ant'
COOP_SECOND_ENCOUNTER_ID = 'garden_thorn_beetle_pair'
COOP_DEMO_MAX_ENCOUNTERS = 2
COOP_LEGACY_CONTENT_VERSION = STORY_CONTENT_VERSION
COOP_STAGE1_REST_CONTENT_VERSION = f'{STORY_CONTENT_VERSION}-coop-stage1-rest-1'
COOP_STAGE1_GARDEN_V1_CONTENT_VERSION = f'{STORY_CONTENT_VERSION}-coop-stage1-garden-1'
COOP_STAGE1_OPENING_V1_CONTENT_VERSION = f'{STORY_CONTENT_VERSION}-coop-stage1-garden-opening-1'
COOP_SHARED_CONTENT_VERSION_RE = re.compile(
    r'[A-Za-z0-9._:-]+-coop-(?:stage1-shared-content|full-journey)-1-[0-9a-f]{12}'
)
COOP_STAGE1_CONTRACT_VERSION = 3
COOP_STAGE1_MAX_FLOOR = 16
COOP_STAGE1_DIFFICULTIES = ('normal', 'hard', 'lunatic')
COOP_STAGE1_SUPPORTED_NODE_TYPES = frozenset({
    'combat',
    'elite',
    'rest',
    'chest',
    'shop',
    'event',
    'boss',
})
COOP_GARDEN_EVENT_ID = 'coop_garden_crossroads'
COOP_STORY_STAGES = {
    1: {
        'biome': 'garden',
        'name': {'zh': '花园', 'en': 'Garden'},
        'complete_title': {'zh': '花园阶段完成', 'en': 'Garden Stage Complete'},
    },
    2: {
        'biome': 'jungle',
        'name': {'zh': '丛林', 'en': 'Jungle'},
        'complete_title': {'zh': '丛林阶段完成', 'en': 'Jungle Stage Complete'},
    },
    3: {
        'biome': 'factory',
        'name': {'zh': '工厂', 'en': 'Factory'},
        'complete_title': {'zh': '神秘人物', 'en': 'Mysterious Person'},
    },
}
COOP_FINAL_STAGE = max(COOP_STORY_STAGES)
COOP_ADAPTED_EVENT_DEFINITIONS = {
    'jungle': {
        'id': 'coop_jungle_waystation',
        'title': {'zh': '藤蔓驿站', 'en': 'Vine Waystation'},
        'description': {
            'zh': '潮湿的驿站里还留着一些可共同使用的补给。',
            'en': 'A damp waystation still holds supplies the party can share.',
        },
        'speaker': {'zh': '藤蔓驿站', 'en': 'Vine Waystation'},
        'portrait': 'jungle',
        'biomes': ('jungle',),
        'modes': ('coop',),
        'coop': {
            'enabled': True,
            'policy': 'unanimous_required',
            'effect_scope': 'all_players',
        },
        'options': (
            {
                'id': 'rest',
                'label': {'zh': '整顿队伍', 'en': 'Regroup'},
                'description': {'zh': '团队每位成员回复18H。', 'en': 'Each member recovers 18 H.'},
                'effects': ({'type': 'heal', 'amount': 18},),
            },
            {
                'id': 'forage',
                'label': {'zh': '搜寻物资', 'en': 'Forage'},
                'description': {'zh': '团队每位成员获得38G。', 'en': 'Each member gains 38 G.'},
                'effects': ({'type': 'gold', 'amount': 38},),
            },
        ),
    },
    'factory': {
        'id': 'coop_factory_salvage',
        'title': {'zh': '废料传送带', 'en': 'Salvage Conveyor'},
        'description': {
            'zh': '停摆的传送带上散落着还能使用的零件。',
            'en': 'Useful parts remain scattered across a stalled conveyor.',
        },
        'speaker': {'zh': '废料传送带', 'en': 'Salvage Conveyor'},
        'portrait': 'factory',
        'biomes': ('factory',),
        'modes': ('coop',),
        'coop': {
            'enabled': True,
            'policy': 'unanimous_required',
            'effect_scope': 'all_players',
        },
        'options': (
            {
                'id': 'repair',
                'label': {'zh': '修复护具', 'en': 'Repair Gear'},
                'description': {'zh': '团队每位成员回复20H。', 'en': 'Each member recovers 20 H.'},
                'effects': ({'type': 'heal', 'amount': 20},),
            },
            {
                'id': 'salvage',
                'label': {'zh': '拆取零件', 'en': 'Salvage Parts'},
                'description': {'zh': '团队每位成员获得45G。', 'en': 'Each member gains 45 G.'},
                'effects': ({'type': 'gold', 'amount': 45},),
            },
        ),
    },
}
COOP_ADAPTED_ENCOUNTERS = {
    ('jungle', 'combat'): (
        'coop_jungle_patrol',
        ({'slug': 'termite-scout', 'def_id': 'coop_jungle_termite_scout',
          'name': {'zh': '协作白蚁斥候', 'en': 'Co-op Termite Scout'},
          'image_url': '/static/assets/story-enemies/soldier-termite.svg',
          'health': 62, 'intent': {'kind': 'attack', 'amount': 8, 'hits': 1}},),
    ),
    ('jungle', 'elite'): (
        'coop_jungle_elite',
        ({'slug': 'canopy-stalker', 'def_id': 'coop_canopy_stalker',
          'name': {'zh': '协作树冠猎手', 'en': 'Co-op Canopy Stalker'},
          'image_url': '/static/assets/story-enemies/stickbug.svg',
          'health': 150, 'intent': {'kind': 'attack', 'amount': 12, 'hits': 1}},),
    ),
    ('jungle', 'boss'): (
        'coop_jungle_boss',
        ({'slug': 'centipede-warden', 'def_id': 'coop_centipede_warden',
          'name': {'zh': '协作百足守卫', 'en': 'Co-op Centipede Warden'},
          'image_url': '/static/assets/story-enemies/evil-centipede-head.svg',
          'health': 270, 'intent': {'kind': 'attack_all', 'amount': 10, 'hits': 1}},),
    ),
    ('factory', 'combat'): (
        'coop_factory_patrol',
        ({'slug': 'mechanical-crab', 'def_id': 'coop_mechanical_crab_sentry',
          'name': {'zh': '协作机械蟹哨兵', 'en': 'Co-op Mechanical Crab Sentry'},
          'image_url': '/static/assets/story-enemies/mechanical-crab.svg',
          'health': 190, 'intent': {'kind': 'attack', 'amount': 13, 'hits': 1}},),
    ),
    ('factory', 'elite'): (
        'coop_factory_elite',
        ({'slug': 'mechanical-wasp', 'def_id': 'coop_mechanical_wasp_guard',
          'name': {'zh': '协作机械蜂守卫', 'en': 'Co-op Mechanical Wasp Guard'},
          'image_url': '/static/assets/story-enemies/mechanical-wasp.svg',
          'health': 245, 'intent': {'kind': 'attack_all', 'amount': 11, 'hits': 1}},),
    ),
    ('factory', 'boss'): (
        'coop_factory_boss',
        ({'slug': 'mechanical-flower', 'def_id': 'coop_mechanical_flower_core',
          'name': {'zh': '协作机械花核心', 'en': 'Co-op Mechanical Flower Core'},
          'image_url': '/static/assets/story-enemies/mechanical-flower.svg',
          'health': 480, 'intent': {'kind': 'attack_all', 'amount': 15, 'hits': 1}},),
    ),
}
_COOP_ADAPTED_MANIFEST = {
    'events': COOP_ADAPTED_EVENT_DEFINITIONS,
    'encounters': {
        f'{biome}:{room_type}': value
        for (biome, room_type), value in COOP_ADAPTED_ENCOUNTERS.items()
    },
}
COOP_FULL_JOURNEY_FINGERPRINT = hashlib.sha256(
    (
        COOP_CONTENT_FINGERPRINT
        + json.dumps(
            _COOP_ADAPTED_MANIFEST,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(',', ':'),
        )
    ).encode('utf-8')
).hexdigest()
COOP_STORY_CONTENT_VERSION = (
    f'{STORY_CONTENT_VERSION}-coop-full-journey-1-'
    f'{COOP_FULL_JOURNEY_FINGERPRINT[:12]}'
)
COOP_STAGE1_OPENING_CONTENT_VERSIONS = frozenset({
    COOP_STAGE1_OPENING_V1_CONTENT_VERSION,
    COOP_STORY_CONTENT_VERSION,
})
COOP_STAGE1_CONTENT_VERSIONS = frozenset({
    COOP_STAGE1_REST_CONTENT_VERSION,
    COOP_STAGE1_GARDEN_V1_CONTENT_VERSION,
    *COOP_STAGE1_OPENING_CONTENT_VERSIONS,
})
COOP_LEGACY_GARDEN_EVENT_DEFINITION = {
    'title': {'zh': '岔路上的园丁车', 'en': "Gardener's Cart"},
    'description': {
        'zh': '一辆废弃园丁车挡在路边。你们必须共同决定如何利用剩余物资。',
        'en': 'An abandoned gardener cart offers one shared choice.',
    },
    'coop': {
        'policy': 'unanimous_then_seeded_random',
        'effect_scope': 'all_players',
    },
    'options': [
        {
            'id': 'mend',
            'label': {'zh': '修整工具', 'en': 'Mend the Tools'},
            'description': {'zh': '团队每位成员回复15H。', 'en': 'Each member recovers 15 H.'},
            'effects': [{'type': 'heal', 'amount': 15}],
        },
        {
            'id': 'supplies',
            'label': {'zh': '搜集物资', 'en': 'Gather Supplies'},
            'description': {'zh': '团队每位成员获得30G。', 'en': 'Each member gains 30 G.'},
            'effects': [{'type': 'gold', 'amount': 30}],
        },
        {
            'id': 'risk',
            'label': {'zh': '冒险拆解', 'en': 'Risky Salvage'},
            'description': {
                'zh': '团队每位成员失去8H（最低保留1H），并获得60G。',
                'en': 'Each member loses 8 H, but not below 1 H, and gains 60 G.',
            },
            'effects': [
                {'type': 'health_loss', 'amount': 8, 'nonlethal': True},
                {'type': 'gold', 'amount': 60},
            ],
            'requires_confirmation': True,
            'risky': True,
        },
    ],
}
COOP_REWARD_GOLD = 15
COOP_CANONICAL_ENEMY_HEALTH_NUMERATOR = 3
COOP_CANONICAL_ENEMY_HEALTH_DENOMINATOR = 2


def _fail(code, message):
    raise CoopCombatError(code, message)


def _is_shared_content_version(content_version):
    return bool(COOP_SHARED_CONTENT_VERSION_RE.fullmatch(str(content_version or '')))


def _is_opening_content_version(content_version):
    return (
        str(content_version or '') in COOP_STAGE1_OPENING_CONTENT_VERSIONS
        or _is_shared_content_version(content_version)
    )


def _strict_nonnegative_int(value, *, code, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(code, f'{label}必须是非负整数')
    return value


def _card_instance_id(card):
    instance_id = str((card or {}).get('instance_id') or '').strip()
    if not instance_id or len(instance_id) > 128:
        _fail('INVALID_CARD_INSTANCE_ID', '卡牌实例标识无效')
    return instance_id


def _card_values(card):
    if not isinstance(card, dict):
        _fail('INVALID_CARD_STATE', '卡牌状态无效')
    def_id = str(card.get('def_id') or '').strip().lower()
    if def_id not in COOP_SUPPORTED_CARD_IDS:
        _fail('UNSUPPORTED_COOP_CARD', f'当前协作章节暂不支持卡牌 {def_id or "?"}')
    definition = COOP_STORY_CONTENT.card_definition(def_id)
    if not isinstance(definition, dict):
        _fail('UNSUPPORTED_COOP_CARD', f'未找到卡牌 {def_id}')
    values = deepcopy(definition)
    upgrade_level = card.get('upgrade_level', 0)
    _strict_nonnegative_int(
        upgrade_level,
        code='INVALID_CARD_STATE',
        label='卡牌升级等级',
    )
    if card.get('upgraded') or upgrade_level > 0:
        values.update(deepcopy(definition.get('upgrade') or {}))
    effects = values.get('effects')
    if not isinstance(effects, (list, tuple)):
        _fail('UNSUPPORTED_COOP_CARD', f'卡牌 {def_id} 缺少可执行效果')
    allowed_effects = {
        'damage', 'shield', 'active_discard', 'draw', 'elixir',
        'heal', 'magic', 'electric_damage',
    }
    if any(str((effect or {}).get('type') or '') not in allowed_effects for effect in effects):
        _fail('UNSUPPORTED_COOP_CARD', f'卡牌 {def_id} 尚未接入协作首战')
    cost_e = values.get('cost_e', 0)
    cost_m = values.get('cost_m', 0)
    _strict_nonnegative_int(cost_e, code='INVALID_CARD_COST', label='卡牌灵药费用')
    _strict_nonnegative_int(cost_m, code='INVALID_CARD_COST', label='卡牌魔法费用')
    values['effects'] = [deepcopy(effect) for effect in effects]
    modifiers = card.get('modifiers') if isinstance(card.get('modifiers'), dict) else {}
    if modifiers:
        values['cost_e'] = max(
            0,
            int(values.get('cost_e') or 0)
            + int(modifiers.get('cost_e_delta') or 0)
            - int(modifiers.get('swift') or 0),
        )
        values['cost_m'] = max(
            0,
            int(values.get('cost_m') or 0)
            + int(modifiers.get('cost_m_delta') or 0)
            - int(modifiers.get('magic_swift') or 0),
        )
        damage_bonus = int(modifiers.get('damage_bonus') or 0)
        shield_bonus = int(modifiers.get('enchantment_shield_bonus_once') or 0)
        for effect in values['effects']:
            if effect.get('type') in {'damage', 'electric_damage'} and damage_bonus:
                effect['amount'] = max(0, int(effect.get('amount') or 0) + damage_bonus)
            if effect.get('type') == 'shield' and shield_bonus:
                effect['amount'] = max(0, int(effect.get('amount') or 0) + shield_bonus)
        tags = set(str(tag) for tag in values.get('tags') or ())
        if modifiers.get('remove_exile'):
            tags.discard('exile')
            tags.discard('void')
        if modifiers.get('force_exile'):
            tags.add('exile')
        if modifiers.get('force_void'):
            tags.add('void')
        if modifiers.get('retain'):
            tags.add('retain')
        tags.update(str(tag) for tag in modifiers.get('extra_tags') or ())
        values['tags'] = sorted(tags)
    return def_id, values


def _validate_persisted_card(card, content_version):
    """Validate old read-only cards without reinterpreting them as new content."""

    if str(content_version or '') == COOP_STORY_CONTENT_VERSION:
        _card_values(card)
        return
    if not isinstance(card, dict):
        _fail('INVALID_CARD_STATE', '卡牌状态无效')
    _card_instance_id(card)
    def_id = str(card.get('def_id') or '').strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,127}', def_id):
        _fail('INVALID_CARD_STATE', '卡牌定义标识无效')
    upgraded = card.get('upgraded', False)
    upgrade_level = card.get('upgrade_level', 0)
    if not isinstance(upgraded, bool):
        _fail('INVALID_CARD_STATE', '卡牌升级状态无效')
    _strict_nonnegative_int(
        upgrade_level,
        code='INVALID_CARD_STATE',
        label='卡牌升级等级',
    )


def _compiled_pool_contains(state, card_id, pool):
    content_version = str((state or {}).get('content_version') or '')
    if _is_shared_content_version(content_version) and content_version != COOP_STORY_CONTENT_VERSION:
        return bool(re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,127}', str(card_id or '')))
    return str(card_id or '') in pool


def _coop_opening_room_id(state):
    return f'opening:{str(state.get("current_node_id") or "").strip()}:blessing'


def prepare_coop_stage1_setup(source_state, *, available_difficulties=None):
    """Version a newly-created run for the leader-owned difficulty action."""

    validate_story_state_v10(source_state, expected_mode='coop')
    if source_state.get('phase') != 'journey_setup':
        _fail('COOP_SETUP_NOT_AVAILABLE', '当前旅程不能进入协作开局设置')
    state = deepcopy(source_state)
    state['content_version'] = COOP_STORY_CONTENT_VERSION
    state['rules_version'] = STORY_RULES_VERSION
    state['completed'] = False
    state['combat'] = None
    state['last_combat'] = None
    state['shared_reward'] = None
    state['rewards_by_player'] = None
    state['room_states_by_player'] = None
    state['coop_progression'] = {
        'contract_version': COOP_STAGE1_CONTRACT_VERSION,
        'chapter': 1,
        'encounter_index': 0,
        'max_floor': int((state.get('map') or {}).get('floor_count') or COOP_STAGE1_MAX_FLOOR),
        'completed_combat_ids': [],
        'completed_node_ids': [],
        'completed_stages': [],
    }
    if available_difficulties is None:
        difficulties = list(COOP_STAGE1_DIFFICULTIES)
    else:
        requested = {
            str(difficulty or '').strip().lower()
            for difficulty in available_difficulties
        }
        difficulties = [
            difficulty
            for difficulty in COOP_STAGE1_DIFFICULTIES
            if difficulty in requested
        ]
    if not difficulties:
        _fail('NO_SHARED_COOP_DIFFICULTY', '队伍成员没有共同可用的协作难度')
    state['room'] = {
        'type': 'journey_setup',
        'stage': 1,
        'biomes': ['garden'],
        'difficulties': difficulties,
        'modes': ['standard'],
        'title': {'zh': '协作旅程设置', 'en': 'Cooperative Journey Setup'},
        'description': {
            'zh': '由队长选择花园第一阶段难度。',
            'en': 'The leader chooses the Garden stage-one difficulty.',
        },
    }
    state['coordination']['combat_ready_seats'] = []
    state['coordination']['combat_ready_round'] = None
    state['coordination']['map_vote'] = None
    state['coordination']['room_decision'] = None
    state['last_events'] = []
    validate_coop_live_state(state)
    return state


def _coop_map_nodes(state):
    story_map = state.get('map')
    if not isinstance(story_map, dict) or not isinstance(story_map.get('floors'), list):
        _fail('INVALID_COOP_MAP', '协作旅程地图无效')
    nodes = {}
    for floor in story_map['floors']:
        if not isinstance(floor, dict) or not isinstance(floor.get('nodes'), list):
            _fail('INVALID_COOP_MAP', '协作旅程地图节点无效')
        for node in floor['nodes']:
            if not isinstance(node, dict):
                _fail('INVALID_COOP_MAP', '协作旅程地图节点无效')
            node_id = str(node.get('id') or '').strip()
            if not re.fullmatch(r'[A-Za-z0-9._:-]{1,96}', node_id) or node_id in nodes:
                _fail('INVALID_COOP_MAP', '协作旅程地图节点标识无效')
            nodes[node_id] = node
    return nodes


def _validate_current_stage_map(state):
    """Validate the complete current-stage graph before any node transition."""

    story_map = state.get('map')
    if not isinstance(story_map, dict):
        _fail('INVALID_COOP_MAP', '协作旅程地图无效')
    floors = story_map.get('floors')
    content_version = str(state.get('content_version') or '')
    allowed_difficulties = (
        set(COOP_STAGE1_DIFFICULTIES)
        if _is_opening_content_version(content_version)
        else {'normal'}
    )
    difficulty = str(state.get('difficulty') or '')
    stage = state.get('stage')
    stage_definition = (
        COOP_STORY_STAGES.get(stage)
        if not isinstance(stage, bool) and isinstance(stage, int)
        else None
    )
    floor_count = story_map.get('floor_count')
    if (
        stage_definition is None
        or state.get('biome') != stage_definition['biome']
        or difficulty not in allowed_difficulties
        or isinstance(story_map.get('stage'), bool)
        or not isinstance(story_map.get('stage'), int)
        or story_map.get('stage') != stage
        or story_map.get('biome') != stage_definition['biome']
        or story_map.get('difficulty') != difficulty
        or isinstance(floor_count, bool)
        or not isinstance(floor_count, int)
        or floor_count not in ({16, 17} if stage == 3 else {16})
        or not isinstance(floors, list)
        or len(floors) != floor_count
    ):
        _fail('INVALID_COOP_MAP', '协作阶段地图元数据无效')

    nodes = _coop_map_nodes(state)
    nodes_by_floor = {}
    for expected_floor, floor_state in enumerate(floors, start=1):
        floor_nodes = floor_state.get('nodes') if isinstance(floor_state, dict) else None
        width = floor_state.get('width') if isinstance(floor_state, dict) else None
        if (
            not isinstance(floor_state, dict)
            or isinstance(floor_state.get('floor'), bool)
            or not isinstance(floor_state.get('floor'), int)
            or floor_state.get('floor') != expected_floor
            or isinstance(width, bool)
            or not isinstance(width, int)
            or width <= 0
            or not isinstance(floor_nodes, list)
            or len(floor_nodes) != width
        ):
            _fail('INVALID_COOP_MAP', '协作地图楼层结构无效')
        floor_ids = []
        for expected_index, node in enumerate(floor_nodes):
            x = node.get('x') if isinstance(node, dict) else None
            if (
                not isinstance(node, dict)
                or isinstance(node.get('floor'), bool)
                or not isinstance(node.get('floor'), int)
                or node.get('floor') != expected_floor
                or isinstance(node.get('index'), bool)
                or not isinstance(node.get('index'), int)
                or node.get('index') != expected_index
                or isinstance(x, bool)
                or not isinstance(x, (int, float))
                or not 0 < float(x) < 1
            ):
                _fail('INVALID_COOP_MAP', '协作地图节点位置无效')
            floor_ids.append(str(node.get('id') or ''))
        nodes_by_floor[expected_floor] = floor_ids

    if (
        len(nodes_by_floor[1]) != 1
        or nodes[nodes_by_floor[1][0]].get('type') != 'blessing'
        or len(nodes_by_floor[floor_count]) != 1
        or nodes[nodes_by_floor[floor_count][0]].get('type') != 'boss'
        or any(
            nodes[node_id].get('type') in {'blessing', 'boss'}
            for floor in range(2, floor_count)
            for node_id in nodes_by_floor[floor]
        )
    ):
        _fail('INVALID_COOP_MAP', '协作地图起点或终层 Boss 无效')

    edges = story_map.get('edges')
    if not isinstance(edges, list) or not edges:
        _fail('INVALID_COOP_MAP', '协作地图路线无效')
    outgoing = {node_id: [] for node_id in nodes}
    incoming = {node_id: [] for node_id in nodes}
    edge_pairs = []
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {'from', 'to'}:
            _fail('INVALID_COOP_MAP', '协作地图路线结构无效')
        source = str(edge.get('from') or '')
        target = str(edge.get('to') or '')
        if (
            source not in nodes
            or target not in nodes
            or int(nodes[target].get('floor') or 0)
            != int(nodes[source].get('floor') or 0) + 1
        ):
            _fail('INVALID_COOP_MAP', '协作地图路线目标无效')
        edge_pairs.append((source, target))
        outgoing[source].append(target)
        incoming[target].append(source)
    if len(edge_pairs) != len(set(edge_pairs)):
        _fail('INVALID_COOP_MAP', '协作地图路线不能重复')

    start_id = nodes_by_floor[1][0]
    boss_id = nodes_by_floor[floor_count][0]
    if any(
        (node_id != boss_id and not outgoing[node_id])
        or (node_id != start_id and not incoming[node_id])
        or (node_id == boss_id and outgoing[node_id])
        or (node_id == start_id and incoming[node_id])
        for node_id in nodes
    ):
        _fail('INVALID_COOP_MAP', '协作地图存在断开的节点')

    reachable = {start_id}
    frontier = [start_id]
    while frontier:
        source = frontier.pop()
        for target in outgoing[source]:
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    if reachable != set(nodes):
        _fail('INVALID_COOP_MAP', '协作地图包含不可到达节点')
    can_reach_boss = {boss_id}
    frontier = [boss_id]
    while frontier:
        target = frontier.pop()
        for source in incoming[target]:
            if source not in can_reach_boss:
                can_reach_boss.add(source)
                frontier.append(source)
    if can_reach_boss != set(nodes):
        _fail('INVALID_COOP_MAP', '协作地图包含无法抵达 Boss 的路线')
    return nodes


def _validate_current_rng_streams(state):
    streams = state.get('rng_streams')
    if not isinstance(streams, dict):
        _fail('INVALID_RNG_STATE', '协作随机流状态无效')
    if any(
        not isinstance(namespace, str)
        or not re.fullmatch(r'[A-Za-z0-9._:-]{1,256}', namespace)
        or isinstance(counter, bool)
        or not isinstance(counter, int)
        or counter < 0
        for namespace, counter in streams.items()
    ):
        _fail('INVALID_RNG_STATE', '协作随机流计数无效')


def _coop_outgoing_node_ids(state, node_id):
    story_map = state['map']
    edges = story_map.get('edges')
    if not isinstance(edges, list):
        _fail('INVALID_COOP_MAP', '协作旅程地图路线无效')
    outgoing = []
    for edge in edges:
        if not isinstance(edge, dict):
            _fail('INVALID_COOP_MAP', '协作旅程地图路线无效')
        if str(edge.get('from') or '') == node_id:
            outgoing.append(str(edge.get('to') or ''))
    return list(dict.fromkeys(outgoing))


def _coop_card_pool_for_player(state, seat, pool, *, include_neutral=False):
    player = state['players'].get(str(seat))
    if not isinstance(player, dict):
        _fail('INVALID_PLAYER_STATE', '协作玩家状态无效')
    character_id = str(player.get('character_id') or state.get('character_id') or 'common_flower')
    owner = 'primary' if character_id == 'common_flower' else character_id
    result = []
    for card_id in pool:
        definition = COOP_STORY_CONTENT.card_definition(card_id) or {}
        card_owner = str(definition.get('owner') or '')
        if card_owner == owner or (include_neutral and card_owner == 'neutral'):
            result.append(card_id)
    return tuple(result)


def _compiled_player_relics(player, script=None):
    relics = player.get('relics')
    if not isinstance(relics, list):
        _fail('INVALID_PLAYER_RELICS', '协作玩家遗物状态无效')
    result = []
    for relic_id in relics:
        definition = COOP_STORY_CONTENT.relic_definition(relic_id)
        if relic_id not in COOP_SUPPORTED_RELIC_IDS or not isinstance(definition, dict):
            continue
        if script is None or str(definition.get('script') or '') == script:
            result.append((relic_id, definition))
    return result


def _compiled_enemy_effect_value(state, effect, field='amount'):
    lunatic_field = f'lunatic_{field}'
    if (
        str(state.get('difficulty') or 'normal') == 'lunatic'
        and effect.get(lunatic_field) is not None
    ):
        return int(effect[lunatic_field])
    default = 1 if field == 'hits' else 0
    return int(effect.get(field, default) or default)


def _compiled_enemy_intent(state, enemy, definition=None):
    definition = definition or COOP_STORY_CONTENT.enemy_definition(enemy.get('def_id'))
    moves = (definition or {}).get('moves')
    move_index = enemy.get('move_index')
    if (
        not isinstance(moves, list)
        or not moves
        or isinstance(move_index, bool)
        or not isinstance(move_index, int)
        or not 0 <= move_index < len(moves)
    ):
        _fail('INVALID_COOP_ENEMY', '权威敌人行动状态无效')
    move = moves[move_index]
    damage_effect = next(
        (
            effect for effect in move.get('effects') or []
            if str(effect.get('type') or '') == 'damage'
        ),
        None,
    )
    intent = {
        'kind': 'idle' if damage_effect is None else 'attack',
        'move_name': deepcopy(move.get('name')),
    }
    if damage_effect is not None:
        intent['amount'] = max(
            0,
            _compiled_enemy_effect_value(state, damage_effect)
            + int(enemy.get('power') or 0),
        )
        intent['hits'] = max(1, _compiled_enemy_effect_value(state, damage_effect, 'hits'))
    return intent


def _shop_discount_ratio(player):
    discounts = _compiled_player_relics(player, 'shop_discount') if player else []
    numerator = 1
    denominator = 1
    for _, definition in discounts:
        discount = min(100, max(0, int(definition.get('amount') or 0)))
        numerator *= 100 - discount
        denominator *= 100
    return numerator, denominator


def _apply_shop_price_rules(value, difficulty='normal', player=None):
    if str(difficulty or 'normal') in {'hard', 'lunatic'}:
        value = (int(value) * 11 + 9) // 10
    numerator, denominator = _shop_discount_ratio(player)
    if numerator < denominator:
        value = max(1, int(value) * numerator // denominator)
    return int(value)


def _shop_card_price(card_id, difficulty='normal', player=None):
    definition = COOP_STORY_CONTENT.card_definition(str(card_id)) or {}
    rarity = str(definition.get('rarity') or 'common')
    prices = {'common': 50, 'rare': 75, 'ultra': 150}
    if rarity not in prices:
        _fail('UNSUPPORTED_COOP_CARD', '协作商店卡牌稀有度无效')
    return _apply_shop_price_rules(prices[rarity], difficulty, player)


def _shop_relic_price(relic_id, difficulty='normal', player=None):
    definition = COOP_STORY_CONTENT.relic_definition(str(relic_id)) or {}
    rarity = str(definition.get('rarity') or '')
    prices = {'common': 175, 'rare': 225, 'ultra': 275}
    if rarity not in prices:
        _fail('UNSUPPORTED_COOP_RELIC', '协作商店遗物稀有度无效')
    return _apply_shop_price_rules(prices[rarity], difficulty, player)


def _shop_enchantment_book_price(
        book_id, difficulty='normal', player=None, *, listed_base=None):
    definition = STORY_ENCHANTMENT_BOOKS.get(str(book_id)) or {}
    rarity = str(definition.get('rarity') or '')
    prices = {'common': 45, 'rare': 70, 'ultra': 130}
    if rarity not in prices:
        _fail('UNKNOWN_ENCHANTMENT_BOOK', '协作商店附魔书稀有度无效')
    base = prices[rarity]
    if listed_base is not None:
        if (
            isinstance(listed_base, bool)
            or not isinstance(listed_base, int)
            or not math.floor(base * 0.9) <= listed_base <= math.ceil(base * 1.1)
        ):
            _fail('INVALID_COOP_ROOM', '协作商店附魔书浮动价格无效')
        base = listed_base
    return _apply_shop_price_rules(base, difficulty, player)


def _coop_event_definition_for_state(state, event_id, stored_definition=None):
    if str(state.get('content_version') or '') == COOP_STORY_CONTENT_VERSION:
        adapted = COOP_ADAPTED_EVENT_DEFINITIONS.get(str(state.get('biome') or ''))
        definition = (
            adapted
            if isinstance(adapted, dict) and str(adapted.get('id') or '') == str(event_id or '')
            else COOP_STORY_CONTENT.event_definition(event_id)
        )
        if not isinstance(definition, dict):
            _fail('UNSUPPORTED_COOP_EVENT', '共享故事事件已经不再兼容当前协作执行器')
        if 'id' in definition:
            definition = {key: deepcopy(value) for key, value in definition.items() if key != 'id'}
        try:
            definition = validate_compiled_coop_event_definition(event_id, definition)
        except CoopStoryContentError:
            _fail('UNSUPPORTED_COOP_EVENT', '共享故事事件已经不再兼容当前协作执行器')
        if stored_definition is not None and stored_definition != definition:
            _fail('INVALID_COOP_ROOM', '协作事件快照与当前内容版本不一致')
        return definition
    if stored_definition is not None:
        try:
            return validate_compiled_coop_event_definition(event_id, stored_definition)
        except CoopStoryContentError:
            _fail('INVALID_COOP_ROOM', '历史协作事件快照无效')
    if str(event_id or '') != COOP_GARDEN_EVENT_ID:
        _fail('UNSUPPORTED_COOP_EVENT', '历史协作事件标识无效')
    return deepcopy(COOP_LEGACY_GARDEN_EVENT_DEFINITION)


def _coop_event_option_ids(definition):
    return tuple(
        str(option.get('id') or '')
        for option in (definition or {}).get('options') or ()
        if isinstance(option, dict)
    )


def _validate_current_compiled_combat(state, room):
    combat = state.get('combat') or {}
    if (
        str(state.get('content_version') or '') != COOP_STORY_CONTENT_VERSION
        or str(room.get('node_type') or '') != 'combat'
        or not (combat.get('enemies') or [])
        or any(
            enemy.get('content_source') != 'story_content'
            for enemy in combat.get('enemies') or []
        )
    ):
        return
    encounter = COOP_STORY_CONTENT.encounter_definition(combat.get('encounter_id'))
    enemies = combat.get('enemies') or []
    members = (encounter or {}).get('members')
    if (
        not isinstance(encounter, dict)
        or not isinstance(members, list)
        or len(members) != len(enemies)
    ):
        _fail('INVALID_COOP_ENCOUNTER', '协作战斗不再对应已编译的权威遭遇')
    for member, enemy in zip(members, enemies):
        definition = COOP_STORY_CONTENT.enemy_definition(member.get('def_id'))
        if (
            not isinstance(definition, dict)
            or enemy.get('content_source') != 'story_content'
            or enemy.get('def_id') != member.get('def_id')
            or enemy.get('name') != definition.get('name')
            or str(enemy.get('image_url') or '') != str(definition.get('image_url') or '')
        ):
            _fail('INVALID_COOP_ENEMY', '协作敌人不是当前权威内容的规范实例')
        base_health = (
            definition.get('lunatic_max_health', definition.get('max_health'))
            if str(state.get('difficulty') or 'normal') == 'lunatic'
            else definition.get('max_health')
        )
        expected_max_health = (
            int(base_health) * COOP_CANONICAL_ENEMY_HEALTH_NUMERATOR
            + COOP_CANONICAL_ENEMY_HEALTH_DENOMINATOR - 1
        ) // COOP_CANONICAL_ENEMY_HEALTH_DENOMINATOR
        if enemy.get('max_health') != expected_max_health:
            _fail('INVALID_COOP_ENEMY', '协作敌人最大生命与当前权威内容不一致')
        expected_intent = _compiled_enemy_intent(state, enemy, definition)
        if expected_intent.get('kind') == 'attack':
            expected_intent['target_seat'] = (enemy.get('intent') or {}).get('target_seat')
        if enemy.get('intent') != expected_intent:
            _fail('INVALID_COOP_ENEMY', '协作敌人意图与当前权威行动不一致')


def _validate_coop_live_state_legacy(state):
    """Frozen validator for the two-encounter pre-stage contract."""

    validate_story_state_v10(state, expected_mode='coop')
    phase = str(state.get('phase') or '')
    if phase not in {'combat', 'reward', 'map', 'complete', 'game_over'}:
        _fail('INVALID_COOP_PHASE', '协作旅程阶段无效')
    combat = state.get('combat')
    if isinstance(combat, dict):
        validate_coop_combat_state(state)
    elif phase in {'combat', 'game_over'}:
        _fail('INVALID_COMBAT_STATE', '协作战斗状态无效')
    progression = state.get('coop_progression')
    if not isinstance(progression, dict):
        _fail('INVALID_COOP_PROGRESSION', '协作章节进度无效')
    chapter = progression.get('chapter')
    encounter_index = progression.get('encounter_index')
    max_encounters = progression.get('max_encounters')
    completed_combat_ids = progression.get('completed_combat_ids')
    if (
        isinstance(chapter, bool)
        or chapter != 1
        or isinstance(encounter_index, bool)
        or not isinstance(encounter_index, int)
        or encounter_index not in {1, 2}
        or isinstance(max_encounters, bool)
        or not isinstance(max_encounters, int)
        or max_encounters != COOP_DEMO_MAX_ENCOUNTERS
        or not isinstance(completed_combat_ids, list)
        or any(
            not isinstance(combat_id, str)
            or not re.fullmatch(r'[A-Za-z0-9._:-]{1,96}', combat_id)
            for combat_id in completed_combat_ids
        )
        or len(completed_combat_ids) != len(set(completed_combat_ids))
    ):
        _fail('INVALID_COOP_PROGRESSION', '协作遭遇进度无效')
    completed_flag = state.get('completed')
    if not isinstance(completed_flag, bool) or completed_flag != (phase == 'complete'):
        _fail('INVALID_COOP_PROGRESSION', '协作章节完成标记与阶段不一致')
    room = state.get('room')
    if not isinstance(room, dict):
        _fail('INVALID_COOP_ROOM', '协作房间状态无效')
    nodes = _coop_map_nodes(state)
    current_node_id = str(state.get('current_node_id') or '')
    current_node = nodes.get(current_node_id)
    if current_node is None:
        _fail('INVALID_COOP_MAP', '协作旅程当前节点无效')
    current_floor = state.get('current_floor')
    node_floor = current_node.get('floor')
    if (
        isinstance(current_floor, bool)
        or not isinstance(current_floor, int)
        or isinstance(node_floor, bool)
        or not isinstance(node_floor, int)
        or node_floor <= 0
        or current_floor != node_floor
    ):
        _fail('INVALID_COOP_MAP', '协作旅程楼层与当前节点不一致')

    second_combat_id = f'garden-route-{current_node_id}'
    if phase in {'combat', 'game_over'}:
        expected_completed = [] if encounter_index == 1 else [COOP_INTRO_COMBAT_ID]
    elif phase in {'reward', 'map'}:
        expected_completed = [COOP_INTRO_COMBAT_ID]
    else:
        expected_completed = [COOP_INTRO_COMBAT_ID, second_combat_id]
    if completed_combat_ids != expected_completed:
        _fail('INVALID_COOP_PROGRESSION', '协作战斗完成记录与当前阶段不一致')
    if phase in {'reward', 'map'} and encounter_index != 1:
        _fail('INVALID_COOP_PROGRESSION', '协作奖励或路线阶段的遭遇进度无效')
    if phase == 'complete' and encounter_index != COOP_DEMO_MAX_ENCOUNTERS:
        _fail('INVALID_COOP_PROGRESSION', '协作章节完成时的遭遇进度无效')

    last_combat = state.get('last_combat')
    if completed_combat_ids:
        expected_last_id = completed_combat_ids[-1]
        expected_last_encounter = (
            COOP_INTRO_ENCOUNTER_ID
            if expected_last_id == COOP_INTRO_COMBAT_ID
            else COOP_SECOND_ENCOUNTER_ID
        )
        if (
            not isinstance(last_combat, dict)
            or str(last_combat.get('id') or '') != expected_last_id
            or str(last_combat.get('encounter_id') or '') != expected_last_encounter
            or last_combat.get('outcome') != 'victory'
            or isinstance(last_combat.get('round'), bool)
            or not isinstance(last_combat.get('round'), int)
            or last_combat.get('round') <= 0
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作上一场战斗摘要无效')
    elif last_combat is not None:
        _fail('INVALID_COOP_PROGRESSION', '尚未获胜时不能保留战斗摘要')

    ready_seats = state['coordination'].get('combat_ready_seats')
    ready_round = state['coordination'].get('combat_ready_round')
    if phase == 'combat':
        expected_combat_id = COOP_INTRO_COMBAT_ID if encounter_index == 1 else second_combat_id
        expected_encounter_id = (
            COOP_INTRO_ENCOUNTER_ID
            if encounter_index == 1
            else COOP_SECOND_ENCOUNTER_ID
        )
        if (
            combat.get('id') != expected_combat_id
            or combat.get('encounter_id') != expected_encounter_id
            or combat.get('outcome') is not None
            or ready_round != combat.get('round')
            or room.get('type') != 'combat'
            or room.get('encounter_id') != expected_encounter_id
            or current_node.get('status') != 'current'
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作战斗与章节进度不一致')
    elif phase == 'game_over':
        expected_combat_id = COOP_INTRO_COMBAT_ID if encounter_index == 1 else second_combat_id
        expected_encounter_id = (
            COOP_INTRO_ENCOUNTER_ID
            if encounter_index == 1
            else COOP_SECOND_ENCOUNTER_ID
        )
        if (
            combat.get('id') != expected_combat_id
            or combat.get('encounter_id') != expected_encounter_id
            or combat.get('outcome') != 'defeat'
            or ready_seats != []
            or ready_round is not None
            or room.get('type') != 'combat'
            or room.get('encounter_id') != expected_encounter_id
            or current_node.get('status') != 'current'
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作失败状态与章节进度不一致')
    elif ready_seats != [] or ready_round is not None:
        _fail('INVALID_COMBAT_READY_STATE', '非战斗阶段不能保留战斗准备状态')
    for seat_key, player in state['players'].items():
        deck = player.get('deck')
        if not isinstance(deck, list):
            _fail('INVALID_PLAYER_DECK', '协作玩家卡组无效')
        ids = [_card_instance_id(card) for card in deck]
        if len(ids) != len(set(ids)):
            _fail('INVALID_PLAYER_DECK', '同一协作卡组不能包含重复实例')
        for card in deck:
            _validate_persisted_card(card, state.get('content_version'))

    rewards = state.get('rewards_by_player')
    map_vote = state['coordination'].get('map_vote')
    if phase == 'reward':
        if combat is not None or not isinstance(rewards, dict) or set(rewards) != set(state['players']):
            _fail('INVALID_COOP_REWARD', '协作奖励状态与队伍不一致')
        if map_vote is not None:
            _fail('INVALID_COOP_REWARD', '奖励阶段不能同时保留路线投票')
        if (
            room.get('type') != 'reward'
            or room.get('combat_id') != COOP_INTRO_COMBAT_ID
            or current_node.get('status') != 'current'
            or not isinstance(state.get('shared_reward'), dict)
            or state['shared_reward'].get('combat_id') != COOP_INTRO_COMBAT_ID
            or state['shared_reward'].get('gold_each') != COOP_REWARD_GOLD
        ):
            _fail('INVALID_COOP_REWARD', '协作奖励与战斗结算不一致')
        for seat_key, reward in rewards.items():
            if not isinstance(reward, dict) or reward.get('status') not in {'pending', 'resolved'}:
                _fail('INVALID_COOP_REWARD', '协作奖励状态无效')
            reward_id = str(reward.get('reward_id') or '')
            if (
                reward_id != f'reward:{COOP_INTRO_COMBAT_ID}:seat:{int(seat_key)}'
                or reward.get('gold') != COOP_REWARD_GOLD
                or not isinstance(reward.get('options'), list)
                or len(reward['options']) != 3
            ):
                _fail('INVALID_COOP_REWARD', '协作奖励选项无效')
            option_ids = []
            for option in reward['options']:
                if not isinstance(option, dict):
                    _fail('INVALID_COOP_REWARD', '协作奖励选项无效')
                card_id = str(option.get('card_id') or '')
                if card_id not in COOP_REWARD_CARD_IDS or not isinstance(option.get('upgraded'), bool):
                    _fail('INVALID_COOP_REWARD', '协作奖励卡牌无效')
                option_ids.append(card_id)
            if len(option_ids) != len(set(option_ids)):
                _fail('INVALID_COOP_REWARD', '协作奖励选项重复')
            selected_card_id = reward.get('selected_card_id')
            skipped = reward.get('skipped')
            if not isinstance(skipped, bool):
                _fail('INVALID_COOP_REWARD', '协作奖励选择状态无效')
            if reward.get('status') == 'pending' and (selected_card_id is not None or skipped):
                _fail('INVALID_COOP_REWARD', '未处理的协作奖励不能包含选择')
            if reward.get('status') == 'resolved' and (
                (selected_card_id is None) == (not skipped)
                or (selected_card_id is not None and selected_card_id not in option_ids)
            ):
                _fail('INVALID_COOP_REWARD', '已处理的协作奖励选择无效')
    elif rewards is not None or state.get('shared_reward') is not None:
        _fail('INVALID_COOP_REWARD', '非奖励阶段不能保留个人奖励')

    if phase == 'map':
        if combat is not None or not isinstance(map_vote, dict):
            _fail('INVALID_COOP_MAP_VOTE', '协作路线投票状态无效')
        from_node_id = str(map_vote.get('from_node_id') or '')
        options = map_vote.get('option_node_ids')
        votes = map_vote.get('votes_by_seat')
        valid_option_ids = bool(
            isinstance(options, list)
            and options
            and all(
                isinstance(node_id, str)
                and re.fullmatch(r'[A-Za-z0-9._:-]{1,96}', node_id)
                and node_id in nodes
                for node_id in options
            )
        )
        option_floors = [nodes[node_id].get('floor') for node_id in options] if valid_option_ids else []
        valid_option_floors = bool(
            option_floors
            and all(
                not isinstance(floor, bool) and isinstance(floor, int) and floor > 0
                for floor in option_floors
            )
        )
        option_floor = min(option_floors) if valid_option_floors else 0
        if (
            from_node_id not in nodes
            or not valid_option_ids
            or not valid_option_floors
            or len(options) != len(set(options))
            or options != _coop_outgoing_node_ids(state, from_node_id)
            or not isinstance(votes, dict)
            or any(seat not in state['players'] for seat in votes)
            or any(node_id not in options for node_id in votes.values())
            or str(state.get('current_node_id') or '') != from_node_id
            or nodes[from_node_id].get('status') != 'completed'
            or any(nodes[node_id].get('status') != 'available' for node_id in options)
            or any(str(nodes[node_id].get('type') or '') != 'combat' for node_id in options)
            or map_vote.get('resolved_node_id') is not None
            or str(map_vote.get('vote_id') or '') != f'route:{from_node_id}:floor:{option_floor}'
            or room.get('type') != 'map_vote'
            or room.get('vote_id') != map_vote.get('vote_id')
            or room.get('floor') != option_floor
        ):
            _fail('INVALID_COOP_MAP_VOTE', '协作路线投票与地图不一致')
    elif map_vote is not None:
        _fail('INVALID_COOP_MAP_VOTE', '非地图阶段不能保留路线投票')
    if phase == 'complete' and (
        combat is not None
        or room.get('type') != 'coop_complete'
        or current_node.get('status') != 'current'
    ):
        _fail('INVALID_COOP_COMPLETION', '协作章节完成状态无效')
    if phase in {'combat', 'game_over', 'complete'} and (rewards is not None or map_vote is not None):
        _fail('INVALID_COOP_PHASE', '协作旅程阶段保留了不兼容的决策状态')
    return True


def _validated_string_list(value, *, code, label):
    if (
        not isinstance(value, list)
        or any(
            not isinstance(item, str)
            or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', item)
            for item in value
        )
        or len(value) != len(set(value))
    ):
        _fail(code, f'{label}无效')
    return value


def _validate_current_player_decks(state):
    content_version = str(state.get('content_version') or '')
    character_id = str(state.get('character_id') or 'common_flower')
    if content_version == COOP_STORY_CONTENT_VERSION:
        try:
            character_capability = COOP_STORY_CONTENT.capability('character', character_id)
        except CoopStoryContentError:
            _fail('UNSUPPORTED_COOP_CHARACTER', '协作故事角色不存在')
        if character_capability.get('state') != 'supported':
            _fail('UNSUPPORTED_COOP_CHARACTER', '该角色的协作执行器尚未完成')
    for seat_key, player in state['players'].items():
        health = player.get('health')
        max_health = player.get('max_health')
        gold = player.get('gold')
        if (
            isinstance(health, bool)
            or not isinstance(health, int)
            or isinstance(max_health, bool)
            or not isinstance(max_health, int)
            or max_health <= 0
            or not 0 <= health <= max_health
            or isinstance(gold, bool)
            or not isinstance(gold, int)
            or gold < 0
        ):
            _fail('INVALID_PLAYER_STATE', '协作玩家生命或金币状态无效')
        if str(player.get('character_id') or 'common_flower') != character_id:
            _fail('INVALID_PLAYER_STATE', '协作队伍角色状态不一致')
        deck = player.get('deck')
        if not isinstance(deck, list):
            _fail('INVALID_PLAYER_DECK', '协作玩家卡组无效')
        seat_ids = []
        for card in deck:
            instance_id = _card_instance_id(card)
            _validate_persisted_card(card, content_version)
            seat_ids.append(instance_id)
        if len(seat_ids) != len(set(seat_ids)):
            _fail('INVALID_PLAYER_DECK', f'席位 {seat_key} 的卡组包含重复实例')
        relics = player.get('relics')
        if (
            not isinstance(relics, list)
            or any(
                not isinstance(relic_id, str)
                or not re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,127}', relic_id)
                for relic_id in relics
            )
        ):
            _fail('INVALID_PLAYER_RELICS', '协作玩家遗物状态无效')
        if content_version == COOP_STORY_CONTENT_VERSION:
            if any(relic_id not in COOP_SUPPORTED_RELIC_IDS for relic_id in relics):
                _fail('UNSUPPORTED_COOP_RELIC', '协作玩家持有未编译的遗物')
            for relic_id in set(relics):
                definition = COOP_STORY_CONTENT.relic_definition(relic_id) or {}
                if relics.count(relic_id) > 1 and not definition.get('stackable'):
                    _fail('INVALID_PLAYER_RELICS', '不可叠加遗物出现了重复实例')
        serial = player.get('next_card_serial')
        if isinstance(serial, bool) or not isinstance(serial, int) or serial <= 0:
            _fail('INVALID_PLAYER_DECK', '协作卡牌实例序号无效')
        books = player.get('enchantment_books')
        book_serial = player.get('next_enchantment_book_serial')
        if (
            not isinstance(books, list)
            or len(books) > int(STORY_RULES['enchantment_book_slots'])
            or isinstance(book_serial, bool)
            or not isinstance(book_serial, int)
            or book_serial <= 0
        ):
            _fail('INVALID_ENCHANTMENT_BOOK_STATE', '协作玩家附魔书状态无效')
        book_instance_ids = []
        for book in books:
            if not isinstance(book, dict):
                _fail('INVALID_ENCHANTMENT_BOOK_STATE', '协作玩家附魔书实例无效')
            instance_id = str(book.get('instance_id') or '')
            book_id = str(book.get('book_id') or '')
            definition = STORY_ENCHANTMENT_BOOKS.get(book_id)
            if (
                not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', instance_id)
                or not isinstance(definition, dict)
                or (
                    definition.get('character_id')
                    and definition.get('character_id') != character_id
                )
            ):
                _fail('INVALID_ENCHANTMENT_BOOK_STATE', '协作玩家附魔书实例无效')
            book_instance_ids.append(instance_id)
        if len(book_instance_ids) != len(set(book_instance_ids)):
            _fail('INVALID_ENCHANTMENT_BOOK_STATE', '协作玩家附魔书实例重复')


def _validate_current_reward_state(state, nodes, current_node, completed_combat_ids):
    rewards = state.get('rewards_by_player')
    shared = state.get('shared_reward')
    room = state.get('room')
    if (
        state.get('combat') is not None
        or not isinstance(rewards, dict)
        or set(rewards) != set(state['players'])
        or not isinstance(shared, dict)
        or not isinstance(room, dict)
        or room.get('type') != 'reward'
        or current_node.get('status') != 'current'
        or not completed_combat_ids
    ):
        _fail('INVALID_COOP_REWARD', '协作奖励状态与旅程不一致')
    combat_id = completed_combat_ids[-1]
    node_type = str(current_node.get('type') or '')
    expected_gold = 25 if node_type == 'elite' else COOP_REWARD_GOLD
    if str(state.get('difficulty') or 'normal') in {'hard', 'lunatic'}:
        expected_gold = (expected_gold * 3) // 4
    if (
        room.get('combat_id') != combat_id
        or shared.get('combat_id') != combat_id
        or shared.get('source') != 'combat_victory'
        or shared.get('gold_each') != expected_gold
    ):
        _fail('INVALID_COOP_REWARD', '协作奖励来源与战斗不一致')
    for seat_key, reward in rewards.items():
        if not isinstance(reward, dict):
            _fail('INVALID_COOP_REWARD', '协作个人奖励无效')
        status = reward.get('status')
        card_status = reward.get('card_status')
        book_status = reward.get('book_status')
        options = reward.get('options')
        card_round_index = reward.get('card_round_index')
        card_round_total = reward.get('card_round_total')
        card_choices = reward.get('card_choices')
        if (
            status not in {'pending', 'resolved'}
            or card_status not in {'pending', 'resolved'}
            or book_status not in {'pending', 'resolved'}
            or (status == 'resolved') != (
                card_status == 'resolved' and book_status == 'resolved'
            )
            or str(reward.get('reward_id') or '')
            != f'reward:{combat_id}:seat:{int(seat_key)}'
            or reward.get('gold') != expected_gold
            or not isinstance(options, list)
            or len(options) != 3
            or isinstance(card_round_index, bool)
            or not isinstance(card_round_index, int)
            or isinstance(card_round_total, bool)
            or not isinstance(card_round_total, int)
            or card_round_total not in {1, 2}
            or not 1 <= card_round_index <= card_round_total
            or not isinstance(card_choices, list)
        ):
            _fail('INVALID_COOP_REWARD', '协作个人奖励状态无效')
        option_ids = []
        character_reward_pool = set(_coop_card_pool_for_player(
            state,
            int(seat_key),
            COOP_REWARD_CARD_IDS,
        ))
        for option in options:
            if not isinstance(option, dict):
                _fail('INVALID_COOP_REWARD', '协作奖励选项无效')
            card_id = str(option.get('card_id') or '')
            if (
                not _compiled_pool_contains(state, card_id, COOP_REWARD_CARD_IDS)
                or (
                    state.get('content_version') == COOP_STORY_CONTENT_VERSION
                    and card_id not in character_reward_pool
                )
                or not isinstance(option.get('upgraded'), bool)
            ):
                _fail('INVALID_COOP_REWARD', '协作奖励卡牌无效')
            option_ids.append(card_id)
        if len(option_ids) != len(set(option_ids)):
            _fail('INVALID_COOP_REWARD', '协作奖励选项重复')
        completed_card_rounds = (
            card_round_total if card_status == 'resolved' else card_round_index - 1
        )
        if len(card_choices) != completed_card_rounds:
            _fail('INVALID_COOP_REWARD', '协作卡牌奖励轮次记录无效')
        for index, card_choice in enumerate(card_choices, 1):
            if (
                not isinstance(card_choice, dict)
                or card_choice.get('round_index') != index
                or not isinstance(card_choice.get('skipped'), bool)
            ):
                _fail('INVALID_COOP_REWARD', '协作卡牌奖励轮次记录无效')
            chosen_id = card_choice.get('card_id')
            if (
                (chosen_id is None) != bool(card_choice.get('skipped'))
                or (
                    chosen_id is not None
                    and str(chosen_id or '') not in character_reward_pool
                )
            ):
                _fail('INVALID_COOP_REWARD', '协作卡牌奖励轮次选择无效')
        selected = reward.get('selected_card_id')
        skipped = reward.get('skipped')
        if not isinstance(skipped, bool):
            _fail('INVALID_COOP_REWARD', '协作奖励选择状态无效')
        if card_status == 'pending' and (selected is not None or skipped):
            _fail('INVALID_COOP_REWARD', '未处理的协作奖励不能包含选择')
        if card_status == 'resolved' and (
            (selected is None and not skipped)
            or (selected is not None and (skipped or selected not in option_ids))
        ):
            _fail('INVALID_COOP_REWARD', '已处理的协作奖励选择无效')
        book_id = reward.get('enchantment_book_id')
        selected_book_id = reward.get('selected_enchantment_book_id')
        skipped_book = reward.get('skipped_enchantment_book')
        if (
            book_id is not None
            and str(book_id or '') not in STORY_ENCHANTMENT_BOOKS
        ) or not isinstance(skipped_book, bool):
            _fail('INVALID_COOP_REWARD', '协作附魔书奖励无效')
        if book_id is None:
            if book_status != 'resolved' or selected_book_id is not None or skipped_book:
                _fail('INVALID_COOP_REWARD', '无附魔书掉落时不能包含附魔书选择')
        elif book_status == 'pending' and (selected_book_id is not None or skipped_book):
            _fail('INVALID_COOP_REWARD', '未处理的附魔书奖励不能包含选择')
        elif book_status == 'resolved' and (
            (selected_book_id is None and not skipped_book)
            or (
                selected_book_id is not None
                and (skipped_book or selected_book_id != book_id)
            )
        ):
            _fail('INVALID_COOP_REWARD', '已处理的附魔书奖励选择无效')


def _validate_current_map_state(state, nodes, current_node):
    vote = state['coordination'].get('map_vote')
    room = state.get('room')
    if (
        state.get('combat') is not None
        or not isinstance(vote, dict)
        or not isinstance(room, dict)
        or room.get('type') != 'map_vote'
        or current_node.get('status') != 'completed'
    ):
        _fail('INVALID_COOP_MAP_VOTE', '协作路线投票状态无效')
    from_node_id = str(vote.get('from_node_id') or '')
    options = vote.get('option_node_ids')
    votes = vote.get('votes_by_seat')
    if (
        from_node_id != str(state.get('current_node_id') or '')
        or from_node_id not in nodes
        or not isinstance(options, list)
        or not options
        or any(not isinstance(node_id, str) or node_id not in nodes for node_id in options)
        or len(options) != len(set(options))
        or options != _coop_outgoing_node_ids(state, from_node_id)
        or any(nodes[node_id].get('status') != 'available' for node_id in options)
        or {
            node_id for node_id, node in nodes.items()
            if node.get('status') == 'available'
        } != set(options)
        or any(str(nodes[node_id].get('type') or '') not in COOP_STAGE1_SUPPORTED_NODE_TYPES for node_id in options)
        or not isinstance(votes, dict)
        or any(seat_key not in state['players'] for seat_key in votes)
        or any(node_id not in options for node_id in votes.values())
        or vote.get('resolved_node_id') is not None
    ):
        _fail('INVALID_COOP_MAP_VOTE', '协作路线投票与地图不一致')
    option_floors = [nodes[node_id].get('floor') for node_id in options]
    if any(isinstance(floor, bool) or not isinstance(floor, int) or floor <= 0 for floor in option_floors):
        _fail('INVALID_COOP_MAP_VOTE', '协作路线楼层无效')
    floor = min(option_floors)
    vote_id = f'route:{from_node_id}:floor:{floor}'
    if (
        str(vote.get('vote_id') or '') != vote_id
        or room.get('vote_id') != vote_id
        or room.get('floor') != floor
    ):
        _fail('INVALID_COOP_MAP_VOTE', '协作路线投票标识无效')


def _validate_current_rest_state(state, nodes, current_node):
    room = state.get('room')
    room_states = state.get('room_states_by_player')
    decision = state['coordination'].get('room_decision')
    current_node_id = str(state.get('current_node_id') or '')
    expected_room_id = f'rest:{current_node_id}'
    if (
        state.get('combat') is not None
        or not isinstance(room, dict)
        or room.get('type') != 'rest'
        or room.get('id') != expected_room_id
        or room.get('node_id') != current_node_id
        or room.get('policy') != 'per_player_barrier'
        or current_node.get('type') != 'rest'
        or current_node.get('status') != 'current'
        or not isinstance(room_states, dict)
        or set(room_states) != set(state['players'])
        or not isinstance(decision, dict)
        or decision.get('decision_id') != expected_room_id
        or decision.get('room_id') != expected_room_id
        or decision.get('policy') != 'per_player_barrier'
    ):
        _fail('INVALID_COOP_ROOM', '协作休息房状态与地图不一致')
    resolved = decision.get('resolved_seats')
    expected_seats = {int(seat_key) for seat_key in state['players']}
    if (
        not isinstance(resolved, list)
        or resolved != sorted(set(resolved))
        or any(isinstance(seat, bool) or not isinstance(seat, int) or seat not in expected_seats for seat in resolved)
        or set(resolved) == expected_seats
    ):
        _fail('INVALID_COOP_ROOM', '协作休息房完成席位无效')
    for seat_key, private in room_states.items():
        seat = int(seat_key)
        expected_options = ['heal', 'upgrade', 'leave']
        if state.get('content_version') == COOP_STORY_CONTENT_VERSION:
            expected_options = [
                'heal',
                'upgrade',
                *(
                    ['gold']
                    if _compiled_player_relics(state['players'][seat_key], 'rest_gold')
                    else []
                ),
                'leave',
            ]
        if (
            not isinstance(private, dict)
            or private.get('options') != expected_options
            or private.get('status') not in {'pending', 'resolved'}
        ):
            _fail('INVALID_COOP_ROOM', '协作休息选项状态无效')
        is_resolved = seat in resolved
        selected = private.get('selected_option')
        if is_resolved != (private.get('status') == 'resolved'):
            _fail('INVALID_COOP_ROOM', '协作休息席位状态不一致')
        if is_resolved and selected not in private['options']:
            _fail('INVALID_COOP_ROOM', '协作休息选择无效')
        if not is_resolved and selected is not None:
            _fail('INVALID_COOP_ROOM', '未完成的协作休息席位不能包含选择')


def _validate_current_chest_state(state, nodes, current_node):
    room = state.get('room')
    room_states = state.get('room_states_by_player')
    decision = state['coordination'].get('room_decision')
    current_node_id = str(state.get('current_node_id') or '')
    expected_room_id = f'chest:{current_node_id}'
    if (
        state.get('combat') is not None
        or not isinstance(room, dict)
        or room.get('type') != 'chest'
        or room.get('id') != expected_room_id
        or room.get('node_id') != current_node_id
        or room.get('policy') != 'per_player_barrier'
        or current_node.get('type') != 'chest'
        or current_node.get('status') != 'current'
        or not isinstance(room_states, dict)
        or set(room_states) != set(state['players'])
        or not isinstance(decision, dict)
        or decision.get('decision_id') != expected_room_id
        or decision.get('room_id') != expected_room_id
        or decision.get('policy') != 'per_player_barrier'
    ):
        _fail('INVALID_COOP_ROOM', '协作宝箱房状态与地图不一致')
    resolved = decision.get('resolved_seats')
    expected_seats = {int(seat_key) for seat_key in state['players']}
    if (
        not isinstance(resolved, list)
        or resolved != sorted(set(resolved))
        or any(isinstance(seat, bool) or not isinstance(seat, int) or seat not in expected_seats for seat in resolved)
        or set(resolved) == expected_seats
    ):
        _fail('INVALID_COOP_ROOM', '协作宝箱完成席位无效')
    for seat_key, private in room_states.items():
        seat = int(seat_key)
        amount = private.get('gold') if isinstance(private, dict) else None
        current_content = state.get('content_version') == COOP_STORY_CONTENT_VERSION
        relic_id = private.get('relic_id') if isinstance(private, dict) else None
        expected_options = (
            ['claim_gold', *(['claim_relic'] if relic_id else []), 'leave']
            if current_content
            else ['claim_gold', 'leave']
        )
        if (
            not isinstance(private, dict)
            or private.get('options') != expected_options
            or private.get('status') not in {'pending', 'resolved'}
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or not 40 <= amount <= 60
        ):
            _fail('INVALID_COOP_ROOM', '协作宝箱选项状态无效')
        if current_content and (
            (relic_id is not None and relic_id not in COOP_CHEST_RELIC_IDS)
            or (relic_id is None and 'claim_relic' in expected_options)
        ):
            _fail('INVALID_COOP_ROOM', '协作宝箱遗物状态无效')
        is_resolved = seat in resolved
        selected = private.get('selected_option')
        if is_resolved != (private.get('status') == 'resolved'):
            _fail('INVALID_COOP_ROOM', '协作宝箱席位状态不一致')
        if is_resolved and selected not in private['options']:
            _fail('INVALID_COOP_ROOM', '协作宝箱选择无效')
        if not is_resolved and selected is not None:
            _fail('INVALID_COOP_ROOM', '未完成的协作宝箱席位不能包含选择')
        owns_relic = relic_id in (state['players'][seat_key].get('relics') or [])
        relic_definition = COOP_STORY_CONTENT.relic_definition(relic_id) or {}
        if current_content:
            if relic_definition.get('stackable'):
                if selected == 'claim_relic' and not owns_relic:
                    _fail('INVALID_COOP_ROOM', '协作宝箱遗物归属与选择不一致')
            elif owns_relic != (selected == 'claim_relic'):
                _fail('INVALID_COOP_ROOM', '协作宝箱遗物归属与选择不一致')


def _validate_current_shop_state(state, nodes, current_node):
    room = state.get('room')
    room_states = state.get('room_states_by_player')
    decision = state['coordination'].get('room_decision')
    current_node_id = str(state.get('current_node_id') or '')
    expected_room_id = f'shop:{current_node_id}'
    if (
        state.get('combat') is not None
        or not isinstance(room, dict)
        or room.get('type') != 'shop'
        or room.get('id') != expected_room_id
        or room.get('node_id') != current_node_id
        or room.get('policy') != 'per_player_barrier'
        or current_node.get('type') != 'shop'
        or current_node.get('status') != 'current'
        or not isinstance(room_states, dict)
        or set(room_states) != set(state['players'])
        or not isinstance(decision, dict)
        or decision.get('decision_id') != expected_room_id
        or decision.get('room_id') != expected_room_id
        or decision.get('policy') != 'per_player_barrier'
    ):
        _fail('INVALID_COOP_ROOM', '协作商店状态与地图不一致')
    resolved = decision.get('resolved_seats')
    expected_seats = {int(seat_key) for seat_key in state['players']}
    if (
        not isinstance(resolved, list)
        or resolved != sorted(set(resolved))
        or any(isinstance(seat, bool) or not isinstance(seat, int) or seat not in expected_seats for seat in resolved)
        or set(resolved) == expected_seats
    ):
        _fail('INVALID_COOP_ROOM', '协作商店完成席位无效')
    for seat_key, private in room_states.items():
        seat = int(seat_key)
        offers = private.get('offers') if isinstance(private, dict) else None
        safe_offers = offers if isinstance(offers, list) else []
        historical_shared = state.get('content_version') != COOP_STORY_CONTENT_VERSION
        expected_options = (
            ['buy_card', 'leave']
            if historical_shared
            else [
                'buy_card',
                *(
                    ['buy_relic']
                    if any(
                        isinstance(offer, dict) and offer.get('kind') == 'relic'
                        for offer in safe_offers
                    )
                    else []
                ),
                'buy_enchantment_book',
                'leave',
            ]
        )
        if (
            not isinstance(private, dict)
            or private.get('options') != expected_options
            or private.get('status') not in {'pending', 'resolved'}
            or not isinstance(offers, list)
            or (
                len(offers) != 3
                if historical_shared
                else not 6 <= len(offers) <= 7
            )
        ):
            _fail('INVALID_COOP_ROOM', '协作商店个人状态无效')
        offer_ids = []
        item_keys = []
        player = state['players'][seat_key]
        character_shop_pool = set(_coop_card_pool_for_player(
            state,
            seat,
            COOP_SHOP_CARD_IDS,
            include_neutral=True,
        ))
        deck = player.get('deck') or []
        deck_by_id = {
            _card_instance_id(card): card
            for card in deck
            if isinstance(card, dict)
        }
        purchased_bargaining_here = sum(
            isinstance(item, dict)
            and item.get('kind') == 'relic'
            and item.get('item_id') == 'bargaining'
            and item.get('status') == 'purchased'
            for item in offers
        ) if not historical_shared else 0
        kind_indexes = {'card': 0, 'relic': 0, 'enchantment_book': 0}
        for index, offer in enumerate(offers):
            if not isinstance(offer, dict):
                _fail('INVALID_COOP_ROOM', '协作商店商品无效')
            offer_id = str(offer.get('offer_id') or '')
            status = str(offer.get('status') or '')
            price = offer.get('price')
            if (
                status not in {'available', 'purchased'}
                or isinstance(price, bool)
                or not isinstance(price, int)
                or price <= 0
            ):
                _fail('INVALID_COOP_ROOM', '协作商店商品契约无效')
            if historical_shared:
                kind = 'card'
                item_id = str(offer.get('card_id') or '')
                expected_offer_id = f'shop:{current_node_id}:seat:{seat}:offer:{index}:{item_id}'
                if (
                    offer_id != expected_offer_id
                    or not _compiled_pool_contains(state, item_id, COOP_SHOP_CARD_IDS)
                    or offer.get('upgraded') is not False
                ):
                    _fail('INVALID_COOP_ROOM', '协作商店商品契约无效')
                instance_id = offer.get('card_instance_id')
            else:
                kind = str(offer.get('kind') or '')
                item_id = str(offer.get('item_id') or '')
                if kind not in kind_indexes:
                    _fail('INVALID_COOP_ROOM', '协作商店商品类型无效')
                kind_index = kind_indexes[kind]
                kind_indexes[kind] += 1
                expected_offer_id = (
                    f'shop:{current_node_id}:seat:{seat}:{kind}:{kind_index}:{item_id}'
                )
                if offer_id != expected_offer_id:
                    _fail('INVALID_COOP_ROOM', '协作商店商品标识无效')
                if kind == 'card':
                    if (
                        offer.get('card_id') != item_id
                        or offer.get('upgraded') is not False
                        or item_id not in COOP_SHOP_CARD_IDS
                        or item_id not in character_shop_pool
                    ):
                        _fail('INVALID_COOP_ROOM', '协作商店卡牌商品无效')
                    current_price = _shop_card_price(item_id, state.get('difficulty'), player)
                elif kind == 'relic':
                    if (
                        offer.get('relic_id') != item_id
                        or item_id not in COOP_SHOP_RELIC_IDS
                    ):
                        _fail('INVALID_COOP_ROOM', '协作商店遗物商品无效')
                    current_price = _shop_relic_price(item_id, state.get('difficulty'), player)
                else:
                    if (
                        offer.get('book_id') != item_id
                        or item_id not in STORY_ENCHANTMENT_BOOKS
                    ):
                        _fail('INVALID_COOP_ROOM', '协作商店附魔书商品无效')
                    current_price = _shop_enchantment_book_price(
                        item_id,
                        state.get('difficulty'),
                        player,
                        listed_base=offer.get('base_price'),
                    )
                if status == 'available' and price != current_price:
                    _fail('INVALID_COOP_ROOM', '协作商店可购商品价格无效')
                if status == 'purchased':
                    non_bargaining_relics = [
                        relic_id for relic_id in player.get('relics') or []
                        if relic_id != 'bargaining'
                    ]
                    final_bargaining_count = sum(
                        relic_id == 'bargaining'
                        for relic_id in player.get('relics') or []
                    )
                    initial_bargaining_count = max(
                        0,
                        final_bargaining_count - purchased_bargaining_here,
                    )
                    allowed_prices = set()
                    for bargaining_count in range(
                        initial_bargaining_count,
                        final_bargaining_count + 1,
                    ):
                        price_player = deepcopy(player)
                        price_player['relics'] = [
                            *non_bargaining_relics,
                            *(['bargaining'] * bargaining_count),
                        ]
                        historical_price = (
                            _shop_card_price(item_id, state.get('difficulty'), price_player)
                            if kind == 'card'
                            else _shop_relic_price(item_id, state.get('difficulty'), price_player)
                            if kind == 'relic'
                            else _shop_enchantment_book_price(
                                item_id,
                                state.get('difficulty'),
                                price_player,
                                listed_base=offer.get('base_price'),
                            )
                        )
                        allowed_prices.add(historical_price)
                    if price not in allowed_prices:
                        _fail('INVALID_COOP_ROOM', '协作商店成交价格无效')
                instance_id = offer.get('item_instance_id')
            if status == 'available' and instance_id is not None:
                _fail('INVALID_COOP_ROOM', '未购买商品不能绑定实例')
            if status == 'purchased' and kind == 'card':
                stored_card = deck_by_id.get(str(instance_id or ''))
                if not isinstance(stored_card, dict) or stored_card.get('def_id') != item_id:
                    _fail('INVALID_COOP_ROOM', '已购商品与个人卡组不一致')
            if status == 'purchased' and kind == 'relic' and (
                instance_id != item_id or item_id not in (player.get('relics') or [])
            ):
                _fail('INVALID_COOP_ROOM', '已购遗物与个人遗物状态不一致')
            if status == 'purchased' and kind == 'enchantment_book' and not re.fullmatch(
                r'[A-Za-z0-9._:-]{1,128}',
                str(instance_id or ''),
            ):
                _fail('INVALID_COOP_ROOM', '已购附魔书实例无效')
            if status == 'available' and kind == 'relic' and item_id in (player.get('relics') or []):
                definition = COOP_STORY_CONTENT.relic_definition(item_id) or {}
                if not definition.get('stackable'):
                    _fail('INVALID_COOP_ROOM', '已拥有遗物不能继续作为可购商品')
            offer_ids.append(offer_id)
            item_keys.append((kind, item_id))
        if len(offer_ids) != len(set(offer_ids)) or len(item_keys) != len(set(item_keys)):
            _fail('INVALID_COOP_ROOM', '协作商店商品重复')
        is_resolved = seat in resolved
        selected = private.get('selected_option')
        if is_resolved != (private.get('status') == 'resolved'):
            _fail('INVALID_COOP_ROOM', '协作商店席位状态不一致')
        if is_resolved and selected != 'leave':
            _fail('INVALID_COOP_ROOM', '协作商店离开状态无效')
        if not is_resolved and selected is not None:
            _fail('INVALID_COOP_ROOM', '未离开的协作商店席位不能包含结束选择')


def _validate_current_event_state(state, nodes, current_node):
    room = state.get('room')
    room_states = state.get('room_states_by_player')
    decision = state['coordination'].get('room_decision')
    current_node_id = str(state.get('current_node_id') or '')
    expected_room_id = f'event:{current_node_id}'
    content_id = str((room or {}).get('content_id') or '')
    current_content = str(state.get('content_version') or '') == COOP_STORY_CONTENT_VERSION
    adapted = COOP_ADAPTED_EVENT_DEFINITIONS.get(str(state.get('biome') or ''))
    allowed_event_ids = set(COOP_STORY_CONTENT.event_ids(state.get('biome')))
    if isinstance(adapted, dict):
        allowed_event_ids.add(str(adapted.get('id') or ''))
    if current_content and content_id not in allowed_event_ids:
        _fail('INVALID_COOP_ROOM', '协作事件不在当前生物群系内容池中')
    definition = _coop_event_definition_for_state(
        state,
        content_id,
        (room or {}).get('content_snapshot'),
    )
    option_ids = _coop_event_option_ids(definition)
    policy = str((definition.get('coop') or {}).get('policy') or '')
    if (
        state.get('combat') is not None
        or not isinstance(room, dict)
        or room.get('type') != 'event'
        or room.get('id') != expected_room_id
        or room.get('node_id') != current_node_id
        or room.get('title') != definition.get('title')
        or room.get('description') != definition.get('description')
        or (current_content and room.get('content_snapshot') != definition)
        or room.get('policy') != policy
        or current_node.get('type') != 'event'
        or current_node.get('status') != 'current'
        or not isinstance(room_states, dict)
        or set(room_states) != set(state['players'])
        or not isinstance(decision, dict)
        or decision.get('decision_id') != expected_room_id
        or decision.get('room_id') != expected_room_id
        or decision.get('policy') != policy
        or decision.get('resolved_option_id') is not None
    ):
        _fail('INVALID_COOP_ROOM', '协作事件状态与地图不一致')
    resolved = decision.get('resolved_seats')
    votes = decision.get('votes_by_seat')
    expected_seats = {int(seat_key) for seat_key in state['players']}
    if (
        not isinstance(resolved, list)
        or resolved != sorted(set(resolved))
        or any(isinstance(seat, bool) or not isinstance(seat, int) or seat not in expected_seats for seat in resolved)
        or set(resolved) == expected_seats
        or not isinstance(votes, dict)
        or set(votes) != {str(seat) for seat in resolved}
        or any(choice not in option_ids for choice in votes.values())
    ):
        _fail('INVALID_COOP_ROOM', '协作事件投票状态无效')
    for seat_key, private in room_states.items():
        seat = int(seat_key)
        if (
            not isinstance(private, dict)
            or private.get('options') != list(option_ids)
            or private.get('status') not in {'pending', 'resolved'}
        ):
            _fail('INVALID_COOP_ROOM', '协作事件个人状态无效')
        is_resolved = seat in resolved
        selected = private.get('selected_option')
        if is_resolved != (private.get('status') == 'resolved'):
            _fail('INVALID_COOP_ROOM', '协作事件席位状态不一致')
        if is_resolved and (selected not in option_ids or votes.get(seat_key) != selected):
            _fail('INVALID_COOP_ROOM', '协作事件选择与投票不一致')
        if not is_resolved and selected is not None:
            _fail('INVALID_COOP_ROOM', '未投票的协作事件席位不能包含选择')


def _validate_current_opening_state(state, nodes, current_node):
    room = state.get('room')
    room_states = state.get('room_states_by_player')
    decision = state['coordination'].get('room_decision')
    expected_room_id = _coop_opening_room_id(state)
    if (
        not _is_opening_content_version(state.get('content_version'))
        or state.get('current_floor') != 1
        or current_node.get('type') != 'blessing'
        or current_node.get('status') != 'current'
        or not isinstance(room, dict)
        or room.get('id') != expected_room_id
        or room.get('type') != 'opening'
        or room.get('node_id') != state.get('current_node_id')
        or room.get('stage') != 'blessing'
        or room.get('policy') != 'per_player_private_barrier'
        or not isinstance(room_states, dict)
        or set(room_states) != set(state['players'])
        or not isinstance(decision, dict)
        or set(decision) != {
            'decision_id', 'room_id', 'policy', 'resolved_seats'
        }
        or decision.get('decision_id') != expected_room_id
        or decision.get('room_id') != expected_room_id
        or decision.get('policy') != 'per_player_private_barrier'
    ):
        _fail('INVALID_COOP_OPENING', '协作开局状态与第一层不一致')
    resolved = decision.get('resolved_seats')
    expected_seats = {int(seat_key) for seat_key in state['players']}
    if (
        not isinstance(resolved, list)
        or resolved != sorted(set(resolved))
        or any(
            isinstance(seat, bool)
            or not isinstance(seat, int)
            or seat not in expected_seats
            for seat in resolved
        )
        or set(resolved) == expected_seats
    ):
        _fail('INVALID_COOP_OPENING', '协作开局完成席位无效')
    for seat_key, private in room_states.items():
        seat = int(seat_key)
        options = private.get('options') if isinstance(private, dict) else None
        selected = private.get('selected_option') if isinstance(private, dict) else None
        is_resolved = seat in resolved
        if (
            not isinstance(private, dict)
            or set(private) != {'status', 'stage', 'options', 'selected_option'}
            or private.get('stage') != 'blessing'
            or private.get('status') not in {'pending', 'resolved'}
            or not isinstance(options, list)
            or len(options) != 3
            or len(set(options)) != len(options)
            or any(
                not _compiled_pool_contains(state, option, COOP_OPENING_BLESSING_IDS)
                for option in options
            )
            or is_resolved != (private.get('status') == 'resolved')
            or (is_resolved and selected not in options)
            or (not is_resolved and selected is not None)
        ):
            _fail('INVALID_COOP_OPENING', '协作开局个人选项无效')
        player = state['players'][seat_key]
        blessing_history = player.get('blessings')
        stage = int(state.get('stage') or 1)
        expected_previous_count = stage - 1
        if (
            not isinstance(blessing_history, list)
            or (is_resolved and (
                player.get('blessing') != selected
                or len(blessing_history) != expected_previous_count + 1
                or blessing_history[-1:] != [selected]
            ))
            or (not is_resolved and (
                len(blessing_history) != expected_previous_count
                or player.get('blessing') != (
                    blessing_history[-1] if blessing_history else None
                )
            ))
        ):
            _fail('INVALID_COOP_OPENING', '协作开局赐福记录无效')


def _validate_coop_live_state_current(state):
    """Validate the three-stage journey without exposing legacy looseness."""

    validate_story_state_v10(state, expected_mode='coop')
    content_version = str(state.get('content_version') or '')
    if content_version not in COOP_STAGE1_CONTENT_VERSIONS and not _is_shared_content_version(content_version):
        _fail('UNSUPPORTED_COOP_CONTENT_VERSION', '协作旅程内容版本不受支持')
    opening_contract = _is_opening_content_version(content_version)
    phase = str(state.get('phase') or '')
    if phase not in {
        'journey_setup', 'combat', 'reward', 'map', 'room',
        'stage_complete', 'complete', 'game_over'
    }:
        _fail('INVALID_COOP_PHASE', '协作旅程阶段无效')
    if not isinstance(state.get('completed'), bool) or state.get('completed') != (phase == 'complete'):
        _fail('INVALID_COOP_PROGRESSION', '协作旅程完成标记与阶段不一致')
    progression = state.get('coop_progression')
    story_map = state.get('map')
    if not isinstance(progression, dict) or not isinstance(story_map, dict):
        _fail('INVALID_COOP_PROGRESSION', '协作阶段进度无效')
    floor_count = story_map.get('floor_count')
    encounter_index = progression.get('encounter_index')
    stage = state.get('stage')
    stage_definition = (
        COOP_STORY_STAGES.get(stage)
        if not isinstance(stage, bool) and isinstance(stage, int)
        else None
    )
    if stage_definition is None:
        _fail('INVALID_COOP_MAP', '协作阶段地图元数据无效')
    if (
        progression.get('contract_version') != COOP_STAGE1_CONTRACT_VERSION
        or progression.get('chapter') != stage
        or state.get('biome') != stage_definition['biome']
        or isinstance(floor_count, bool)
        or not isinstance(floor_count, int)
        or floor_count <= 1
        or progression.get('max_floor') != floor_count
        or isinstance(encounter_index, bool)
        or not isinstance(encounter_index, int)
        or encounter_index < (0 if opening_contract else 1)
    ):
        _fail('INVALID_COOP_PROGRESSION', '协作阶段进度无效')
    completed_combat_ids = _validated_string_list(
        progression.get('completed_combat_ids'),
        code='INVALID_COOP_PROGRESSION',
        label='协作战斗完成记录',
    )
    completed_node_ids = _validated_string_list(
        progression.get('completed_node_ids'),
        code='INVALID_COOP_PROGRESSION',
        label='协作节点完成记录',
    )
    completed_stages = _validated_string_list(
        [str(value) for value in progression.get('completed_stages', [])]
        if isinstance(progression.get('completed_stages'), list)
        else progression.get('completed_stages'),
        code='INVALID_COOP_PROGRESSION',
        label='协作阶段完成记录',
    )
    try:
        completed_stages = [int(value) for value in completed_stages]
    except (TypeError, ValueError):
        _fail('INVALID_COOP_PROGRESSION', '协作阶段完成记录无效')
    expected_completed_stages = list(range(1, stage))
    if phase in {'stage_complete', 'complete'}:
        expected_completed_stages.append(stage)
    if completed_stages != expected_completed_stages:
        _fail('INVALID_COOP_PROGRESSION', '协作阶段完成记录不是连续旅程')
    expected_encounter_index = len(completed_combat_ids) + (
        1 if phase in {'combat', 'game_over'} else 0
    )
    if (
        encounter_index != expected_encounter_index
        or (
            not opening_contract
            and completed_combat_ids
            and completed_combat_ids[0] != COOP_INTRO_COMBAT_ID
        )
    ):
        _fail('INVALID_COOP_PROGRESSION', '协作遭遇序号与完成记录不一致')
    nodes = _validate_current_stage_map(state)
    _validate_current_rng_streams(state)
    if any(
        str(node.get('type') or '') not in (
            {'blessing'} if int(node.get('floor') or 0) == 1 else COOP_STAGE1_SUPPORTED_NODE_TYPES
        )
        for node in nodes.values()
    ):
        _fail('INVALID_COOP_MAP', '协作地图包含尚未接入的节点')
    if any(node_id not in nodes or nodes[node_id].get('status') != 'completed' for node_id in completed_node_ids):
        _fail('INVALID_COOP_PROGRESSION', '协作节点完成记录与地图不一致')
    current_node_id = str(state.get('current_node_id') or '')
    current_node = nodes.get(current_node_id)
    current_floor = state.get('current_floor')
    if (
        current_node is None
        or isinstance(current_floor, bool)
        or not isinstance(current_floor, int)
        or current_floor != current_node.get('floor')
    ):
        _fail('INVALID_COOP_MAP', '协作当前节点与楼层不一致')
    completed_through_current = phase in {'map', 'stage_complete', 'complete'}
    expected_completed_count = current_floor if completed_through_current else current_floor - 1
    if (
        expected_completed_count < 0
        or len(completed_node_ids) != expected_completed_count
        or any(
            nodes[node_id].get('floor') != expected_floor
            for expected_floor, node_id in enumerate(completed_node_ids, start=1)
            if node_id in nodes
        )
    ):
        _fail('INVALID_COOP_PROGRESSION', '协作已完成节点不是连续楼层路径')
    path_node_ids = list(completed_node_ids)
    if not completed_through_current:
        path_node_ids.append(current_node_id)
    edge_pairs = {
        (str(edge.get('from') or ''), str(edge.get('to') or ''))
        for edge in story_map['edges']
    }
    if any(
        (source, target) not in edge_pairs
        for source, target in zip(path_node_ids, path_node_ids[1:])
    ):
        _fail('INVALID_COOP_PROGRESSION', '协作已完成节点没有形成真实路线')
    allowed_statuses = {'locked', 'available', 'current', 'completed'}
    if any(node.get('status') not in allowed_statuses for node in nodes.values()):
        _fail('INVALID_COOP_MAP', '协作地图节点状态无效')
    map_completed_ids = {
        node_id for node_id, node in nodes.items() if node.get('status') == 'completed'
    }
    if map_completed_ids != set(completed_node_ids):
        _fail('INVALID_COOP_PROGRESSION', '协作节点完成记录与地图状态不一致')
    current_status_ids = {
        node_id for node_id, node in nodes.items() if node.get('status') == 'current'
    }
    expected_current_ids = (
        set() if phase in {'map', 'stage_complete', 'complete'} else {current_node_id}
    )
    if current_status_ids != expected_current_ids:
        _fail('INVALID_COOP_MAP', '协作地图当前节点状态不唯一')
    expected_completed_combat_ids = []
    for node_id in completed_node_ids:
        node = nodes[node_id]
        if not opening_contract and int(node.get('floor') or 0) == 1:
            expected_completed_combat_ids.append(COOP_INTRO_COMBAT_ID)
        elif str(node.get('type') or '') in {'combat', 'elite', 'boss'}:
            expected_completed_combat_ids.append(f'{state["biome"]}-route-{node_id}')
    if phase == 'reward' and current_node_id not in completed_node_ids:
        expected_completed_combat_ids.append(
            COOP_INTRO_COMBAT_ID
            if not opening_contract and current_floor == 1
            else f'{state["biome"]}-route-{current_node_id}'
        )
    if completed_combat_ids != expected_completed_combat_ids:
        _fail('INVALID_COOP_PROGRESSION', '协作战斗完成记录与地图路径不一致')
    _validate_current_player_decks(state)

    combat = state.get('combat')
    ready_seats = state['coordination'].get('combat_ready_seats')
    ready_round = state['coordination'].get('combat_ready_round')
    room = state.get('room')
    if not isinstance(room, dict):
        _fail('INVALID_COOP_ROOM', '协作房间状态无效')
    setup_difficulties = room.get('difficulties') if isinstance(room, dict) else None
    valid_setup_difficulties = (
        isinstance(setup_difficulties, list)
        and bool(setup_difficulties)
        and len(setup_difficulties) == len(set(setup_difficulties))
        and setup_difficulties == [
            difficulty
            for difficulty in COOP_STAGE1_DIFFICULTIES
            if difficulty in set(setup_difficulties)
        ]
    )
    if phase == 'journey_setup' and (
        not opening_contract
        or current_floor != 1
        or current_node.get('type') != 'blessing'
        or current_node.get('status') != 'current'
        or room.get('type') != 'journey_setup'
        or room.get('stage') != 1
        or room.get('biomes') != ['garden']
        or not valid_setup_difficulties
        or room.get('modes') != ['standard']
    ):
        _fail('INVALID_COOP_SETUP', '协作旅程设置状态无效')
    if phase in {'combat', 'game_over'}:
        if not isinstance(combat, dict):
            _fail('INVALID_COMBAT_STATE', '协作战斗状态无效')
        validate_coop_combat_state(state)
        _validate_current_compiled_combat(state, room)
        expected_combat_id = (
            COOP_INTRO_COMBAT_ID
            if not opening_contract and current_floor == 1
            else f'{state["biome"]}-route-{current_node_id}'
        )
        expected_encounter = (
            COOP_INTRO_ENCOUNTER_ID
            if not opening_contract and current_floor == 1
            else str(room.get('encounter_id') or '')
        )
        if (
            combat.get('id') != expected_combat_id
            or combat.get('encounter_id') != expected_encounter
            or room.get('type') != 'combat'
            or current_node.get('status') != 'current'
            or (
                (opening_contract or current_floor > 1)
                and current_node.get('type') not in {'combat', 'elite', 'boss'}
            )
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作战斗与地图进度不一致')
        if phase == 'combat' and (
            combat.get('outcome') is not None
            or ready_round != combat.get('round')
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作战斗回合状态无效')
        if phase == 'game_over' and (
            combat.get('outcome') != 'defeat'
            or ready_seats != []
            or ready_round is not None
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作失败状态无效')
    elif combat is not None or ready_seats != [] or ready_round is not None:
        _fail('INVALID_COOP_PHASE', '非战斗阶段不能保留战斗状态')

    last_combat = state.get('last_combat')
    if completed_combat_ids:
        if (
            not isinstance(last_combat, dict)
            or last_combat.get('id') != completed_combat_ids[-1]
            or last_combat.get('outcome') != 'victory'
            or not isinstance(last_combat.get('encounter_id'), str)
            or isinstance(last_combat.get('round'), bool)
            or not isinstance(last_combat.get('round'), int)
            or last_combat.get('round') <= 0
        ):
            _fail('INVALID_COOP_PROGRESSION', '协作上一场战斗摘要无效')
    elif last_combat is not None:
        _fail('INVALID_COOP_PROGRESSION', '尚未胜利时不能保留战斗摘要')

    rewards = state.get('rewards_by_player')
    shared_reward = state.get('shared_reward')
    map_vote = state['coordination'].get('map_vote')
    room_states = state.get('room_states_by_player')
    room_decision = state['coordination'].get('room_decision')
    if phase == 'reward':
        if map_vote is not None or room_states is not None or room_decision is not None:
            _fail('INVALID_COOP_REWARD', '奖励阶段保留了不兼容的决策状态')
        _validate_current_reward_state(state, nodes, current_node, completed_combat_ids)
    elif rewards is not None or shared_reward is not None:
        _fail('INVALID_COOP_REWARD', '非奖励阶段不能保留个人奖励')
    if phase == 'map':
        if room_states is not None or room_decision is not None:
            _fail('INVALID_COOP_MAP_VOTE', '路线阶段保留了房间私有状态')
        _validate_current_map_state(state, nodes, current_node)
    elif map_vote is not None:
        _fail('INVALID_COOP_MAP_VOTE', '非路线阶段不能保留路线投票')
    if phase == 'room':
        room_type = str(room.get('type') or '')
        if room_type == 'opening':
            _validate_current_opening_state(state, nodes, current_node)
        elif room_type == 'rest':
            _validate_current_rest_state(state, nodes, current_node)
        elif room_type == 'chest':
            _validate_current_chest_state(state, nodes, current_node)
        elif room_type == 'shop':
            _validate_current_shop_state(state, nodes, current_node)
        elif room_type == 'event':
            _validate_current_event_state(state, nodes, current_node)
        else:
            _fail('INVALID_COOP_ROOM', '协作房间类型尚未接入')
    elif phase != 'stage_complete' and (room_states is not None or room_decision is not None):
        _fail('INVALID_COOP_ROOM', '非房间阶段不能保留房间私有状态')
    if phase == 'stage_complete':
        expected_seats = {int(seat_key) for seat_key in state['players']}
        resolved = room_decision.get('resolved_seats') if isinstance(room_decision, dict) else None
        if (
            room.get('type') != 'stage_complete'
            or room.get('id') != f'stage-complete:{stage}'
            or room.get('stage') != stage
            or room.get('policy') != 'all_members_ready'
            or state.get('completed_stage') != stage
            or current_floor != floor_count
            or current_node.get('type') != 'boss'
            or current_node.get('status') != 'completed'
            or current_node_id not in completed_node_ids
            or not isinstance(room_states, dict)
            or set(room_states) != set(state['players'])
            or any(
                not isinstance(private, dict)
                or set(private) != {'status'}
                or private.get('status') not in {'pending', 'resolved'}
                for private in room_states.values()
            )
            or not isinstance(room_decision, dict)
            or set(room_decision) != {
                'decision_id', 'room_id', 'policy', 'resolved_seats'
            }
            or room_decision.get('decision_id') != room.get('id')
            or room_decision.get('room_id') != room.get('id')
            or room_decision.get('policy') != 'all_members_ready'
            or not isinstance(resolved, list)
            or resolved != sorted(set(resolved))
            or any(seat not in expected_seats for seat in resolved)
            or set(resolved) == expected_seats
            or any(
                (private.get('status') == 'resolved') != (int(seat_key) in resolved)
                for seat_key, private in room_states.items()
            )
        ):
            _fail('INVALID_COOP_COMPLETION', '协作阶段完成状态无效')
    elif phase == 'complete':
        if (
            stage != COOP_FINAL_STAGE
            or room.get('type') != 'coop_complete'
            or room.get('stage') != COOP_FINAL_STAGE
            or state.get('completed_stage') != COOP_FINAL_STAGE
            or current_floor != floor_count
            or current_node.get('type') != 'boss'
            or current_node.get('status') != 'completed'
            or room_states is not None
            or room_decision is not None
        ):
            _fail('INVALID_COOP_COMPLETION', '协作完整旅程完成状态无效')
    elif state.get('completed_stage') != (completed_stages[-1] if completed_stages else None):
        _fail('INVALID_COOP_COMPLETION', '协作已完成阶段标记无效')
    if phase in {'combat', 'game_over'} and (
        rewards is not None or map_vote is not None or room_states is not None or room_decision is not None
    ):
        _fail('INVALID_COOP_PHASE', '协作战斗阶段保留了不兼容的决策状态')
    return True


def validate_coop_live_state(state):
    """Route each persisted cooperative contract through its frozen validator."""

    version = str((state or {}).get('content_version') or '') if isinstance(state, dict) else ''
    if version == COOP_LEGACY_CONTENT_VERSION:
        return _validate_coop_live_state_legacy(state)
    if version in COOP_STAGE1_CONTENT_VERSIONS or _is_shared_content_version(version):
        return _validate_coop_live_state_current(state)
    _fail('UNSUPPORTED_COOP_CONTENT_VERSION', '协作旅程内容版本不受支持')
