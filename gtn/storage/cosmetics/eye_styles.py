# -*- coding: utf-8 -*-
"""眼睛款式目录、每日商店、永久库存与装备。"""

from .face_styles import (
    FaceStyleShop,
    OFFER_COUNT as EYE_STYLE_OFFER_COUNT,
    REFRESH_BASE_COST as EYE_STYLE_REFRESH_BASE_COST,
    REFRESH_COST_STEP as EYE_STYLE_REFRESH_COST_STEP,
)


BASE_EYE_SHAPES = frozenset({'oval', 'rectangle', 'diamond', 'hexagon'})
EYE_STYLE_CATALOG = (
    {'eye_shape': 'oval', 'name': '椭圆', 'price': 0, 'weight': 0, 'asset_url': ''},
    {'eye_shape': 'rectangle', 'name': '长方形', 'price': 0, 'weight': 0, 'asset_url': ''},
    {'eye_shape': 'diamond', 'name': '菱形', 'price': 0, 'weight': 0, 'asset_url': ''},
    {'eye_shape': 'hexagon', 'name': '六边形', 'price': 0, 'weight': 0, 'asset_url': ''},
    {'eye_shape': 'angry', 'name': '愤怒', 'price': 10000, 'weight': 5, 'asset_url': '/static/assets/eye-styles/angry.svg'},
    {'eye_shape': 'coin', 'name': '金币', 'price': 10000, 'weight': 5, 'asset_url': '/static/assets/eye-styles/coin.svg'},
    {'eye_shape': 'dizzy', 'name': '眩晕', 'price': 10000, 'weight': 5, 'asset_url': '/static/assets/eye-styles/dizzy.svg'},
)
EYE_STYLE_BY_ID = {item['eye_shape']: item for item in EYE_STYLE_CATALOG}


_shop = FaceStyleShop(
    'eye', '眼睛', 'oval', EYE_STYLE_CATALOG, EYE_STYLE_BY_ID, BASE_EYE_SHAPES,
)
ensure_eye_style_schema = _shop.ensure_schema
list_owned_eye_shapes = _shop.list_owned
get_equipped_eye_shape = _shop.equipped
eye_style_payload = _shop.payload
get_eye_style_shop = _shop.get_shop
refresh_eye_style_shop = _shop.refresh_shop
purchase_eye_style_offer = _shop.purchase_offer


def equip_eye_style(conn, user_id, eye_shape):
    return _shop.equip(conn, user_id, eye_shape)
