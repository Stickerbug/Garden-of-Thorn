"""反馈 #167：装备多个 DNA 时每回合只能变换一次。

根因：``_bio_resolve_dna_choice`` 在排队第二个 DNA 选择时只返回
``{'success': True, 'needs_choice': True}``，服务端据此再发一次
``choice_request``，内容是空的；客户端上刚弹出的真实选择窗口被这份空请求
顶掉（并可能立刻按取消回传），于是多个 DNA 每回合只完成一次变换。

这里验证引擎侧的返回值和服务端实际发出的第二次选择请求。
"""

from pathlib import Path
from unittest.mock import patch

from cards import CARD_DEFS, CardInstance
from game_engine import EquipmentInstance, GameEngine
from mod_loader import load_mod


ROOT = Path(__file__).resolve().parents[1]
BIO_PACKAGE = ROOT / "mods" / "Bio Cards Addition.gtnmod"


def _register_dna():
    mod = load_mod(str(BIO_PACKAGE))
    if mod.errors:
        raise AssertionError(mod.errors)
    cards = {}
    for card in mod.cards:
        CARD_DEFS[card.id] = card.to_card_def()
        cards[card.id] = card
    return cards


def _engine_with_dnas(count: int, engine: GameEngine | None = None) -> GameEngine:
    if engine is None:
        engine = GameEngine()
    engine.phase = "action"
    engine.round_num = 2
    engine.first_player = 0
    engine.current_player = 0
    for player in engine.players:
        player.health = 100
        player.deck = []
        player.hand = []
        player.discard = []
        player.equipment = []
    player = engine.players[0]
    player.hand = [CardInstance("Basic"), CardInstance("Bone")]
    player.equipment = [EquipmentInstance(CardInstance("DNA"), 0) for _ in range(count)]
    return engine


def test_each_equipped_dna_asks_for_its_own_transform():
    previous = CARD_DEFS.get("DNA")
    try:
        _register_dna()
        engine = _engine_with_dnas(2)
        assert engine._bio_queue_dna_turn_start(0, "") is True
        prompts = 0
        while engine.pending_choice is not None and prompts < 5:
            prompts += 1
            target = engine.pending_choice["hand_cards"][0]["instance_id"]
            result = engine.resolve_choice(0, {"target_instance_id": target})
            if result.get("needs_choice"):
                assert result.get("choice_type") == "choose_card_from_hand", result
                assert result.get("hand_cards"), "第二个 DNA 的请求必须带着候选手牌"
                assert result.get("card", {}).get("def_id") == "DNA", result
            else:
                assert result.get("success"), result
        assert prompts == 2
    finally:
        if previous is None:
            CARD_DEFS.pop("DNA", None)
        else:
            CARD_DEFS["DNA"] = previous


def test_only_one_dna_still_asks_once():
    previous = CARD_DEFS.get("DNA")
    try:
        _register_dna()
        engine = _engine_with_dnas(1)
        assert engine._bio_queue_dna_turn_start(0, "") is True
        target = engine.pending_choice["hand_cards"][0]["instance_id"]
        result = engine.resolve_choice(0, {"target_instance_id": target})
        assert result.get("success") and not result.get("needs_choice"), result
        assert engine.pending_choice is None
    finally:
        if previous is None:
            CARD_DEFS.pop("DNA", None)
        else:
            CARD_DEFS["DNA"] = previous


def test_server_emits_second_dna_choice_payload():
    import app as gtn

    clients = [gtn.socketio.test_client(gtn.app) for _ in range(2)]
    room_id = 9167
    sids = []
    try:
        for index, client in enumerate(clients):
            client.emit('login', {'nickname': f'DnaPromptProbe{index}', 'mode': '1v1'})
            login = next(event for event in client.get_received() if event['name'] == 'login_ok')
            sids.append(login['args'][0]['sid'])

        with patch.dict(CARD_DEFS):
            _register_dna()
            room = gtn.GameRoom(room_id, sids, None, mode='1v1', match_mode='casual_1v1')
            engine = _engine_with_dnas(2, room.engine)
            assert engine._bio_queue_dna_turn_start(0, '')
            with gtn._lock:
                gtn.rooms[room_id] = room
                for sid in sids:
                    gtn.players[sid].update(room_id=room_id, status='in_game')

            target = engine.pending_choice['hand_cards'][0]['instance_id']
            clients[0].emit('resolve_choice', {'choice': {'target_instance_id': target}})
            payloads = [
                event['args'][0] for event in clients[0].get_received()
                if event['name'] == 'choice_request'
            ]
            assert len(payloads) == 1
            payload = payloads[0]
            assert payload['choice_type'] == 'choose_card_from_hand'
            assert payload['card']['def_id'] == 'DNA'
            assert payload['hand_cards'] == engine.pending_choice['hand_cards']
            assert payload['hand_cards']
            assert not any(event['name'] == 'choice_request' for event in clients[1].get_received())
    finally:
        with gtn._lock:
            gtn.rooms.pop(room_id, None)
            for sid in sids:
                if sid in gtn.players:
                    gtn.players[sid].update(room_id=None, status='lobby')
        for client in clients:
            if client.is_connected():
                client.disconnect()
