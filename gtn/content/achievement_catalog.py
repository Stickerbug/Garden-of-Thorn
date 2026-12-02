"""Achievement definitions and their bundled translations."""

import gzip
import json
import os
import zlib


ACHIEVEMENT_DEFS = [
    {'id': 'games_10', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 I', 'name_en': 'Gardener Path I', 'description_cn': '完成10场有效对局。', 'description_en': 'Complete 10 valid matches.', 'target': 10, 'metric': 'games_played', 'reward_dew': 200},
    {'id': 'games_20', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 II', 'name_en': 'Gardener Path II', 'description_cn': '完成20场有效对局。', 'description_en': 'Complete 20 valid matches.', 'target': 20, 'metric': 'games_played', 'reward_dew': 300},
    {'id': 'games_50', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 III', 'name_en': 'Gardener Path III', 'description_cn': '完成50场有效对局。', 'description_en': 'Complete 50 valid matches.', 'target': 50, 'metric': 'games_played', 'reward_dew': 500},
    {'id': 'games_100', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 IV', 'name_en': 'Gardener Path IV', 'description_cn': '完成100场有效对局。', 'description_en': 'Complete 100 valid matches.', 'target': 100, 'metric': 'games_played', 'reward_dew': 800},
    {'id': 'games_200', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 V', 'name_en': 'Gardener Path V', 'description_cn': '完成200场有效对局。', 'description_en': 'Complete 200 valid matches.', 'target': 200, 'metric': 'games_played', 'reward_dew': 1200},
    {'id': 'games_500', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 VI', 'name_en': 'Gardener Path VI', 'description_cn': '完成500场有效对局。', 'description_en': 'Complete 500 valid matches.', 'target': 500, 'metric': 'games_played', 'reward_dew': 2000},
    {'id': 'games_1000', 'series': 'games', 'type': 'milestone', 'name_cn': '园丁之路 VII', 'name_en': 'Gardener Path VII', 'description_cn': '完成1000场有效对局。', 'description_en': 'Complete 1000 valid matches.', 'target': 1000, 'metric': 'games_played', 'reward_dew': 3500},
    {'id': 'cards_played_100', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 I', 'name_en': 'Cards in Motion I', 'description_cn': '累计成功打出100张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 100 cards, regardless of where they go afterward.', 'target': 100, 'metric': 'cards_played_total', 'reward_dew': 200},
    {'id': 'cards_played_500', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 II', 'name_en': 'Cards in Motion II', 'description_cn': '累计成功打出500张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 500 cards, regardless of where they go afterward.', 'target': 500, 'metric': 'cards_played_total', 'reward_dew': 600},
    {'id': 'cards_played_1000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 III', 'name_en': 'Cards in Motion III', 'description_cn': '累计成功打出1000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 1,000 cards, regardless of where they go afterward.', 'target': 1000, 'metric': 'cards_played_total', 'reward_dew': 900},
    {'id': 'cards_played_2000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 IV', 'name_en': 'Cards in Motion IV', 'description_cn': '累计成功打出2000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 2,000 cards, regardless of where they go afterward.', 'target': 2000, 'metric': 'cards_played_total', 'reward_dew': 1500},
    {'id': 'cards_played_5000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 V', 'name_en': 'Cards in Motion V', 'description_cn': '累计成功打出5000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 5,000 cards, regardless of where they go afterward.', 'target': 5000, 'metric': 'cards_played_total', 'reward_dew': 2500},
    {'id': 'cards_played_10000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 VI', 'name_en': 'Cards in Motion VI', 'description_cn': '累计成功打出10000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 10,000 cards, regardless of where they go afterward.', 'target': 10000, 'metric': 'cards_played_total', 'reward_dew': 3500},
    {'id': 'cards_played_20000', 'series': 'cards_played', 'type': 'milestone', 'name_cn': '花牌流转 VII', 'name_en': 'Cards in Motion VII', 'description_cn': '累计成功打出20000张牌，无论其打出后进入何处。', 'description_en': 'Successfully play 20,000 cards, regardless of where they go afterward.', 'target': 20000, 'metric': 'cards_played_total', 'reward_dew': 5000},
    {'id': 'damage_output_500', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 I', 'name_en': 'Overwhelming Force I', 'description_cn': '累计造成500点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 500 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 500, 'metric': 'damage_output_total', 'reward_dew': 250},
    {'id': 'damage_output_2000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 II', 'name_en': 'Overwhelming Force II', 'description_cn': '累计造成2000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 2,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 2000, 'metric': 'damage_output_total', 'reward_dew': 600},
    {'id': 'damage_output_10000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 III', 'name_en': 'Overwhelming Force III', 'description_cn': '累计造成10000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 10,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 10000, 'metric': 'damage_output_total', 'reward_dew': 1500},
    {'id': 'damage_output_50000', 'series': 'damage_output', 'type': 'milestone', 'name_cn': '摧枯拉朽 IV', 'name_en': 'Overwhelming Force IV', 'description_cn': '累计造成50000点伤害。被防御效果吸收及超过目标剩余H的伤害仍计入。', 'description_en': "Deal 50,000 total damage. Damage prevented by defensive effects and damage beyond a target's remaining H still count.", 'target': 50000, 'metric': 'damage_output_total', 'reward_dew': 3500},
    {'id': 'dodge_damage_100', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 I', 'name_en': 'Through the Flowers Untouched I', 'description_cn': '累计通过闪避免除100点物理伤害。', 'description_en': 'Prevent 100 physical damage with Dodge.', 'target': 100, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 250},
    {'id': 'dodge_damage_250', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 II', 'name_en': 'Through the Flowers Untouched II', 'description_cn': '累计通过闪避免除250点物理伤害。', 'description_en': 'Prevent 250 physical damage with Dodge.', 'target': 250, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 400},
    {'id': 'dodge_damage_500', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 III', 'name_en': 'Through the Flowers Untouched III', 'description_cn': '累计通过闪避免除500点物理伤害。', 'description_en': 'Prevent 500 physical damage with Dodge.', 'target': 500, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 600},
    {'id': 'dodge_damage_1000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 IV', 'name_en': 'Through the Flowers Untouched IV', 'description_cn': '累计通过闪避免除1000点物理伤害。', 'description_en': 'Prevent 1,000 physical damage with Dodge.', 'target': 1000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 900},
    {'id': 'dodge_damage_2000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 V', 'name_en': 'Through the Flowers Untouched V', 'description_cn': '累计通过闪避免除2000点物理伤害。', 'description_en': 'Prevent 2,000 physical damage with Dodge.', 'target': 2000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 1400},
    {'id': 'dodge_damage_5000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 VI', 'name_en': 'Through the Flowers Untouched VI', 'description_cn': '累计通过闪避免除5000点物理伤害。', 'description_en': 'Prevent 5,000 physical damage with Dodge.', 'target': 5000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 2400},
    {'id': 'dodge_damage_10000', 'series': 'dodge_damage', 'type': 'milestone', 'name_cn': '万花丛中过，片叶不沾身 VII', 'name_en': 'Through the Flowers Untouched VII', 'description_cn': '累计通过闪避免除10000点物理伤害。', 'description_en': 'Prevent 10,000 physical damage with Dodge.', 'target': 10000, 'metric': 'dodge_damage_prevented_total', 'reward_dew': 3500},
    {'id': 'wins_10', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 I', 'name_en': 'Blooming Wins I', 'description_cn': '赢得10场有效对局。', 'description_en': 'Win 10 valid matches.', 'target': 10, 'metric': 'wins', 'reward_dew': 250},
    {'id': 'wins_20', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 II', 'name_en': 'Blooming Wins II', 'description_cn': '赢得20场有效对局。', 'description_en': 'Win 20 valid matches.', 'target': 20, 'metric': 'wins', 'reward_dew': 400},
    {'id': 'wins_50', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 III', 'name_en': 'Blooming Wins III', 'description_cn': '赢得50场有效对局。', 'description_en': 'Win 50 valid matches.', 'target': 50, 'metric': 'wins', 'reward_dew': 700},
    {'id': 'wins_100', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 IV', 'name_en': 'Blooming Wins IV', 'description_cn': '赢得100场有效对局。', 'description_en': 'Win 100 valid matches.', 'target': 100, 'metric': 'wins', 'reward_dew': 1100},
    {'id': 'wins_200', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 V', 'name_en': 'Blooming Wins V', 'description_cn': '赢得200场有效对局。', 'description_en': 'Win 200 valid matches.', 'target': 200, 'metric': 'wins', 'reward_dew': 1800},
    {'id': 'wins_500', 'series': 'wins', 'type': 'milestone', 'name_cn': '胜利花枝 VI', 'name_en': 'Blooming Wins VI', 'description_cn': '赢得500场有效对局。', 'description_en': 'Win 500 valid matches.', 'target': 500, 'metric': 'wins', 'reward_dew': 3000},
    {'id': 'losses_10', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 I', 'name_en': 'Consolation Prize I', 'description_cn': '累计经历10场失败。', 'description_en': 'Accumulate 10 losses.', 'target': 10, 'metric': 'losses', 'reward_dew': 120},
    {'id': 'losses_20', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 II', 'name_en': 'Consolation Prize II', 'description_cn': '累计经历20场失败。', 'description_en': 'Accumulate 20 losses.', 'target': 20, 'metric': 'losses', 'reward_dew': 200},
    {'id': 'losses_50', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 III', 'name_en': 'Consolation Prize III', 'description_cn': '累计经历50场失败。', 'description_en': 'Accumulate 50 losses.', 'target': 50, 'metric': 'losses', 'reward_dew': 350},
    {'id': 'losses_100', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 IV', 'name_en': 'Consolation Prize IV', 'description_cn': '累计经历100场失败。', 'description_en': 'Accumulate 100 losses.', 'target': 100, 'metric': 'losses', 'reward_dew': 550},
    {'id': 'losses_200', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 V', 'name_en': 'Consolation Prize V', 'description_cn': '累计经历200场失败。', 'description_en': 'Accumulate 200 losses.', 'target': 200, 'metric': 'losses', 'reward_dew': 900},
    {'id': 'losses_500', 'series': 'losses', 'type': 'milestone', 'name_cn': '安慰奖 VI', 'name_en': 'Consolation Prize VI', 'description_cn': '累计经历500场失败。', 'description_en': 'Accumulate 500 losses.', 'target': 500, 'metric': 'losses', 'reward_dew': 1500},
    {'id': 'draws_1', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 I', 'name_en': 'Evenly Matched I', 'description_cn': '达成1场平局。', 'description_en': 'Finish 1 match in a draw.', 'target': 1, 'metric': 'draws', 'reward_dew': 100},
    {'id': 'draws_2', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 II', 'name_en': 'Evenly Matched II', 'description_cn': '累计达成2场平局。', 'description_en': 'Accumulate 2 draws.', 'target': 2, 'metric': 'draws', 'reward_dew': 250},
    {'id': 'draws_5', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 III', 'name_en': 'Evenly Matched III', 'description_cn': '累计达成5场平局。', 'description_en': 'Accumulate 5 draws.', 'target': 5, 'metric': 'draws', 'reward_dew': 400},
    {'id': 'draws_10', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 IV', 'name_en': 'Evenly Matched IV', 'description_cn': '累计达成10场平局。', 'description_en': 'Accumulate 10 draws.', 'target': 10, 'metric': 'draws', 'reward_dew': 650},
    {'id': 'draws_20', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 V', 'name_en': 'Evenly Matched V', 'description_cn': '累计达成20场平局。', 'description_en': 'Accumulate 20 draws.', 'target': 20, 'metric': 'draws', 'reward_dew': 1100},
    {'id': 'draws_30', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 VI', 'name_en': 'Evenly Matched VI', 'description_cn': '累计达成30场平局。', 'description_en': 'Accumulate 30 draws.', 'target': 30, 'metric': 'draws', 'reward_dew': 1800},
    {'id': 'draws_50', 'series': 'draws', 'type': 'milestone', 'name_cn': '五五开 VII', 'name_en': 'Evenly Matched VII', 'description_cn': '累计达成50场平局。', 'description_en': 'Accumulate 50 draws.', 'target': 50, 'metric': 'draws', 'reward_dew': 2600},
    {'id': 'first_win', 'type': 'battle', 'name_cn': '第一朵花', 'name_en': 'First Bloom', 'description_cn': '赢得第一场有效对局。', 'description_en': 'Win your first valid match.', 'target': 1, 'metric': 'wins', 'reward_dew': 150},
    {'id': 'first_1v1_win', 'type': 'mode', 'name_cn': '单挑胜者', 'name_en': 'Duel Winner', 'description_cn': '赢得一场1v1对局。', 'description_en': 'Win a 1v1 match.', 'target': 1, 'metric': 'mode_1v1_win', 'reward_dew': 200},
    {'id': 'first_2v2_win', 'type': 'mode', 'name_cn': '共同花园', 'name_en': 'Shared Garden', 'description_cn': '赢得一场2v2对局。', 'description_en': 'Win a 2v2 match.', 'target': 1, 'metric': 'mode_2v2_win', 'reward_dew': 250},
    {'id': 'first_random_deck_win', 'type': 'mode', 'name_cn': '随机也赢', 'name_en': 'Random Winner', 'description_cn': '赢得一场随机卡组对局。', 'description_en': 'Win a Random Deck match.', 'target': 1, 'retired': True, 'reward_dew': 200},
    {'id': 'first_urf_win', 'type': 'mode', 'name_cn': '火力压制', 'name_en': 'Firepower Victory', 'description_cn': '赢得一场无限火力对局。', 'description_en': 'Win an Infinite Fire match.', 'target': 1, 'retired': True, 'reward_dew': 200},
    {'id': 'backwater_win', 'type': 'battle', 'name_cn': '背水一战', 'name_en': 'Last Stand', 'description_cn': '1v1中，在无敌时击败对手。', 'description_en': 'In 1v1, defeat your opponent while invincible.', 'target': 1, 'metric': 'flag_backwater_win', 'reward_dew': 700},
    {'id': 'revive_leaf_win', 'type': 'battle', 'name_cn': '复苏之叶', 'name_en': 'Leaf of Revival', 'description_cn': '用世界树之叶复活玩家，并最终获胜。', 'description_en': 'Revive a player with Yggdrasil and win.', 'target': 1, 'metric': 'flag_revive_leaf_win', 'reward_dew': 700},
    {'id': 'no_thorn_win', 'type': 'battle', 'name_cn': '不靠攻击', 'name_en': 'No Thorns Needed', 'description_cn': '赢得一局，自己全局没有打出Thorn牌，且对方没有投降。', 'description_en': 'Win a match without playing Thorn cards and without the opponent surrendering.', 'target': 1, 'metric': 'flag_no_thorn_win', 'reward_dew': 500},
    {'id': 'one_hp_win', 'type': 'battle', 'name_cn': '起死回生', 'name_en': 'Back from the Brink', 'description_cn': '本局中曾经H降到5或以下，且没有触发过无敌，最后赢得对局。', 'description_en': 'Drop to 5 H or lower during a match without triggering invincibility, then win.', 'target': 1, 'metric': 'flag_one_hp_win', 'reward_dew': 600},
    {'id': 'last_one_win', 'type': 'battle', 'name_cn': '最后一人', 'name_en': 'Last One Standing', 'description_cn': '2v2中，队友前6回合阵亡后最终获胜。', 'description_en': 'In 2v2, win after your teammate is defeated within the first 6 rounds.', 'target': 1, 'metric': 'flag_last_one_win', 'reward_dew': 700},
    {'id': 'fire_30', 'type': 'battle', 'name_cn': '烧开水', 'name_en': 'Boiling Point', 'description_cn': '使一名敌方玩家拥有30或更多层灼烧。', 'description_en': 'Make an enemy have 30 or more Fire.', 'target': 1, 'metric': 'flag_fire_30', 'reward_dew': 400},
    {'id': 'poison_30', 'type': 'battle', 'name_cn': '绝命毒师', 'name_en': 'Poison Master', 'description_cn': '使一名敌方玩家拥有30或更多层中毒。', 'description_en': 'Make an enemy have 30 or more Poison.', 'target': 1, 'metric': 'flag_poison_30', 'reward_dew': 400},
    {'id': 'one_hit_60', 'type': 'battle', 'name_cn': '一击必杀', 'name_en': 'One-Hit Strike', 'description_cn': '一击造成60点或更多实际伤害。', 'description_en': 'Deal 60 or more actual damage in one hit.', 'target': 1, 'metric': 'flag_one_hit_60', 'reward_dew': 500},
    {'id': 'self_caused_death', 'type': 'battle', 'name_cn': '自刎归天', 'name_en': 'Self-Made End', 'description_cn': '因自己出牌导致的反伤或效果伤害死亡。', 'description_en': 'Die from reflected or effect damage caused by your own play.', 'target': 1, 'metric': 'flag_self_caused_death', 'reward_dew': 300},
    {'id': 'blitz_win', 'type': 'battle', 'name_cn': '闪电战', 'name_en': 'Blitz', 'description_cn': '在4回合内结束战斗并获胜。', 'description_en': 'Win within 4 rounds.', 'target': 1, 'metric': 'flag_blitz_win', 'reward_dew': 500},
    {'id': 'a_plus_win', 'type': 'battle', 'name_cn': 'A+', 'name_en': 'A+', 'description_cn': '获胜时H大于等于开局时H。', 'description_en': 'Win with H at least equal to your starting H.', 'target': 1, 'metric': 'flag_a_plus_win', 'reward_dew': 400},
    {'id': 'first_five_rounds_clean', 'type': 'battle', 'name_cn': '完美而潇洒的花花', 'name_en': 'Graceful Flower', 'description_cn': '对局前5回合H没有降低，并最终获胜。', 'description_en': 'Win after keeping your H from dropping during the first 5 rounds.', 'target': 1, 'metric': 'flag_first_five_rounds_clean', 'reward_dew': 450},
    {'id': 'fifteen_cards_turn', 'type': 'battle', 'name_cn': '无限？', 'name_en': 'Infinite?', 'description_cn': '一回合内打出15张或更多牌。', 'description_en': 'Play 15 or more cards in one turn.', 'target': 1, 'metric': 'flag_15_cards_turn', 'reward_dew': 600},
    {'id': 'fifteen_e_turn', 'type': 'battle', 'name_cn': '永恒', 'name_en': 'Eternity', 'description_cn': '一回合内回复15点或更多E。', 'description_en': 'Gain 15 or more E in one turn.', 'target': 1, 'metric': 'flag_15e_turn', 'reward_dew': 350},
    {'id': 'same_card_10', 'type': 'battle', 'name_cn': '钟爱', 'name_en': 'Favorite', 'description_cn': '在一局游戏中，使同一张卡牌进入弃牌堆7次或更多。', 'description_en': 'Make the same card instance enter the discard pile 7 or more times in one match.', 'target': 1, 'metric': 'flag_same_card_10', 'reward_dew': 700},
    {'id': 'heal_100', 'type': 'battle', 'name_cn': '重生', 'name_en': 'Rebirth', 'description_cn': '在一局中累计回复100点或更多H。', 'description_en': 'Heal 100 or more H in one match.', 'target': 1, 'metric': 'flag_heal_100', 'reward_dew': 400},
    {'id': 'same_name_streak_5', 'type': 'battle', 'name_cn': '重影', 'name_en': 'Afterimage', 'description_cn': '连续打出5张除轻以外的同名卡牌。', 'description_en': 'Play 5 cards with the same name in a row, excluding Light.', 'target': 1, 'metric': 'flag_same_name_streak_5', 'reward_dew': 500},
    {'id': 'perfect_zero_win_5', 'series': 'perfect_zero', 'type': 'battle', 'name_cn': '完美击杀', 'name_en': 'Perfect Kill', 'description_cn': '1v1中，使敌方H正好等于0获胜5次。', 'description_en': 'In 1v1, win with the enemy H exactly 0 five times.', 'target': 5, 'metric': 'flag_perfect_zero_win', 'reward_dew': 800},
    {'id': 'scrap_destroyer', 'type': 'battle', 'name_cn': '破铜烂铁', 'name_en': 'Scrap Breaker', 'description_cn': '1局内摧毁7个或更多装备。', 'description_en': 'Destroy 7 or more equipment in one match.', 'target': 1, 'metric': 'flag_equipment_destroy_7', 'reward_dew': 550},
    {'id': 'early_prevention', 'type': 'battle', 'name_cn': '防微杜渐', 'name_en': 'Early Prevention', 'description_cn': '一局内反制6次或更多。', 'description_en': 'Counter 6 or more times in one match.', 'target': 1, 'metric': 'flag_counter_6', 'reward_dew': 800},
    {'id': 'poison_fire_dual', 'type': 'battle', 'name_cn': '毒火双修', 'name_en': 'Poison and Fire', 'description_cn': '使一名敌方玩家同时拥有至少15层中毒和15层灼烧。', 'description_en': 'Make an enemy have at least 15 Poison and 15 Fire at the same time.', 'target': 1, 'metric': 'flag_poison_fire_dual_15', 'reward_dew': 750},
    {'id': 'fire_frost_dual', 'type': 'battle', 'name_cn': '冰火两重天', 'name_en': 'Two Heavens of Ice and Fire', 'description_cn': '使一名敌方玩家同时拥有至少10层灼烧和30层霜冻。', 'description_en': 'Make an enemy have at least 10 Fire and 30 Frost at the same time.', 'target': 1, 'metric': 'flag_fire_frost_dual', 'reward_dew': 800},
    {'id': 'barren_field', 'type': 'battle', 'name_cn': '寸草不生', 'name_en': 'Barren Field', 'description_cn': '使一名敌方玩家的手牌、抽牌堆、弃牌堆合计为10张或更少。', 'description_en': 'Make an enemy have 10 or fewer cards total in hand, deck, and discard.', 'target': 1, 'metric': 'flag_enemy_cards_10', 'reward_dew': 650},
    {'id': 'team_double_resources', 'type': 'battle', 'name_cn': '彼竭我盈', 'name_en': 'Their Exhaustion, Our Fullness', 'description_cn': '非2v2双人对局中，自己的H、E、M曾同时达到对手的2倍或更多。', 'description_en': 'In a non-2v2 two-player match, have your H, E, and M simultaneously reach at least twice your opponent’s values at any moment.', 'target': 1, 'metric': 'flag_team_double_resources', 'reward_dew': 600},
    {'id': 'enemy_attack_blocked_5', 'type': 'battle', 'name_cn': '转攻为守', 'name_en': 'Turn Attack to Defense', 'description_cn': '单局累计使一名敌方玩家获得过5或更多层禁攻。', 'description_en': 'In one match, make an enemy gain 5 or more total Attack Blocked layers.', 'target': 1, 'metric': 'flag_enemy_attack_blocked_5', 'reward_dew': 500},
    {'id': 'untargetable_3', 'type': 'battle', 'name_cn': '遁迹匿影', 'name_en': 'Vanish into Shadow', 'description_cn': '单局累计获得过3或更多层不可选中。', 'description_en': 'In one match, gain 3 or more total Untargetable layers.', 'target': 1, 'metric': 'flag_untargetable_3', 'reward_dew': 450},
    {'id': 'over_defense', 'type': 'battle', 'name_cn': '过度防御', 'name_en': 'Over Defense', 'description_cn': '对局中，自己曾经拥有20或更多层护甲。', 'description_en': 'Have 20 or more Armor at any point in a match.', 'target': 1, 'metric': 'flag_armor_20', 'reward_dew': 450},
    {'id': 'deep_roots', 'type': 'hidden', 'hidden': True, 'name_cn': '根系发达', 'name_en': 'Deep Roots', 'description_cn': '同时装备4个或更多装备。', 'description_en': 'Have 4 or more equipment at the same time.', 'target': 1, 'metric': 'flag_max_equipment_5', 'reward_dew': 500},
    {'id': 'calculated_finish', 'type': 'hidden', 'hidden': True, 'name_cn': '精打细算', 'name_en': 'Calculated Finish', 'description_cn': '1v1中，对手死亡时自己的E和M均为0。', 'description_en': 'In 1v1, win while your E and M are both 0 when the opponent dies.', 'target': 1, 'metric': 'flag_1v1_zero_resources_win', 'reward_dew': 750},
    {'id': 'enemy_6_statuses', 'type': 'hidden', 'hidden': True, 'name_cn': '狂乱的鸡尾酒', 'name_en': 'Mad Cocktail', 'description_cn': '使一名敌方玩家同时拥有6个或更多不同状态。', 'description_en': 'Make an enemy have 6 or more different statuses at once.', 'target': 1, 'metric': 'flag_enemy_6_statuses', 'reward_dew': 700},
    {'id': 'solo_status_25', 'type': 'hidden', 'hidden': True, 'name_cn': '为什么会变成这样呢？', 'name_en': 'How Did It Come to This?', 'description_cn': '在单人训练场，使双方玩家状态总数为30或更多。', 'description_en': 'In Solo Training, make both players have 30 or more total status types.', 'target': 1, 'metric': 'flag_solo_status_25', 'reward_dew': 600},
    {'id': 'creative_mode_mana_pool', 'type': 'easter_egg', 'hidden': True, 'invisible_until_unlocked': True, 'name_cn': '永恒魔力池', 'name_en': 'The Everlasting Guilty Pool', 'description_cn': '选择魔力加速配装后，在对局中使用拟态复制一张带有共生的拟态。', 'description_en': 'After choosing Magic Acceleration, use Mimic to copy a Mimic with Symbiosis.', 'target': 1, 'metric': 'flag_creative_mode_mana_pool', 'reward_dew': 800},
]


def _load_achievement_i18n() -> None:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'achievement_i18n.json')
    try:
        try:
            source = gzip.open(path + '.gz', 'rt', encoding='utf-8')
        except FileNotFoundError:
            source = open(path, 'r', encoding='utf-8')
        with source as handle:
            payload = json.load(handle)
    except (OSError, EOFError, ValueError, TypeError, zlib.error):
        return
    entries = payload.get('achievements') if isinstance(payload, dict) else {}
    if not isinstance(entries, dict):
        return
    for item in ACHIEVEMENT_DEFS:
        localized = entries.get(str(item.get('id') or ''))
        if not isinstance(localized, dict):
            continue
        names = localized.get('name') if isinstance(localized.get('name'), dict) else {}
        descriptions = localized.get('description') if isinstance(localized.get('description'), dict) else {}
        item['name_i18n'] = {
            lang: str(names.get(lang) or names.get('en') or names.get('zh') or item.get('name_en') or item.get('name_cn') or item.get('id') or '')
            for lang in ('zh', 'en', 'fr', 'ja')
        }
        item['description_i18n'] = {
            lang: str(descriptions.get(lang) or descriptions.get('en') or descriptions.get('zh') or item.get('description_en') or item.get('description_cn') or '')
            for lang in ('zh', 'en', 'fr', 'ja')
        }


_load_achievement_i18n()
ACHIEVEMENT_DEF_MAP = {item['id']: item for item in ACHIEVEMENT_DEFS}
