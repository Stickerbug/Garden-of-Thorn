"""新卡表（96 张）接入引擎的契约测试。

覆盖三件事：
1. 内容层能按角色开关卡牌规则版本；
2. 新表本身符合引擎的字段契约（类型 / 稀有度 / 目标 / 效果 op / 标签）；
3. 打开版本 2 之后，一局真实旅程能起手、进战斗、出牌。
"""

import re

import pytest

from gtn.content.story import card_registry
from gtn.content.story.card_catalog_v2 import CARDS
from gtn.content.story.card_runtime_v2 import build_cards, coverage
from gtn.content.story.story_content import (
    STORY_BLESSINGS,
    STORY_CARD_TYPES,
    STORY_RARITIES,
    STORY_TAGS,
)
from gtn.rules.story_effects import STORY_EFFECT_TYPES, story_effect_steps
from gtn.rules.story_engine import apply_story_action
from gtn.rules.story_mode import (
    STORY_CARD_RULES_VERSION,
    build_initial_story_state,
    card_rules_version_for,
)

_ALLOWED_TARGETS = {"none", "self", "enemy", "all"}


def _engine_ops():
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "gtn" / "rules" / "story_engine.py"
    text = source.read_text(encoding="utf-8")
    return set(re.findall(r"effect_type == '([a-z_]+)'", text)) | STORY_EFFECT_TYPES


def _collect_ops(effects):
    ops = set()
    for effect in story_effect_steps(effects or ()):
        if isinstance(effect, dict) and effect.get("type"):
            ops.add(effect["type"])
    return ops


def test_card_rules_version_is_scoped_to_full_new_character():
    assert STORY_CARD_RULES_VERSION == 2
    assert card_rules_version_for("common_flower") == 2
    assert card_rules_version_for("mage") == 1
    assert card_rules_version_for("") == 2


def test_engine_defaults_to_legacy_rules_for_replays_without_a_version():
    state = build_initial_story_state("rules-default")
    assert state.get("card_rules_version", 1) == 1
    legacy_state = build_initial_story_state(
        "rules-v2", card_rules_version=STORY_CARD_RULES_VERSION
    )
    assert legacy_state["card_rules_version"] == 2


def test_new_journey_carries_the_version_and_uses_new_starter_cards():
    state = build_initial_story_state("rules-v2", card_rules_version=STORY_CARD_RULES_VERSION)
    assert state["card_rules_version"] == 2
    new_ids = set(build_cards())
    deck_ids = {card["def_id"] for card in state["player"]["deck"]}
    assert deck_ids <= new_ids


def test_legacy_character_keeps_the_old_table():
    state = build_initial_story_state("rules-legacy", character_id="mage")
    assert state.get("card_rules_version", 1) == 1
    new_ids = set(build_cards())
    deck_ids = {card["def_id"] for card in state["player"]["deck"]}
    assert deck_ids - new_ids, "法师牌组里应有新表没有的旧专属牌"


def test_registry_switches_the_visible_table():
    token = card_registry.activate(2)
    try:
        catalog_ids = {card['id'] for card in CARDS}
        assert catalog_ids <= set(card_registry.STORY_CARDS)
        extras = set(card_registry.STORY_CARDS) - catalog_ids
        assert 'corruption' in extras
        assert all(card_registry.STORY_CARDS[card_id]['rarity'] == 'special' for card_id in extras)
    finally:
        card_registry.deactivate(token)
    assert card_registry.STORY_CARDS["basic"] == card_registry.legacy_cards()["basic"]


def test_new_cards_follow_the_engine_field_contract():
    cards = build_cards()
    implemented, pending = coverage()["implemented"], coverage()["pending"]
    assert set(implemented) | set(pending) == {card["id"] for card in CARDS}
    assert not set(implemented) & set(pending)
    engine_ops = _engine_ops()
    unknown_ops = set()
    for card_id in implemented:
        card = cards[card_id]
        assert card["type"] in STORY_CARD_TYPES, card_id
        assert card["rarity"] in STORY_RARITIES, card_id
        if card["target"] != "none":
            assert card["target"] in _ALLOWED_TARGETS, card_id
        assert set(card["tags"]) <= set(STORY_TAGS), card_id
        unknown_ops |= _collect_ops(card["effects"]) - engine_ops
        upgrade = card.get("upgrade") or {}
        unknown_ops |= _collect_ops(upgrade.get("effects")) - engine_ops
        if upgrade.get("infinite_formula"):
            continue
    assert not unknown_ops


def test_version_two_combat_can_play_a_new_card():
    seed = "rules-v2-combat"
    state = build_initial_story_state(
        seed, card_rules_version=STORY_CARD_RULES_VERSION
    )
    state, _ = apply_story_action(
        state,
        "start_journey",
        {"biome": "garden", "difficulty": "normal"},
        seed,
    )
    state["blessing_options"] = list(STORY_BLESSINGS)
    state, _ = apply_story_action(
        state, "choose_blessing", {"blessing_id": "max_health"}, seed
    )
    node = next(
        node
        for floor in state["map"]["floors"]
        for node in floor["nodes"]
        if node["status"] == "available"
    )
    state, _ = apply_story_action(state, "enter_node", {"node_id": node["id"]}, seed)
    combat = state.get("combat")
    if not combat:
        pytest.skip("第一个房间不是战斗")
    attack = next(
        (card for card in combat["hand"] if card["def_id"] == "basic"),
        None,
    )
    if not attack:
        pytest.skip("起手没有基本")
    target = combat["enemies"][0]
    before = target["health"]
    state, events = apply_story_action(
        state,
        "play_card",
        {"card_instance_id": attack["instance_id"], "target_id": target["id"]},
        seed,
    )
    hit = [event for event in events if event.get("type") == "enemy_damage"]
    assert hit, events
    assert state["combat"]["enemies"][0]["health"] <= before
