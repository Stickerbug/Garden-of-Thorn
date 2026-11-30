"""Anonymous, two-seat real-page differential on the sealed local application host."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright
import sys

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[2]
ORACLE = CANDIDATE.with_name('GTN-audit-source')
for folder in ('ui', 'host'):
    sys.path.insert(0, str(HERE.parent / folder))
from compare import PIN, check_oracle
from match_wire import first_diff
from fixture import serving
from probe import BOOT, EDGE, READY, git, guard_proxy, restore_temp
from host_worker import NAMES
from touch_lifecycle import with_touch_lifecycle

PROFILES = (
    {'style': 'minimal', 'width': 390, 'height': 844, 'dpr': 2, 'touch': True, 'cores': 2},
    {'style': 'classic', 'width': 1280, 'height': 900, 'dpr': 1, 'touch': False, 'cores': 8},
)
ACTION_RX = {'play_card': ['turn_timer_update', 'card_played', 'state_update'],
             'end_turn': ['turn_timer_update', 'state_update']}
TIMEOUT = 12000
# These are genuine responses from both layouts on the frozen checkout, not stubbed routes.
EXPECTED_HTTP_ERRORS = {
    (401, '/api/rewards/status'), (401, '/api/card-skins'), (401, '/api/thorn-dew'),
    (401, '/api/rank/season-settlement'), (404, '/static/assets/card-skins/front/%E5%88%9D%E5%A7%8B.svg'),
}


def await_json(path, process, log):
    deadline = time.monotonic() + 40
    while not path.exists():
        if process.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError(f'host control {path.name}: exit={process.poll()}\n{log.read_text(encoding="utf-8", errors="replace")[-6500:]}')
        time.sleep(.025)
    return json.loads(path.read_text(encoding='utf-8'))


@contextmanager
def host(executable, tree, coalesce_ms, out):
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(PYTHONHASHSEED='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    log = out / 'host.log'
    with tempfile.TemporaryDirectory(prefix='synthetic-', dir=out) as directory, log.open('wb') as output:
        base = Path(directory)
        process = subprocess.Popen([str(executable), '-B', str(HERE / 'host_worker.py'), str(tree),
                                    str(base), str(coalesce_ms)], cwd=base, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT)
        sequence = 0

        def control(command):
            nonlocal sequence
            path = base / f'{sequence:03}-request.json'
            pending = path.with_suffix('.tmp')
            pending.write_text(json.dumps(command), encoding='utf-8')
            os.replace(pending, path)
            response = await_json(base / f'{sequence:03}-response.json', process, log)
            sequence += 1
            return response

        try:
            ready = await_json(base / 'ready.json', process, log)
            yield ready, control
            assert control('stop') == {'stopped': True}
            assert process.wait(timeout=10) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def same_origin(url, origin, *, websocket=False):
    parsed, expected = urlsplit(url), urlsplit(origin)
    if (parsed.scheme, parsed.netloc) != ('ws' if websocket else 'http', expected.netloc):
        return False
    if websocket:
        query = parse_qs(parsed.query)
        return parsed.path == '/socket.io/' and query.get('EIO') == ['4'] and query.get('transport') == ['websocket']
    return True


def seat_page(stack, browser, origin, profile, observer, journal):
    context = stack.enter_context(browser.new_context(
        viewport={'width': profile['width'], 'height': profile['height']}, device_scale_factor=profile['dpr'],
        is_mobile=profile['touch'], has_touch=profile['touch'], service_workers='block', locale='zh-CN'))
    requests, ws = Counter(), Counter()
    journal.update(requests=requests, websocket=ws, blocked=[], httpErrors=[], failedRequests=[], pageErrors=[])

    def http_route(route):
        request = route.request
        if same_origin(request.url, origin) and request.method in ('GET', 'HEAD'):
            requests[f'{request.method} {urlsplit(request.url).path}'] += 1
            route.continue_()
        else:
            journal['blocked'].append({'type': 'http', 'method': request.method, 'url': request.url})
            route.abort('blockedbyclient')

    def websocket_route(route):
        if same_origin(route.url, origin, websocket=True):
            ws['/socket.io/?EIO=4&transport=websocket'] += 1
            route.connect_to_server()
        else:
            journal['blocked'].append({'type': 'websocket', 'url': route.url})
            route.close(code=1008, reason='Not the synthetic host')

    context.route('**/*', http_route)
    context.route_web_socket('**/*', websocket_route)
    context.add_init_script(script=f'({BOOT})({json.dumps(profile)})')
    page = context.new_page()
    page.set_default_timeout(TIMEOUT)
    page.on('pageerror', lambda error: journal['pageErrors'].append(str(error)))
    page.on('response', lambda response: response.status >= 400 and journal['httpErrors'].append(
        [response.status, urlsplit(response.url).path]))
    page.on('requestfailed', lambda request: journal['failedRequests'].append(
        [request.failure, urlsplit(request.url).path]))
    doc = page.goto(origin + '/', wait_until='domcontentloaded')
    assert doc.status == 200 and 'text/html' in doc.headers.get('content-type', '')
    assert "connect-src 'self'" in doc.headers.get('content-security-policy', '')
    page.wait_for_function(READY)
    page.evaluate(observer)
    return page


def within(packet, fixture):
    assert packet['room_id'] == fixture['roomId'] and packet['match_key'] == fixture['matchKey'], packet


def hand(player):
    return [card['instance_id'] for card in player['hand']]


def snapshot(row, fixture, seat, *, port, turn, refresh=False):
    assert row['name'] == 'state_update'
    packet = row['packet']
    within(packet, fixture)
    assert packet['your_id'] == seat and packet['mode'] == '1v1' and packet['phase'] == 'action'
    assert packet['current_player'] == turn and not packet.get('spectating') and not packet.get('solo')
    assert 'instance_port' not in packet if refresh else packet.get('instance_port') == port
    assert 'hand' not in packet['opponent'] or not packet['opponent']['hand'], 'opponent private hand'
    assert not packet['opponent'].get('revealed_hand')
    assert packet['log_start'] + len(packet['log']) == packet['log_total']
    assert row['applied'] == {'roomId': fixture['roomId'], 'hand': hand(packet['you']),
                              'logTotal': packet['log_total']}, row['applied']
    assert row['at'] <= row['appliedAt'] <= row['twoRafAt']
    return packet


def visible_state(trace, packet, seat, *, check_opponent_count=True):
    view = trace['view']
    game = view['game']
    assert view['gameVisible'] and not view['loginVisible'] and view['socketConnected'] and not view['recovering']
    assert view['transport'] == 'websocket' and view['seat'] == seat
    assert (view['roomId'], view['matchKey'], view['phase'], view['turn']) == (
        packet['room_id'], packet['match_key'], packet['phase'], packet['current_player'])
    assert game is not None and game['style'] == PROFILES[seat]['style']
    assert all(nick in displayed for nick, displayed in zip((NAMES[seat], NAMES[1 - seat]), game['names']))
    assert game['hand'] == view['hand'] == hand(packet['you']) and not game['pending']
    assert game['selection'] == {'id': None, 'cards': [], 'touchConfirm': False, 'targets': []}
    assert view['opponentCount'] == packet['opponent']['hand_count']
    if check_opponent_count:
        assert game['opponentBacks'] == view['opponentCount'], game
    assert (game['endTurnEnabled'], bool(game['playable'])) == ((seat == view['turn']), (seat == view['turn'])), game


def traces(pages, offsets, seats=(0, 1)):
    try:
        for seat in seats:
            pages[seat].wait_for_function('i => __browserMatch.readySince(i)', arg=offsets[seat][0])
    except Exception as exc:
        diagnostics = [{'rx': names(trace, 'rx'), 'tx': names(trace, 'tx'), 'view': trace['view']}
                       for trace in traces(pages, offsets, seats=())]
        raise AssertionError(f'No fully applied snapshot after input: {diagnostics}') from exc
    return [page.evaluate('i => __browserMatch.trace(i)', offset) for page, offset in zip(pages, offsets)]


def markers(pages):
    return [page.evaluate('__browserMatch.offset()') for page in pages]


def names(trace, direction):
    return [row['name'] for row in trace[direction]]


def turn_input(page, seat):
    button = page.locator('#btn-end-turn' if seat == 0 else '#classic-end-turn')
    # The classic ready button pulses forever; native keyboard activation avoids
    # forcing an unstable pointer target or changing CSS for this test.
    button.tap() if seat == 0 else button.press('Space')


def play_input(page, seat, instance, *, touch_diagnostic=None):
    selector = f'[data-instance-id="{instance}"]'
    settled = None

    def projection():
        view = page.evaluate('__browserMatch.project()')
        return {'focus': view['focus'], 'selection': view['game']['selection']}

    if seat == 0:
        page.locator(f'#you-hand .card{selector}').tap()
        selected = projection()
        assert selected['selection']['touchConfirm']
        if touch_diagnostic is not None:
            page.evaluate('__browserMatch.startTouchFocus()')
        page.locator('#mobile-play-ok').tap()
        own_target = page.locator('.player-section.target-pickable #you-label')
        own_target.wait_for(state='visible')
        # The usual strict run reads focus immediately, as in the original probe.
        # The optional diagnostic observes this checkpoint too; it adds a second
        # read at a rendering boundary without modifying focus.
        if touch_diagnostic is None:
            targeting = projection()
        else:
            targeting, settled = page.evaluate("""() => {
                const raw = __browserMatch.sampleTouchFocus('target-visible');
                return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => {
                    resolve([raw, __browserMatch.sampleTouchFocus('target-two-raf')]);
                })));
            }""")
        own_target.tap()
        assert sorted(targeting['selection']['targets']) == [0, 1]
        if touch_diagnostic is not None:
            touch_diagnostic['touchFocusTrace'] = page.evaluate('__browserMatch.stopTouchFocus()')
            touch_diagnostic['touchFocusAfterTwoRaf'] = settled
            assert settled['selection'] == targeting['selection'] and not settled['selection']['touchConfirm']
            assert settled['focus']['id'] not in ('mobile-play-ok', 'mobile-play-cancel'), settled
    else:
        hand_order = page.locator('#classic-hand-fan .classic-hand-card').evaluate_all(
            '(cards) => cards.map(card => Number(card.dataset.instanceId))')
        slot = hand_order.index(instance) + 1
        assert 1 <= slot <= 9
        page.keyboard.press(f'Digit{slot}')
        selected, targeting = projection(), None
        assert not selected['selection']['touchConfirm']
        page.keyboard.press('KeyE')
    assert selected['selection']['id'] == instance and selected['selection']['cards'] == [instance], selected
    result = {'selected': selected, 'targeting': targeting}
    if settled is not None:
        result['targetingAfterTwoRaf'] = settled
    return result


def expect_normal(stages, label, offsets, pages, port, fixture, *, command=None, actor=None, turn=0, played=None):
    stage = stages[label] = traces(pages, offsets)
    packets = []
    for seat, trace in enumerate(stage):
        incoming = ['state_update'] if command is None else ACTION_RX[command]
        assert names(trace, 'rx') == incoming, (label, seat, names(trace, 'rx'))
        assert names(trace, 'tx') == ([command] if seat == actor else []), (label, seat, names(trace, 'tx'))
        for event in trace['rx']:
            data = event['packet']
            if event['name'] == 'card_played':
                # Existing classic event is room-scoped, with no match_key on the wire.
                assert data['room_id'] == fixture['roomId'] and 'match_key' not in data
                assert (data['actor_id'], data['target_id'], data['card']['instance_id']) == (actor, actor, played)
                assert not data['has_response_window']
            else:
                within(data, fixture)
        packet = snapshot(trace['rx'][-1], fixture, seat, port=port, turn=turn)
        visible_state(trace, packet, seat)
        packets.append(packet)
        if seat == actor:
            assert all(trace['tx'][0]['packet'].get(key) == packet[key] for key in ('room_id', 'match_key'))
            if played is not None:
                sent = trace['tx'][0]['packet']
                assert sent['card_instance_id'] == played and sent['target_player_id'] == actor
                assert played not in hand(packet['you'])
        if played is not None:
            player = packet['you'] if seat == actor else packet['opponent']
            assert played in [item['card_instance']['instance_id'] for item in player['equipment']]
    for seat, packet in enumerate(packets):
        assert packet['opponent']['hand_count'] == len(hand(packets[1 - seat]['you']))
    return packets


def scenario(stack, browser, origin, host_info, control, result, *, trace_touch_focus=False):
    result['network'] = [{}, {}]
    adapter = (HERE / 'observer.js').read_text(encoding='utf-8')
    pages = [seat_page(stack, browser, origin, profile, adapter, journal)
             for profile, journal in zip(PROFILES, result['network'])]
    for page, nickname in zip(pages, NAMES):
        page.locator('#input-nickname').fill(nickname)
        page.locator('#btn-connect').click()
        page.locator('#view-lobby').wait_for(state='visible')
        page.evaluate('__browserMatch.attach()')
    assert pages[0].evaluate('gtnSocket.id') != pages[1].evaluate('gtnSocket.id')
    stages = result['stages'] = {}
    input_views = result['inputViews'] = {}
    offsets = markers(pages)
    fixture = result['fixture'] = control('seed')
    port = host_info['port']
    boot = expect_normal(stages, 'entry', offsets, pages, port, fixture)
    assert [hand(packet['you']) for packet in boot] == fixture['hands']
    assert all(card['def_id'] == 'Leaf' for packet in boot for card in packet['you']['hand'])
    instance = fixture['hands'][0][0]
    offsets = markers(pages)
    input_views['minimal_play_card'] = play_input(
        pages[0], 0, instance, touch_diagnostic=result if trace_touch_focus else None)
    played = expect_normal(stages, 'minimal_play_card', offsets, pages, port, fixture,
                           command='play_card', actor=0, played=instance)
    assert [len(hand(packet['you'])) for packet in played] == [3, 4]
    offsets = markers(pages)
    turn_input(pages[0], 0)
    normal_turn = expect_normal(stages, 'minimal_end_turn', offsets, pages, port, fixture,
                                 command='end_turn', actor=0, turn=1)
    instance = next(card['instance_id'] for card in normal_turn[1]['you']['hand'] if card['def_id'] == 'Leaf')
    offsets = markers(pages)
    input_views['classic_play_card'] = play_input(pages[1], 1, instance)
    before_loss = expect_normal(stages, 'classic_play_card', offsets, pages, port, fixture,
                                command='play_card', actor=1, turn=1, played=instance)
    assert len(hand(before_loss[1]['you'])) == len(hand(normal_turn[1]['you'])) - 1
    # The production shortcut has a startup throttle. Wait until its real guard can send;
    # do not patch the clock, resync timestamp, socket emit, or a browser action handler.
    pages[0].wait_for_function('() => performance.now() - gameStateResyncRateLimitedAt >= 10000 && '
                               'performance.now() - lastGameStateResyncRequestAt >= 3500')
    assert control('arm_drop') == {'armed': True}
    offsets = markers(pages)
    turn_input(pages[1], 1)
    loss = stages['lost_seat0_state'] = traces(pages, offsets, seats=(1,))
    assert names(loss[0], 'rx') == ['turn_timer_update'] and not names(loss[0], 'tx')
    assert names(loss[1], 'rx') == ACTION_RX['end_turn'] and names(loss[1], 'tx') == ['end_turn']
    authoritative = snapshot(loss[1]['rx'][-1], fixture, 1, port=port, turn=0)
    visible_state(loss[1], authoritative, 1)
    proof = result['beforeRefresh'] = control('inspect')
    assert len(proof['dropApplied']) == 1 and proof['dropApplied'][0]['seat'] == 0
    assert proof['dropApplied'][0]['logTotal'] > before_loss[0]['log_total']
    assert loss[0]['view']['hand'] == loss[0]['view']['game']['hand'] == hand(before_loss[0]['you'])
    # The real timer packet advances current_player even while the withheld snapshot
    # leaves the displayed controls stale; this round need not draw a new card.
    assert loss[0]['view']['turn'] == 0 and not loss[0]['view']['game']['endTurnEnabled']
    assert not loss[0]['view']['game']['playable'], 'must show stale out-of-turn controls'
    assert loss[0]['view']['logTotal'] == before_loss[0]['log_total']
    assert proof['currentPlayer'] == 0 and proof['replayActions'] == ['play_card', 'end_turn', 'play_card', 'end_turn']
    offsets = markers(pages)
    pages[0].keyboard.press('KeyR')
    refresh = stages['refresh_seat0'] = traces(pages, offsets, seats=(0,))
    assert names(refresh[0], 'rx') == ['game_phase', 'state_update'] and names(refresh[0], 'tx') == ['request_game_state']
    assert refresh[0]['tx'][0]['packet'] == {}
    assert not names(refresh[1], 'rx') and not names(refresh[1], 'tx'), 'refresh fanned out to wrong seat'
    recovered = snapshot(refresh[0]['rx'][-1], fixture, 0, port=port, turn=0, refresh=True)
    visible_state(refresh[0], recovered, 0)
    assert hand(recovered['you']) == proof['hands'][0] and recovered['log_start'] == 0
    assert recovered['log_total'] == proof['dropApplied'][0]['logTotal']
    offsets = markers(pages)
    assert control('disconnect') == {'disconnectedSeat': 0}
    pages[0].locator('#view-login').wait_for(state='visible')
    pages[1].wait_for_function('i => __browserMatch.trace(i).rx.some(row => row.name === "opponent_disconnected")',
                               arg=offsets[1])
    failed = stages['hard_disconnect_seat0'] = traces(pages, offsets, seats=())
    assert failed[0]['disconnects'] == ['io server disconnect']
    view = failed[0]['view']
    assert view['loginVisible'] and not view['gameVisible'] and not view['socketConnected'] and not view['recovering']
    assert view['roomId'] is None and view['matchKey'] is None and view['game'] is None
    assert failed[1]['view']['gameVisible'] and failed[1]['view']['socketConnected']
    assert names(failed[0], 'rx') == [] and names(failed[1], 'rx') == ['opponent_disconnected']
    notice = failed[1]['rx'][0]['packet']
    within(notice, fixture)
    assert (notice['disconnect_attempt'], notice['reconnect_timeout'], notice['wait_forever']) == (1, 120, False)
    assert not any(t['tx'] for t in failed)
    for journal in result['network']:
        assert not journal['blocked'] and not journal['pageErrors'], journal
        assert not (set(map(tuple, journal['httpErrors'])) - EXPECTED_HTTP_ERRORS), journal['httpErrors']
        assert all(error == 'net::ERR_ABORTED' and path.startswith('/static/audio/music/')
                   for error, path in journal['failedRequests']), journal['failedRequests']
        assert journal['websocket'] == {'/socket.io/?EIO=4&transport=websocket': 1}, journal['websocket']
        assert not any('/socket.io/' in request for request in journal['requests']), 'unexpected polling'


def canonical(result):
    def packet(value):
        if value is not None and 'instance_port' in value:
            assert value['instance_port'] == result['host']['port'], value['instance_port']
            return dict(value, instance_port='<ephemeral local port>')
        return value

    return {'fixture': result['fixture'], 'beforeRefresh': result['beforeRefresh'], 'inputViews': result['inputViews'],
            'stages': {stage: [{'view': trace['view'], 'disconnects': trace['disconnects'],
                                **{direction: [[row['name'], packet(row['packet'])] for row in trace[direction]]
                                   for direction in ('rx', 'tx')}} for trace in seats]
                       for stage, seats in result['stages'].items()}}


def timing_samples(stages):
    # Only the three complete normal actions. Entry, deliberate loss, manual
    # refresh and disconnect are not interchangeable timing samples.
    samples = {}
    for stage, sender in (('minimal_play_card', 0), ('minimal_end_turn', 0), ('classic_play_card', 1)):
        trace = stages[stage][sender]
        tx = trace['tx'][0]['at']
        rx = trace['rx'][-1]
        samples[stage] = {'sendToDispatch': round(rx['at'] - tx, 1),
                          'dispatchToMicrotask': round(rx['appliedAt'] - rx['at'], 1),
                          'sendToTwoRaf': round(rx['twoRafAt'] - tx, 1)}
    return samples


def run_arm(pw, proxy, args, tree, delay, out, result):
    with host(args.host_python, tree, delay, out) as (info, control):
        result['host'] = info
        origin = f"http://127.0.0.1:{info['port']}"
        before = proxy.journal()['denied']
        with ExitStack() as stack:
            browser = pw.chromium.launch(executable_path=str(args.edge), headless=True, timeout=15000,
                proxy={'server': proxy.origin, 'bypass': '<-loopback>,' + urlsplit(origin).netloc},
                args=['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--disable-quic',
                      '--disable-background-networking', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                      '--disable-gpu', '--force-color-profile=srgb'])
            stack.callback(browser.close)
            result['edgeVersion'] = browser.version
            guard_proxy(browser, proxy)
            journal = proxy.journal()['denied']
            assert all(journal.get(f'{verb} s0-ui-block.invalid', 0) > before.get(f'{verb} s0-ui-block.invalid', 0)
                       for verb in ('GET', 'CONNECT')), journal
            scenario(stack, browser, origin, info, control, result, trace_touch_focus=args.trace_touch_focus)
        # Browser control-plane traffic can reach the same never-forwarding proxy even when
        # both inspected page contexts have zero blocked/unexpected requests. Preserve evidence;
        # the page route/WS gates and required deny canaries, not an Edge hostname list, are strict.
        result['proxyDenied'] = dict(Counter(proxy.journal()['denied']) - Counter(before))
        result['browserActionTimingMs'] = timing_samples(result['stages'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host-python', type=Path,
        default=CANDIDATE.with_name('GTN-architecture-audit') / 'scratch' / 'runtime' / 'Scripts' / 'python.exe')
    parser.add_argument('--edge', type=Path, default=EDGE)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--smoke', action='store_true', help='frozen 60 ms only')
    actions.add_argument('--aa', action='store_true', help='frozen 60 ms twice')
    actions.add_argument('--candidate-default', action='store_true',
                         help='only retained production-shaped behavior (frozen/candidate/frozen, all 60 ms)')
    parser.add_argument('--trace-touch-focus', action='store_true',
                        help='add passive minimal focus events and a strict two-RAF focus checkpoint')
    parser.add_argument('--run', required=True, help='unique directory basename under .runs')
    parser.add_argument('--touch-lifecycle-contract', action='store_true',
                        help='separately validate the native focus lifecycle for the retained 60 ms host')
    args = parser.parse_args()
    if args.touch_lifecycle_contract:
        if not args.candidate_default:
            parser.error('--touch-lifecycle-contract requires --candidate-default')
        args.trace_touch_focus = True
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', args.run):
        parser.error('run must be a safe path basename')
    check_oracle(ORACLE)
    args.edge = args.edge.resolve(strict=True)
    args.host_python = args.host_python.resolve(strict=True)
    out = HERE / '.runs' / args.run
    out.mkdir(parents=True, exist_ok=False)
    arms = [('oracle60', ORACLE, 60)]
    if not (args.aa or args.smoke):
        arms.append(('candidate60', CANDIDATE, 60))
        if not args.candidate_default:
            arms.append(('candidate25', CANDIDATE, 25))
    if not args.smoke:
        arms += [('oracle60-repeat', ORACLE, 60)]
    report = {'oraclePin': PIN, 'candidateHead': git(CANDIDATE, 'rev-parse', 'HEAD'),
              'candidateStatus': git(CANDIDATE, 'status', '--porcelain=v1', '--untracked-files=normal'),
              'profiles': PROFILES, 'traceTouchFocus': args.trace_touch_focus,
               'comparison': ('native-touch-lifecycle' if args.touch_lifecycle_contract else 'strict-raw'),
              'runtime': {'os': platform.platform(), 'driverPython': platform.python_version(),
                  'playwright': version('playwright'), 'edgeExecutable': str(args.edge)}, 'arms': {}}
    try:
        with tempfile.TemporaryDirectory(prefix='edge-driver-', dir=out) as private, ExitStack() as stack:
            keys = ('TEMP', 'TMP', 'TMPDIR')
            stack.callback(restore_temp, {key: os.environ.get(key) for key in keys})
            os.environ.update(dict.fromkeys(keys, private))
            proxy = stack.enter_context(serving())
            pw = stack.enter_context(sync_playwright())
            for name, tree, delay in arms:
                print(f'Starting {name}', flush=True)
                case = report['arms'][name] = {}
                directory = out / name
                directory.mkdir()
                run_arm(pw, proxy, args, tree, delay, directory, case)
                print(f"{name}: {len(case['stages'])} stages, sealed lanes", flush=True)
        check_oracle(ORACLE)
        raw = {name: canonical(case) for name, case in report['arms'].items()}
        report['differences'] = {name: first_diff(raw['oracle60'], case) for name, case in list(raw.items())[1:]}
        report['rawPassed'] = not any(report['differences'].values())
        if args.touch_lifecycle_contract:
            alternate = {}
            report['touchLifecycleObserved'] = observations = {}
            for name, case in report['arms'].items():
                alternate[name], observations[name] = with_touch_lifecycle(raw[name], case)
            report['touchLifecycleDifferences'] = {
                name: first_diff(alternate['oracle60'], case) for name, case in list(alternate.items())[1:]
            }
            assert not any(report['touchLifecycleDifferences'].values()), report['touchLifecycleDifferences']
        else:
            assert report['rawPassed'], report['differences']
        report['passed'] = True
    except Exception as exc:
        report.update(passed=False, failure=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        path = out / 'report.json'
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding='utf-8')
        print(f'Report: {path}', flush=True)


if __name__ == '__main__':
    main()
