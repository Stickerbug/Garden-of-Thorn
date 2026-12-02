"""Optional native copies for isolated gameplay predictions and response views."""

from contextvars import ContextVar
import copy
import copyreg
import logging
import os
import sys


def _load_native_copy():
    if os.environ.get('GTN_NATIVE_CARD_COPY') != '1':
        return None
    if sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 12) or sys.platform != 'linux':
        logging.getLogger(__name__).warning('Native card state copy requires CPython 3.12 on Linux')
        return None
    try:
        from _gtn_card_copy_native import ABI_VERSION, copy_attributes
    except ImportError:
        logging.getLogger(__name__).warning('Native card state copy extension is unavailable')
        return None
    if type(ABI_VERSION) is not int or ABI_VERSION != 1 or not callable(copy_attributes):
        logging.getLogger(__name__).warning('Native card state copy extension has an unsupported ABI')
        return None
    return copy_attributes


_native_copy = _load_native_copy()
_native_log_copy = None
_native_payload_copy = None
if os.environ.get('GTN_RUST_RULES') == '1':
    import _gtn_rules

    _native_log_copy = getattr(_gtn_rules, 'copy_prediction_log', None)
    # The chat entry ABI also detaches exact plain dictionaries for response views.
    _native_payload_copy = getattr(_gtn_rules, 'copy_room_chat_entry', None)

_prediction_memo = ContextVar('prediction_card_state_memo', default=None)
_NATIVE_LOG_MIN_LINES = 128
_DEFAULT_DEEPCOPY = copy.deepcopy
_LIST_COPIER = copy._deepcopy_dispatch.get(list)
_TEXT_COPIER = copy._deepcopy_dispatch.get(str)
_PAYLOAD_COPIERS = {
    kind: copy._deepcopy_dispatch.get(kind)
    for kind in (dict, list, str, int, float, bool, type(None))
}


def copy_response_payload(payload: dict | None) -> dict | None:
    """Detach a state response while preserving legacy object graphs."""
    if payload is None:
        return None
    if (
        _native_payload_copy is not None and type(payload) is dict
        and copy.deepcopy is _DEFAULT_DEEPCOPY
        and all(copy._deepcopy_dispatch.get(kind) is copier for kind, copier in _PAYLOAD_COPIERS.items())
    ):
        detached = _native_payload_copy(payload)
        if detached is not None:
            return detached
    return copy.deepcopy(payload)


def copy_prediction_engine(engine):
    if _native_copy is None and _native_log_copy is None:
        return copy.deepcopy(engine)
    memo = {}
    token = _prediction_memo.set(memo)
    try:
        return copy.deepcopy(engine, memo)
    finally:
        _prediction_memo.reset(token)


def copy_prediction_log(log, memo):
    if (
        _native_log_copy is not None and _prediction_memo.get() is memo
        and type(log) is list and len(log) >= _NATIVE_LOG_MIN_LINES
        and copy.deepcopy is _DEFAULT_DEEPCOPY
        and copy._deepcopy_dispatch.get(list) is _LIST_COPIER
        and copy._deepcopy_dispatch.get(str) is _TEXT_COPIER
    ):
        key = id(log)
        if key not in memo:
            cloned = _native_log_copy(log, memo)
            if cloned is not None:
                memo[key] = cloned
                copy._keep_alive(log, memo)
                return cloned
    return copy.deepcopy(log, memo)


def _copy_plain_attributes(source, destination, memo):
    return _prediction_memo.get() is memo and _native_copy(source, destination, memo, copy, copyreg)


copy_plain_attributes = _copy_plain_attributes if _native_copy is not None else None
