"""故事内容接口的延迟优化：按版本缓存 + ETag 复用 + 冷构建不占事件循环。

`/api/story/content` 过去每次现建 2.8MB（deepcopy 全部卡牌/敌人/事件，实测 ~150ms），
而且是在事件循环里同步跑的；玩家进入故事模式就会按一下整个服务器。
"""

import hashlib
import json
import re
from pathlib import Path

import app


ROOT = Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


def test_story_content_prefix_is_cached_per_version():
    first_prefix, first_etag = app._story_content_cached_prefix()
    second_prefix, second_etag = app._story_content_cached_prefix()

    assert first_prefix is second_prefix
    assert first_etag == second_etag
    content = first_prefix.split(b',"content":', 1)[1]
    assert first_etag == hashlib.sha256(content).hexdigest()[:32]
    assert 'cards' in json.loads(content)
    assert app._STORY_CONTENT_CACHE['key'][0] == app.STORY_CONTENT_VERSION


def test_story_content_cache_key_follows_content_version():
    app._story_content_cached_prefix()
    original = app._STORY_CONTENT_CACHE['key']
    app._STORY_CONTENT_CACHE['key'] = (original[0], original[1], 'stale-signature')
    _, _ = app._story_content_cached_prefix()
    assert app._STORY_CONTENT_CACHE['key'] == original


def test_story_content_route_preserves_response_bytes_and_etag(monkeypatch):
    prefix = b'{"success":true,"content_version":"version","content":{"cards":{}}'
    monkeypatch.setattr(app, '_story_content_cached_prefix', lambda: (prefix, 'test-etag'))
    monkeypatch.setattr(app, '_require_account_json', lambda: (41, 'Tester', None))
    monkeypatch.setattr(app, '_story_progress_without_blocking', lambda user_id: {'name': '旅程'})
    monkeypatch.setattr(app, '_list_story_discoveries_without_blocking', lambda user_id: [])

    client = app.app.test_client()
    response = client.get('/api/story/content', headers={'Accept-Encoding': 'gzip'})
    expected = prefix + ',"progress":{"name": "旅程"},"discoveries":[]}'.encode('utf-8')
    assert response.status_code == 200
    assert response.data == expected
    assert response.headers['Content-Length'] == str(len(expected))
    assert response.headers['Cache-Control'] == 'private, no-cache'
    assert response.headers['ETag'] == '"test-etag"'
    assert response.headers['Content-Encoding'] == 'identity'

    response = client.get('/api/story/content', headers={'If-None-Match': '"test-etag"'})
    assert response.status_code == 304
    assert response.data == b''
    assert response.headers['Cache-Control'] == 'private, no-cache'
    assert response.headers['ETag'] == '"test-etag"'


def test_client_resyncs_before_reporting_no_response():
    # 6 秒超时后先补发状态查询，state_update 回来就撤掉兜底提示
    assert 'function requestResyncAfterActionTimeout()' in GAME_JS
    assert "socket.emit('request_game_state');" in GAME_JS
    timeout_block = GAME_JS.split('pendingServerActionTimer = setTimeout(', 1)[1].split('}, timeoutMs);', 1)[0]
    assert 'requestResyncAfterActionTimeout();' in timeout_block
    assert '正在重新同步对局状态' in GAME_JS
    assert 'clearActionResyncTimer();' in GAME_JS
    assert re.search(r"bindSocketEvent\('state_update'[\s\S]{0,400}clearActionResyncTimer\(\);", GAME_JS)
