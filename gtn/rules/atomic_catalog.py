"""Engine handler names in the Mod v2 discovery contract.

Includes retained private handlers. Validation, classification, and dispatch
remain separate; adding a method does not implicitly publish a name.
"""

ENGINE_ATOM_NAMES: tuple[str, ...] = (
    'add_tag', 'add_tag_to_zone', 'auto_play', 'break', 'card_prop_add_to_zone',
    'card_prop_change', 'card_var_change', 'charge_self_damage', 'cogwheel_return',
    'continue', 'copy_card', 'copy_card_instance', 'create_copies_to_deck_top',
    'crit_multiplier_add', 'deal_damage', 'defer_game_over', 'delayed_effect',
    'direct_damage', 'discard_choice_then_draw', 'draw', 'equipment_op',
    'equipment_prop_change', 'for_each', 'give_card_to_hand', 'health_op', 'if_else',
    'log', 'move_card', 'multiply_next_damage', 'on_event', 'pick', 'place_as_equip',
    'player_prop_change', 'player_stat_change', 'player_var_change', 'random',
    'repeat', 'request', 'resource_op', 'reveal', 'shuffle', 'snapshot',
    'status_add_named', 'status_op', 'tag_op', 'turn_control',
)
