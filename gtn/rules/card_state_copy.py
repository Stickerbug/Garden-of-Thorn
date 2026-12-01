"""Optional native card copies inside pending-response simulations."""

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
_prediction_memo = ContextVar('prediction_card_state_memo', default=None)


def copy_response_engine(engine):
    if _native_copy is None:
        return copy.deepcopy(engine)
    memo = {}
    token = _prediction_memo.set(memo)
    try:
        return copy.deepcopy(engine, memo)
    finally:
        _prediction_memo.reset(token)


def _copy_plain_attributes(source, destination, memo):
    return _prediction_memo.get() is memo and _native_copy(source, destination, memo, copy, copyreg)


copy_plain_attributes = _copy_plain_attributes if _native_copy is not None else None
