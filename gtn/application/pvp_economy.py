"""Authoritative newcomer entitlements and atomic PvP reward settlement."""

import hashlib
import json
import math
import re
from datetime import datetime, timezone

import db
from . import account_integrity as integrity


def _account(conn, uid):
    row = integrity._user(conn, uid)
    progress = conn.execute('SELECT * FROM pvp_economy_accounts WHERE user_id=?',(uid,)).fetchone()
    valid = max(int(row['games_played'] or 0), int(progress['valid_games'] if progress else 0))
    ranked = int(row['total_ranked_games'] or 0)
    return row, valid, ranked, int(progress['win_streak'] if progress else 0)


def profile_conn(conn, uid):
    uid = integrity._id(uid)
    row, valid, ranked, streak = _account(conn,uid)
    group = integrity._group(conn,uid)
    primary = True
    if group:
        members = [_account(conn,member) for member in integrity._members(conn,group['id'])]
        if members:
            primary = uid == min(members,key=lambda entry:(str(entry[0]['created_at']),int(entry[0]['id'])))[0]['id']
            # One person's allowance is not multiplied by account count. Games
            # already played on any confirmed account consume the shared quota.
            valid = sum(entry[1] for entry in members)
            ranked = sum(entry[2] for entry in members)
    # 标识与增幅是两项独立权益：标识看有效 PvP 场次，增幅只看前 20 个天梯计分局。
    # 两者都要求在历史最高段位（不是当前段位）上从未达到 rare basic。
    from gtn.rules import rank_system as _rank
    _rare_start = _rank.MAJOR_TIERS.index('rare') * len(_rank.SUB_TIERS) + 1
    newcomer_boost = (
        primary
        and int(row['rank_highest_tier'] or 1) < _rare_start
        and int(row['rank_newbie_games'] or 0) < 20
    )
    is_newcomer = (
        primary
        and valid < 20
        and int(row['rank_highest_tier'] or 1) < _rare_start
    )
    return {'is_newcomer':is_newcomer,'valid_games':valid,'ranked_games':ranked,
            'reward_multiplier':2 if newcomer_boost else 1,
            'protected_ranked_remaining':max(0,3-ranked) if primary else 0,
            'title_remaining':max(0,20-valid) if primary else 0,'win_streak':streak,
            'linked_secondary':not primary}


def protected_loss_conn(conn, uid):
    return profile_conn(conn,uid)['protected_ranked_remaining']>0


def _canonical_peer(conn, uid):
    if uid is None:
        return ('guest',0)  # Changing an unregistered nickname never resets repeat decay.
    group=integrity._group(conn,uid)
    return ('group',group['id']) if group else ('user',uid)


def _counts(conn,uid,opponents,start,end):
    group=integrity._group(conn,uid)
    members=integrity._members(conn,group['id']) if group else [uid]
    placeholders=','.join('?' for _ in members)
    # Group membership stays fixed for the settlement transaction.
    peers = {}

    def peer(other):
        if type(other) is not int:
            return _canonical_peer(conn, other)
        if other not in peers:
            peers[other] = _canonical_peer(conn, other)
        return peers[other]

    rows=conn.execute(f'''SELECT opponent_ids_json FROM pvp_reward_participants
        WHERE user_id IN ({placeholders}) AND played_at>=? AND played_at<?''',(*members,start,end)).fetchall()
    peer_keys={peer(other) for other in opponents}
    repeats={key:0 for key in peer_keys}
    for row in rows:
        seen={peer(other) for other in json.loads(row['opponent_ids_json'])}
        for key in seen & peer_keys:
            repeats[key]+=1
    legacy=conn.execute(f'''SELECT user_id,source_id FROM user_currency_transactions
        WHERE user_id IN ({placeholders}) AND source_type='match_reward'
        AND source_id NOT LIKE '%:pvp-v1' AND created_at>=? AND created_at<?''',(*members,start,end)).fetchall()
    for receipt in legacy:
        match=re.match(r'match:([0-9]+):u:',receipt['source_id'] or '')
        if not match: continue
        stored=conn.execute('SELECT summary_json FROM matches WHERE id=?',(int(match.group(1)),)).fetchone()
        if not stored: continue
        summary=json.loads(stored['summary_json'] or '{}')
        ids=summary.get('player_ids') or []
        if receipt['user_id'] not in ids: continue
        teams=summary.get('teams') or ([[0,1],[2,3]] if len(ids)==4 else [[0],[1]])
        own=next((side for side,t in enumerate(teams) if ids.index(receipt['user_id']) in t),None)
        if own is None: continue
        seen={peer(ids[index]) for index in teams[1-own] if 0<=index<len(ids)}
        for key in seen & peer_keys: repeats[key]+=1
    return len(rows)+len(legacy),max(repeats.values(),default=0)


def _settlement_input(match_id,summary):
    mid=integrity._id(match_id)
    data=dict(summary or {})
    relevant={key:data.get(key) for key in ('mode','match_type','match_mode','player_ids','teams',
        'winner_user_ids','winner_index','result','valid_for_stats','valid_for_ranking',
        'ended_by_surrender','duration_seconds','started_at','ended_at','rounds')}
    fingerprint=hashlib.sha256(integrity._json(relevant).encode()).hexdigest()
    key=str(data.get('match_key') or f'match:{mid}')
    return mid,data,key,fingerprint


def _award_xp_for_special_match(conn,match_id,data,award_time=None):
    """特殊模式/不计分对局仍发通行证经验（Phelren AI 对局除外）。

    2026-11-12 需求：任何非 AI 的休闲对局都要给经验，包括开了特殊模式的。
    """
    if bool(data.get('ai_match')) or str(data.get('match_kind') or '').lower()=='phelren':
        return []
    ids=list(data.get('player_ids') or [])
    registered=[uid for uid in ids if isinstance(uid,int) and uid>0]
    if not registered:
        return []
    winners=set(uid for uid in (data.get('winner_user_ids') or []) if isinstance(uid,int))
    winner_index=data.get('winner_index')
    teams=data.get('teams') or []
    when=db._parse_utc_datetime(award_time) if award_time else datetime.now(timezone.utc)
    awards=[]
    for uid in registered:
        won=uid in winners
        if not won and not winners and isinstance(winner_index,int) and isinstance(teams,list) and len(teams)>winner_index:
            try:
                side_team=teams[winner_index]
                won=any(ids[index]==uid for index in side_team if isinstance(index,int) and 0<=index<len(ids))
            except Exception:
                won=False
        try:
            from . import battle_pass as _bp
            result=_bp.grant_match_xp(
                conn,uid,match_id=match_id,
                seconds=data.get('duration_seconds') or 0,
                rounds=data.get('rounds') or 0,
                won=won,
                now=when.timestamp(),
            )
            if result.get('applied'):
                awards.append({'user_id':uid,'xp':result['xp'],'level':result['level_after'],
                               'base_xp':result.get('base_xp')})
        except Exception:
            pass
    return awards


def settle_conn(conn,match_id,summary,award_time=None):
    """Caller owns an IMMEDIATE transaction; all money/progress commits together."""
    data=dict(summary or {})
    if data.get('result') not in ('win','draw'):
        return {'awarded':[],'xp_awarded':[],'skipped':'result'}
    if bool(data.get('ai_match')) or str(data.get('match_kind') or '').lower() == 'phelren':
        return {'awarded':[],'xp_awarded':[],'skipped':'phelren_ai_match'}
    if not data.get('valid_for_stats',data.get('valid_for_ranking',True)):
        # 不计分/特殊模式对局：荆露不发，但通行证经验照发（需求 2026-11-12）。
        xp_awards=_award_xp_for_special_match(conn,match_id,data,award_time)
        return {'awarded':[],'xp_awarded':xp_awards,'skipped':data.get('ranking_invalid_reason') or 'not_valid'}
    early=bool(data.get('ended_by_surrender')) and int(data.get('duration_seconds') or 0)<60
    if early and not data.get('player_ids'):
        return {'awarded':[],'xp_awarded':[],'skipped':'early_surrender'}
    mid,data,key,fingerprint=_settlement_input(match_id,data)
    prior=conn.execute('SELECT * FROM pvp_reward_settlements WHERE settlement_key=? OR match_id=?',(key,mid)).fetchone()
    if prior:
        if prior['request_fingerprint']!=fingerprint:
            return {'awarded':[],'skipped':'settlement_conflict'}
        return {**json.loads(prior['result_json']),'duplicate':True}
    mode=str(data.get('mode') or '')
    if mode not in db.THORN_DEW_MODE_REWARDS:
        return {'awarded':[],'skipped':'unsupported_mode'}
    ids=data.get('player_ids') or []
    required=4 if mode=='2v2' else 2
    if len(ids)!=required or any(uid is not None and (type(uid) is not int or uid<=0) for uid in ids):
        return {'awarded':[],'skipped':'invalid_participants'}
    registered=[uid for uid in ids if uid is not None]
    if len(set(registered))!=len(registered):
        return {'awarded':[],'skipped':'duplicate_player'}
    if not registered:
        return {'awarded':[],'skipped':'no_registered'}
    stored=conn.execute('SELECT player_ids_json FROM matches WHERE id=?',(mid,)).fetchone()
    if not stored or json.loads(stored['player_ids_json'] or '[]')!=ids:
        return {'awarded':[],'skipped':'match_mismatch'}
    teams=data.get('teams') or ([[0,1],[2,3]] if required==4 else [[0],[1]])
    if (not isinstance(teams,list) or len(teams)!=2 or any(not isinstance(t,list) or len(t)!=required//2 for t in teams)
            or any(type(index) is not int for t in teams for index in t)
            or sorted(index for t in teams for index in t)!=list(range(required))):
        return {'awarded':[],'skipped':'invalid_teams'}
    is_draw=data['result']=='draw'
    winners=data.get('winner_user_ids') or []
    match_type=str(data.get('match_type') or data.get('match_mode') or '').lower()
    casual = match_type == 'casual' or match_type.startswith('casual_')
    if any(type(uid) is not int or uid not in registered for uid in winners):
        return {'awarded':[],'skipped':'unknown_winner'}
    winner_side=data.get('winner_index')
    if winners:
        sides=[i for i,t in enumerate(teams) if set(winners).issubset({ids[index] for index in t})]
        if len(sides)!=1:
            return {'awarded':[],'skipped':'unknown_winner'}
        winner_side=sides[0]
    if not is_draw and (type(winner_side) is not int or winner_side not in (0,1)):
        return {'awarded':[],'skipped':'unknown_winner'}
    when=db._parse_utc_datetime(award_time) if award_time else datetime.now(timezone.utc)
    now=db.utc_iso(when)
    start,end=db._thorn_dew_day_bounds_utc(db._thorn_dew_date(when))
    awards=[]
    xp_awards=[]
    conn.execute('INSERT INTO pvp_reward_settlements VALUES (?,?,?,?,?)',(key,mid,fingerprint,'{}',now))
    for uid in registered:
        user,valid,_,streak=_account(conn,uid)
        own=next(i for i,t in enumerate(teams) if any(ids[index]==uid for index in t))
        opponents=[ids[index] for index in teams[1-own]]
        outcome='draw' if is_draw else 'win' if own==winner_side else 'loss'
        next_streak=0 if outcome!='win' else streak if early else min(streak+1,10)
        profile=profile_conn(conn,uid)
        daily_count,same_count=_counts(conn,uid,opponents,start,end)
        multiplier=min(db._thorn_dew_daily_multiplier(daily_count),db._thorn_dew_same_opponent_multiplier(same_count))
        base=100 if outcome=='win' else 60
        if mode not in ('1v1','2v2'):
            base=db.THORN_DEW_MODE_REWARDS[mode]+(db.THORN_DEW_WIN_BONUS if outcome=='win' else 0)
        streak_bonus=10*next_streak if outcome=='win' and not early else 0
        casual_amount=math.floor((base+streak_bonus)*(0.75 if casual else 1))
        amount=math.floor(casual_amount*profile['reward_multiplier']*multiplier)
        amount=integrity.reward_amount_conn(conn,uid,amount)
        # 荆露获取全局倍率（控制台调控）
        amount=db.scale_dew_gain_conn(conn,amount)
        # 通行证 · 黄金之路：荆露收益 ×1.5（0 奖励仍为 0，不产生「凭空到账」）
        if amount>0:
            try:
                from . import battle_pass as _bp
                amount=_bp.apply_golden_dew(conn,uid,amount)
            except Exception:
                pass
        allowed=integrity.match_reward_allowed_conn(conn,uid,registered,int(data.get('duration_seconds') or 0),same_count)
        if early or not allowed:
            amount=0
            if outcome=='win': next_streak=streak
        # Preserve pre-P7 currency receipts: rollout must not issue an old match
        # again simply because its new settlement record does not exist yet.
        old_receipt=conn.execute("SELECT 1 FROM user_currency_transactions WHERE user_id=? AND source_type='match_reward' AND source_id LIKE ?",(uid,f'match:{mid}:u:{uid}:%')).fetchone()
        if old_receipt:
            continue
        conn.execute('''INSERT INTO pvp_economy_accounts VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE
            SET valid_games=excluded.valid_games,win_streak=excluded.win_streak''',(uid,valid+1,next_streak,now))
        free=int(user['thorn_dew_free'] or 0)+amount
        paid=int(user['thorn_dew_paid'] or 0)
        reward_note='娱乐×0.75 ' if casual else ''
        if early or not allowed:
            # 0 奖励必须把原因写明白（反馈 GB-194）：此前仍打印基础/连胜公式，
            # 玩家看到「赢了 0 荆露 + 一串乘数」完全不知道为什么。
            block_note='对局过早结束，无奖励' if early else '对手被判定为关联账号，对局不计奖励'
            reason=f'有效对局奖励 {mode} {outcome}；{block_note}'
        else:
            reason=(
                f'有效对局奖励 {mode} {outcome}；{reward_note}'
                f'基础{base} 连胜+{streak_bonus} 新人×{profile["reward_multiplier"]} 衰减×{multiplier:g}'
            )
        source=f'match:{mid}:u:{uid}:pvp-v1'
        conn.execute('UPDATE users SET thorn_dew_free=? WHERE id=?',(free,uid))
        conn.execute('''INSERT INTO user_currency_transactions
            (user_id,currency,free_delta,paid_delta,reason,source_type,source_id,balance_free_after,balance_paid_after,admin_username,created_at)
            VALUES (?,'thorn_dew',?,0,?,'match_reward',?,?,?,'',?)''',(uid,amount,reason,source,free,paid,now))
        conn.execute('INSERT INTO pvp_reward_participants VALUES (?,?,?,?,?,?)',(key,uid,integrity._json(opponents),amount,outcome,now))
        # 通行证经验（2026-11-11）：Min{40, ceil(秒/10), 回合*5}，胜利 ×1.5；
        # 黄金之路再 ×1.5。对局是否计奖励不影响经验（早退局由回合数天然压到 0）。
        # 与 Phelren 的 AI 对战不给经验（结算入口已按 ai_match 跳过，这里再兜一层）。
        if not data.get('ai_match') and str(data.get('match_kind') or '').lower() != 'phelren':
            try:
                from . import battle_pass as _bp
                xp_result=_bp.grant_match_xp(
                    conn,uid,match_id=mid,
                    seconds=data.get('duration_seconds') or 0,
                    rounds=data.get('rounds') or 0,
                    won=(outcome=='win'),
                    now=when.timestamp(),
                )
                if xp_result.get('applied'):
                    xp_awards.append({'user_id':uid,'xp':xp_result['xp'],'level':xp_result['level_after'],
                                      'base_xp':xp_result.get('base_xp')})
            except Exception:
                pass
        if not early:
            awards.append({'user_id':uid,'amount':amount,'multiplier':multiplier,'reason':reason,
                           'base':base,'streak_bonus':streak_bonus,'newcomer_multiplier':profile['reward_multiplier']})
    # 休闲花园门票（设计 2026-09-26）：天梯胜场渠道——本局赢家各领 1 张/天（上限见
    # leisure_ticket），前提是本局无人被扣信誉分（reputation_ledger 关联本局）。
    ticket_awards = []
    try:
        if winners and not is_draw:
            penalty_rows = conn.execute(
                "SELECT 1 FROM reputation_ledger WHERE match_id=? LIMIT 1", (mid,),
            ).fetchone()
            if not penalty_rows:
                from gtn.minigames import leisure_ticket as _lt
                for uid in winners:
                    ticket_granted, _ = _lt.claim_daily_channel_ticket(conn, uid, _lt.CHANNEL_LADDER)
                    if ticket_granted:
                        ticket_awards.append({'user_id': uid, 'amount': 1})
    except Exception:
        pass
    result={
        'awarded': awards,
        'xp_awarded': xp_awards,
        'leisure_ticket_awarded': ticket_awards,
        'skipped': 'early_surrender' if early else None,
    }
    conn.execute('UPDATE pvp_reward_settlements SET result_json=? WHERE settlement_key=?',(integrity._json(result),key))
    return result


def award_match(match_id,summary,award_time=None):
    with integrity._transaction() as conn:
        return settle_conn(conn,match_id,summary,award_time)
