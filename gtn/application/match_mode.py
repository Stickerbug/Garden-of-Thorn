"""Canonical PvP modes and pure match identity projections."""

PVP_MODES = ('1v1', '2v2', 'urf', 'random_deck')
DUEL_INVITE_MODES = ('1v1', 'urf', 'random_deck')
PVP_MATCH_MODES = (
    'casual_1v1',
    'casual_2v2',
    'ranked_1v1',
    'ranked_2v2',
    'casual_urf',
    'casual_random_deck',
)
RANKED_MATCH_MODES = ('ranked_1v1', 'ranked_2v2')
# 设计 2026-09-30：模组随机抽选（候选+双方禁用）挂到天梯；娱乐改为双方
# 各自模组设置直开（自选，与旧天梯口径一致）。历史名 CASUAL_MOD_DRAW 已改。
MOD_DRAW_MATCH_MODES = ('ranked_1v1', 'ranked_2v2')


def normalize_pvp_match_mode(value, default='casual_1v1'):
    """Return the canonical matchmaking mode while preserving legacy clients.

    ``mode`` remains the engine topology (1v1/2v2/urf/random_deck).  Ranked
    intent is carried separately so an old client can never become ranked by
    accident.
    """
    raw = str(value or '').strip().lower().replace('-', '_')
    aliases = {
        '1v1': 'casual_1v1',
        '2v2': 'casual_2v2',
        'urf': 'casual_urf',
        'random': 'casual_random_deck',
        'randomdeck': 'casual_random_deck',
        'random_deck': 'casual_random_deck',
    }
    canonical = aliases.get(raw, raw)
    if canonical in PVP_MATCH_MODES:
        return canonical
    fallback = str(default or 'casual_1v1').strip().lower().replace('-', '_')
    return aliases.get(fallback, fallback) if aliases.get(fallback, fallback) in PVP_MATCH_MODES else 'casual_1v1'


def pvp_match_mode_parts(value):
    match_mode = normalize_pvp_match_mode(value)
    if match_mode.startswith('ranked_'):
        return match_mode.removeprefix('ranked_'), 'ranked', match_mode
    return match_mode.removeprefix('casual_'), 'casual', match_mode


def player_match_mode(player):
    player = player or {}
    explicit = player.get('match_mode')
    if explicit:
        return normalize_pvp_match_mode(explicit)
    engine_mode = str(player.get('mode') or '1v1')
    match_type = str(player.get('match_type') or 'casual').strip().lower()
    prefix = 'ranked' if match_type == 'ranked' and engine_mode in ('1v1', '2v2') else 'casual'
    return normalize_pvp_match_mode(f'{prefix}_{engine_mode}')


def room_match_type(room):
    return 'ranked' if str(getattr(room, 'match_type', 'casual')).lower() == 'ranked' else 'casual'


def room_match_mode(room):
    explicit = getattr(room, 'match_mode', None)
    if explicit:
        return normalize_pvp_match_mode(explicit)
    prefix = 'ranked' if room_match_type(room) == 'ranked' else 'casual'
    return normalize_pvp_match_mode(f'{prefix}_{getattr(room, "mode", "1v1")}')


def room_match_payload(room):
    return {
        'match_type': room_match_type(room),
        'match_mode': room_match_mode(room),
        'ranked': room_match_type(room) == 'ranked',
    }


def room_special_modes(room) -> list[str]:
    return [mode for mode in ('reality', 'fancy', 'ordered') if bool(getattr(room, f'{mode}_mode', False))]


def room_match_key(room):
    return f"{room.room_id}:{getattr(room, 'match_seq', 1)}:{int(getattr(room, 'created_at', 0) * 1000)}"
