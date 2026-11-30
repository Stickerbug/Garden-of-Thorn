"""Cooperative persistence contract; public cooperative entry points stay closed."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json

import pytest

import db
from gtn.rules.story_coop import build_initial_coop_story_state


@pytest.fixture
def members(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'coop-contract.sqlite'))
    db.init_db()
    result = []
    for name, role in (('CoopFixtureLead', 'staff'), ('CoopFixturePeer', 'staff'), ('CoopFixtureOther', None)):
        user, error = db.create_user(name, 'local-fixture-password-2026')
        assert error is None
        result.append(user)
        if role is not None:
            _, profile, error = db.admin_set_user_role(name, role)
            assert error is None and profile['role_type'] == role
    return result


def test_party_invites_are_one_time_responses_and_revision_scoped(members):
    lead, peer, outsider = (user['id'] for user in members)
    assert db.create_story_coop_party(outsider) == (None, None, 'ineligible')
    with pytest.raises(db.StoryCoopDataError) as error:
        db.create_story_coop_party(lead, max_players=True)
    assert error.value.code == 'INVALID_MAX_PLAYERS'

    opened, token, outcome = db.create_story_coop_party(lead)
    assert outcome == 'created' and token
    party_id = opened['party']['id']
    assert opened['party']['revision'] == 1
    assert opened['viewer'] == {'seat': 0, 'party_role': 'leader', 'can_start': False}
    assert db.get_active_story_coop_party(lead) == opened
    assert db.create_story_coop_party(lead) == (opened, None, 'existing')
    assert db.get_active_story_coop_party(outsider) is None
    with closing(db.get_db_connection()) as conn:
        stored = conn.execute('SELECT invite_code_hash FROM story_coop_parties WHERE id = ?', (party_id,)).fetchone()
        assert stored[0] == hashlib.sha256(token.encode()).hexdigest()

    joined, outcome = db.join_story_coop_party(peer, token)
    assert outcome == 'joined' and joined['party']['revision'] == 2
    assert joined['viewer'] == {'seat': 1, 'party_role': 'member', 'can_start': False}
    assert db.get_active_story_coop_party(lead)['viewer']['can_start']
    assert db.join_story_coop_party(outsider, token) == (None, 'ineligible')
    assert db.join_story_coop_party(peer, token) == (joined, 'existing')
    stale, new_token, outcome = db.rotate_story_coop_invite(lead, party_id, 1)
    assert outcome == 'version' and new_token is None and stale['party']['revision'] == 2
    rotated, new_token, outcome = db.rotate_story_coop_invite(lead, party_id, 2)
    assert outcome == 'rotated' and new_token and new_token != token
    assert rotated['party']['revision'] == 3
    assert db.join_story_coop_party(peer, token) == (None, 'not_found')


def test_run_action_cas_receipt_and_history_read_survive_duplicate(members):
    lead, peer, outsider = (user['id'] for user in members)
    opened, token, status = db.create_story_coop_party(lead)
    assert status == 'created'
    party_id = opened['party']['id']
    joined, status = db.join_story_coop_party(peer, token)
    assert status == 'joined'
    seed = 'batch15-disposable-story'
    state = build_initial_coop_story_state(seed, joined['party']['members'])
    version = state['content_version']
    started, status = db.create_story_coop_run(lead, party_id, 2, seed, version, state)
    assert status == 'created'
    run_id = started['run']['id']
    assert started['run']['revision'] == 1
    assert db.get_story_coop_run_for_member(peer, run_id, party_id)['id'] == run_id
    assert db.get_story_coop_run_for_member(outsider, run_id, party_id) is None

    action_id = 'fixture:receipt-01'
    action_type = 'select_opening'
    payload = {'choice': True}
    fingerprints = [db.story_coop_action_fingerprint(0, action_type, {'choice': value}) for value in (True, 1)]
    assert fingerprints[0] != fingerprints[1]
    next_state = deepcopy(state)
    next_state['coordination']['action_sequence'] = 1
    receipt = {'action_id': action_id, 'action_type': action_type, 'actor_user_id': lead,
               'actor_seat': 0, 'action_sequence': 1, 'request_fingerprint': fingerprints[0]}

    def submit(*, revision=1, body=payload, response=receipt, ident=action_id):
        return db.commit_story_coop_run_action(lead, party_id, run_id, revision, ident,
                                              action_type, body, response, next_state)

    with pytest.raises(db.StoryCoopDataError) as error:
        submit(response={})
    assert error.value.code == 'INVALID_ACTION_RECEIPT'
    assert db.get_story_coop_run_for_member(lead, run_id, party_id)['revision'] == 1
    assert db.get_story_coop_action_receipt(lead, party_id, action_id) is None

    run, returned, status = submit()
    assert status == 'committed' and returned == receipt and run['revision'] == 2
    # SQLite stores the state as JSON; tuple-valued content fields read back as lists.
    assert run['state'] == json.loads(json.dumps(next_state))
    assert submit() == (run, receipt, 'duplicate')
    assert submit(body={'choice': 1}) == (run, receipt, 'action_conflict')
    assert submit(ident='fixture:another-action') == (run, None, 'version')
    assert db.get_story_coop_action_receipt(peer, party_id, action_id) is None
    assert db.get_story_coop_action_receipt(outsider, party_id, action_id) is None
    stored = db.get_story_coop_action_receipt(lead, party_id, action_id)
    assert stored['resulting_revision'] == 2 and stored['receipt'] == receipt and stored['payload'] == payload
    with closing(db.get_db_connection()) as conn:
        assert conn.execute('SELECT COUNT(*) FROM story_coop_run_actions WHERE run_id = ?', (run_id,)).fetchone()[0] == 1
