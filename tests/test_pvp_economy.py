from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

import db
from gtn.application import account_integrity as integrity
from gtn.application import pvp_economy as economy
from gtn.application import battle_pass
from gtn.application.match_outcome import MatchOutcome, MatchParticipants
from gtn.application.match_results import MatchSettlementPorts, persist_match_settlement


NOW=datetime(2026,9,1,4,tzinfo=timezone.utc)


@pytest.mark.parametrize('failure', [None, 'recoverable', 'summary', 'replay'])
def test_match_settlement_keeps_effect_order_and_receipts(failure):
    effects = Mock()
    effects.save_match_summary.return_value = 91
    effects.match_key.return_value = 'fixture-match'
    effects.match_type.return_value = 'ranked'
    effects.award_match_thorn_dew.return_value = {'awarded': []}
    effects.save_replay.return_value = 101
    effects.apply_gr_match_result.return_value = {'applied': True}
    effects.process_match_achievements.return_value = {'unlocks': []}
    effects.player_rank_tiers.return_value = [3, 5]
    effects.draft_stats_mode.return_value = '1v1:ranked'
    if failure == 'recoverable':
        effects.apply_match_penalty.side_effect = [RuntimeError('penalty unavailable'), None]
        effects.award_match_thorn_dew.side_effect = RuntimeError('dew unavailable')
        effects.apply_gr_match_result.side_effect = RuntimeError('rank unavailable')
        effects.emit_achievement_unlocks.side_effect = RuntimeError('delivery unavailable')
    elif failure == 'summary':
        effects.save_match_summary.side_effect = RuntimeError('summary unavailable')
    elif failure == 'replay':
        effects.save_replay.side_effect = RuntimeError('replay unavailable')
    ports = MatchSettlementPorts(
        save_match_summary=effects.save_match_summary,
        apply_match_penalty=effects.apply_match_penalty,
        match_key=effects.match_key,
        match_type=effects.match_type,
        award_match_thorn_dew=effects.award_match_thorn_dew,
        save_replay=effects.save_replay,
        increment_user_stats=effects.increment_user_stats,
        notify_mod_unlocks=effects.notify_mod_unlocks,
        apply_gr_match_result=effects.apply_gr_match_result,
        process_match_achievements=effects.process_match_achievements,
        emit_achievement_unlocks=effects.emit_achievement_unlocks,
        add_user_play_seconds=effects.add_user_play_seconds,
        draft_stats_mode=effects.draft_stats_mode,
        player_rank_tiers=effects.player_rank_tiers,
        record_card_draft_win_result=effects.record_card_draft_win_result,
        record_opening_event_win_result=effects.record_opening_event_win_result,
        admin_event=effects.admin_event,
    )
    room = SimpleNamespace(mode='1v1')
    engine = SimpleNamespace(game_over=True)
    participants = MatchParticipants(['One', 'Two'], [11, 22], [11, 22], [])
    outcome = MatchOutcome('draw', None, [], [], 'draw')
    summary = {
        'ended_by_surrender': True,
        'surrender_player_indices': [1, -1, 5, 0],
        'opening_event_ids_by_player': ['2', '3'],
    }
    original_summary = dict(summary)
    history_entry = {}
    replay_data = {'actions': []}
    mod_snapshots = [{'name': 'Test Mod'}]
    drafts = [['A'], ['B']]

    expected_error = (
        pytest.raises(RuntimeError, match=f'{failure} unavailable')
        if failure in ('summary', 'replay') else nullcontext()
    )
    with expected_error:
        persist_match_settlement(
            room, engine, summary, history_entry, participants, outcome, drafts,
            replay_data=replay_data, community_snapshots=mod_snapshots,
            result='finished', duration_seconds=40, valid_for_stats=True,
            valid_for_ranking=True, ranking_invalid_reason='', ports=ports,
        )

    expected = [call.save_match_summary(summary)]
    if failure == 'summary':
        assert effects.mock_calls == expected
        assert summary == original_summary and history_entry == {}
        return
    expected.extend([
        call.match_key(room),
        call.match_type(room),
        call.apply_match_penalty(
            22, 'early_surrender', 'reputation:early-surrender:fixture-match:1', ranked=True, match_id=91,
        ),
    ])
    if failure == 'recoverable':
        expected.append(call.admin_event('error', 'early surrender reputation failed: penalty unavailable'))
    expected.extend([
        call.match_key(room),
        call.match_type(room),
        call.apply_match_penalty(
            11, 'early_surrender', 'reputation:early-surrender:fixture-match:0', ranked=True, match_id=91,
        ),
        call.award_match_thorn_dew(91, summary),
    ])
    replay_summary = {**original_summary, 'match_id': 91}
    if failure == 'recoverable':
        expected.append(call.admin_event('error', 'failed to award thorn dew: dew unavailable'))
        assert 'thorn_dew_result' not in summary
    else:
        replay_summary['thorn_dew_result'] = {'awarded': []}
    expected.append(call.save_replay(
        91, {**replay_summary, 'replay': replay_data, 'community_mod_snapshots': mod_snapshots},
    ))
    if failure == 'replay':
        assert effects.mock_calls == expected
        assert summary == replay_summary and history_entry == {}
        return
    assert history_entry == {'match_id': 91, 'replay_id': 101}
    assert summary['match_id'] == 91 and summary['replay_id'] == 101

    expected.extend([
        call.increment_user_stats([11, 22], [], 'draw'),
        call.notify_mod_unlocks(room),
        call.apply_gr_match_result(91, summary),
    ])
    if failure == 'recoverable':
        expected.append(call.admin_event('error', 'failed to apply GR result: rank unavailable'))
        assert 'gr_result' not in summary
    else:
        assert summary['gr_result'] == {'applied': True}
    expected.extend([
        call.process_match_achievements(91, summary),
        call.emit_achievement_unlocks(room, {'unlocks': []}),
    ])
    if failure == 'recoverable':
        expected.append(call.admin_event('error', 'failed to process achievements: delivery unavailable'))
    expected.extend([
        call.add_user_play_seconds([11, 22], 40),
        call.draft_stats_mode(room),
        call.player_rank_tiers(room),
        call.record_card_draft_win_result('1v1:ranked', drafts, [], 'draw', player_rank_tiers=[3, 5]),
        call.draft_stats_mode(room),
        call.record_opening_event_win_result('1v1:ranked', ['2', '3'], [], 'draw'),
    ])
    assert effects.mock_calls == expected
    assert summary['achievement_result'] == {'unlocks': []}


@pytest.fixture
def accounts(tmp_path,monkeypatch):
    monkeypatch.setattr(db,'DB_PATH',str(tmp_path/'economy.sqlite3'))
    db.init_db()
    with db.get_db_connection() as conn:
        for uid in range(1,9):
            conn.execute('''INSERT INTO users(id,username,username_lower,password_hash,created_at,gr_season_id)
                VALUES (?,?,?,?,?,?)''',(uid,f'eco{uid}',f'eco{uid}','unused',integrity._iso(NOW),db.current_gr_season()['id']))
            integrity.initialize_user_conn(conn,uid,NOW)
        conn.commit()


def game(ids=(1,2),win=0,*,key=None,early=False,ranked=False,day=0,**extra):
    mode='2v2' if len(ids)==4 else '1v1'
    teams=[[0,1],[2,3]] if len(ids)==4 else [[0],[1]]
    ended=NOW+timedelta(days=day)
    data={'mode':mode,'match_type':'ranked' if ranked else 'casual',
          'match_mode':f'{"ranked" if ranked else "casual"}_{mode}','player_ids':list(ids),
          'players':[f'eco{uid}' for uid in ids],'teams':teams,'winner_index':win,
          'winner_user_ids':[] if win==-1 else [ids[index] for index in teams[win]],
          'result':'draw' if win==-1 else 'win','valid_for_stats':True,'valid_for_ranking':ranked,
          'started_at':integrity._iso(ended-timedelta(seconds=10 if early else 300)),
          'ended_at':integrity._iso(ended),'duration_seconds':10 if early else 300,'ended_by_surrender':early}
    if key: data['match_key']=key
    data.update(extra)
    return db.save_match_summary(data),data


def profile(uid):
    with db.get_db_connection() as conn:
        return economy.profile_conn(conn,uid)


def award(ids=(1,2),win=0,**kwargs):
    mid,data=game(ids,win,**kwargs)
    return db.award_match_thorn_dew(mid,data,award_time=data['ended_at'])


def balances():
    with db.get_db_connection() as conn:
        return [row[0] for row in conn.execute('SELECT thorn_dew_free FROM users ORDER BY id')]


@pytest.mark.parametrize('dry_run', [True, False])
def test_dew_backfill_prepares_ordered_snapshot_before_settlement(accounts, monkeypatch, dry_run):
    first_id, first = game(key='backfill-first', ranked=True)
    second_id, second = game(key='backfill-second', ranked=True, win=-1)
    game(key='backfill-beyond-limit', ranked=True)
    original_balances = balances()
    prepare = db._prepare_match_thorn_dew_summary
    prepare_order = []
    settle_order = []

    def prepare_with_concurrent_update(conn, row, user_ids, usernames):
        if row['id'] == first_id:
            with db.get_db_connection() as writer:
                writer.execute(
                    "UPDATE matches SET result='aborted', winner_index=0 WHERE id=?",
                    (second_id,),
                )
        summary, recovered = prepare(conn, row, user_ids, usernames)
        prepare_order.append((row['id'], summary['result']))
        return summary, recovered

    def check_settlement(match_id, summary, award_time):
        assert prepare_order == [(first_id, 'win'), (second_id, 'draw')]
        if not settle_order:
            with db.get_db_connection() as observer:
                busy, written, checkpointed = observer.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
                assert busy == 0 and 0 < written == checkpointed
        settle_order.append((match_id, award_time, summary['result']))

    estimate = db._estimate_match_thorn_dew_awards_for_conn
    award = db.award_match_thorn_dew

    def observe_estimate(conn, match_id, summary, award_time):
        check_settlement(match_id, summary, award_time)
        return estimate(conn, match_id, summary, award_time)

    def observe_award(match_id, summary, award_time):
        check_settlement(match_id, summary, award_time)
        return award(match_id, summary, award_time)

    monkeypatch.setattr(db, '_prepare_match_thorn_dew_summary', prepare_with_concurrent_update)
    monkeypatch.setattr(db, '_estimate_match_thorn_dew_awards_for_conn', observe_estimate)
    monkeypatch.setattr(db, 'award_match_thorn_dew', observe_award)
    result = db.backfill_match_thorn_dew_from_matches(dry_run=dry_run, limit='2')

    assert result['errors'] == []
    assert result['matches_seen'] == result['matches_awarded'] == 2
    assert result['transactions'] == 4
    assert settle_order == [(first_id, first['ended_at'], 'win'), (second_id, second['ended_at'], 'draw')]
    with db.get_db_connection() as conn:
        recorded_ids = [row[0] for row in conn.execute('SELECT match_id FROM pvp_reward_settlements ORDER BY match_id')]
    assert recorded_ids == ([] if dry_run else [first_id, second_id])
    assert sum(balances()) - sum(original_balances) == (0 if dry_run else result['total_dew'])


@pytest.mark.parametrize('dry_run', [True, False])
def test_dew_backfill_preparation_failure_releases_cursor_before_any_award(accounts, monkeypatch, dry_run):
    first_id, _ = game(key='prep-failure-first')
    second_id, _ = game(key='prep-failure-second')
    game(key='prep-failure-third')
    prepare = db._prepare_match_thorn_dew_summary

    def fail_preparing_second(conn, row, user_ids, usernames):
        if row['id'] == first_id:
            with db.get_db_connection() as writer:
                writer.execute('UPDATE matches SET duration_seconds=301 WHERE id=?', (first_id,))
        if row['id'] == second_id:
            raise ValueError('fixture preparation failed')
        return prepare(conn, row, user_ids, usernames)

    estimate = Mock()
    award = Mock()
    monkeypatch.setattr(db, '_prepare_match_thorn_dew_summary', fail_preparing_second)
    monkeypatch.setattr(db, '_estimate_match_thorn_dew_awards_for_conn', estimate)
    monkeypatch.setattr(db, 'award_match_thorn_dew', award)

    with pytest.raises(ValueError, match='fixture preparation failed') as failure:
        db.backfill_match_thorn_dew_from_matches(dry_run=dry_run)
    assert failure.traceback  # Keep the failed scan frame alive during the checkpoint.
    estimate.assert_not_called()
    award.assert_not_called()
    with db.get_db_connection() as observer:
        busy, written, checkpointed = observer.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
        assert busy == 0 and 0 < written == checkpointed


@pytest.mark.parametrize('ranked',[True,False])
@pytest.mark.parametrize('ids',[(1,2),(1,2,3,4)])
def test_newcomer_base_rewards_and_no_title_double_multiplier(accounts,ids,ranked):
    result=award(ids,ranked=ranked)
    amounts={row['user_id']:row['amount'] for row in result['awarded']}
    expected_win=220 if ranked else 164  # casual keeps 75% of the ranked result.
    expected_lose=120 if ranked else 90
    assert amounts[1]==expected_win
    assert amounts[ids[-1]]==expected_lose
    assert profile(1)['valid_games']==1
    assert profile(1)['win_streak']==1


def test_settlement_awards_battle_pass_xp(accounts):
    # 通行证经验（2026-11-11）：Min{40, ceil(秒/10), 回合×5}，胜方 ×1.5。
    result=award(rounds=4, day=(battle_pass.PASS_SEASON_START.date() - NOW.date()).days)  # 300 秒 → 30，回合 4×5=20 → 取 20；胜方 30
    by_uid={row['user_id']:row['xp'] for row in result['xp_awarded']}
    assert by_uid=={1:30,2:20}
    # base_xp 记的是「本局基准经验」，胜方的 1.5 倍已折进基准（普通账号倍率为 1）。
    assert [row['base_xp'] for row in result['xp_awarded']]==[30,20]
    with db.get_db_connection() as conn:
        rows=conn.execute('SELECT user_id,xp,source FROM battle_pass_xp_ledger ORDER BY user_id').fetchall()
    assert [(row['user_id'],row['xp'],row['source']) for row in rows]==[
        (1,30,'match'),(2,20,'match'),
    ]


def test_special_mode_match_still_awards_battle_pass_xp(accounts):
    # 特殊模式/不计分对局：荆露不发，但通行证经验照发（需求 2026-11-12）。
    result=award(rounds=5,valid_for_stats=False,valid_for_ranking=False,
                 ranking_invalid_reason='special_mode')
    assert result['awarded']==[]
    assert result['skipped']=='special_mode'
    by_uid={row['user_id']:row['xp'] for row in result['xp_awarded']}
    assert by_uid=={1:38,2:25}  # 回合 5×5=25，胜方 ×1.5 = 37.5 四舍五入 → 38
    with db.get_db_connection() as conn:
        rows=conn.execute('SELECT user_id,xp,source FROM battle_pass_xp_ledger ORDER BY user_id').fetchall()
    assert [(row['user_id'],row['xp'],row['source']) for row in rows]==[
        (1,38,'match'),(2,25,'match'),
    ]


def test_ai_match_awards_no_battle_pass_xp(accounts):
    # 与 Phelren 的对战不计通行证经验（也不发荆露）：结算入口直接跳过。
    result=award(rounds=6,ai_match=True,match_kind='phelren')
    assert result['skipped']=='phelren_ai_match'
    assert result['awarded']==[]
    assert result['xp_awarded']==[]
    with db.get_db_connection() as conn:
        battle_pass.ensure_pass_schema(conn)
        ledger=conn.execute('SELECT COUNT(*) FROM battle_pass_xp_ledger').fetchone()[0]
    assert ledger==0


def test_ladder_ticket_awards_report_only_actual_grants(accounts):
    first = award()
    assert first['leisure_ticket_awarded'] == [{'user_id': 1, 'amount': 1}]
    # 同一玩家每日渠道只能领取一次；后续胜利不会重复给票或重复播动画。
    second = award()
    assert second['leisure_ticket_awarded'] == []


def test_bonus_tenth_game_and_title_twentieth_boundaries(accounts):
    # 2026-10-02 新口径：增幅×2 不再按总局数（旧前10局），而是「从未达 rare
    # 且前 20 个计分局」——本测试走 casual award（不计 rank_newbie_games），
    # 新人零计分局 → 恒 ×2；is_newcomer（称号口径）仍按 20 总局。
    for n in range(1,22):
        result=award(win=-1,day=n)
        assert result['awarded'][0]['amount']==90
        assert profile(1)['is_newcomer']==(n<20)
    assert profile(1)['title_remaining']==0


def test_win_streak_caps_and_draw_loss_reset(accounts):
    for n in range(12):
        result=award(day=n)
        assert result['awarded'][0]['streak_bonus']==min(n+1,10)*10
    award(win=-1,day=12)
    assert profile(1)['win_streak']==0
    assert award(day=13)['awarded'][0]['streak_bonus']==10
    award(win=1,day=14)
    assert profile(1)['win_streak']==0


def test_early_surrender_no_rewards_and_breaks_loser_streak(accounts):
    award()
    before=balances()
    result=award(win=1,early=True)
    assert result['awarded']==[]
    assert result['skipped']=='early_surrender'
    assert isinstance(result.get('leisure_ticket_awarded'), list)
    assert balances()==before
    assert profile(1)['win_streak']==0
    assert profile(2)['win_streak']==0


def test_phelren_ai_match_never_awards_or_mutates_win_streak(accounts):
    award()
    assert profile(1)['win_streak'] == 1
    before = balances()

    _, data = game()
    data.update({
        'ai_match': True,
        'match_kind': 'phelren',
        'valid_for_stats': False,
        'valid_for_ranking': False,
        'ranking_invalid_reason': 'phelren_ai_match',
    })
    result = economy.award_match(data.get('match_id') or 999999, data, award_time=data['ended_at'])

    assert result == {'awarded': [], 'xp_awarded': [], 'skipped': 'phelren_ai_match'}
    assert balances() == before
    assert profile(1)['win_streak'] == 1


@pytest.mark.parametrize('value,amount',[(60,164),(59,82),(40,82),(39,0)])
def test_reputation_applies_after_all_bonuses(accounts,value,amount):
    integrity.change_reputation(1,value-85,'test','set',now=NOW)
    assert award()['awarded'][0]['amount']==amount


def test_reconnect_retry_conflict_and_concurrent_settlement(accounts):
    mid,data=game(key='server-room:4:2')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:db.award_match_thorn_dew(mid,data,award_time=data['ended_at']),range(2)))
    assert sorted(bool(r.get('duplicate')) for r in results)==[False,True]
    assert balances()[:2]==[164,90]
    assert profile(1)['valid_games']==1
    duplicate_mid=db.save_match_summary(data)
    assert db.award_match_thorn_dew(duplicate_mid,data)['duplicate']
    assert db.award_match_thorn_dew(mid,{**data,'winner_user_ids':[2]})['skipped']=='settlement_conflict'
    assert profile(1)['win_streak']==1


def test_two_vs_two_counts_real_opponents_not_teammates(accounts):
    for n in range(8):
        # Same opponent, alternating our teammate and their teammate.
        result=award((1,2 if n%2 else 5,3,4 if n%2 else 6),win=-1)
        assert result['awarded'][0]['multiplier']==1
    assert award((1,7,3,8),win=-1)['awarded'][0]['multiplier']==.8


def test_confirmed_secondary_loses_newcomer_but_suspected_does_not(accounts):
    for uid in (1,2):
        integrity.record_identity_event(uid,'a'*64,'b'*64,now=NOW)
    assert profile(2)['reward_multiplier']==2
    for day in (1,2):
        for uid in (1,2):
            integrity.record_identity_event(uid,'a'*64,'b'*64,now=NOW+timedelta(days=day))
    assert profile(1)['reward_multiplier']==2
    assert profile(2)['linked_secondary']
    assert not profile(2)['is_newcomer']
    assert profile(2)['reward_multiplier']==1
    assert profile(2)['protected_ranked_remaining']==0
    assert award((1,2))['awarded'][0]['amount']==0


def test_first_three_ranked_losses_protected_and_preview_agrees(accounts):
    for n in range(4):
        preview=db.preview_gr_match_result('1v1',[1,2],viewer_user_id=2)
        assert (preview['viewer']['loss_delta']==0)==(n<3)
        mid,data=game(ranked=True,day=n)
        result=db.apply_gr_match_result(mid,data)
        assert (result['season_deltas']['2']==0)==(n<3)
        assert (result['total_deltas']['2']==0)==(n<3)
        assert (2 in result['newcomer_protected_user_ids'])==(n<3)
        db.apply_gr_match_result(mid,data)
        assert profile(2)['ranked_games']==n+1


def test_ranked_two_vs_two_protects_each_newcomer(accounts):
    mid,data=game((1,2,3,4),ranked=True)
    result=db.apply_gr_match_result(mid,data)
    assert result['newcomer_protected_user_ids']==[3,4]
    assert result['season_deltas']['3']==result['season_deltas']['4']==0


def test_legacy_ranked_games_do_not_reset_protection(accounts):
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET gr_season_id='S202608',total_ranked_games=25,games_played=30 WHERE id=2")
        conn.commit()
    db.ensure_current_gr_season([2])
    assert profile(2)['ranked_games']==25
    assert profile(2)['protected_ranked_remaining']==0
    assert not profile(2)['is_newcomer']


def test_preview_does_not_write_and_matches_actual_award(accounts):
    mid,data=game()
    before=balances()
    with db.get_db_connection() as conn:
        estimated=db._estimate_match_thorn_dew_awards_for_conn(conn,mid,data,award_time=data['ended_at'])
        assert conn.execute('SELECT COUNT(*) FROM pvp_reward_settlements').fetchone()[0]==0
    assert balances()==before
    assert db.award_match_thorn_dew(mid,data,award_time=data['ended_at'])==estimated


def test_failed_settlement_rolls_back_money_and_progress(accounts,monkeypatch):
    original=integrity.reward_amount_conn
    def fail_second(conn,uid,amount):
        if uid==2: raise RuntimeError('simulated failure')
        return original(conn,uid,amount)
    monkeypatch.setattr(integrity,'reward_amount_conn',fail_second)
    with pytest.raises(RuntimeError): award()
    assert balances()==[0]*8
    assert profile(1)['valid_games']==0
    with db.get_db_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM pvp_reward_settlements').fetchone()[0]==0


def test_old_currency_receipt_cannot_be_paid_again(accounts):
    mid,data=game()
    with db.get_db_connection() as conn:
        conn.execute("INSERT INTO user_currency_transactions(user_id,currency,free_delta,paid_delta,reason,source_type,source_id,balance_free_after,balance_paid_after,created_at) VALUES (1,'thorn_dew',45,0,'old','match_reward',?,45,0,?)",(f'match:{mid}:u:1:opp:old',integrity._iso(NOW)))
        conn.execute('UPDATE users SET thorn_dew_free=45 WHERE id=1')
        conn.commit()
    result=db.award_match_thorn_dew(mid,data)
    assert 1 not in [r['user_id'] for r in result['awarded']]
    assert balances()[0]==45


def test_legacy_match_dew_compensation_is_one_time(accounts):
    mid, _data = game(ids=(1, 2), day=-3)
    preview = db.compensate_legacy_match_thorn_dew(dry_run=True)
    assert preview['matches_counted'] == 1
    assert preview['players'] == 2
    assert preview['total_dew'] == 80

    confirmed = db.compensate_legacy_match_thorn_dew(dry_run=False)
    assert confirmed['players'] == 2
    assert confirmed['total_dew'] == 80
    assert balances()[:2] == [40, 40]

    again = db.compensate_legacy_match_thorn_dew(dry_run=False)
    assert again['players'] == 0
    assert again['already_compensated'] == 2
    assert balances()[:2] == [40, 40]


def test_legacy_match_dew_compensation_only_covers_valid_matches(accounts):
    game(ids=(1, 2), day=-3)
    game(ids=(3, 4), day=-3, valid_for_stats=False, ranking_invalid_reason='too_short')
    game(ids=(5, 6), day=-3, ai_match=True, match_kind='phelren')
    game(ids=(7, 8), day=-3, valid_for_ranking=False)

    preview = db.compensate_legacy_match_thorn_dew(dry_run=True)
    assert preview['matches_counted'] == 2
    assert preview['players'] == 4
    assert preview['total_dew'] == 160
    assert preview['skipped'] == {'not_valid': 1, 'phelren_ai_match': 1}

    confirmed = db.compensate_legacy_match_thorn_dew(dry_run=False)
    assert confirmed['players'] == 4
    assert confirmed['total_dew'] == 160
    assert balances()[:8] == [40, 40, 0, 0, 0, 0, 40, 40]


def test_guest_nickname_changes_use_one_repeat_bucket(accounts):
    for n in range(9):
        mid,data=game()
        data['player_ids']=[1,None]
        data['players']=['eco1',f'guest{n}']
        data['winner_user_ids']=[1]
        mid=db.save_match_summary(data)
        result=db.award_match_thorn_dew(mid,data,award_time=data['ended_at'])
        assert result['awarded'][0]['multiplier']==(1 if n<8 else .8)


def test_public_badge_has_no_private_newcomer_history(accounts):
    import app as gtn
    source={'nickname':'eco1','reputation_profile':integrity.get_reputation_profile(1)}
    fields=gtn.special_public_fields(source)
    assert fields['reputation_profile']['newcomer']=={'is_newcomer':True}
    serialized=json.dumps(fields)
    assert 'ranked_games' not in serialized
    assert 'linked_secondary' not in serialized


def test_system_newcomer_title_is_not_an_equipment_choice(accounts):
    payload,error=db.set_user_equipped_titles(1,[])
    assert error is None
    assert profile(1)['is_newcomer']
    _,error=db.set_user_equipped_titles(1,['system_newcomer'])
    assert error is not None
    assert profile(1)['is_newcomer']


def test_newcomer_requires_valid_games_below_20_and_highest_rank_below_rare(accounts):
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET games_played=19,rank_tier=9,rank_highest_tier=9 WHERE id=1")
        conn.commit()
    assert not profile(1)['is_newcomer']
    assert profile(1)['reward_multiplier']==1

    # 当前段位不是判定依据；低当前段位且历史最高未达 rare basic 时可保有新人资格。
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET rank_tier=1,rank_highest_tier=1,rank_newbie_games=19 WHERE id=1")
        conn.commit()
    assert profile(1)['is_newcomer']
    assert profile(1)['reward_multiplier']==2
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET games_played=20 WHERE id=1")
        conn.commit()
    assert not profile(1)['is_newcomer']
    # 增幅仍按原 rank_newbie_games 口径，不随新人标识的场次口径改变。
    assert profile(1)['reward_multiplier']==2
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET rank_newbie_games=20 WHERE id=1")
        conn.commit()
    assert profile(1)['reward_multiplier']==1


def _rank_row(uid):
    with db.get_db_connection() as conn:
        return dict(conn.execute('''SELECT rank_tier,rank_points,rank_streak,rank_newbie_games,
            rank_shield_armed,rank_double_armed FROM users WHERE id=?''',(uid,)).fetchone())


def test_non_newcomer_rank_unchanged_against_newcomer_but_gr_still_settles(accounts):
    with db.get_db_connection() as conn:
        conn.execute('''UPDATE users SET rank_tier=9,rank_highest_tier=9,rank_points=10,
            rank_streak=5,total_ranked_games=20,rank_double_armed=1 WHERE id=1''')
        conn.execute("UPDATE users SET total_ranked_games=3 WHERE id=2")
        conn.commit()
    preview=db.preview_gr_match_result('1v1',[1,2],viewer_user_id=1)
    assert preview['non_newcomer_protected_user_ids']==[1]
    mid,data=game(ranked=True,win=1)
    result=db.apply_gr_match_result(mid,data)
    assert result['applied']
    assert result['non_newcomer_protected_user_ids']==[1]
    assert result['rank']['after']['1']['delta']==0
    assert result['rank']['after']['1']['points']==10
    assert result['rank']['after']['1']['tier_index']==9
    assert result['rank']['after']['1']['streak']==5
    assert result['rank']['deltas']['1']==0
    assert result['rank']['after']['2']['delta']>0
    assert result['rank']['after']['2']['streak']==1
    assert result['season_deltas']['1']!=0
    assert result['total_deltas']['1']!=0
    assert _rank_row(1)=={'rank_tier':9,'rank_points':10,'rank_streak':5,'rank_newbie_games':1,
                           'rank_shield_armed':0,'rank_double_armed':0}
    assert _rank_row(2)['rank_newbie_games']==1


def test_non_newcomer_versus_non_newcomer_rank_still_changes(accounts):
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET rank_tier=9,rank_highest_tier=9,rank_points=10,games_played=20 WHERE id IN (1,2)")
        conn.commit()
    mid,data=game(ranked=True)
    result=db.apply_gr_match_result(mid,data)
    assert result['non_newcomer_protected_user_ids']==[]
    assert result['rank']['deltas']['1']>0
    assert result['rank']['deltas']['2']<0


def test_two_vs_two_protects_only_non_newcomers_facing_newcomer(accounts):
    # 实际分组为 [1,2] 对 [3,4]：只有新人3号的对方非新人1、2号受保护。
    with db.get_db_connection() as conn:
        conn.execute("UPDATE users SET rank_tier=9,rank_highest_tier=9,rank_points=10,rank_streak=2 WHERE id IN (1,2)")
        # 4号当前已掉到低段，但历史最高达到过 rare basic，仍是新人3号的非新人队友。
        conn.execute("UPDATE users SET rank_tier=1,rank_highest_tier=9,rank_points=10,rank_streak=2 WHERE id=4")
        conn.commit()
    mid,data=game((1,2,3,4),ranked=True,win=1)
    result=db.apply_gr_match_result(mid,data)
    assert result['non_newcomer_protected_user_ids']==[1,2]
    for uid in (1,2):
        assert result['rank']['deltas'][str(uid)]==0
        assert _rank_row(uid)['rank_tier']==9
        assert _rank_row(uid)['rank_points']==10
        assert _rank_row(uid)['rank_streak']==2
    assert 3 not in result['non_newcomer_protected_user_ids']
    assert 4 not in result['non_newcomer_protected_user_ids']
    assert result['rank']['deltas']['3']>0
    assert result['rank']['deltas']['4']>0
    assert db.preview_gr_match_result('2v2',[1,2,3,4])['non_newcomer_protected_user_ids']==[1,2]


def test_frontend_shows_newcomer_and_current_economy_rules():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/'static/js/game.js').read_text(encoding='utf-8')
    assert "profile?.newcomer?.is_newcomer === true" in source
    assert '未达到 rare basic 才显示新人标识' in source
    assert '前20个天梯计分局' in source
    assert 'gr.non_newcomer_protected_user_ids' in source
    assert '与新人对战：非新人段位分不变' in source
    assert '胜利100，失败或平局60' in source


def test_rating_rebuild_keeps_original_newcomer_protection(accounts):
    mid,data=game(ranked=True)
    result=db.apply_gr_match_result(mid,data)
    assert result['season_deltas']['2']==0
    for _ in range(2):
        db.rebuild_gr_from_matches(dry_run=False)
        with db.get_db_connection() as conn:
            stored=json.loads(conn.execute('SELECT summary_json FROM matches WHERE id=?',(mid,)).fetchone()[0])
            assert stored['gr_result']['newcomer_protected_user_ids']==[2]
            assert stored['gr_result']['season_deltas']['2']==0


def test_rating_rebuild_orders_history_and_defers_wal_append(accounts, monkeypatch):
    late, _ = game(ranked=True, day=2, key='late')
    early, _ = game(ranked=True, day=1, key='early')
    tied, _ = game(ranked=True, day=1, key='tied')
    fillers = [game(day=1, key=f'casual-{index}')[0] for index in range(256)]
    with db.get_db_connection() as conn:
        assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        conn.execute('UPDATE matches SET ended_at = NULL WHERE id = ?', (early,))
        conn.commit()

    prepare = db._gr_prepare_match_summary
    seen = []
    appended = []

    def append_during_scan(conn, row, user_ids, username_keys):
        if not seen:
            match_id, _ = game(ranked=True, day=1, key='appended')
            appended.append(match_id)
            with db.get_db_connection() as writer:
                writer.execute("UPDATE matches SET result = 'disconnect' WHERE id = ?", (late,))
                writer.commit()
        seen.append(row['id'])
        return prepare(conn, row, user_ids, username_keys)

    with monkeypatch.context() as context:
        context.setattr(db, '_gr_prepare_match_summary', append_during_scan)
        first = db.rebuild_gr_from_matches(dry_run=False)

    def ordered_results():
        with db.get_db_connection() as conn:
            return [tuple(row) for row in conn.execute(
                'SELECT match_id, repeat_count FROM gr_match_results ORDER BY id',
            )]

    assert first['counted_matches'] == 3 and first['matches'] == len(fillers) + 3
    assert seen == [early, tied, *fillers, late]
    assert ordered_results() == [(early, 0), (tied, 1), (late, 0)]
    appended_id, = appended
    second = db.rebuild_gr_from_matches(dry_run=False)
    assert second['counted_matches'] == 3 and second['matches'] == len(fillers) + 4
    assert ordered_results() == [(early, 0), (tied, 1), (appended_id, 2)]


def test_rating_rebuild_preview_preserves_changes_without_retaining_match_results(accounts, monkeypatch):
    game(ranked=True, key='preview-win')
    game(ranked=True, win=-1, key='preview-draw')
    simulate = db._simulate_gr_from_matches
    result_counts = []

    with db.get_db_connection() as conn:
        assert len(simulate(conn)['match_results']) == 2

    def observe(conn, *, collect_match_results=True, store_match_result=None):
        result = simulate(conn, collect_match_results=collect_match_results, store_match_result=store_match_result)
        result_counts.append((collect_match_results, store_match_result is not None, len(result['match_results'])))
        return result

    monkeypatch.setattr(db, '_simulate_gr_from_matches', observe)
    preview = db.rebuild_gr_from_matches()
    assert 'ratings' not in preview and 'match_results' not in preview
    with db.get_db_connection() as conn:
        assert conn.execute('SELECT count(*) FROM gr_match_results').fetchone()[0] == 0

    assert db.rebuild_gr_from_matches(dry_run=False) == preview
    assert preview['counted_matches'] == 2
    assert result_counts == [(False, False, 0), (False, True, 0)]
    with db.get_db_connection() as conn:
        assert conn.execute('SELECT count(*) FROM gr_match_results').fetchone()[0] == 2


def test_rating_writeback_rolls_back_if_decoding_a_later_receipt_fails(accounts, monkeypatch):
    game(ranked=True, key='rebuild-first')
    game(ranked=True, win=-1, key='rebuild-second')
    db.rebuild_gr_from_matches(dry_run=False)

    def stored_rows():
        queries = (
            'SELECT id, season_gr, total_gr, total_ranked_games FROM users ORDER BY id',
            'SELECT id, summary_json FROM matches ORDER BY id',
            'SELECT * FROM gr_match_results ORDER BY id',
            'SELECT * FROM gr_daily_snapshots ORDER BY user_id, snapshot_date',
            'SELECT name, seq FROM sqlite_sequence ORDER BY name',
        )
        with db.get_db_connection() as conn:
            return [[tuple(row) for row in conn.execute(sql)] for sql in queries]

    before = stored_rows()
    codec = db._rank_gr_storage.marshal
    decoded = 0

    def fail_second(blob):
        nonlocal decoded
        decoded += 1
        if decoded == 2:
            raise ValueError('receipt interrupted')
        return codec.loads(blob)

    with monkeypatch.context() as context:
        context.setattr(db._rank_gr_storage, 'marshal', SimpleNamespace(dumps=codec.dumps, loads=fail_second))
        with pytest.raises(ValueError, match='receipt interrupted'):
            db.rebuild_gr_from_matches(dry_run=False)

    assert decoded == 2
    assert stored_rows() == before
    assert db.rebuild_gr_from_matches(dry_run=False)['counted_matches'] == 2


def _latest_reason(uid):
    with db.get_db_connection() as conn:
        return conn.execute("SELECT reason,free_delta FROM user_currency_transactions"
                            " WHERE user_id=? AND source_type='match_reward'"
                            " ORDER BY id DESC LIMIT 1",(uid,)).fetchone()


def test_zero_reward_reasons_say_why(accounts):
    """反馈 GB-194：0 奖励的明细要写明原因，不能再只打印奖励公式。"""
    award(win=1,early=True)
    reason,delta=_latest_reason(1)
    assert delta==0
    assert '对局过早结束' in reason

    award(ids=(3,4),win=0)  # 先给 3/4 各一局正常奖励，作为对照
    with db.get_db_connection() as conn:
        stamp=integrity._iso(NOW)
        conn.execute("INSERT INTO account_link_decisions(user_id_low,user_id_high,state,risk_score,"
                     "categories_json,reasons_json,input_fingerprint,recompute_id,rule_version,created_at,updated_at)"
                     " VALUES (3,4,'confirmed',100,'[]','[]','test','test','test',?,?)",(stamp,stamp))
        conn.commit()
    result=award(ids=(3,4),win=0)
    assert result['awarded'][0]['amount']==0
    reason,delta=_latest_reason(3)
    assert delta==0
    assert '关联账号' in reason
    assert '基础' not in reason
