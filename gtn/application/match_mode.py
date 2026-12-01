"""Canonical PvP modes and pure match identity projections."""

PVP_MODES = ('1v1', '2v2')
DUEL_INVITE_MODES = ('1v1',)
PVP_MATCH_MODES = (
    'casual_1v1',
    'casual_2v2',
    'ranked_1v1',
    'ranked_2v2',
)
RANKED_MATCH_MODES = ('ranked_1v1', 'ranked_2v2')
# 设计 2026-09-30：模组随机抽选（候选+双方禁用）挂到天梯；娱乐改为双方
# 各自模组设置直开（自选，与旧天梯口径一致）。历史名 CASUAL_MOD_DRAW 已改。
MOD_DRAW_MATCH_MODES = ('ranked_1v1', 'ranked_2v2')


def parse_pvp_match_mode(value: object) -> str | None:
    """Accept only playable modes, including the short forms of casual games."""
    raw = str(value or '').strip().lower().replace('-', '_')
    canonical = f'casual_{raw}' if raw in PVP_MODES else raw
    return canonical if canonical in PVP_MATCH_MODES else None


def normalize_pvp_match_mode(value, default='casual_1v1'):
    """Resolve a saved lobby preference to a playable mode."""
    return parse_pvp_match_mode(value) or parse_pvp_match_mode(default) or 'casual_1v1'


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
