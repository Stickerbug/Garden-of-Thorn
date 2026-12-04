import unittest

import app
from cards import CardInstance
from game_engine import EquipmentInstance, GameEngine
from game_engine_2v2 import GameEngine2v2


class ResponseEquipmentTargetTests(unittest.TestCase):
    def test_sewage_response_payload_identifies_selected_equipment(self):
        engine = GameEngine()
        target_equipment = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.append(target_equipment)
        sewage = CardInstance('Sewage')
        engine.pending_response = {
            'card': sewage.to_dict(),
            'player_id': 0,
            'target_player_id': 1,
            'original_choice': {
                'target_player_id': 1,
                'target_instance_id': target_equipment.card_instance.instance_id,
            },
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )

        self.assertEqual(payload['card']['def_id'], 'Sewage')
        self.assertEqual(payload['destroy_target_equipment']['owner_id'], 1)
        self.assertEqual(
            payload['destroy_target_equipment']['card_instance']['instance_id'],
            target_equipment.card_instance.instance_id,
        )
        self.assertEqual(
            payload['destroy_target_equipment']['card_instance']['def_id'],
            'Disc',
        )

    def test_non_destroy_response_does_not_attach_equipment_target(self):
        engine = GameEngine()
        target_equipment = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.append(target_equipment)
        attack = CardInstance('Basic')
        engine.pending_response = {
            'original_choice': {
                'target_player_id': 1,
                'target_instance_id': target_equipment.card_instance.instance_id,
            },
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=attack.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('Bubble')],
            target_player_id=1,
        )

        self.assertNotIn('destroy_target_equipment', payload)

    def test_magic_sewage_response_lists_every_equipment_being_destroyed(self):
        engine = GameEngine()
        first = EquipmentInstance(CardInstance('Disc'), owner=1)
        second = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.extend([first, second])
        magic_sewage = CardInstance('MagicSewage')
        engine.pending_response = {
            'card': magic_sewage.to_dict(),
            'player_id': 0,
            'target_player_id': 1,
            'original_choice': None,
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=magic_sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )

        destroyed = payload.get('destroy_target_equipments') or []
        self.assertEqual(len(destroyed), 2)
        self.assertEqual(
            {item['card_instance']['instance_id'] for item in destroyed},
            {
                first.card_instance.instance_id,
                second.card_instance.instance_id,
            },
        )
        self.assertNotIn('destroy_target_equipment', payload)

    def test_magic_sewage_response_excludes_surviving_equipment(self):
        engine = GameEngine()
        armored = EquipmentInstance(CardInstance('Disc'), owner=1)
        armored.armor = 1
        protected = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.extend([armored, protected])
        engine.players[1].equipment_protection = 1
        indestructible = EquipmentInstance(CardInstance('Disc'), owner=1)
        indestructible.card_instance.instance_flags.add('indestructible')
        engine.players[1].equipment.append(indestructible)
        magic_sewage = CardInstance('MagicSewage')
        engine.pending_response = {
            'card': magic_sewage.to_dict(),
            'player_id': 0,
            'target_player_id': 1,
            'original_choice': None,
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=magic_sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )

        self.assertNotIn('destroy_target_equipment', payload)
        self.assertNotIn('destroy_target_equipments', payload)

        protected.card_instance.instance_flags.add('indestructible')
        engine.players[1].equipment_protection = 0
        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=magic_sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )
        self.assertNotIn('destroy_target_equipment', payload)
        self.assertNotIn('destroy_target_equipments', payload)

    def test_magic_sewage_response_applies_shared_protection_in_order(self):
        engine = GameEngine()
        first = EquipmentInstance(CardInstance('Disc'), owner=1)
        second = EquipmentInstance(CardInstance('Disc'), owner=1)
        third = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.extend([first, second, third])
        engine.players[1].equipment_protection = 1
        magic_sewage = CardInstance('MagicSewage')
        engine.pending_response = {
            'card': magic_sewage.to_dict(),
            'player_id': 0,
            'target_player_id': 1,
            'original_choice': None,
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=magic_sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )

        destroyed = payload.get('destroy_target_equipments') or []
        self.assertEqual(len(destroyed), 2)
        self.assertEqual(
            [item['card_instance']['instance_id'] for item in destroyed],
            [
                second.card_instance.instance_id,
                third.card_instance.instance_id,
            ],
        )
        self.assertNotIn('destroy_target_equipment', payload)

    def test_armor_and_shared_protection_agree_in_admission_and_projection(self):
        for engine_type, seat in ((GameEngine, 1), (GameEngine2v2, 2)):
            engine = engine_type()
            owner = engine.players[seat]
            equipment = [EquipmentInstance(CardInstance('Disc'), owner=seat) for _ in range(5)]
            equipment[0].card_instance.instance_flags.add('indestructible')
            equipment[1].armor = 1
            owner.equipment.extend(equipment)
            original_armor = [item.armor for item in equipment]
            spell = CardInstance('MagicSewage')
            played = spell.to_dict()

            for protection, expected in ((1, equipment[3:]), (3, [])):
                with self.subTest(mode=engine_type.__name__, protection=protection):
                    owner.equipment_protection = protection
                    eligible = engine._equipment_destroy_response_player_ids(0, spell)
                    projected = app._response_destroy_target_equipments(engine, played, {}, seat)
                    self.assertEqual(eligible, [seat] if expected else [])
                    self.assertEqual(
                        [(item['owner_id'], item['card_instance']['instance_id']) for item in projected],
                        [(seat, item.card_instance.instance_id) for item in expected],
                    )
                    self.assertEqual(owner.equipment, equipment)
                    self.assertEqual([item.armor for item in equipment], original_armor)
                    self.assertEqual(owner.equipment_protection, protection)

    def test_destruction_target_selection_agrees_in_admission_and_projection(self):
        for engine_type, seat in ((GameEngine, 1), (GameEngine2v2, 2)):
            engine = engine_type()
            first, second, third = [EquipmentInstance(CardInstance('Disc'), owner=seat) for _ in range(3)]
            first.card_instance.instance_flags.add('indestructible')
            engine.players[seat].equipment.extend((first, second, third))
            cases = (
                ('Sewage', None, [second]),
                ('Sewage', str(third.card_instance.instance_id), [third]),
                ('Sewage', first.card_instance.instance_id, []),
                ('Sewage', -1, []),
                ('Sewage', 'invalid', []),
                ('MagicSewage', third.card_instance.instance_id, [second, third]),
                ('MagicSewage', 'invalid', [second, third]),
            )
            for card_id, requested, expected in cases:
                with self.subTest(mode=engine_type.__name__, card=card_id, requested=requested):
                    choice = {'target_player_id': seat, 'target_instance_id': requested}
                    spell = CardInstance(card_id)
                    eligible = engine._equipment_destroy_response_player_ids(0, spell, choice)
                    projected = app._response_destroy_target_equipments(
                        engine, spell.to_dict(), {'original_choice': choice}, seat,
                    )
                    self.assertEqual(eligible, [seat] if expected else [])
                    self.assertEqual(
                        [item['card_instance']['instance_id'] for item in projected],
                        [item.card_instance.instance_id for item in expected],
                    )

    def test_destroy_all_projects_from_card_flags(self):
        engine = GameEngine2v2()
        equipment = [EquipmentInstance(CardInstance('Disc'), owner=2) for _ in range(2)]
        engine.players[2].equipment.extend(equipment)
        spell = CardInstance('Basic', instance_flags={'destroys_equipment', 'destroys_all_equipment'})
        choice = {'target_player_id': 2, 'target_instance_id': equipment[0].card_instance.instance_id}
        self.assertEqual(engine._equipment_destroy_response_player_ids(0, spell, choice), [2])
        projected = app._response_destroy_target_equipments(
            engine, spell.to_dict(), {'original_choice': choice}, 2,
        )
        self.assertEqual(
            [item['card_instance']['instance_id'] for item in projected],
            [item.card_instance.instance_id for item in equipment],
        )

    def test_single_destroy_target_keeps_legacy_field_for_compatibility(self):
        engine = GameEngine()
        selected = EquipmentInstance(CardInstance('Disc'), owner=1)
        engine.players[1].equipment.append(selected)
        sewage = CardInstance('Sewage')
        engine.pending_response = {
            'card': sewage.to_dict(),
            'player_id': 0,
            'target_player_id': 1,
            'original_choice': {
                'target_player_id': 1,
                'target_instance_id': selected.card_instance.instance_id,
            },
        }
        engine.build_response_damage_prediction = None

        payload = app.build_response_request_payload(
            engine,
            responder_id=1,
            played_card=sewage.to_dict(),
            player_id=0,
            counter_cards=[CardInstance('GoldenNazar')],
            target_player_id=1,
        )

        destroyed = payload.get('destroy_target_equipments') or []
        self.assertEqual(len(destroyed), 1)
        self.assertEqual(
            destroyed[0]['card_instance']['instance_id'],
            selected.card_instance.instance_id,
        )
        self.assertEqual(
            payload['destroy_target_equipment']['card_instance']['instance_id'],
            selected.card_instance.instance_id,
        )


if __name__ == '__main__':
    unittest.main()
