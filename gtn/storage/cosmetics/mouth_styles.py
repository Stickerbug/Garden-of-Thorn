# -*- coding: utf-8 -*-
"""嘴型款式目录、每日商店、永久库存与装备。"""

from .face_styles import (
    FaceStyleShop,
    OFFER_COUNT as MOUTH_STYLE_OFFER_COUNT,
    REFRESH_BASE_COST as MOUTH_STYLE_REFRESH_BASE_COST,
    REFRESH_COST_STEP as MOUTH_STYLE_REFRESH_COST_STEP,
)


BASE_MOUTH_SHAPES = frozenset({'original'})
MOUTH_STYLE_CATALOG = (
    {'mouth_shape': 'original', 'name': '原版嘴型', 'price': 0, 'weight': 0, 'asset_url': ''},
    {'mouth_shape': 'cat', 'name': 'w嘴', 'price': 5000, 'weight': 5, 'asset_url': '/static/assets/mouth-styles/cat.svg'},
    {'mouth_shape': 'smirk', 'name': '歪嘴', 'price': 5000, 'weight': 5, 'asset_url': '/static/assets/mouth-styles/smirk.svg'},
    {'mouth_shape': 'open', 'name': '张口', 'price': 5000, 'weight': 5, 'asset_url': '/static/assets/mouth-styles/open.svg'},
    {'mouth_shape': 'angry', 'name': '愤怒', 'price': 5000, 'weight': 5, 'asset_url': '/static/assets/mouth-styles/angry.svg'},
)
MOUTH_STYLE_BY_ID = {item['mouth_shape']: item for item in MOUTH_STYLE_CATALOG}


def _reprice_old_offers(conn):
    # 已生成的当日／锁定商品也跟随当前目录价格，避免展示价与扣款价不一致。
    conn.execute(
        "UPDATE mouth_shop_offers SET price = 5000 WHERE mouth_shape IN ('cat', 'smirk', 'open', 'angry') AND price <> 5000",
    )


_shop = FaceStyleShop(
    'mouth', '嘴型', 'original', MOUTH_STYLE_CATALOG, MOUTH_STYLE_BY_ID, BASE_MOUTH_SHAPES,
    reprice_offers=_reprice_old_offers,
)
ensure_mouth_style_schema = _shop.ensure_schema
list_owned_mouth_shapes = _shop.list_owned
get_equipped_mouth_shape = _shop.equipped
mouth_style_payload = _shop.payload
get_mouth_style_shop = _shop.get_shop
refresh_mouth_style_shop = _shop.refresh_shop
purchase_mouth_style_offer = _shop.purchase_offer


def equip_mouth_style(conn, user_id, mouth_shape):
    return _shop.equip(conn, user_id, mouth_shape)
