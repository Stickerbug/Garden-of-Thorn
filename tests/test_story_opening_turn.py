"""开局的能量必须走「回合开始」判定，而不是单独写死一个数值。"""

from gtn.content.story.story_content import STORY_BLESSINGS
from gtn.rules.story_engine import apply_story_action
from gtn.rules.story_mode import build_initial_story_state


def _begin_combat(seed='opening-turn', relics=(), card_rules_version=1):
    state = build_initial_story_state(
        seed,
        'common_flower',
        card_rules_version=card_rules_version,
    )
    state, _ = apply_story_action(
        state,
        'start_journey',
        {'biome': 'garden', 'difficulty': 'normal'},
        seed,
    )
    for relic_id in relics:
        if relic_id not in state['player']['relics']:
            state['player']['relics'].append(relic_id)
    state['blessing_options'] = list(STORY_BLESSINGS)
    state, _ = apply_story_action(
        state,
        'choose_blessing',
        {'blessing_id': 'max_health'},
        seed,
    )
    node = next(
        node
        for floor in state['map']['floors']
        for node in floor['nodes']
        if node['status'] == 'available'
    )
    return apply_story_action(state, 'enter_node', {'node_id': node['id']}, seed)


def test_opening_refill_is_a_real_turn_start_gain():
    state, events = _begin_combat(card_rules_version=2)
    assert state['combat']['elixir'] == state['player']['max_elixir'] == 5
    refills = [
        event
        for event in events
        if event.get('type') == 'elixir' and int(event.get('before') or 0) == 0
    ]
    assert refills, '开局应当产生一条 0→5 的回费事件'
    assert refills[0]['amount'] == 5
    assert refills[0]['after'] == 5


def test_opening_fires_turn_start_relic_hooks():
    state, events = _begin_combat(
        'opening-turn-relic',
        relics=('mana_spring',),
        card_rules_version=2,
    )
    assert state['combat']['elixir'] == state['player']['max_elixir'] == 5
    # 魔力源泉是 on_turn_start 钩子：开局那一回合也要给魔力。
    assert state['combat']['magic'] == 1
