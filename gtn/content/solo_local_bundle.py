# -*- coding: utf-8 -*-
"""Build the self-contained Python bundle used by the browser solo worker."""

from __future__ import annotations

import os
from pathlib import Path
import threading

from gtn.content import worker_bundle


ROOT = Path(__file__).resolve().parents[2]
_CACHE = {'key': None, 'payload': None}
_CACHE_LOCK = threading.Lock()
_REUSE_INPUTS_FLAG = 'GTN_SOLO_BUNDLE_REUSE_INPUTS'
_CACHE_IMPORTS_FLAG = 'GTN_SOLO_BUNDLE_CACHE_IMPORTS'
_IMPORT_CACHE = worker_bundle.LiteralImportCache()


def _python_dependencies() -> list[str]:
    cache = _IMPORT_CACHE if os.environ.get(_CACHE_IMPORTS_FLAG) == '1' else None
    return worker_bundle.python_dependencies(ROOT, import_cache=cache)


def _cache_key(disabled_card_ids, disabled_mod_files):
    return worker_bundle.cache_key(ROOT, _python_dependencies(), worker_bundle.mod_paths(ROOT),
                                   disabled_card_ids, disabled_mod_files)


def runtime_bundle(disabled_card_ids=(), disabled_mod_files=()):
    selection = None
    if os.environ.get(_REUSE_INPUTS_FLAG) == '1':
        # Share paths only within one request, assuming a stable source tree.
        # Contents and file metadata still follow the existing ZIP and ETag rules.
        selection = _python_dependencies(), tuple(worker_bundle.mod_paths(ROOT))
        key = worker_bundle.cache_key(ROOT, *selection, disabled_card_ids, disabled_mod_files)
    else:
        key = _cache_key(disabled_card_ids, disabled_mod_files)

    with _CACHE_LOCK:
        if _CACHE['key'] == key and _CACHE['payload'] is not None:
            return _CACHE['payload']
        if selection is None:
            # Default: keep the second discovery on a miss, inside the lock.
            selection = _python_dependencies(), worker_bundle.mod_paths(ROOT)
        data = worker_bundle.build_zip(ROOT, *selection, disabled_card_ids, disabled_mod_files)
        payload = (data, key)
        _CACHE['key'] = key
        _CACHE['payload'] = payload
        return payload
