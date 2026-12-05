"""爬塔附魔书改版表（2026-12-04），来源：`附魔书设计改版` sheet。

改版只调整数值与少量措辞，29 本的机制沿用既有 `script`。本模块以旧表为基底覆写，
保证 id、卡面与结算脚本完全一致；由 `enchant_registry` 按 `card_rules_version` 切换。
"""

from __future__ import annotations

import copy
from typing import Any, Dict

from gtn.content.story.story_content import STORY_ENCHANTMENT_BOOKS

# 数值改版：id -> {字段}
OVERRIDES: Dict[str, Dict[str, Any]] = {
    "sharp": {
        "amount": 25,
        "description": {
            "zh": "选择一张手中的攻击牌，使其获得25层[[tag:power]]；该牌打出一次后失去这些威力。",
            "en": "Choose an Attack in hand. It gains 25 [[tag:power]], lost after that card is played once.",
        },
    },
    "protection": {
        "amount": 12,
        "description": {
            "zh": "选择一张手中的技能牌，使其在本场战斗中获得12层[[tag:firmness]]；使用后清空。",
            "en": "Choose a Skill in hand. It gains 12 [[tag:firmness]] for this combat, cleared after use.",
        },
    },
    "efficiency": {
        "amount": 2,
        "description": {
            "zh": "选择一张手中的牌，使其在本场战斗中获得[[tag:swift]]2。",
            "en": "Choose a card in hand. It gains [[tag:swift]] 2 for this combat.",
        },
    },
    "underwater_rapid_digging": {
        "amount": 5,
        "description": {
            "zh": "选择一张手中的牌，使其在本回合获得[[tag:temporary_swift]]5。",
            "en": "Choose a card in hand. It gains [[tag:temporary_swift]] 5 this turn.",
        },
    },
    "attract_lightning": {
        "amount": 25,
        "description": {
            "zh": "选择一张手中的攻击牌，使其在本场战斗中获得25层[[tag:electric_power]]。仅限魔法师。",
            "en": "Choose an Attack in hand. It gains 25 [[tag:electric_power]] for this combat. Mage only.",
        },
    },
    "dense": {
        "amount": 40,
        "heavy": 2,
        "description": {
            "zh": "选择一张手中的攻击牌，使其在本回合获得[[tag:temporary_heavy]]2，并获得40层[[tag:power]]；该牌打出一次后失去这些威力。",
            "en": "Choose an Attack in hand. It gains [[tag:temporary_heavy]] 2 this turn and 40 [[tag:power]], lost after that card is played once.",
        },
    },
    "flame_bonus": {
        "amount": 13,
        "description": {
            "zh": "选择一张手中的攻击牌，使其下一次命中时施加13层[[status:fire]]。",
            "en": "Choose an Attack in hand. Its next hit applies 13 [[status:fire]].",
        },
    },
    "strength": {
        "amount": 4,
        "description": {
            "zh": "选择一张手中的牌，使其下一次使用时获得4层[[status:power]]。",
            "en": "Choose a card in hand. The next time it is used, gain 4 [[status:power]].",
        },
    },
    "thorns": {
        "amount": 5,
        "description": {
            "zh": "选择一张手中的牌，使其下一次使用时获得5层[[status:reflection]]。",
            "en": "Choose a card in hand. The next time it is used, gain 5 [[status:reflection]].",
        },
    },
}


def build_books() -> Dict[str, Dict[str, Any]]:
    books = copy.deepcopy(STORY_ENCHANTMENT_BOOKS)
    for book_id, patch in OVERRIDES.items():
        entry = books.get(book_id)
        if entry is None:
            continue
        entry.update(copy.deepcopy(patch))
    return books


BOOKS: Dict[str, Dict[str, Any]] = build_books()
