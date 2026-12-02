import pathlib
import shutil
import subprocess
import tempfile
import unittest

from gtn.content.changelog import content_version, default_changelog_path


ROOT = pathlib.Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


def source_between(source, start, end):
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


class ChangelogStateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required to run the browser code')
    def test_live_announcements_ignore_stale_or_failing_changelog(self):
        source = '\n'.join((
            source_between(GAME_JS, 'window.GtnAnnouncementList =', 'function renderChangelogItems('),
            source_between(GAME_JS, 'function getChangelogUnreadCount(', 'function updateChangelogBadge('),
            source_between(GAME_JS, 'function currentChangelogCacheVersion(', 'function formatChangelogDate('),
            source_between(GAME_JS, 'function loadCachedChangelog(', 'function initChangelogBadge('),
        ))
        probe = r'''
const assert = require('node:assert/strict');
const window = { __GTN_CHANGELOG_VERSION__: 'expected' };
const cached = {items: [], announcements: [{id: 1}], communityReadIds: [2]};
let changelogCache = cached;
let changelogLoaded = false;
let changelogLoadingPromise = null;
let displayedChangelogItems = [];
let liveAnnouncements = [];
let liveAnnouncementReadIds = [];
let rendered = [];
let mode = 'mismatch';
let requests = 0;
const $ = () => null;
const isChangelogPopoverOpen = () => true;
const refreshAnnouncementEmpty = () => {};
const sortAnnouncementList = () => {};
const renderChangelogItems = () => { rendered = liveAnnouncements.map(item => item.id); };
const updateChangelogBadge = () => {};
const readChangelogMarker = () => '';
const fetch = async () => {
    requests += 1;
    return {ok: mode !== 'offline', status: 503, json: async () => ({version: 'stale'})};
};
'''
        exercise = r'''
(async () => {
    window.GtnAnnouncementList.updateAnnouncements([{id: 2}, {id: 3}], []);
    assert.deepEqual(rendered, [2, 3]);
    assert.equal(getChangelogUnreadCount(), 1);
    assert.equal(await loadChangelog(true), false);
    assert.equal(requests, 2);
    assert.deepEqual(rendered, [2, 3]);
    changelogCache = null;
    mode = 'offline';
    assert.equal(await loadChangelog(true), false);
    window.GtnAnnouncementList.updateAnnouncements([{id: 4}], []);
    assert.deepEqual(rendered, [4]);
    assert.equal(getChangelogUnreadCount(), 1);
    window.GtnAnnouncementList.updateAnnouncements([{id: 4}], [4]);
    assert.equal(getChangelogUnreadCount(), 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
        result = subprocess.run(
            ['node', '-'], input=probe + source + exercise, capture_output=True,
            text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_version_depends_on_content_not_deployment_timestamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = pathlib.Path(temp_dir)
            legacy = root / 'CHANGELOG.txt'
            archive = root / 'docs' / 'OLD_CHANGELOGS.txt'
            archive.parent.mkdir()
            legacy.write_text('original entry', encoding='utf-8')
            previous = content_version(default_changelog_path(temp_dir))
            self.assertEqual(len(previous), 20)
            shutil.copyfile(legacy, archive)
            self.assertEqual(default_changelog_path(temp_dir), str(archive))
            self.assertEqual(content_version(str(archive)), previous)
            archive.write_text('new entry', encoding='utf-8')
            self.assertNotEqual(content_version(str(archive)), previous)

    def test_opening_waits_for_an_inflight_refresh_before_marking_read(self):
        section = source_between(
            GAME_JS,
            'async function loadChangelog(',
            'function initChangelogBadge(',
        )
        loading_check = section.index('if (changelogLoadingPromise)')
        cached_check = section.index('if (changelogLoaded && !force)')
        self.assertLess(loading_check, cached_check)
        toggle = source_between(
            GAME_JS,
            'function toggleChangelogPopover(',
            'function closeAbout(',
        )
        self.assertIn('Promise.resolve(loadChangelog()).then(markChangelogRead)', toggle)

    def test_read_markers_use_persistent_fallbacks(self):
        storage_section = source_between(
            GAME_JS,
            'const GTN_COOKIE_FALLBACK_KEYS',
            'const GTN_COOKIE_FALLBACK_PREFIXES',
        )
        for key in (
            'gtn_changelog_read_version_v1',
            'gtn_changelog_read_latest_date_v1',
            'gtn_changelog_boot_version_v1',
        ):
            self.assertIn(key, storage_section)

        cookie_reader = source_between(
            GAME_JS,
            'function readStorageFallbackCookie(',
            'function writeStorageFallbackCookie(',
        )
        self.assertIn(".split(';')", cookie_reader)
        self.assertIn('.map(item => item.trim())', cookie_reader)

        marker_section = source_between(
            GAME_JS,
            'function readChangelogMarker(',
            'function currentChangelogCacheVersion(',
        )
        cookie_read = marker_section.index('readStorageFallbackCookie(storageKey)')
        local_read = marker_section.index('localStorage.getItem(storageKey)')
        self.assertLess(cookie_read, local_read)
        self.assertIn('window.sessionStorage.getItem(storageKey)', marker_section)
        self.assertIn('window.sessionStorage.setItem(storageKey, text)', marker_section)
        self.assertIn('writeStorageFallbackCookie(', marker_section)
        self.assertIn('function readChangelogReadReceipt()', marker_section)
        self.assertIn('.sort((left, right)', marker_section)

    def test_mark_read_is_also_saved_in_cached_changelog(self):
        section = source_between(
            GAME_JS,
            'function markChangelogRead(',
            'function loadCachedChangelog(',
        )
        self.assertIn('changelogCache = { ...changelogCache, readVersion, readDate }', section)
        self.assertIn('writeChangelogReadReceipt(readVersion, readDate)', section)
        self.assertIn('localStorage.setItem(CHANGELOG_CACHE_KEY', section)

    def test_stale_response_cannot_poison_current_changelog_cache(self):
        helper = source_between(
            GAME_JS,
            'function isCurrentChangelogCache(',
            'async function loadChangelog(',
        )
        self.assertIn("serverVersion === expectedVersion", helper)
        self.assertIn("cache: 'no-store'", helper)
        self.assertIn('serverVersion !== expectedVersion', helper)
        self.assertIn('fetchCurrentChangelog(expectedVersion, true)', helper)

        loader = source_between(
            GAME_JS,
            'async function loadChangelog(',
            'function initChangelogBadge(',
        )
        mismatch_check = helper.index('serverVersion !== expectedVersion')
        cache_write = loader.index('localStorage.setItem(CHANGELOG_CACHE_KEY')
        self.assertGreaterEqual(mismatch_check, 0)
        self.assertGreaterEqual(cache_write, 0)
        self.assertIn('writeChangelogMarker(CHANGELOG_BOOT_VERSION_KEY, cacheVersion)', loader)

    def test_boot_marker_is_not_written_before_refresh_succeeds(self):
        section = source_between(
            GAME_JS,
            'function initChangelogBadge(',
            'function openAbout(',
        )
        self.assertIn('isCurrentChangelogCache(cached, cacheVersion)', section)
        marker_write = section.index('writeChangelogMarker(CHANGELOG_BOOT_VERSION_KEY, cacheVersion)')
        refresh = section.index('loadChangelog(true, { silent: true })')
        self.assertLess(marker_write, refresh)

if __name__ == '__main__':
    unittest.main()
