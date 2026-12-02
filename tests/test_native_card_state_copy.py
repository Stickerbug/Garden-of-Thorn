"""Keep optional card copying within one prediction and preserve its fallback."""

import copy
import os
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

import cards
from gtn.rules import card_state_copy


class NativeCardCopyTests(unittest.TestCase):
    @unittest.skipUnless(
        sys.platform == 'linux' and sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 12),
        'native loader targets Linux CPython 3.12',
    )
    def test_loader_requires_explicit_enable_and_matching_abi(self):
        extension = ModuleType('_gtn_card_copy_native')
        extension.ABI_VERSION = 1
        extension.copy_attributes = Mock()
        with patch.dict(sys.modules, {extension.__name__: extension}):
            with patch.dict(os.environ, {'GTN_NATIVE_CARD_COPY': '0'}):
                self.assertIsNone(card_state_copy._load_native_copy())
            with patch.dict(os.environ, {'GTN_NATIVE_CARD_COPY': '1'}):
                self.assertIs(card_state_copy._load_native_copy(), extension.copy_attributes)
                extension.ABI_VERSION = 2
                with self.assertLogs(card_state_copy.__name__, level='WARNING'):
                    self.assertIsNone(card_state_copy._load_native_copy())
        with patch.dict(sys.modules, {extension.__name__: None}), patch.dict(os.environ, {'GTN_NATIVE_CARD_COPY': '1'}):
            with self.assertLogs(card_state_copy.__name__, level='WARNING'):
                self.assertIsNone(card_state_copy._load_native_copy())

    @unittest.skipUnless(cards._CARD_COPY_USES_ATOMIC_MEMO, 'card shortcut is unavailable on this interpreter')
    def test_regular_copies_and_explicit_memos_stay_on_python(self):
        first = cards.CardInstance('Basic')
        second = cards.CardInstance('Bubble')
        backend = Mock(return_value=False)

        class NestedCopy:
            def __deepcopy__(self, memo):
                copy.deepcopy(second, {})
                return copy.deepcopy(first, memo)

        with patch.object(card_state_copy, '_native_copy', backend), patch.object(
            cards, 'copy_plain_attributes', card_state_copy._copy_plain_attributes,
        ):
            copy.deepcopy(first)
            backend.assert_not_called()
            result = card_state_copy.copy_prediction_engine(NestedCopy())
            backend.assert_called_once()
            self.assertIs(backend.call_args.args[0], first.__dict__)
            self.assertEqual(result.instance_id, first.instance_id)
            copy.deepcopy(first)
            backend.assert_called_once()

    def test_failed_prediction_restores_previous_copy_context(self):
        previous_context = {}

        class BrokenCopy:
            def __deepcopy__(self, memo):
                if card_state_copy._prediction_memo.get() is not memo:
                    raise AssertionError('prediction memo was not active')
                raise ValueError('copy failed')

        token = card_state_copy._prediction_memo.set(previous_context)
        try:
            with patch.object(card_state_copy, '_native_copy', Mock()):
                with self.assertRaisesRegex(ValueError, 'copy failed'):
                    card_state_copy.copy_prediction_engine(BrokenCopy())
                self.assertIs(card_state_copy._prediction_memo.get(), previous_context)
        finally:
            card_state_copy._prediction_memo.reset(token)

    @unittest.skipIf(card_state_copy._native_copy is None, 'optional extension is not enabled')
    def test_native_copy_preserves_aliases_and_dynamic_python_fallback(self):
        card = cards.CardInstance('Basic')
        card.empty_alias = card.custom_vars
        card.flag_alias = card.disabled_flags
        native = card_state_copy._native_copy
        with patch.object(card_state_copy, '_native_copy', wraps=native) as tracked:
            clone = card_state_copy.copy_prediction_engine(card)
            tracked.assert_called_once()
            self.assertEqual(clone.__dict__, card.__dict__)
            self.assertIs(clone.empty_alias, clone.custom_vars)
            self.assertIsNot(clone.custom_vars, card.custom_vars)
            self.assertIs(clone.flag_alias, clone.disabled_flags)
            self.assertIsNot(clone.disabled_flags, card.disabled_flags)

        original = copy.deepcopy
        tail = [1, 2]

        class InstallHook:
            def __deepcopy__(self, memo):
                def during_copy(value, memo=None):
                    if value is tail:
                        return ['new hook']
                    return original(value, memo)
                copy.deepcopy = during_copy
                return None

        card.hook = InstallHook()
        card.tail = tail
        try:
            clone = card_state_copy.copy_prediction_engine(card)
        finally:
            copy.deepcopy = original
        self.assertEqual(clone.tail, ['new hook'])

    @unittest.skipIf(card_state_copy._native_copy is None, 'optional extension is not enabled')
    def test_native_copy_accepts_scalar_card_variables_and_keeps_nested_fallback(self):
        card = cards.CardInstance('Basic')
        card.custom_vars.update(turns=2, label='标记', active=True, limit=1.5, cleared=None)
        card.variables_alias = card.custom_vars
        native = card_state_copy._native_copy
        decisions = []

        def record_decision(*args):
            accepted = native(*args)
            decisions.append(accepted)
            return accepted

        with patch.object(card_state_copy, '_native_copy', side_effect=record_decision):
            plain = card_state_copy.copy_prediction_engine(card)
            card.custom_vars['nested'] = {'times': [3, 4]}
            nested = card_state_copy.copy_prediction_engine(card)

        self.assertEqual(decisions, [True, False])
        self.assertEqual(list(plain.custom_vars), ['turns', 'label', 'active', 'limit', 'cleared'])
        self.assertIs(plain.variables_alias, plain.custom_vars)
        self.assertEqual(nested.custom_vars, card.custom_vars)
        self.assertIs(nested.variables_alias, nested.custom_vars)
        self.assertIsNot(nested.custom_vars, card.custom_vars)
        self.assertIsNot(nested.custom_vars['nested']['times'], card.custom_vars['nested']['times'])

    @unittest.skipIf(card_state_copy._native_log_copy is None, 'optional Rust log copy is not enabled')
    def test_native_prediction_log_keeps_list_identity_and_falls_back_for_custom_lines(self):
        from game_engine import GameEngine

        class CustomLine(str):
            def __deepcopy__(self, memo):
                return 'custom copy'

        engine = GameEngine()
        engine.log = [f'战报 {line}' for line in range(128)]
        engine.log_alias = engine.log
        with patch.object(card_state_copy, '_native_log_copy', wraps=card_state_copy._native_log_copy) as native:
            cloned = card_state_copy.copy_prediction_engine(engine)
            native.assert_called_once()
            self.assertEqual(cloned.log, engine.log)
            self.assertIs(cloned.log_alias, cloned.log)
            self.assertIsNot(cloned.log, engine.log)
            self.assertIs(cloned.log[0], engine.log[0])
            engine.log.append(CustomLine('legacy'))
            self.assertEqual(card_state_copy.copy_prediction_engine(engine).log[-1], 'custom copy')
            self.assertEqual(native.call_count, 2)
