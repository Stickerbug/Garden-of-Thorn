import pathlib
import shutil
import tempfile

import pytest

from gtn.content.story import relic_catalog, relic_registry
from gtn.content.story.story_content import STORY_RELICS as LEGACY_RELICS
from gtn.rules import story_engine, story_mode, story_relics


@pytest.fixture(autouse=True)
def _restore_version():
    token = relic_registry.activate(1)
    yield
    relic_registry.deactivate(token)


@pytest.fixture()
def story_state(tmp_path):
    state = story_mode.build_initial_story_state(
        seed=1234, character_id="common_flower", card_rules_version=2
    )
    assert state["card_rules_version"] == 2
    return state


def test_v1_table_is_the_legacy_one():
    relic_registry.activate(1)
    table = relic_registry.active_relics()
    assert table == LEGACY_RELICS
    assert "body_training" not in table


def test_v2_table_merges_new_and_legacy_entries():
    relic_registry.activate(2)
    table = relic_registry.active_relics()
    for relic in relic_catalog.RELICS:
        assert relic["id"] in table
    # 旧 id 仍在表里：引擎里 12 处静态引用（战斗/商店/弃牌）靠它工作。
    assert "bargaining" in table
    # 新表有 20 个 id 与旧表同名（如 energetic / rigid），合并后按并集计。
    overlap = {relic["id"] for relic in relic_catalog.RELICS} & set(LEGACY_RELICS)
    assert len(table) == len(LEGACY_RELICS) + len(relic_catalog.RELICS) - len(overlap)
    assert len(overlap) == 20


def test_v2_inherits_legacy_scripts_through_aliases():
    relic_registry.activate(2)
    table = relic_registry.active_relics()
    # 磨刀石 → 旧「sharpen」是获得时升级 2 张
    assert table["whetstone"]["script"] == LEGACY_RELICS["sharpen"]["script"]
    assert table["whetstone"]["amount"] == LEGACY_RELICS["sharpen"]["amount"]
    # 富甲一方 → 旧「rich」是获得时发金币
    assert table["wealthy"]["script"] == LEGACY_RELICS["rich"]["script"]
    assert table["wealthy"]["amount"] == LEGACY_RELICS["rich"]["amount"]
    # 返回原点与新表同名，直接继承脚本
    assert table["return_to_origin"]["script"] == LEGACY_RELICS["return_to_origin"]["script"]


def test_pools_follow_the_new_design_table():
    relic_registry.activate(2)
    assert len(relic_registry.pool_ids("common")) == 31
    assert len(relic_registry.pool_ids("boss")) == 25
    assert len(relic_registry.pool_ids("special")) == 4
    assert len(relic_registry.pool_ids("easy")) == 6
    assert len(relic_registry.pool_ids("initial")) == 3
    assert len(relic_registry.pool_ids("limited")) == 3
    assert set(relic_registry.pool_ids("boss")) == {
        relic["id"] for relic in relic_catalog.RELICS if relic["pool"] == "boss"
    }


def test_initial_relics_are_rewritten_to_new_ids():
    relic_registry.activate(1)
    assert relic_registry.initial_relics_for(["energetic"]) == ["energetic"]
    relic_registry.activate(2)
    assert relic_registry.initial_relics_for(["energetic"]) == ["energetic"]
    assert relic_registry.initial_relics_for(["magic_source"]) == ["mana_spring"]
    assert relic_registry.initial_relics_for(["orbital_surround"]) == ["orbit_ring"]


def test_every_catalog_entry_has_a_handler_or_an_engine_branch():
    """新表 72 条要么在本层有钩子，要么有可命中的旧引擎分支。"""
    engine_src = pathlib.Path(story_engine.__file__).read_text(encoding="utf-8")
    import re

    referenced = set(re.findall(r"_has_relic\(state, '([a-z0-9_]+)'\)", engine_src))
    referenced |= set(re.findall(r"_relic_amount\(state, '([a-z0-9_]+)'\)", engine_src))
    referenced |= set(re.findall(r"_relic_count\(state, '([a-z0-9_]+)'\)", engine_src))
    referenced.update(relic_id for relic_id, _, _ in story_engine._TURN_RELIC_STATUSES)
    missing = []
    for relic in relic_catalog.RELICS:
        relic_id = relic["id"]
        if relic_id in story_relics.HANDLED:
            continue
        legacy = story_relics.LEGACY_ALIAS.get(relic_id)
        if legacy and legacy in referenced:
            continue
        missing.append(relic_id)
    # 72 条天赋现在全部有着落：钩子处理器、引擎旧分支，或「操控现实」的商店结算。
    assert missing == []


def test_new_relics_can_be_gained(story_state):
    token = relic_registry.activate(2)
    try:
        _gain_new_relics(story_state)
    finally:
        relic_registry.deactivate(token)


def _gain_new_relics(story_state):
    player = story_state["player"]
    before_hp = player["max_health"]
    story_engine._gain_relic(story_state, "body_training", 0, [])
    assert player["max_health"] == before_hp + 10
    gold_before = player["gold"]
    story_engine._gain_relic(story_state, "wealthy", 0, [])
    assert player["gold"] == gold_before + 200


def test_whetstone_queues_a_deck_operation(story_state):
    token = relic_registry.activate(2)
    try:
        story_engine._gain_relic(story_state, "whetstone", 0, [])
    finally:
        relic_registry.deactivate(token)
    operations = story_state.get("pending_deck_operations") or []
    assert operations and operations[-1]["kind"] == "upgrade"
    assert operations[-1]["count"] == 2


def test_build_initial_state_uses_new_relic_ids():
    state = story_mode.build_initial_story_state(
        seed=99, character_id="common_flower", card_rules_version=2
    )
    assert state["player"]["relics"] == ["energetic"]


def test_v1_states_keep_the_legacy_table():
    state = story_mode.build_initial_story_state(
        seed=99, character_id="mage", card_rules_version=1
    )
    assert state["player"]["relics"] == ["magic_source"]
