"""Filesystem selection, input validator and ZIP writer for the solo Worker."""

from __future__ import annotations

import ast
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
import hashlib
import io
import json
from pathlib import Path
from threading import Lock
import zipfile


# Track changes to the writer as well as the server-side entrypoint. Neither
# of these sources is an extra member in the Worker ZIP.
_PACKER_FILES = ('gtn/content/solo_local_bundle.py', 'gtn/content/worker_bundle.py')
_NAMESPACE_PACKAGE = 'gtn'
_NAMESPACE_INIT = _NAMESPACE_PACKAGE + '/__init__.py'
_RULES_PACKAGE = _NAMESPACE_PACKAGE + '.rules'
_RULES_SOURCE = _RULES_PACKAGE.replace('.', '/')
_RULES_PREFIX = _RULES_SOURCE + '/'
_INFRASTRUCTURE_PACKAGE = _NAMESPACE_PACKAGE + '.infrastructure'
_INFRASTRUCTURE_SOURCE = _INFRASTRUCTURE_PACKAGE.replace('.', '/')
_INFRASTRUCTURE_PREFIX = _INFRASTRUCTURE_SOURCE + '/'
_PACKAGE_MODULES = (_RULES_PACKAGE, _INFRASTRUCTURE_PACKAGE)
_PACKAGE_SOURCES = (_RULES_SOURCE, _INFRASTRUCTURE_SOURCE)
_PACKAGE_SOURCE_PREFIXES = tuple(source + '/' for source in _PACKAGE_SOURCES)
# Approve each training content leaf explicitly; the rest is host-only.
_CONTENT_PACKAGE = _NAMESPACE_PACKAGE + '.content'
_TRAINING_CONTENT_SOURCES = {
    module: module.replace('.', '/')
    for module in (_CONTENT_PACKAGE + '.card_i18n', _CONTENT_PACKAGE + '.mod_i18n',
                   _CONTENT_PACKAGE + '.text_moderation')
}
_EXACT_CONTENT_FILES = frozenset({
    _CONTENT_PACKAGE.replace('.', '/') + '/__init__.py',
    *(source + '.py' for source in _TRAINING_CONTENT_SOURCES.values()),
})


def _import_targets(module: str, inside_package: bool, members: Iterable[str] = ()) -> Iterator[str]:
    first = module.split('.', 1)[0]
    if module == _NAMESPACE_PACKAGE:
        yield _NAMESPACE_PACKAGE
        for package in _PACKAGE_MODULES:
            if package.rsplit('.', 1)[1] in members:
                yield package.replace('.', '/')
    elif module in _TRAINING_CONTENT_SOURCES:
        yield _TRAINING_CONTENT_SOURCES[module]
    elif any(module == package or module.startswith(package + '.') for package in _PACKAGE_MODULES):
        target = module.replace('.', '/')
        yield target
        for member in members:
            if member != '*':
                yield f'{target}/{member}'
    elif first != _NAMESPACE_PACKAGE and not inside_package:
        yield first + '.py'


def _literal_imports(source: str, name: str) -> Iterator[str]:
    # Root references keep the legacy .py form. Rules references keep the
    # full module path so discovery can distinguish packages and modules.
    inside_package = name in _EXACT_CONTENT_FILES or name.startswith(_PACKAGE_SOURCE_PREFIXES)
    package = name.split('/')[:-1] if inside_package or name == _NAMESPACE_INIT else []
    for node in ast.walk(ast.parse(source, filename=name)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield from _import_targets(alias.name, bool(package))
        elif isinstance(node, ast.ImportFrom):
            module = node.module
            if node.level:
                if not package:
                    if module:
                        yield module.split('.', 1)[0] + '.py'
                    continue
                if node.level > len(package) - (1 if inside_package else 0):
                    continue  # a relative import cannot leave its approved package
                parent = '.'.join(package[:len(package) + 1 - node.level])
                module = f'{parent}.{module}' if module else parent
            if module:
                yield from _import_targets(module, bool(package), (alias.name for alias in node.names))


def _rule_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if path.resolve() != path:
        raise ValueError(f'rules package source must be a local file: {path}')
    return True


def _rule_source_paths(root: Path, target: str) -> Iterator[str]:
    """Resolve a whitelisted literal target through regular package markers."""
    path = root
    for part in target.split('/'):
        path = path / part
        initializer = path / '__init__.py'
        if _rule_file(initializer):
            yield initializer.relative_to(root).as_posix()
            continue
        if path.parent == root:
            # No regular package at the root: keep historical .py selection.
            yield _NAMESPACE_PACKAGE + '.py'
        elif path.parent != root / _NAMESPACE_PACKAGE:
            module = path.with_suffix('.py')
            if _rule_file(module):
                yield module.relative_to(root).as_posix()
        return  # no child lookup below a module or a missing package


class LiteralImportCache:
    """Memoize successful parsing, never a tree inventory or file contents."""

    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[str, bytes], tuple[str, ...]] = OrderedDict()
        self._lock = Lock()

    def imports(self, source: str, name: str) -> tuple[str, ...]:
        # The original parser consumes UTF-8 text with universal newlines.
        # The ZIP validator still hashes the original file bytes, not this key.
        key = (name, hashlib.sha256(source.encode('utf-8')).digest())
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                return entry
        entry = tuple(_literal_imports(source, name))
        if len(entry) <= 2048 and sum(map(len, entry)) <= 32_768:
            with self._lock:
                self._entries[key] = entry
                self._entries.move_to_end(key)
                while len(self._entries) > 64:
                    self._entries.popitem(last=False)
        return entry


def python_dependencies(root: Path, *, import_cache: LiteralImportCache | None = None) -> list[str]:
    """Find the root-file closure plus reachable sources in approved gtn packages."""
    files = {path.name: path for path in root.glob('*.py')}
    pending = ['solo_local_runner.py']
    seen: set[str] = set()
    resolved_rules: set[str] = set()
    rule_root = None
    while pending:
        name = pending.pop()
        if name in seen or name not in files:
            continue
        seen.add(name)
        source = files[name].read_text(encoding='utf-8')
        imports = import_cache.imports(source, name) if import_cache is not None else _literal_imports(source, name)
        for target in imports:
            if (target in (_NAMESPACE_PACKAGE, *_PACKAGE_SOURCES, *_TRAINING_CONTENT_SOURCES.values())
                    or target.startswith(_PACKAGE_SOURCE_PREFIXES)):
                if target in resolved_rules:
                    continue
                resolved_rules.add(target)
                if rule_root is None:
                    rule_root = root.resolve()
                for candidate in _rule_source_paths(rule_root, target):
                    if (candidate == _NAMESPACE_INIT or candidate in _EXACT_CONTENT_FILES
                            or candidate.startswith(_PACKAGE_SOURCE_PREFIXES)):
                        files[candidate] = rule_root / candidate
                    pending.append(candidate)
            elif target in files:
                pending.append(target)
    return sorted(seen)


def mod_paths(root: Path) -> Iterator[Path]:
    """Yield Mods in ZIP order, not interpreter registration order."""
    for path in sorted((root / 'mods').glob('*')):
        if path.suffix.lower() in ('.json', '.gtnmod'):
            yield path


def cache_key(
    root: Path,
    python_names: Sequence[str],
    mods: Iterable[Path],
    disabled_card_ids: Iterable[str],
    disabled_mod_files: Iterable[str],
) -> str:
    """Keep the input validator recipe; the packer files are version inputs."""
    digest = hashlib.sha256()
    for name in [*python_names, *_PACKER_FILES]:
        digest.update(name.encode('utf-8'))
        digest.update((root / name).read_bytes())
    for path in mods:
        stat = path.stat()
        digest.update(f'{path.name}:{stat.st_mtime_ns}:{stat.st_size}'.encode('utf-8'))
    digest.update(repr(sorted(set(disabled_card_ids))).encode('utf-8'))
    digest.update(repr(sorted(set(disabled_mod_files))).encode('utf-8'))
    return digest.hexdigest()


def build_zip(
    root: Path,
    python_names: Iterable[str],
    mods: Iterable[Path],
    disabled_card_ids: Iterable[str],
    disabled_mod_files: Iterable[str],
) -> bytes:
    """Write the unchanged runtime ZIP format from ordered input paths."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in python_names:
            archive.write(root / name, arcname=name)
        manifest = {
            'format': 1,
            'disabled_card_ids': sorted(set(disabled_card_ids)),
            'disabled_mod_files': sorted(set(disabled_mod_files)),
        }
        archive.writestr('solo_local_manifest.json', json.dumps(manifest, ensure_ascii=False, separators=(',', ':')))
        for path in mods:
            archive.write(path, arcname=f'mods/{path.name}')
    return buffer.getvalue()
