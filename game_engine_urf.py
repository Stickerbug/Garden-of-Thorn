import random
from typing import List, Optional

from game_engine import GameEngine, PlayerState
from gtn.rules.infinite_pool import (
    INFINITE_EXCLUDED_EFFECTS as INFINITE_EXCLUDED_EFFECTS,
    INFINITE_EXCLUDED_IDS as INFINITE_EXCLUDED_IDS,
    URF_WEIGHT_OVERRIDES as URF_WEIGHT_OVERRIDES,
    active_unique_card_ids,
    available_infinite_candidates,
    build_infinite_by_type,
    build_infinite_pool,
    get_infinite_weight as get_infinite_weight,
    is_infinite_excluded as is_infinite_excluded,
    select_infinite_candidates,
)
from gtn.rules.turn_start import apply_common_turn_start
from cards import (
    CardInstance, CARD_DEFS, INITIAL_HEALTH, INITIAL_ELIXIR,
    INITIAL_MAGIC, FIRST_PLAYER_ELIXIR, SECOND_PLAYER_HEALTH,
    BASE_MAX_HEALTH, DRAW_PER_TURN, ELIXIR_RECOVERY,
)
from gtn.rules.damage_types import DAMAGE_TAG_FIRE, DAMAGE_TAG_POISON, DAMAGE_TYPE_MAGIC


URF_HAND_LIMIT = 10
URF_EQUIPMENT_LIMIT = 3
URF_STARTING_HAND_COUNTS = {
    'thorn': 4,
    'bloom': 3,
    'root': 2,
    'guard': 1,
}
CARD_TYPE_CN = {
    'thorn': '攻击',
    'bloom': '技能',
    'root': '装备',
    'guard': '反制',
}


class InfinitePlayerState(PlayerState):
    def __init__(self, player_id: int, engine):
        super().__init__(player_id)
        self._infinite_engine = engine

    def hand_limit(self) -> int:
        return URF_HAND_LIMIT

    def _draw_one_infinite(self, card_type: Optional[str] = None) -> Optional[CardInstance]:
        return self._infinite_engine.create_infinite_card(card_type, player_id=self.player_id)

    def draw_cards(self, count: int) -> List[CardInstance]:
        drawn = []
        sprout_queue = []
        for _ in range(count):
            card = self._draw_one_infinite()
            if card is None:
                break
            if self._infinite_engine.add_card_to_urf_hand(self.player_id, card, log=False):
                drawn.append(card)
                if 'sprout' in card.flags:
                    sprout_queue.append(card)
        while sprout_queue:
            trigger = sprout_queue.pop(0)
            if trigger not in self.hand:
                continue
            extra = self._draw_one_infinite()
            if extra is None:
                break
            if self._infinite_engine.add_card_to_urf_hand(self.player_id, extra, log=False):
                drawn.append(extra)
                if 'sprout' in extra.flags:
                    sprout_queue.append(extra)
        return drawn


class GameEngineInfiniteFire(GameEngine):
    mode = 'infinite_fire'

    def __init__(self):
        super().__init__()
        self.players = [InfinitePlayerState(0, self), InfinitePlayerState(1, self)]
        self._bind_player_callbacks()
        self.infinite_card_pool: List[str] = []
        self.infinite_card_weights: List[int] = []
        self.infinite_by_type = {}
        self._urf_pending_response_replenish = None

    def _build_infinite_pool(self):
        ids, weights = build_infinite_pool(
            CARD_DEFS.items(),
            lambda def_id: self.allowed_card_ids is None or def_id in self.allowed_card_ids,
            is_infinite_excluded,
            get_infinite_weight,
        )
        self.infinite_card_pool = ids
        self.infinite_card_weights = weights
        self.infinite_by_type = build_infinite_by_type(ids, CARD_DEFS, get_infinite_weight)

    def _active_unique_card_ids(self, player_id: Optional[int]) -> set:
        if player_id is None or not 0 <= player_id < len(self.players):
            return set()
        return active_unique_card_ids(self.players[player_id])

    def _available_infinite_candidates(
        self,
        ids: List[str],
        weights: List[int],
        player_id: Optional[int],
        excluded_def_ids: Optional[set] = None,
    ):
        blocked_unique_ids = self._active_unique_card_ids(player_id)
        return available_infinite_candidates(ids, weights, blocked_unique_ids, excluded_def_ids)

    def create_infinite_card(
        self,
        card_type: Optional[str] = None,
        player_id: Optional[int] = None,
        excluded_def_ids: Optional[set] = None,
    ) -> Optional[CardInstance]:
        candidates = select_infinite_candidates(self, card_type, player_id, excluded_def_ids)
        if candidates is None:
            return None
        ids, weights = candidates
        def_id = random.choices(ids, weights=weights, k=1)[0]
        return CardInstance(def_id=def_id)

    def add_card_to_urf_hand(self, player_id: int, card: CardInstance, log: bool = True) -> bool:
        ps = self.players[player_id]
        if len(ps.hand) >= URF_HAND_LIMIT:
            ps.discard.append(card)
            if log:
                self.log_msg(f"{self.pn(player_id)}手牌已满，补充的牌进入弃牌堆")
            return False
        ps.add_to_hand(card)
        return True

    def _draw_to_hand_by_type(self, player_id: int, card_type: str):
        card = self.create_infinite_card(card_type, player_id=player_id)
        if not card:
            return
        self.add_card_to_urf_hand(player_id, card, log=False)

    def _replenish_card_types(self, player_id: int, card_types: List[str]):
        for card_type in card_types:
            if card_type:
                self._draw_to_hand_by_type(player_id, card_type)

    def _replenish_or_defer_for_response(self, player_id: int, card_types: List[str], result: dict):
        card_types = [card_type for card_type in card_types if card_type]
        if not card_types:
            return
        if result.get('needs_response') and self.pending_response is not None:
            self._urf_pending_response_replenish = {
                'player_id': player_id,
                'card_types': card_types,
            }
            return
        self._replenish_card_types(player_id, card_types)

    def _fusion_extra_replenish_types(self, player_id: int, card: Optional[CardInstance], choice) -> List[str]:
        if not card or card.def_id != 'Fusion' or not isinstance(choice, dict):
            return []
        ids = choice.get('target_instance_ids') or []
        if not isinstance(ids, list) or len(ids) < 2:
            return []
        selected = []
        for instance_id in ids[:3]:
            target = self.players[player_id].find_hand_card(instance_id)
            if target is not None and target.instance_id != card.instance_id:
                selected.append(target)
        if len(selected) < 2:
            return []
        if any(c.card_type != 'thorn' for c in selected):
            return []
        if len({c.def_id for c in selected}) != 1:
            return []
        return [selected[0].card_type] * (len(selected) - 1)

    def _deal_starting_hand(self, ps: InfinitePlayerState):
        ps.hand = []
        for card_type, count in URF_STARTING_HAND_COUNTS.items():
            for _ in range(count):
                card = self.create_infinite_card(card_type, player_id=ps.player_id)
                if card:
                    self.add_card_to_urf_hand(ps.player_id, card, log=False)

    def start_draft(self):
        self.start_game()

    def start_game(self):
        if self._game_start_applied:
            return False
        self._game_start_applied = True
        self._clear_turn_card_tracking()
        self.phase = 'playing'
        self._build_infinite_pool()
        self.first_player = random.randint(0, 1)
        self.current_player = self.first_player
        self.opening_event_picks = [None, None]
        self.opening_event_sub_choices = [None, None]
        for i in range(2):
            ps = self.players[i]
            ps.is_first_player = (i == self.first_player)
            ps.deck = []
            ps.discard = []
            ps.exile = []
            ps.hand = []
            ps.equipment = []
            ps.health = INITIAL_HEALTH
            ps.max_health = BASE_MAX_HEALTH
            ps.base_max_health = BASE_MAX_HEALTH
            ps.elixir = INITIAL_ELIXIR
            ps.magic = INITIAL_MAGIC
            ps.urf_replace_available = True
            ps.urf_sell_available = True
        other = 1 - self.first_player
        self.players[other].health = SECOND_PLAYER_HEALTH
        self.players[other].max_health = SECOND_PLAYER_HEALTH
        self.players[other].base_max_health = SECOND_PLAYER_HEALTH
        for i in range(2):
            ps = self.players[i]
            if i == self.first_player:
                ps.elixir = FIRST_PLAYER_ELIXIR
            self._deal_starting_hand(ps)
        # Unique: exile duplicate unique cards from hand (URF has no deck)
        for pid in range(2):
            ps = self.players[pid]
            unique_ids = set()
            new_hand = []
            for card in ps.hand:
                if 'unique' in card.flags:
                    if card.def_id in unique_ids:
                        ps.exile.append(card)
                        self.log_msg(f"{self.pn(pid)}的唯一牌{card.name_cn}多余副本被放逐")
                    else:
                        unique_ids.add(card.def_id)
                        new_hand.append(card)
                else:
                    new_hand.append(card)
            ps.hand = new_hand
        self._save_all_match_start_snapshots()
        self.round_num = 1
        self.log_msg(f"无限火力开始！{self.pn(self.first_player)}先手。")
        self.log_msg(f"=== 第{self.round_num}回合 ===")
        self._apply_late_round_fire_pressure()
        if self.game_over:
            return
        if getattr(self, 'v2_event_hooks', None):
            # Round 66 / 批次 BD：``on_game_start`` / ``on_match_start``（同义组）
            # ——无限火力没有抽选与开局事件，开局流程就位后同样触发一次。
            self._run_v2_event_hooks(
                'on_game_start',
                {
                    'source_player': self.first_player,
                    'target_player': self.first_player,
                    'vars': {'first_player': self.first_player, 'round': self.round_num,
                             'mode': 'urf'},
                    'current_event': 'game_start',
                    'current_action': {
                        'first_player': self.first_player,
                        'round': self.round_num,
                    },
                },
                None,
            )
        # Keep the opening action owner visible even when a turn-start effect
        # opens a choice before the ordinary action entry continuation.
        self.phase = 'action'
        self._start_player_turn(self.first_player)
        return True

    def _start_draw_phase(self):
        self._clear_turn_card_tracking()
        for i in range(2):
            ps = self.players[i]
            ps.magic_battery_m_this_turn = 0
            ps.urf_replace_available = True
            ps.urf_sell_available = True
        self.log_msg(f"=== 第{self.round_num}回合 ===")
        self._apply_late_round_fire_pressure()
        if self.game_over:
            return
        self._start_player_turn(self.first_player)

    def _start_player_turn(self, player_id: int):
        ps = self.players[player_id]
        ps.urf_replace_available = True
        ps.urf_sell_available = True
        super()._start_player_turn(player_id)

    def _apply_turn_start_effects(self, player_id: int):
        ps = self.players[player_id]
        self._activate_pending_corruption()
        opp_id = 1 - player_id
        opp = self.players[opp_id]
        self._save_turn_start_snapshot(player_id)
        self._antennae_reveal[player_id] = None
        self._reset_turn_damage_counters()
        self._run_v2_event_hooks('turn_start', {
            'source_player': player_id,
            'target_player': player_id,
            'vars': {'player_id': player_id},
            'current_action': {'player_id': player_id},
        })
        if self.game_over or getattr(self, 'pending_v2_ui', None):
            return
        self._trigger_v2_status_events_for_player(player_id, 'on_turn_start', {'player_id': player_id})
        if self.game_over or getattr(self, 'pending_v2_ui', None):
            return
        apply_common_turn_start(self, player_id, ps)
        # Cogwheel: return cards from last turn (if marked by v2 event)
        if ps.cogwheel_pending_return:
            returned = []
            for iid in ps.cogwheel_pending_return:
                for c in list(ps.discard):
                    if c.instance_id == iid:
                        ps.discard.remove(c)
                        c.mimic_discount = 0
                        ps.add_to_hand(c)
                        returned.append(c.name_cn)
                        break
            if returned:
                self.log_msg(f"{self.pn(player_id)}的齿轮效果：{', '.join(returned)}回到手中")
            ps.cogwheel_pending_return = []
        if ps.shovel_active:
            ps.shovel_active = False
            ps.untargetable = False
            self.log_msg(f"{self.pn(player_id)}的铲子效果结束")
        # Infinite Fire has no normal turn draw, so sluggish has no draw to
        # modify. Settle it here instead of leaving the status indefinitely.
        self._clear_sluggish_after_draw(player_id)
        # Keep old rooms and cards added through mode-specific paths from
        # retaining unable-counter stacks alongside an eligible guard card.
        self._apply_unable_counter_to_current_hand(player_id)
        self._clear_turn_start_action_statuses(player_id)
        early_owner_turn_start_equipment = self._run_owner_turn_start_action_status_equipment(player_id)
        if self.game_over or getattr(self, 'pending_v2_ui', None):
            return
        for owner_id, owner_state in enumerate(self.players):
            for eq in list(owner_state.equipment):
                if self._has_card_event(eq.card_def, 'any_turn_start'):
                    self._run_card_event(owner_id, eq.card_instance, 'any_turn_start', None,
                                         {'source_id': owner_id, 'target_id': player_id})
        for eq in list(opp.equipment):
            if self._has_card_event(eq.card_def, 'enemy_turn_start') and self._run_card_event(
                    opp_id, eq.card_instance, 'enemy_turn_start', None,
                    {'source_id': opp_id, 'target_id': player_id}):
                continue
        early_owner_turn_start_equipment |= self._run_owner_turn_start_healing_equipment(player_id)
        if self.game_over or getattr(self, 'pending_v2_ui', None):
            return
        self._defer_turn_start_death_checks = True
        try:
            self._trigger_v2_status_events_for_player(player_id, 'on_turn_start_before_status_damage', {'player_id': player_id})
            if ps.poison > 0:
                if not self._is_status_immune(player_id):
                    self._deal_direct_damage(player_id, ps.poison, '中毒', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_POISON)
                self._decay_poison_after_turn_start(player_id)
                self._trigger_v2_status_events_for_player(player_id, 'on_poison_resolved', {'player_id': player_id})
            if ps.fire > 0 and not self._is_status_immune(player_id):
                self._deal_direct_damage(player_id, ps.fire, '灼烧', damage_type=DAMAGE_TYPE_MAGIC, damage_tag=DAMAGE_TAG_FIRE)
            if self.round_num > 1:
                elixir_recovery = ELIXIR_RECOVERY
                for eq in list(opp.equipment):
                    if eq.card_def.effects:
                        elixir_recovery += self._declared_aura_elixir_bonus(eq, opp_id)
                        continue
                    if eq.def_id == 'Pincer':
                        ps.overload += 1
                        self.log_msg(f"{self.pn(player_id)}被螫针施加1层超载")
                elixir_recovery = max(0, elixir_recovery - ps.enemy_e_reduction)
                ps.gain_elixir(elixir_recovery)
                self.log_msg(f"{self.pn(player_id)}回复{elixir_recovery}E")
                self._trigger_v2_status_events_for_player(player_id, 'on_turn_start_after_recovery', {'player_id': player_id})
            # Overload: deduct E at turn start, then clear
            if ps.overload > 0:
                if not self._is_status_immune(player_id):
                    deduct = min(ps.overload, ps.elixir)
                    ps.elixir -= deduct
                    self.log_msg(f"{self.pn(player_id)}的超载扣除{deduct}E")
                ps.overload = 0
            for owner_state in self.players:
                for eq in getattr(owner_state, 'equipment', []):
                    eq.uses_this_turn = 0
            for owner_id, eq in self._iter_equipment_targeting_player(player_id):
                eq_key = self._equipment_turn_start_key(eq)
                if eq_key not in early_owner_turn_start_equipment:
                    eq.turns_equipped += 1
                else:
                    continue
                effect_target_id = int(getattr(eq, 'effect_target', owner_id))
                if not (0 <= effect_target_id < len(self.players)):
                    effect_target_id = player_id
                if self._has_card_event(eq.card_def, 'target_turn_start') and self._run_card_event(
                        owner_id, eq.card_instance, 'target_turn_start', None,
                        {'source_id': owner_id, 'target_id': effect_target_id}):
                    continue
                if self._has_card_event(eq.card_def, 'owner_turn_start') and self._run_card_event(
                        owner_id, eq.card_instance, 'owner_turn_start', None,
                        {'source_id': owner_id, 'target_id': effect_target_id}):
                    continue
                if eq.def_id == 'Leaf':
                    ps.heal(2)
                    self.log_msg(f"{self.pn(player_id)}的叶子效果：+2H")
                elif eq.def_id == 'Yucca':
                    self._apply_yucca_turn_start_heal(player_id)
                elif eq.def_id == 'MagicLeaf':
                    ps.gain_magic(1)
                    self.log_msg(f"{self.pn(player_id)}的魔法叶效果：+1M")
                elif eq.def_id == 'MagicYucca':
                    ps.gain_magic(2)
                    self.log_msg(f"{self.pn(player_id)}的魔法丝兰效果：+2M")
                elif eq.def_id == 'Powder':
                    ps.gain_elixir(2)
                    self.log_msg(f"{self.pn(player_id)}的粉末效果：+2E")
                elif eq.def_id == 'GoldenLeaf':
                    self._draw_cards_with_v2_hooks(player_id, DRAW_PER_TURN, 'golden_leaf')
                    self.log_msg(f"{self.pn(player_id)}的黄金叶效果：补充手牌")
        finally:
            self._defer_turn_start_death_checks = False
        if ps.health <= 0:
            self._check_yggdrasil(player_id)
            self._check_game_over()
            if self.game_over:
                return
        # Foresight: allow replacing cards from hand
        if ps.foresight > 0 and ps.hand:
            max_replace = min(ps.foresight, len(ps.hand))
            self._pending_foresight = {'player_id': player_id, 'max_replace': max_replace}
            self.pending_choice = {
                'player_id': player_id,
                'choice_type': 'foresight_replace',
                'card': None,
                'max_replace': max_replace,
                'message': f'预知：选择最多{max_replace}张手牌替换',
            }

    def can_play_card(self, player_id: int, card: CardInstance):
        ok, reason = super().can_play_card(player_id, card)
        if not ok:
            return ok, reason
        if card.card_type == 'root' and len(self.players[player_id].equipment) >= URF_EQUIPMENT_LIMIT:
            return False, f'无限火力装备上限为{URF_EQUIPMENT_LIMIT}，请先售卖装备'
        return True, ''

    def play_card(self, player_id: int, card_instance_id: int, choice=None) -> dict:
        ps = self.players[player_id]
        card = ps.find_hand_card(card_instance_id)
        card_type = card.card_type if card else None
        extra_replenish_types = self._fusion_extra_replenish_types(player_id, card, choice)
        result = super().play_card(player_id, card_instance_id, choice)
        if result.get('success') and not result.get('ignored') and not result.get('needs_choice') and card_type:
            self._replenish_or_defer_for_response(
                player_id,
                [card_type, *extra_replenish_types],
                result,
            )
        return result

    def resolve_choice(self, player_id: int, choice: dict) -> dict:
        pending = self.pending_choice or {}
        pending_card = None
        card_type = None
        if pending.get('card'):
            try:
                pending_card = CardInstance.from_dict(pending['card'])
                card_type = pending_card.card_type
            except Exception:
                card_type = None
        extra_replenish_types = self._fusion_extra_replenish_types(player_id, pending_card, choice)
        result = super().resolve_choice(player_id, choice)
        if result.get('success') and not result.get('cancelled') and card_type:
            self._replenish_or_defer_for_response(
                player_id,
                [card_type, *extra_replenish_types],
                result,
            )
        return result

    def handle_response(self, responder_id: int, card_instance_id: Optional[int]) -> dict:
        deferred_replenish = getattr(self, '_urf_pending_response_replenish', None)
        self._urf_pending_response_replenish = None
        counter_type = None
        counter_instance_id = None
        if card_instance_id is not None and 0 <= responder_id < len(self.players):
            counter = self.players[responder_id].find_hand_card(card_instance_id)
            if counter:
                counter_type = counter.card_type
                counter_instance_id = counter.instance_id
        result = super().handle_response(responder_id, card_instance_id)
        if result.get('success') and isinstance(deferred_replenish, dict):
            source_player_id = deferred_replenish.get('player_id')
            source_card_types = deferred_replenish.get('card_types') or []
            if isinstance(source_player_id, int) and 0 <= source_player_id < len(self.players):
                self._replenish_card_types(source_player_id, source_card_types)
        if result.get('success') and counter_type and counter_instance_id is not None:
            if self.players[responder_id].find_hand_card(counter_instance_id) is None:
                self._draw_to_hand_by_type(responder_id, counter_type)
        return result

    def _effect_mimic(self, player_id: int, card: CardInstance, choice=None):
        ps = self.players[player_id]
        if choice and 'target_instance_id' in choice:
            target = ps.find_hand_card(choice['target_instance_id'])
            if target:
                if not self._pay_mimic_special_cost(player_id, target, card):
                    return
                copy_card = target.copy()
                copy_card.mimic_discount = 1
                if self.add_card_to_urf_hand(player_id, copy_card, log=False):
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}")
                else:
                    self.log_msg(f"{self.pn(player_id)}使用了{card.name_cn}，但手牌已满")

    def replace_hand_card(self, player_id: int, card_instance_id: int) -> dict:
        if self.phase != 'action' or self.current_player != player_id:
            return {'success': False, 'error': '不是你的回合'}
        ps = self.players[player_id]
        if not getattr(ps, 'urf_replace_available', True):
            return {'success': False, 'error': '本回合已经替换过手牌'}
        card = ps.find_hand_card(card_instance_id)
        if not card:
            return {'success': False, 'error': '卡牌不在手中'}
        new_card = self.create_infinite_card(
            card.card_type,
            player_id=player_id,
            excluded_def_ids={card.def_id},
        )
        if not new_card:
            return {'success': False, 'error': '当前没有不同的同类型牌可供替换'}
        card = ps.remove_hand_card(card_instance_id)
        if not card:
            return {'success': False, 'error': '卡牌不在手中'}
        ps.discard.append(card)
        added = self.add_card_to_urf_hand(player_id, new_card, log=False)
        type_name = CARD_TYPE_CN.get(card.card_type, card.card_type)
        if added:
            self.log_msg(f"{self.pn(player_id)}替换1张{type_name}牌")
        else:
            self.log_msg(f"{self.pn(player_id)}替换1张{type_name}牌，手牌已满，新牌进入弃牌堆")
        ps.urf_replace_available = False
        return {'success': True}

    def sell_equipment(self, player_id: int, equipment_instance_id: int) -> dict:
        if self.phase != 'action' or self.current_player != player_id:
            return {'success': False, 'error': '不是你的回合'}
        ps = self.players[player_id]
        if not getattr(ps, 'urf_sell_available', True):
            return {'success': False, 'error': '本回合已经售卖过装备'}
        eq = ps.find_equipment(equipment_instance_id)
        if not eq:
            return {'success': False, 'error': '装备不存在'}
        if 'indestructible' in eq.card_instance.flags:
            return {'success': False, 'error': '不可摧毁装备不能被售卖'}
        refund_e = (eq.card_def.cost_e + 1) // 2
        refund_m = (eq.card_def.cost_m + 1) // 2
        destroyed = self._destroy_equipment(player_id, eq, check_protection=False)
        if not destroyed:
            return {'success': False, 'error': '装备无法售卖'}
        ps.gain_elixir(refund_e)
        ps.gain_magic(refund_m)
        ps.urf_sell_available = False
        self.log_msg(f"{self.pn(player_id)}售卖{eq.card_def.name_cn}，回复{refund_e}E/{refund_m}M")
        return {'success': True}

    def get_public_state(self, for_player: int) -> dict:
        state = super().get_public_state(for_player)
        state['mode'] = 'urf'
        state['infinite_fire'] = True
        state['you']['deck_count'] = '∞'
        state['opponent']['deck_count'] = '∞'
        state['urf_replace_available'] = getattr(self.players[for_player], 'urf_replace_available', True)
        state['urf_sell_available'] = getattr(self.players[for_player], 'urf_sell_available', True)
        state['urf_hand_limit'] = URF_HAND_LIMIT
        return state
