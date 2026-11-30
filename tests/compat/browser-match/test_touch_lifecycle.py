"""Both observed legacy timings are accepted only after strict lifecycle checks."""
from copy import deepcopy

import pytest

from touch_lifecycle import BODY, CONFIRM, with_touch_lifecycle


def sample(before_blur, *, after_tap=8):
    selection = {'id': None, 'cards': [], 'touchConfirm': False, 'targets': [1, 0]}
    visible, ready = [False, False, False], [True, True, True]
    immediate_focus = CONFIRM if before_blur else BODY
    immediate = {'focus': immediate_focus, 'selection': selection}
    stable = {'focus': BODY, 'selection': selection}
    before = dict(kind='before-confirm', at=1, focus=BODY, classes=visible)
    enter = dict(kind='focusin', at=2, focus=CONFIRM, classes=visible, target=CONFIRM, related=None)
    hide = dict(kind='visibility-classes', at=3, focus=CONFIRM, classes=ready)
    peek = dict(kind='target-visible', at=4 if before_blur else 5,
                focus=immediate_focus, classes=ready, observed=immediate)
    blur = dict(kind='focusout', at=5 if before_blur else 4, focus=BODY, classes=ready, target=CONFIRM, related=None)
    frame = dict(kind='target-two-raf', at=6, focus=BODY, classes=ready, observed=stable)
    pointer = dict(kind='target-pointerdown', at=7, focus=BODY, classes=ready, trusted=True, pointerType='touch', player=0)
    after = dict(kind='after-target-tap', at=after_tap, focus=BODY, classes=ready)
    events = [before, enter, hide, *(sorted([peek, blur], key=lambda row: row['at'])), frame, pointer, after]
    raw = {'inputViews': {'minimal_play_card': {'selected': {'focus': BODY},
             'targeting': immediate, 'targetingAfterTwoRaf': stable}}, 'other': ['same exact values']}
    stage = {'tx': [{'name': 'play_card', 'at': 100, 'packet': {'target_player_id': 0}}],
             'rx': [{'name': 'turn_timer_update', 'at': 105}]}
    case = {'touchFocusTrace': events, 'stages': {'minimal_play_card': [stage]}}
    # Clone inputs so these tests never modify the shared expected descriptors.
    return deepcopy((raw, case))


def test_both_frozen_orders_are_visible_and_share_only_the_second_contract():
    raw_in, observed_in = sample(True)
    raw_out, observed_out = sample(False)
    initial = deepcopy(raw_in)
    stable_in, debug_in = with_touch_lifecycle(raw_in, observed_in)
    stable_out, debug_out = with_touch_lifecycle(raw_out, observed_out)
    assert raw_in == initial and raw_in != raw_out and stable_in == stable_out
    assert stable_in['other'] == raw_in['other']
    assert debug_in['focusoutMinusImmediateMs'] == 1 and debug_out['focusoutMinusImmediateMs'] == -1


@pytest.mark.parametrize('after_tap', [8, 102])
def test_driver_tap_return_can_straddle_eventual_send(after_tap):
    contract, timing = with_touch_lifecycle(*sample(True, after_tap=after_tap))
    assert contract['inputViews']['minimal_play_card']['targeting']['focus']['twoRaf'] == BODY
    assert timing['pointerToSendMs'] == 93
    assert timing['sendMinusDriverTapReturnSampleMs'] == 100 - after_tap


@pytest.mark.parametrize('defect', ['stranded', 'uncorrelated', 'eager-action', 'short-feedback',
    'missing-focusout', 'shifted-target', 'missing-pointer', 'untrusted-pointer', 'wrong-pointer', 'late-action'])
def test_reject_semantic_change(defect):
    raw, case = sample(True)
    records = case['touchFocusTrace']
    if defect == 'stranded':
        records[5]['focus'] = CONFIRM
    elif defect == 'uncorrelated':
        records[3]['focus'] = BODY
    elif defect == 'eager-action':
        case['stages']['minimal_play_card'][0]['tx'][0]['at'] = 5
    elif defect == 'short-feedback':
        case['stages']['minimal_play_card'][0]['tx'][0]['at'] = 95
    elif defect == 'missing-pointer':
        del records[6]
    elif defect == 'untrusted-pointer':
        records[6]['trusted'] = False
    elif defect == 'wrong-pointer':
        records[6]['player'] = 1
    elif defect == 'late-action':
        case['stages']['minimal_play_card'][0]['tx'][0]['at'] = 120
    elif defect == 'missing-focusout':
        del records[4]
    elif defect == 'shifted-target':
        raw['inputViews']['minimal_play_card']['targeting']['selection']['targets'] = [0, 1]
    with pytest.raises(AssertionError):
        with_touch_lifecycle(raw, case)
