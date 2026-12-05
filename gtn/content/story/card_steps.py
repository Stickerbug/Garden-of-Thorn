"""Authoring helpers for repeated card effect definitions."""


def discard_choice(count: int, *, exact: bool = False) -> dict:
    return {
        'type': 'move_cards', 'from_zone': 'hand', 'zone': 'discard_pile',
        'active_discard': True, 'save': 'discarded',
        'selection': {'count': count, 'exact': exact, 'take_all_if_few': exact},
    }


def draw_and_discard(draw: int, discard: int) -> dict:
    return {
        'type': 'draw', 'amount': draw, 'then': ({
            'type': 'choose_cards', 'kind': 'active_discard', 'amount': discard,
            'zones': ('hand',), 'exclude_tag': 'sublime', 'auto_all': True, 'show_source': True,
            'title': {'zh': '主动丢弃{count}张牌', 'en': 'Actively discard {count} cards'},
            'move': {'zone': 'discard_pile', 'active_discard': True},
        },),
    }


def draw_and_topdeck(draw: int, choose: int) -> dict:
    return {
        'type': 'sequence', 'steps': (
            {'type': 'draw', 'amount': draw},
            {
                'type': 'choose_cards', 'kind': 'hand_to_draw_top', 'amount': choose,
                'zones': ('hand',), 'exclude_tag': 'sublime',
                'title': {'zh': '选择{count}张牌置于抽牌堆顶', 'en': 'Choose {count} cards for the draw pile'},
                'move': {'zone': 'draw_pile', 'position': 'top', 'reverse': True},
            },
        ),
    }


def inspect_top_cards(look: int, choose: int) -> dict:
    return {
        'type': 'choose_cards', 'kind': 'inspect_draw', 'look': look, 'amount': choose,
        'title': {'zh': '选择{count}张牌加入手牌', 'en': 'Choose {count} cards for your hand'},
        'move': {'zone': 'hand', 'rest_zone': 'discard_pile'},
    }


def offer_generated_cards(count: int, *, upgraded: bool = False) -> dict:
    return {
        'type': 'choose_cards', 'kind': 'generated_card', 'amount': 1,
        'title': {'zh': '选择1张牌', 'en': 'Choose 1 card'},
        'sample': {'count': count, 'rng': 'assembler_options', 'upgraded': upgraded},
        'move': {'zone': 'hand', 'modifiers': {'force_exile': True, 'force_void': True},
                 'minimum_modifiers': {'swift': 99}},
    }


RETRIEVE_FROM_PILES = {
    'type': 'choose_cards', 'kind': 'retrieve_from_piles', 'amount': 1,
    'zones': ('draw_pile', 'discard_pile'),
    'title': {'zh': '选择1张牌加入手牌', 'en': 'Choose 1 card for your hand'},
    'move': {'zone': 'hand'},
}

RAPIDS_CHOICE = {
    'type': 'choose_cards', 'kind': 'enchantment_retrieve',
    'zones': ('draw_pile', 'discard_pile'),
    'title': {
        'zh': '激流：从每个非空牌堆各取1张牌',
        'en': 'Rapids: take 1 card from each non-empty pile',
    },
    'move': {'zone': 'hand', 'one_per_zone': True, 'log_source': 'rapids',
             'group_message': '请从抽牌堆与弃牌堆各选择1张牌'},
}
