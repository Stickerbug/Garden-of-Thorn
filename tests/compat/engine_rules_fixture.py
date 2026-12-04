"""Load shipped Mod v2 rules into synthetic engines without starting a host."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# Checked independently of the caller's Git check. An old runner copied into a
# candidate checkout must never become a fallback for the current rules fixture.
_ORACLE_ENGINE_SHA256 = 'b1f4bf965b9139381525212502eb9dbc35d33a2d3373f2e987569c7da6f7d679'
_ORACLE_RUNNER_SHA256 = 'c34d5f32169e03ccd6ebc2e3df2bc3655b9eff921c3e1d1aeba1f07ec81cce62'


@dataclass(frozen=True)
class EngineRules:
    loadout: object
    allowed_card_ids: frozenset[str]
    content: dict

    def apply(self, engine):
        registries = self.loadout.registries
        engine.v2_loadout = self.loadout
        engine.allowed_card_ids = set(self.allowed_card_ids)
        engine.v2_ui_components = dict(registries['ui_components'])
        engine.v2_tag_defs = dict(registries['tags'])
        engine.v2_status_defs = dict(registries['statuses'])
        engine.v2_opening_event_defs = dict(registries['opening_events'])
        engine.v2_event_hooks = list(self.loadout.event_hooks)


def _engine_source() -> Path:
    import game_engine

    return Path(game_engine.__file__).resolve()


def _source_digest(path: Path) -> str:
    return sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def pinned_training_runner():
    """The retired dispatch ABI remains checkable only in the fixed oracle."""
    engine_path = _engine_source()
    runner_path = engine_path.with_name('solo_local_runner.py')
    if (not runner_path.is_file() or runner_path.resolve() != runner_path
            or _source_digest(engine_path) != _ORACLE_ENGINE_SHA256
            or _source_digest(runner_path) != _ORACLE_RUNNER_SHA256):
        raise RuntimeError('legacy training requires the exact fixed oracle artifacts')
    import solo_local_runner

    if Path(solo_local_runner.__file__).resolve() != runner_path:
        raise RuntimeError('legacy training runner was imported from outside the oracle')
    return solo_local_runner


def load_shipped_rules(stack, *, extra_mod=None, extra_data=None) -> EngineRules:
    import cards
    import mod_loader
    from game_engine import GameEngine

    stack.enter_context(patch.dict(cards.CARD_DEFS))
    stack.enter_context(patch.multiple(mod_loader, MODS_DIR=mod_loader.MODS_DIR,
                                       _MODS_CACHE_SIGNATURE=None, _MODS_CACHE=[]))
    runtime_path = _engine_source().parent / 'gtn' / 'application' / 'mod_loadout_runtime.py'
    if not runtime_path.is_file():
        legacy = pinned_training_runner()
        stack.enter_context(patch.dict(vars(legacy.initialize)))
        stack.enter_context(patch.multiple(legacy, _MANIFEST={}, _DISABLED_CARD_IDS=set(),
                                           _DISABLED_MOD_FILES=set(), _DISABLED_MOD_IDS=set()))
        config = {'community_mod_data': [extra_data]} if extra_data is not None else {}
        content = json.loads(legacy.initialize(config))
        return EngineRules(legacy.initialize.v2_loadout, frozenset(legacy.initialize.allowed_card_ids), content)

    from mod_loadout_v2 import build_v2_loadout
    from gtn.application import mod_loadout_runtime
    from gtn.content.card_i18n import apply_card_i18n_defaults

    if Path(mod_loadout_runtime.__file__).resolve() != runtime_path:
        raise RuntimeError('rules loader came from outside the selected engine tree')
    mods = [mod for mod in mod_loader.load_all_mods(force=True) if not mod.errors]
    mod_loader.merge_mod_cards_to_card_defs()
    if extra_mod is not None:
        mods.append(extra_mod)
    loadout = build_v2_loadout(mod for mod in mods if mod.format_version == 2)
    if not loadout.ok:
        raise AssertionError(loadout.errors)
    # The registration method takes these five ports. Build no Flask app,
    # database, external fetcher or per-player policy for synthetic rules.
    registration_ports = SimpleNamespace(
        card_defs=lambda: cards.CARD_DEFS,
        # The fixed baseline still takes these definition-building ports.
        card_def_type=lambda: cards.CardDef,
        normalize_card_flag=cards.normalize_card_flag,
        normalize_card_flags=cards.normalize_card_flags,
        apply_card_i18n_defaults=apply_card_i18n_defaults,
    )
    registered = mod_loadout_runtime.ModLoadoutRuntime(registration_ports).register_v2_loadout_cards(loadout)
    allowed = {cards.ERROR_CARD_ID, *GameEngine.BUILTIN_SETUP_CARD_IDS, *registered}
    allowed.update(card.id for mod in mods for card in mod.cards if card.id in cards.CARD_DEFS)
    if mods:
        allowed.update(cards.ALL_MOD_SHARED_CARD_IDS & cards.CARD_DEFS.keys())
    content = {'success': True, 'card_count': len(cards.CARD_DEFS), 'allowed_count': len(allowed), 'manifest': {}}
    return EngineRules(loadout, frozenset(allowed), content)
