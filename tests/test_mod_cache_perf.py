"""性能回归：模组数据不能在每个请求里重新深拷贝整包。

背景：login 一次会调用 load_all_mods() 3-6 次，旧实现每次 deepcopy 20 个包 /
352 张卡，玩家登录要 ~870ms、改模组设置要 ~1.2s，全部阻塞在单进程 eventlet
事件循环上。这里锁住「共享缓存 + 只读」的约定。
"""

from types import SimpleNamespace

import mod_loader
from game_engine import GameEngine
from game_engine_2v2 import GameEngine2v2
from gtn.application import mod_unlocks
from gtn.application.mod_loadout_runtime import ModLoadoutRuntime
from gtn.content.card_i18n import apply_card_i18n_defaults
from mod_loadout_v2 import build_v2_loadout


def test_load_all_mods_returns_shared_cache():
    first = mod_loader.load_all_mods()
    second = mod_loader.load_all_mods()
    assert first is second


def test_initializing_match_state_does_not_read_installed_packages(monkeypatch):
    reads = []

    def load_mods():
        reads.append(True)
        return []

    monkeypatch.setattr(mod_loader, 'load_all_mods', load_mods)
    for engine in (GameEngine(), GameEngine2v2()):
        assert engine.custom_vars == engine.team_custom_vars == {}
    assert reads == []


def test_card_def_does_not_alias_mutable_mod_containers():
    mod = next(m for m in mod_loader.load_all_mods() if m.cards)
    card = mod.cards[0]
    card_def = card.to_card_def()
    assert card_def.flags is not card.flags
    assert card_def.effects is not card.effects
    assert card_def.scripts is not card.scripts
    assert card_def.v2_events is not card.v2_events
    assert card_def.v2_resource is not card.v2_resource
    card_def.flags.add('__perf_probe__')
    assert '__perf_probe__' not in card.flags


def test_loadout_registers_the_same_card_fields_and_applies_patches():
    document = {
        'format_version': 2,
        'manifest': {'id': 'fixture', 'name': 'Fixture', 'version': '1.0.0', 'api_version': '2.0'},
        'registries': {'cards': [{
            'id': 'fixture:sample', 'name_cn': '示例', 'cost_e': 2, 'card_type': 'thorn',
            'heavy_value': 3, 'flags': ['heavy'],
        }]},
        'patches': [{
            'op': 'modify_numeric_field', 'target_type': 'card', 'target': 'fixture:sample',
            'field': 'cost_e', 'value': 4,
        }],
    }
    mod = mod_loader.load_v2_mod_from_data(document)
    loadout = build_v2_loadout([mod])
    assert loadout.ok, loadout.errors
    definitions = {}
    runtime = ModLoadoutRuntime(SimpleNamespace(
        card_defs=lambda: definitions, apply_card_i18n_defaults=apply_card_i18n_defaults,
    ))
    assert runtime.register_v2_loadout_cards(loadout) == ['fixture:sample']
    installed, = mod.cards
    active = definitions[installed.id]
    assert active.heavy_value == installed.heavy_value == 3
    assert active.flags == installed.flags
    assert (installed.cost_e, active.cost_e) == (2, 4)


def test_official_mod_filenames_is_cached_by_signature(monkeypatch):
    mod_unlocks._OFFICIAL_NAMES_CACHE = None
    first = mod_unlocks.official_mod_filenames()
    calls = {'count': 0}
    original = mod_loader.load_all_mods

    def counted(force=False):
        calls['count'] += 1
        return original(force=force)

    monkeypatch.setattr(mod_loader, 'load_all_mods', counted)
    monkeypatch.setattr(mod_unlocks, 'load_all_mods', counted)
    second = mod_unlocks.official_mod_filenames()

    assert first == second
    assert calls['count'] == 0
