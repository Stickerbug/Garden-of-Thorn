"""Long-term reward status projection for the account progression routes.

The host route keeps its error mapping in the transport layer; this module is a
pure assembly of the incremental cursors, ticket balance, card-skin inventory,
pass-XP walk and the derived inventory lists. Every live dependency arrives
through RewardStatusPorts so the payload stays comparable with the original
handler without importing Flask.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


_UserId = int | str
_JsonPayload = dict[str, object]


@dataclass(frozen=True)
class RewardStatusPorts:
    """Resolve each live host dependency only at its original use site."""

    get_thorn_dew_reward_updates: Callable[..., _JsonPayload]
    get_db_connection: Callable[[], Any]
    get_ticket_balance: Callable[[Any, _UserId], int]
    get_card_skin_payload: Callable[[Any, _UserId], _JsonPayload]
    get_xp_reward_updates: Callable[[Any, _UserId, int | None], _JsonPayload]
    get_user_title_center: Callable[[_UserId | None], _JsonPayload | None]
    load_mod_unlock_state: Callable[[_UserId | None], _JsonPayload | None]
    get_story_progress: Callable[[_UserId | None], _JsonPayload | None]
    story_characters: Callable[[], Mapping[str, Mapping[str, Any]]]
    rank_cards_payload: Callable[[_UserId | None], _JsonPayload | None]


def build_reward_status_payload(
    ports: RewardStatusPorts,
    user: Mapping[str, object],
    *,
    after_id: int | None,
    xp_after_id: int | None,
) -> _JsonPayload:
    """Assemble the /api/rewards/status payload for an authenticated account."""
    user_id = user['id']
    updates = ports.get_thorn_dew_reward_updates(user_id, after_id)
    golden_updates = ports.get_thorn_dew_reward_updates(
        user_id, after_id, currency='golden_dew',
    )
    with ports.get_db_connection() as conn:
        ticket_balance = ports.get_ticket_balance(conn, user_id)
        owned_skins = ports.get_card_skin_payload(conn, user_id).get('items') or []
        xp_updates = ports.get_xp_reward_updates(conn, user_id, xp_after_id)
    title_items = (ports.get_user_title_center(user_id) or {}).get('items') or []
    unlocked_mods = (ports.load_mod_unlock_state(user_id) or {}).get('unlocked_official') or []
    progress_characters = (ports.get_story_progress(user_id) or {}).get('characters') or {}
    story_characters = ports.story_characters()
    inventory = {
        'titles': [
            {
                'id': str(item.get('id') or item.get('title_id') or ''),
                'name': str(item.get('name') or item.get('name_cn') or item.get('name_en') or ''),
            }
            for item in title_items
            if isinstance(item, dict) and (item.get('id') or item.get('title_id'))
        ],
        'skins': [
            {
                'id': str(item.get('skin_id') or ''),
                'name': str(item.get('name') or item.get('skin_id') or ''),
                'image_url': str(item.get('front_url') or ''),
            }
            for item in owned_skins
            if isinstance(item, dict) and item.get('owned') and item.get('skin_id')
        ],
        'mods': [
            {'id': str(filename), 'name': str(filename)}
            for filename in unlocked_mods
            if str(filename or '').strip()
        ],
        'characters': [
            {
                'id': str(character_id),
                'name': str(
                    (story_characters.get(character_id) or {}).get('name', {}).get('zh')
                    or character_id
                ),
            }
            for character_id, info in progress_characters.items()
            if isinstance(info, dict) and info.get('unlocked')
        ],
    }
    return {
        'success': True,
        'user_id': int(user_id),
        'dew_cursor': max(int(updates.get('cursor') or 0), int(golden_updates.get('cursor') or 0)),
        'dew_rewards': updates.get('items') or [],
        'golden_dew_rewards': golden_updates.get('items') or [],
        'xp_cursor': int((xp_updates or {}).get('cursor') or 0),
        'xp_rewards': (xp_updates or {}).get('items') or [],
        'leisure_tickets': int(ticket_balance),
        'rank_cards': ports.rank_cards_payload(user_id),
        'inventory': inventory,
    }
