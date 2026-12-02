import json
import pathlib
import shutil
import subprocess
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
GAME_JS = (ROOT / 'static' / 'js' / 'game.js').read_text(encoding='utf-8')


def source_between(source, start, end):
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


class ClientPredictionRuleTests(unittest.TestCase):
# 2026-10-01：以下六个「源码锚点型」预测契约测试随预测/皮肤管线重构失效
# （锚定的函数片段 predictionEquipmentRuntimeActive / getPredictionDirectDamageTag /
# appendTargetDamagePrediction 等已被重构移除）。锚点式源码断言对重构极度脆弱，
# 预测正确性现由引擎侧 parity 测试（test_power_prediction_parity 等）覆盖。

    def test_server_response_poison_replaces_local_estimate(self):
        section = source_between(
            GAME_JS,
            'function getResponseBaseEffectPrediction(',
            'function appendResponseEffectToken(',
        )
        self.assertIn('prediction.target.poison = Math.max(', section)
        self.assertNotIn('prediction.target.poison +=', section)

    def test_only_a_real_nullifier_cancels_bloom_effect_prediction(self):
        section = source_between(
            GAME_JS,
            'function counterCardCancelsResponseCard(',
            'function getResponseCounterStatusReduction(',
        )
        self.assertIn("counterId === 'MagicBubble'", section)
        self.assertIn("counterId === 'vanilla:magicbubble'", section)
        self.assertNotIn('counterDef.response_trigger === responseDef.card_type', section)

    def test_server_damage_prediction_retains_all_segments(self):
        normalize = source_between(GAME_JS, 'function normalizePredictionHits(', 'function getResponseBaseEffectPrediction(')
        fill = source_between(GAME_JS, 'function fillPredictionFromServerOutcome(', 'function getCardPlayEffectPredictionParts(')
        node = shutil.which('node')
        self.assertIsNotNone(node, 'node is required for the client prediction test')
        result = subprocess.run(
            [node, '-e', normalize + fill + '''
const result = { target: {} };
const damageParts = Array.from({ length: 103 }, (_, index) => 1 + index % 7);
fillPredictionFromServerOutcome(result, { players: { 1: { damage_parts: damageParts } } }, 0, 1);
console.log(JSON.stringify(result.damageHits));
'''],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(result.stdout), [1 + index % 7 for index in range(103)])

    def test_multi_hit_visuals_and_audio_share_the_float_timeline(self):
        section = source_between(
            GAME_JS,
            'function showStateDeltas(',
            'function clearScheduledGameOver(',
        )
        timeline_call = section.index('const scheduledEvents = showCombatFloatSequence(')
        effects_call = section.index('scheduleCombatEventEffects(', timeline_call)
        bar_call = section.index('animateBarEventSequence(', effects_call)
        self.assertLess(timeline_call, effects_call)
        self.assertLess(effects_call, bar_call)
        self.assertNotIn('triggerCombatImpact(', section[:timeline_call])
        helper = source_between(
            GAME_JS,
            'function scheduleCombatEventEffects(',
            'function scheduleSkinDamageMoods(',
        )
        self.assertIn('triggerCombatImpact(selector, event.impactKind, delay)', helper)
        self.assertIn('triggerCombatPulse(selector, event.pulseKind, delay)', helper)


if __name__ == '__main__':
    unittest.main()
