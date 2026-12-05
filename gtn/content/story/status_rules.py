"""Stacking, immunity and turn timing for story statuses."""

NEGATIVE_STATUSES = frozenset({
    'attack_blocked', 'blind', 'bleed', 'blockade', 'broken', 'entangle',
    'fire', 'fragile', 'poison', 'stagnation', 'stun', 'toxic_poison',
    'vulnerable', 'weak',
})
COUNTED_STATUSES = (
    'shield', 'power', 'temporary_power', 'endurance', 'weak',
    'vulnerable', 'fragile', 'evade', 'poison', 'reflection', 'wither',
    'broken', 'rockfall', 'blind', 'entangle', 'negative_status_immunity',
    'evil_eye', 'toxic_poison', 'stagnation', 'bleed', 'fire', 'blockade',
    'attack_blocked', 'fragment', 'overload', 'magic_overload', 'static', 'untargetable',
)

TURN_DECAY = {
    'start': ('weak', 'vulnerable', 'fragile'),
    'end': ('attack_blocked',),
}

STACK_LIMITS = {2: {'stun': 1}}
