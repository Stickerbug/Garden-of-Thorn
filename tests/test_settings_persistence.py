import pathlib
import shutil
import subprocess
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')
STORY_JS = (ROOT / 'static' / 'js' / 'story.js').read_text(encoding='utf-8')
INDEX_HTML = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
STORY_HTML = (ROOT / 'templates' / 'story.html').read_text(encoding='utf-8')
EXPORTER_HTML = (ROOT / 'templates' / 'card_exporter.html').read_text(encoding='utf-8')
EXPORTER_JS = (ROOT / 'static' / 'js' / 'card_exporter.js').read_text(encoding='utf-8')


def source_between(source, start, end):
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


class SettingsPersistenceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required to run the browser code')
    def test_storage_survives_isolated_failures_without_resurrecting_old_data(self):
        subprocess.run(['node', '-'], input=r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const script = require('node:fs').readFileSync('static/js/client-storage.js', 'utf8');

function fakeStorage() {
    const values = new Map();
    const blockedSets = new Set();
    const blockedRemoves = new Set();
    return {
        values, blockedSets, blockedRemoves,
        getItem(key) { return values.get(key) ?? null; },
        setItem(key, value) {
            if (blockedSets.has(key)) throw new Error('quota exceeded');
            values.set(key, value);
        },
        removeItem(key) {
            if (blockedRemoves.has(key)) throw new Error('operation denied');
            values.delete(key);
        },
    };
}

const localStorage = fakeStorage();
const sessionStorage = fakeStorage();
const cookies = new Map();
const listeners = [];
let cookiesAllowed = true;
const document = {
    get cookie() { return Array.from(cookies, ([k, v]) => k + '=' + v).join('; '); },
    set cookie(value) {
        if (!cookiesAllowed) return;
        const [entry, age] = value.split('; ');
        const [key, valueText] = entry.split('=');
        if (age === 'Max-Age=0') cookies.delete(key);
        else cookies.set(key, valueText);
    },
};
function open(options) {
    const window = {
        localStorage, sessionStorage, location: { protocol: 'https:' },
        addEventListener(type, callback) { listeners.push(callback); },
    };
    vm.runInNewContext(script, { window, document });
    return window.GTNClientStorage.create(options);
}

let prefs = open();
prefs.setItem('gtn_account_user', 'old account');
localStorage.blockedSets.add('gtn_solo_decks');
localStorage.values.set('gtn_solo_decks', 'old deck');
prefs.setItem('gtn_solo_decks', 'new deck');
prefs.removeItem('gtn_account_user');
prefs.setItem('gtn_ui_style', 'classic');
assert.equal(localStorage.getItem('gtn_account_user'), null);
assert.equal(localStorage.getItem('gtn_ui_style'), 'classic');
assert.equal(cookies.get('gtn_ui_style'), 'classic');
assert.equal(cookies.has('gtn_account_user') || cookies.has('gtn_solo_decks'), false);
assert.equal(sessionStorage.getItem('gtn_ui_style'), null);

prefs = open();
assert.equal(prefs.getItem('gtn_solo_decks'), 'new deck');
assert.equal(prefs.isPersistent('gtn_solo_decks'), false);
localStorage.values.set('gtn_solo_decks', 'deck from another tab');
for (const callback of listeners) callback({
    storageArea: localStorage, key: 'gtn_solo_decks', newValue: 'deck from another tab',
});
assert.equal(prefs.getItem('gtn_solo_decks'), 'deck from another tab');

localStorage.values.set('gtn_account_user', 'account with failed deletion');
localStorage.blockedRemoves.add('gtn_account_user');
prefs.removeItem('gtn_account_user');
assert.equal(prefs.getItem('gtn_account_user'), null);
prefs = open();
assert.equal(prefs.getItem('gtn_account_user'), null);
localStorage.blockedRemoves.clear();
prefs.removeItem('gtn_account_user');
sessionStorage.values.set('gtn_account_user', 'legacy mirror of old account');
assert.equal(open().getItem('gtn_account_user'), null);

localStorage.blockedSets.add('gtn_audio_story_music');
prefs.setItem('gtn_audio_story_music', 'off');
assert.equal(cookies.get('gtn_audio_story_music'), 'off');
assert.equal(open().getItem('gtn_audio_story_music'), 'off');
assert.equal(prefs.isPersistent('gtn_audio_story_music'), true);
cookiesAllowed = false;
prefs.setItem('gtn_audio_story_music', 'on');
assert.equal(open().getItem('gtn_audio_story_music'), 'on');
assert.equal(prefs.isPersistent('gtn_audio_story_music'), false);
sessionStorage.blockedSets.add('__gtn_storage_pending__:gtn_audio_story_music');
prefs.setItem('gtn_audio_story_music', '');
assert.equal(prefs.getItem('gtn_audio_story_music'), '');

open({ beta: true }).setItem('gtn_ui_style', 'minimal');
assert.equal(cookies.get('gtn_beta_ui_style'), undefined);
assert.equal(open({ beta: true }).getItem('gtn_ui_style'), 'minimal');
assert.equal(open().getItem('gtn_ui_style'), 'classic');
prefs.setItem('gtn_cards_cache_example', 'payload');
assert.equal(prefs.hasPersistentValue('gtn_cards_cache_example', 'payload'), true);
localStorage.values.set('gtn_cards_cache_example', 'updated');
assert.equal(prefs.getItem('gtn_cards_cache_example'), 'updated');
assert.equal(prefs.hasPersistentValue('gtn_cards_cache_example', 'payload'), false);
""", text=True, cwd=ROOT, check=True, capture_output=True)

    def test_game_and_story_bootstrap_preferences_use_shared_storage(self):
        for template, consumer in (
            (INDEX_HTML, '/static/js/game.js'),
            (STORY_HTML, '/static/js/story.js'),
            (EXPORTER_HTML, '/static/js/game.js'),
        ):
            self.assertLess(template.index('/static/js/client-storage.js'), template.index(consumer))
        self.assertIn('window.GTNClientStorage.create({ beta: window.__GTN_BETA_MODE__ })', INDEX_HTML)
        self.assertIn("storage.getItem('gtn_lang')", INDEX_HTML)
        self.assertIn("storage.getItem('gtn_theme')", INDEX_HTML)
        self.assertIn("setAttribute('data-theme', theme)", INDEX_HTML)
        self.assertIn('const storyStorage = window.GTN_STORAGE;', STORY_JS)
        self.assertIn("storyStorage.getItem('gtn_audio_story_music')", STORY_JS)
        self.assertIn("storyStorePreference('gtn_audio_story_music',", STORY_JS)
        self.assertIn('window.GTN_STORAGE || window.localStorage', EXPORTER_JS)

    def test_new_players_default_to_classic_without_overwriting_saved_style(self):
        section = source_between(
            GAME_JS,
            'function migrateStoredUiStyle()',
            'let currentUiStyle = migrateStoredUiStyle();',
        )
        self.assertIn("return stored === 'minimal' ? 'minimal' : 'classic';", section)
        self.assertNotIn('setItem', section)
        self.assertIn('data-ui-style="classic"', INDEX_HTML)
        bootstrap = source_between(INDEX_HTML, '<script nonce="{{ csp_nonce }}">', '</script>')
        self.assertIn("const uiStyle = savedUiStyle === 'minimal' ? 'minimal' : 'classic';", bootstrap)
        self.assertNotIn('storage.setItem(uiStyleKey', bootstrap)


if __name__ == '__main__':
    unittest.main()
