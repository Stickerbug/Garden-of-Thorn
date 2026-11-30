"""Validate the observed Edge touch lifecycle independently of raw focus equality."""
from typing import Any


Record = dict[str, Any]
BODY: Record = {'tag': 'BODY', 'id': None, 'instanceId': None}
CONFIRM: Record = {'tag': 'BUTTON', 'id': 'mobile-play-ok', 'instanceId': None}
# The board handler intentionally waits 90 ms after native pointerdown.
# Allow 1 ms of timestamp granularity, not skipping the visual feedback.
MIN_TARGET_FEEDBACK_MS = 89


def with_touch_lifecycle(raw: Record, case: Record) -> tuple[Record, Record]:
    """Return a second contract and timing diagnostics, without editing the raw one.

    Only the observed ordering of the out-of-band target-visible sample relative
    to focusout may differ. Native focus events, stage/action ordering and all
    ordinary contract fields are still checked. This is specific to the real
    Edge 60 ms fixture, neither a browser support claim nor a latency threshold.
    """
    rows = case['touchFocusTrace']
    kinds = [row['kind'] for row in rows]
    prefix = ['before-confirm', 'focusin', 'visibility-classes']
    suffix = ['target-two-raf', 'target-pointerdown', 'after-target-tap']
    assert kinds[:3] == prefix and kinds[3:5] in (
        ['target-visible', 'focusout'], ['focusout', 'target-visible']
    ) and kinds[5:] == suffix, ('native focus lifecycle sequence', kinds)
    assert all(earlier['at'] <= later['at'] for earlier, later in zip(rows, rows[1:])), kinds
    events = {row['kind']: row for row in rows}
    before, enter, hide = (events[key] for key in prefix)
    blur, instant = (events[key] for key in ('focusout', 'target-visible'))
    settled, pointer, after = (events[key] for key in suffix)
    assert before['classes'] == enter['classes'] == [False, False, False]
    assert hide['classes'] == blur['classes'] == instant['classes'] == settled['classes'] == [True, True, True]
    assert before['focus'] == blur['focus'] == settled['focus'] == after['focus'] == BODY
    assert enter['focus'] == hide['focus'] == enter['target'] == blur['target'] == CONFIRM
    assert enter['related'] is None and blur['related'] is None
    instant_before_blur = kinds[3] == 'target-visible'
    assert instant['focus'] == (CONFIRM if instant_before_blur else BODY), instant

    assert pointer['focus'] == BODY and pointer['classes'] == [True, True, True], pointer
    assert pointer['trusted'] is True and pointer['pointerType'] == 'touch' and pointer['player'] == 0, pointer
    stage = case['stages']['minimal_play_card'][0]
    actions = stage['tx']
    assert [row['name'] for row in actions] == ['play_card']
    assert actions[0]['packet']['target_player_id'] == pointer['player']
    feedback_ms = actions[0]['at'] - pointer['at']
    assert feedback_ms >= MIN_TARGET_FEEDBACK_MS, ('game action preceded target feedback', pointer, actions)
    assert actions[0]['at'] <= stage['rx'][0]['at'], ('first game reply preceded send', actions, stage['rx'][0])
    views = raw['inputViews']
    move = views['minimal_play_card']
    targeting = move['targeting']
    assert targeting == instant['observed'] and targeting['focus'] == instant['focus']
    assert move['targetingAfterTwoRaf'] == settled['observed']
    assert settled['observed']['focus'] == BODY, settled
    assert targeting['selection'] == settled['observed']['selection']
    assert targeting['selection'] == {'id': None, 'cards': [], 'touchConfirm': False, 'targets': [1, 0]}
    lifecycle = {'beforeConfirm': before['focus'], 'focusin': enter['target'],
                 'whenHidden': hide['focus'], 'focusout': blur['target'],
                 'twoRaf': settled['focus'], 'afterTargetTap': after['focus']}
    alternate = {**raw, 'inputViews': {**views, 'minimal_play_card': {
        **move, 'targeting': {**targeting, 'focus': lifecycle},
    }}}
    return alternate, {'immediateFocus': instant['focus'], 'twoRafFocus': settled['focus'],
                       'focusoutMinusImmediateMs': round(blur['at'] - instant['at'], 3),
                       'pointerToSendMs': round(feedback_ms, 3),
                       'sendMinusDriverTapReturnSampleMs': round(actions[0]['at'] - after['at'], 3)}
