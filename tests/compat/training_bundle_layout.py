"""Load the exact host training packer for a compatibility arm."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType


_LEGACY = ('solo_local_bundle.py', 'gtn_content/worker_bundle.py')
_NAMESPACE = ('gtn/content/solo_local_bundle.py', 'gtn/content/worker_bundle.py')


def _local_file(path: Path) -> None:
    if not path.is_file() or path.resolve() != path:
        raise ImportError(f'Expected a local training packer source: {path}')


def load_training_bundle(tree: Path, *, namespace_layout: bool) -> tuple[ModuleType, tuple[str, ...]]:
    """Return the canonical module and its ordered validator source paths."""
    selected, other = (_NAMESPACE, _LEGACY) if namespace_layout else (_LEGACY, _NAMESPACE)
    owner, writer = selected
    for name in other:
        path = tree / name
        if path.exists() or path.is_symlink():
            raise ImportError(f'Unexpected training packer source for the selected layout: {path}')
    _local_file(tree / owner)
    if namespace_layout:
        for name in ('gtn/__init__.py', 'gtn/content/__init__.py'):
            _local_file(tree / name)
    # The frozen oracle predates the writer split; older split trees keep it.
    writer_path = tree / writer
    has_writer = namespace_layout or writer_path.exists() or writer_path.is_symlink()
    if has_writer:
        _local_file(writer_path)

    sys.path.insert(0, str(tree))  # each isolated child imports from exactly one checkout
    module_name = owner.removesuffix('.py').replace('/', '.')
    bundle = import_module(module_name)
    if Path(bundle.__file__).resolve() != tree / owner or bundle.ROOT != tree:
        raise ImportError(f'Unexpected training packer provenance: {bundle.__file__}')
    if has_writer and Path(bundle.worker_bundle.__file__).resolve() != writer_path:
        raise ImportError(f'Unexpected training writer provenance: {bundle.worker_bundle.__file__}')
    return bundle, selected if has_writer else (owner,)
