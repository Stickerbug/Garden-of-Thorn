import lzma
from pathlib import Path

import pytest

import db
from gtn.content import player_ids


def test_legacy_player_id_blacklist_path_prefers_existing_list_then_packaged_list(tmp_path, monkeypatch):
    legacy = tmp_path / 'playerid_blacklist.txt'
    bundled = tmp_path / 'bundled.txt'
    bundled.write_text('b2\n', encoding='utf-8')
    monkeypatch.setattr(player_ids, 'LEGACY_PLAYER_ID_BLACKLIST_PATH', legacy)
    monkeypatch.setattr(player_ids, 'DEFAULT_PLAYER_ID_BLACKLIST_PATH', bundled)
    monkeypatch.setattr(db, 'PLAYER_ID_BLACKLIST_PATH', str(legacy))
    monkeypatch.setattr(db, '_PLAYER_ID_BLACKLIST_CACHE', None)

    assert not db.validate_player_id('a1b2c3')
    legacy.write_text('D4\n', encoding='utf-8')
    # An installed process continues using its cached list.
    assert not db.validate_player_id('a1b2c3')
    monkeypatch.setattr(db, '_PLAYER_ID_BLACKLIST_CACHE', None)
    assert db.validate_player_id('a1b2c3')
    assert not db.validate_player_id('a1d4c3')


def test_custom_blacklist_missing_file_and_format(tmp_path, monkeypatch):
    custom = tmp_path / 'custom.txt'
    monkeypatch.setattr(db, 'PLAYER_ID_BLACKLIST_PATH', str(custom))
    monkeypatch.setattr(db, '_PLAYER_ID_BLACKLIST_CACHE', None)
    assert db.validate_player_id('A1B2C3')
    custom.write_bytes(b' b2 \n A1B \nB2\nC3\xff\nVERYLONG\n')
    monkeypatch.setattr(db, '_PLAYER_ID_BLACKLIST_CACHE', None)
    assert db._load_player_id_blacklist() == ('A1B', 'B2', 'C3')
    assert not db.validate_player_id('A1B2C3')


def test_packaged_blacklist_archive_retains_legacy_text_overrides(tmp_path, monkeypatch):
    legacy_root = tmp_path / 'playerid_blacklist.txt'
    legacy_bundled = tmp_path / 'content' / 'playerid_blacklist.txt'
    legacy_bundled.parent.mkdir()
    archive = legacy_bundled.with_suffix('.txt.xz')
    archive.write_bytes(lzma.compress(b'a1b\r\nB2\nC3\xff\nVERYLONG\n'))
    monkeypatch.setattr(player_ids, 'LEGACY_PLAYER_ID_BLACKLIST_PATH', legacy_root)
    monkeypatch.setattr(player_ids, 'LEGACY_PACKAGED_PLAYER_ID_BLACKLIST_PATH', legacy_bundled)
    monkeypatch.setattr(player_ids, 'DEFAULT_PLAYER_ID_BLACKLIST_PATH', archive)

    for path in (archive, legacy_root, legacy_bundled):
        assert player_ids.read_player_id_blacklist(path) == ('A1B', 'B2', 'C3')

    legacy_bundled.write_text('D4\n', encoding='utf-8')
    assert player_ids.read_player_id_blacklist(legacy_bundled) == ('D4',)
    assert player_ids.read_player_id_blacklist(legacy_root) == ('D4',)

    legacy_root.write_text('E5\n', encoding='utf-8')
    assert player_ids.read_player_id_blacklist(legacy_root) == ('E5',)
    assert player_ids.read_player_id_blacklist(archive) == ('A1B', 'B2', 'C3')


@pytest.mark.parametrize('raw', ('AA2C4D', 'ABC2D5', '4982A4', '123A4B', '321A4B', 'A1I2C3', None))
def test_invalid_id_does_not_read_blacklist(raw, monkeypatch):
    def unexpected():
        pytest.fail('invalid ID accessed the blacklist')

    monkeypatch.setattr(db, '_load_player_id_blacklist', unexpected)
    assert not db.validate_player_id(raw)


def test_packaged_blacklist_stays_out_of_font_subset():
    pytest.importorskip('fontTools')
    from gtn.infrastructure.subset_fonts import should_scan_file

    path = player_ids.DEFAULT_PLAYER_ID_BLACKLIST_PATH
    assert isinstance(path, Path) and path.is_file()
    assert player_ids.read_player_id_blacklist(path)
    assert not should_scan_file(path)
    assert not should_scan_file(player_ids.LEGACY_PACKAGED_PLAYER_ID_BLACKLIST_PATH)
    assert not should_scan_file(player_ids.LEGACY_PLAYER_ID_BLACKLIST_PATH)
