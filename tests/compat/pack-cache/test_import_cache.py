"""Bounded memo behavior; no Flask, SQLite, or browser process."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from gtn.content import worker_bundle


class LiteralImportCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = worker_bundle.LiteralImportCache()

    def test_source_contents_and_traversal_order(self):
        cache = self.cache
        source = 'import alpha.tool, beta\nfrom gamma import helper\nfrom . import ignored\nif True:\n    import delta\n'
        with patch.object(worker_bundle, '_literal_imports', wraps=worker_bundle._literal_imports) as parse:
            first = cache.imports(source, 'same.py')
            self.assertEqual(first, ('alpha.py', 'beta.py', 'gamma.py', 'delta.py'))
            self.assertIs(cache.imports(source, 'same.py'), first)
            self.assertEqual(cache.imports(source.replace('beta', 'zeta'), 'same.py')[1], 'zeta.py')
            self.assertEqual(parse.call_count, 2)

    def test_lru_keeps_recent_empty_result_and_evicts_oldest(self):
        cache = self.cache
        with patch.object(worker_bundle, '_literal_imports', wraps=worker_bundle._literal_imports) as parse:
            for index in range(64):
                cache.imports('pass\n', f'module_{index}.py')
            self.assertEqual(cache.imports('pass\n', 'module_0.py'), ())
            cache.imports('pass\n', 'new.py')
            self.assertEqual(cache.imports('pass\n', 'module_0.py'), ())
            self.assertEqual(parse.call_count, 65)
            cache.imports('pass\n', 'module_1.py')
            self.assertEqual(parse.call_count, 66)
            self.assertEqual(len(cache._entries), 64)

    def test_large_metadata_and_errors_are_not_retained(self):
        cache = self.cache
        dense = 'import short\n' * 2049
        wide = 'import ' + 'a' * 32_768
        with patch.object(worker_bundle, '_literal_imports', wraps=worker_bundle._literal_imports) as parse:
            for source in (dense, wide):
                self.assertEqual(cache.imports(source, 'wide.py'), cache.imports(source, 'wide.py'))
            for _ in range(2):
                with self.assertRaises(SyntaxError) as exc:
                    cache.imports('import [', 'bad.py')
                self.assertEqual(exc.exception.filename, 'bad.py')
            self.assertEqual(parse.call_count, 6)
            self.assertFalse(cache._entries)

    def test_concurrent_cache_lookups_never_disagree(self):
        def generate(index):
            n = index % 80
            result = self.cache.imports(f'import module{n}\n', f'in_{n}.py')
            return result, (f'module{n}.py',)

        with ThreadPoolExecutor(max_workers=4) as pool:
            for result, expected in pool.map(generate, range(420)):
                self.assertEqual(result, expected)
        self.assertLessEqual(len(self.cache._entries), 64)


class RulesPackageClosureTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory(prefix='gtn-rules-unit-'))
        self.root = Path(scratch) / 'tree'
        self.root.mkdir()
        self.cache = worker_bundle.LiteralImportCache()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding='utf-8')
        return path

    def check_paths(self, *expected):
        for cache in (None, self.cache, self.cache):
            self.assertEqual(worker_bundle.python_dependencies(self.root, import_cache=cache), sorted(expected))

    def test_root_legacy_and_only_literal_reachable_package_paths(self):
        self.write('solo_local_runner.py', 'import old_root.branch\nfrom .negative import member\n'
                   'from gtn.rules.inner import use\nimport not_allowed_package.branch\n'
                   '__import__("gtn.rules.unused")\n')
        self.write('old_root.py', '')
        self.write('negative.py', '')
        self.write('gtn/__init__.py', '')
        self.write('gtn/rules/__init__.py', 'from . import helper as helper_alias\n')
        self.write('gtn/rules/helper.py', 'import gtn.rules.inner.use\n')
        self.write('gtn/rules/inner/__init__.py', '')
        self.write('gtn/rules/inner/use.py', 'from .. import support\nfrom . import bridge\n'
                   'from ...escape import payload\nfrom foreign import payload\n'
                   'import package_only_host\nfrom gtn.storage import private\n')
        self.write('gtn/rules/inner/bridge.py', 'from gtn.rules import helper\n')
        self.write('gtn/rules/support.py', 'from .helper import scalar\n')
        for name in ('gtn/rules/unused.py', 'gtn/rules/inner/unused.py', 'gtn.py',
                     'not_allowed_package/__init__.py', 'not_allowed_package/branch.py',
                     'escape.py', 'foreign.py', 'package_only_host.py',
                     'gtn/storage/__init__.py', 'gtn/storage/private.py'):
            self.write(name, 'raise [not valid Python\n')
        self.check_paths('solo_local_runner.py', 'old_root.py', 'negative.py', 'gtn/__init__.py',
                         'gtn/rules/__init__.py',
                         'gtn/rules/helper.py', 'gtn/rules/inner/__init__.py', 'gtn/rules/inner/use.py',
                         'gtn/rules/inner/bridge.py', 'gtn/rules/support.py')

    def test_training_content_leaves_do_not_expand_host_content(self):
        self.write('solo_local_runner.py', 'from gtn.content.card_i18n import apply_card_i18n_defaults\n'
                   'from gtn.content.mod_i18n import apply_mod_locales\n'
                   'from gtn.content.text_moderation import moderate_text\n'
                   'from gtn.content.text_moderation_extra import nothing\n'
                   'from gtn.content.card_i18n_extra import nothing\n'
                   'from gtn.content.worker_bundle import build_zip\n'
                   'from gtn.content import story\n')
        self.write('gtn/__init__.py', '')
        self.write('gtn/content/__init__.py', 'from . import worker_bundle\n')
        self.write('gtn/content/card_i18n.py', 'from . import worker_bundle\n')
        self.write('gtn/content/mod_i18n.py', 'import copy\nfrom .story import content\n')
        self.write('gtn/content/text_moderation.py', 'from . import text_moderation_extra\n')
        for path in ('copy.py', 'gtn/content/worker_bundle.py', 'gtn/content/story/__init__.py',
                     'gtn/content/story/content.py', 'gtn/content/mod_i18n_extra.py',
                     'gtn/content/card_i18n_extra.py', 'card_i18n.py',
                     'gtn/content/text_moderation_extra.py', 'moderation.py',
                     'static/data/moderation_rules.json'):
            self.write(path, 'import [\n')
        self.check_paths('solo_local_runner.py', 'gtn/__init__.py',
                         'gtn/content/__init__.py', 'gtn/content/card_i18n.py', 'gtn/content/mod_i18n.py',
                         'gtn/content/text_moderation.py')

    def test_unreferenced_or_implicit_namespace_never_expands(self):
        self.write('solo_local_runner.py', 'import gtn.rules.leaf\n')
        self.write('gtn/rules/leaf.py', 'import [\n')
        self.write('gtn.py', 'import fallback\n')
        self.write('fallback.py', '')
        self.check_paths('solo_local_runner.py', 'gtn.py', 'fallback.py')
        self.write('gtn/__init__.py', '')
        self.check_paths('solo_local_runner.py', 'gtn/__init__.py')
        self.write('solo_local_runner.py', 'pass\n')
        self.write('gtn/rules/__init__.py', 'import [\n')
        self.check_paths('solo_local_runner.py')

    def test_referenced_symlink_cannot_read_a_sibling_of_the_root(self):
        self.write('solo_local_runner.py', 'import gtn.rules.external\n')
        self.write('gtn/__init__.py', '')
        self.write('gtn/rules/__init__.py', '')
        external = self.root.parent / 'outside.py'
        external.write_text('import [\n', encoding='utf-8')
        try:
            (self.root / 'gtn/rules/external.py').symlink_to(external)
        except OSError as exc:
            self.skipTest(f'creating a file symlink is unavailable: {exc}')
        with self.assertRaisesRegex(ValueError, 'rules package source must be a local file'):
            worker_bundle.python_dependencies(self.root, import_cache=self.cache)


if __name__ == '__main__':
    unittest.main()
