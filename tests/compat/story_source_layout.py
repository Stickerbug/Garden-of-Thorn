"""Exact server counterpart of the seven unchanged Story Worker inputs."""
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
import sys


STORY_SOURCE_NAMES = (
    'story_verify.py', 'story_content_model.py', 'story_character_content.py',
    'story_events_12.py', 'story_content.py', 'story_engine.py', 'story_mode.py',
)
CONTENT_PACKAGE = 'gtn/content/story'
CONTENT_PACKAGE_MARKER = CONTENT_PACKAGE + '/__init__.py'
MOVED_CONTENT_ROOTS = frozenset({
    'story_content.py', 'story_content_model.py', 'story_character_content.py', 'story_events_12.py',
})
SERVER_SOURCE_PATHS = {
    **{name: CONTENT_PACKAGE + '/' + name for name in sorted(MOVED_CONTENT_ROOTS)},
    'story_verify.py': 'gtn/rules/story_verify.py',
    **{leaf + '.py': 'gtn/rules/' + leaf + '.py' for leaf in ('story_engine', 'story_mode')},
}
STORY_RULE_ROOTS = frozenset({'story_engine.py', 'story_mode.py'})
STORY_RULE_NAMES = ('story_engine', 'story_mode')
STORY_RULE_MODULES = tuple(SERVER_SOURCE_PATHS[leaf + '.py'].removesuffix('.py').replace('/', '.')
                           for leaf in STORY_RULE_NAMES)
StoryRuleLayout = dict[str, tuple[str, Path]]
STORY_MODEL_IMPORT_REWRITE = (b'from story_content_model import ', b'from gtn.content.story.story_content_model import ')
STORY_CONTENT_IMPORT_REWRITE = (b'from story_content import ', b'from gtn.content.story.story_content import ')
STORY_ENGINE_IMPORT_REWRITE = (b'from story_engine import ', b'from gtn.rules.story_engine import ')
STORY_MODE_IMPORT_REWRITE = (b'from story_mode import ', b'from gtn.rules.story_mode import ')
_IMPORT_REWRITES = {
    'story_verify.py': (STORY_ENGINE_IMPORT_REWRITE,),
    'story_engine.py': (
        STORY_CONTENT_IMPORT_REWRITE,
        (b'import story_events_12 as events12', b'from gtn.content.story import story_events_12 as events12'),
        (b'from story_score import compute_score', b'from gtn.application.story.story_score import compute_score'),
        STORY_MODE_IMPORT_REWRITE,
    ),
    'story_mode.py': (
        STORY_CONTENT_IMPORT_REWRITE,
        STORY_MODEL_IMPORT_REWRITE,
    ),
    'story_content.py': (
        (b'from story_character_content import ', b'from .story_character_content import '),
        (b'from story_events_12 import ', b'from .story_events_12 import '),
    ),
    'story_content_model.py': (
        (b'from story_content import ', b'from .story_content import '),
        (b'from story_character_content import ', b'from .story_character_content import '),
    ),
}

# Batch 39: only the server implementation was split. The browser still uses
# the seven immutable Worker inputs. Pin the complete leaves, including their
# new imports, and reverse the reviewed move before comparing the server engine.
_JOURNAL_LEAVES = {
    'story_journal': '18890307b2952d564ed96107b79129d23872da6c6104c7ab8a2b3b62296493ea',
    'story_errors': '71ab1eeb15d42b74170b3498fd1a40f9e18e5acfb0ed8f1a63125d90dbf0d47d',
}
STORY_JOURNAL_SOURCES = frozenset('gtn/rules/' + name + '.py' for name in _JOURNAL_LEAVES)
_JOURNAL_IMPORT_SHA256 = '16d646d694e0f48489279fb609d119a9c97dea0f8bad3a02faf85af12b9f8b8f'
# 1-based insertion line in the progressively restored engine, then the
# leaf name and the two inclusive leaf line numbers.
_JOURNAL_SPLICES = (
    (59, 'story_journal', 14, 31),
    (173, 'story_journal', 34, 94),
    (673, 'story_errors', 4, 12),
    (684, 'story_journal', 97, 191),
    (808, 'story_journal', 194, 236),
    (10131, 'story_journal', 239, 283),
    (13453, 'story_journal', 286, 493),
)


# Batch 40: retract the card/relic extraction to the exact batch-39 engine
# before retracting the journal extraction. No browser input changes.
_STORY_CARDS_SHA256 = 'fd823b95ba5f05ab0e6d2b150d401344161544e66523a4ca3626c776d3f5a1aa'
_STORY_CARDS_IMPORT_SHA256 = '70f81cd2384d0aa16c3677a74d304fcfc1e5f0c0a6e25ffe47682c81280562ef'
_STORY_CARDS_ENGINE_PREIMAGE = 'ae2fa3ea352395fa15b21112ecf7c98c0ebbc40a100a8efcba618913471bcd38'
STORY_CARD_SOURCES = frozenset({'gtn/rules/story_cards.py'})
# Insertion line in the progressively restored engine, inclusive leaf lines,
# and exact number of separators removed with that block.
_STORY_CARDS_SPLICES = ((66, 14, 18, 1), (642, 21, 271, 2), (1020, 274, 295, 2))


def _restore_story_cards(tree: Path, content: bytes) -> bytes:
    path = tree / 'gtn/rules/story_cards.py'
    assert path.is_file() and path.resolve() == path, path
    leaf = path.read_bytes()
    assert sha256(leaf).hexdigest() == _STORY_CARDS_SHA256, ('unreviewed story cards leaf', path)
    leaf_lines = leaf.splitlines(keepends=True)
    lines = content.splitlines(keepends=True)
    start, stop = 32, 49
    assert sha256(b''.join(lines[start:stop])).hexdigest() == _STORY_CARDS_IMPORT_SHA256, (
        'unreviewed story cards imports', tree)
    del lines[start:stop]
    for dest, first, last, blank_count in _STORY_CARDS_SPLICES:
        lines[dest - 1:dest - 1] = [*leaf_lines[first - 1:last], *([b'\n'] * blank_count)]
    restored = b''.join(lines)
    assert sha256(restored).hexdigest() == _STORY_CARDS_ENGINE_PREIMAGE, (
        'story cards extraction did not reproduce batch 39', tree)
    return restored


def _restore_story_engine(tree: Path, content: bytes) -> bytes:
    leaves: dict[str, list[bytes]] = {}
    for name, digest in _JOURNAL_LEAVES.items():
        path = tree / 'gtn' / 'rules' / (name + '.py')
        assert path.is_file() and path.resolve() == path, path
        source = path.read_bytes()
        assert sha256(source).hexdigest() == digest, ('unreviewed story journal leaf', path)
        leaves[name] = source.splitlines(keepends=True)
    lines = content.splitlines(keepends=True)
    start, stop = 32, 50
    assert sha256(b''.join(lines[start:stop])).hexdigest() == _JOURNAL_IMPORT_SHA256, (
        'unreviewed story journal imports', tree)
    del lines[start:stop]
    for dest, leaf, first, last in _JOURNAL_SPLICES:
        lines[dest - 1:dest - 1] = [*leaves[leaf][first - 1:last], b'\n', b'\n']
    return b''.join(lines)


def select_story_rule_layout(tree: Path) -> StoryRuleLayout:
    """Select one complete regular-file pair; never use an import fallback."""
    tree = tree.resolve(strict=True)
    options = tuple({leaf: (module, tree / (module.replace('.', '/') + '.py'))
                     for leaf, module in zip(STORY_RULE_NAMES, modules, strict=True)}
                    for modules in (STORY_RULE_NAMES, STORY_RULE_MODULES))
    present = [layout for layout in options if any(path.exists() or path.is_symlink()
                                                   for _, path in layout.values())]
    assert len(present) == 1, ('expected exactly one story rule pair', tree, present)
    layout = present[0]
    for module, path in layout.values():
        assert path.is_file() and path.resolve(strict=True) == path, ('wrong story rule source', module, path)
    return layout


def check_story_rule_origins(layout: StoryRuleLayout, *, required: tuple[str, ...] = ()) -> None:
    for leaf, packaged in zip(STORY_RULE_NAMES, STORY_RULE_MODULES, strict=True):
        name, path = layout[leaf]
        alternate = packaged if name == leaf else leaf
        assert alternate not in sys.modules, ('mixed story rule imports', alternate)
        module = sys.modules.get(name)
        if module is None and leaf not in required:
            continue
        assert module is not None and module.__name__ == name, ('story rule not loaded canonically', name)
        assert Path(module.__file__).resolve(strict=True) == path, ('wrong story rule origin', name, module.__file__)


def checked_candidate_story_sources(tree: Path, frozen: Mapping[str, bytes]) -> dict[str, bytes]:
    """Accept only the reviewed host layout, import substitutions and exact extraction."""
    assert set(frozen) == set(STORY_SOURCE_NAMES), 'incomplete frozen story sources'
    marker = tree / CONTENT_PACKAGE_MARKER
    assert marker.is_file() and marker.resolve() == marker and marker.read_bytes() == b'', marker
    sources = {}
    for name in STORY_SOURCE_NAMES:
        relative = SERVER_SOURCE_PATHS.get(name, name)
        if relative != name:
            retired = tree / name
            assert not retired.exists() and not retired.is_symlink(), ('old server story path remains', retired)
        source = tree / relative
        assert source.is_file() and source.resolve() == source, source
        expected = frozen[name]
        for old, new in _IMPORT_REWRITES.get(name, ()):
            count = 5 if (name, old) == ('story_engine.py', STORY_MODE_IMPORT_REWRITE[0]) else 1
            assert expected.count(old) == count, ('frozen story import changed', name, old)
            expected = expected.replace(old, new)
        actual = source.read_bytes()
        comparable = actual
        if name == 'story_engine.py':
            comparable = _restore_story_engine(tree, _restore_story_cards(tree, actual))
        assert comparable == expected, ('server story source differs', relative)
        sources[name] = actual
    return sources
