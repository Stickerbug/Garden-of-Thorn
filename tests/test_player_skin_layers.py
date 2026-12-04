# -*- coding: utf-8 -*-
"""玩家形象贴图／装饰层及其存档兼容测试。"""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

import db


ROOT = Path(__file__).resolve().parents[1]
PLAYER_SKINS_JS = (ROOT / 'static/js/player-skins.js').read_text(encoding='utf-8')
PLAYER_SKINS_CSS = (ROOT / 'static/css/player-skins.css').read_text(encoding='utf-8')
STYLE_CSS = (ROOT / 'static/css/style.css').read_text(encoding='utf-8')
GAME_JS = (ROOT / 'static/js/game.js').read_text(encoding='utf-8')
STORY_JS = (ROOT / 'static/js/story.js').read_text(encoding='utf-8')
SUIKA_JS = (ROOT / 'static/js/minigame_suika.js').read_text(encoding='utf-8')
DIRECT_NODE = Path.home() / 'AppData/Local/Programs/Kimi/resources/resources/runtime/node.cmd'
NODE = str(DIRECT_NODE) if DIRECT_NODE.exists() else shutil.which('node')


def source_between(source, start, end):
    start_index = source.index(start)
    return source[start_index:source.index(end, start_index)]


class PlayerSkinConfigTests(unittest.TestCase):
    def test_valid_ids_and_legacy_configs_are_normalized(self):
        for skin_id in sorted(db.SKIN_IDS):
            normalized = db.normalize_skin_config({
                'primary_color': '#a1b2c3',
                'eye_shape': 'diamond',
                'skin_id': skin_id,
            })
            self.assertEqual(normalized, {
                'primary_color': '#A1B2C3',
                'eye_shape': 'diamond',
                'mouth_shape': 'original',
                'skin_id': skin_id,
            })
        legacy = db.normalize_skin_config({'primary_color': '#FFE763'})
        self.assertEqual(legacy['skin_id'], 'classic')
        camel_case = db.normalize_skin_config({'skinId': 'GHOST'})
        self.assertEqual(camel_case['skin_id'], 'ghost')
        from_json = db.normalize_skin_config('{"skin_id":"ghost"}')
        self.assertEqual(from_json['skin_id'], 'ghost')

    def test_unknown_or_unsafe_ids_fall_back_to_classic(self):
        for value in ('unknown', 'sprout', 'thorn', 'javascript:alert(1)', '../../secret', {'id': 'ghost'}):
            normalized = db.normalize_skin_config({'skin_id': value})
            self.assertEqual(normalized['skin_id'], 'classic')


@unittest.skipIf(NODE is None, '需要 Node.js 检查共享玩家皮肤目录')
def skin_block(skin_id):
    marker = "id: '%s'," % skin_id
    start = PLAYER_SKINS_JS.index(marker)
    end = PLAYER_SKINS_JS.find("id: '", start + len(marker))
    if end == -1:  # 最后一个皮肤后面没有下一个 id
        end = PLAYER_SKINS_JS.index('  ].map(', start)
    return PLAYER_SKINS_JS[start:end]

class PlayerSkinCatalogTests(unittest.TestCase):
    def test_shared_catalog_and_layer_markup(self):
        script = (
            'const vm = require("vm");\n'
            'globalThis.window = {};\n'
            f'vm.runInThisContext({json.dumps(PLAYER_SKINS_JS)});\n'
            'console.log(JSON.stringify({\n'
            '  ids: window.GTNPlayerSkins.definitions.map((item) => item.id),\n'
            '  definitions: window.GTNPlayerSkins.definitions,\n'
            '  fixedColorIds: window.GTNPlayerSkins.definitions.filter((item) => item.fixedColor).map((item) => item.id),\n'
            '  invalid: window.GTNPlayerSkins.normalize("../../secret"),\n'
            '  classic: window.GTNPlayerSkins.renderLayers("classic"),\n'
            '  ghost: window.GTNPlayerSkins.renderLayers("ghost"),\n'
            '  facelessSvg: decodeURIComponent(window.GTNPlayerSkins.textureUrl("faceless", "#123456", "#654321").split(",").slice(1).join(",")),\n'
            '  ghostColor: window.GTNPlayerSkins.textureUrl("ghost", "#123456", "#654321"),\n'
            '  corruptedColor: window.GTNPlayerSkins.textureUrl("corrupted", "#123456", "#654321"),\n'
            '  eyelessClasses: window.GTNPlayerSkins.layerClass("nazar"),\n'
            '  rotations: [\n'
            '    window.GTNPlayerSkins.lookRotation({ x: 0.707, y: -0.707 }),\n'
            '    window.GTNPlayerSkins.lookRotation({ x: 1, y: 0 }),\n'
            '    window.GTNPlayerSkins.lookRotation({ x: 0, y: 1 }),\n'
            '  ],\n'
            '}));\n'
        )
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cjs', prefix='tmp_player_skins_',
            dir=ROOT, delete=False, encoding='utf-8',
        ) as script_file:
            script_path = Path(script_file.name)
            script_file.write(script)
        try:
            try:
                completed = subprocess.run(
                    [NODE, str(script_path)], capture_output=True,
                    text=True, encoding='utf-8', timeout=20,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
                output = completed.stdout
            except subprocess.TimeoutExpired as exc:
                # eventlet 接管 subprocess/time 后，已完成进程也可能抛出负剩余时间。
                if not exc.stdout:
                    self.fail(f'Node 未返回皮肤目录：{exc.stderr or "无错误输出"}')
                output = exc.stdout
        finally:
            script_path.unlink(missing_ok=True)
        result = json.loads(output)
        self.assertEqual(set(result['ids']), db.SKIN_IDS)
        self.assertEqual(set(result['fixedColorIds']), {
            'corrupted', 'mark', 'nazar',
            'centipede_head', 'desert_centipede_head', 'evil_centipede_head',
            'tower_curse_ironclad', 'tower_curse_silent', 'tower_curse_defect',
            'tower_curse_necrobinder', 'tower_curse_regent',
        })
        self.assertEqual(result['invalid'], 'classic')
        self.assertEqual(result['classic'], '')
        self.assertIn('fill="#123456"', result['facelessSvg'])
        self.assertIn('stroke="#654321"', result['facelessSvg'])
        self.assertNotIn('__FILL__', result['facelessSvg'])
        self.assertNotIn('__STROKE__', result['facelessSvg'])
        self.assertTrue(result['ghostColor'].startswith('data:image/svg+xml'))
        self.assertRegex(result['corruptedColor'], r'^/static/assets/player-avatars/corrupted-body\.svg\?v=[0-9]+$')
        self.assertEqual(result['ghost'].count('skin-texture-layer'), 1)
        self.assertEqual(result['ghost'].count('skin-decoration-layer'), 0)
        self.assertIn('skin-hide-eyes', result['eyelessClasses'])
        self.assertIn('skin-hide-mouth', result['eyelessClasses'])
        for actual, expected in zip(result['rotations'], (-45, 0, 90)):
            self.assertAlmostEqual(actual, expected, places=6)
        for definition in result['definitions']:
            if definition['id'] in {'faceless', 'ghost', 'brain_damage', 'right_angle'}:
                self.assertTrue(definition.get('art'), definition['id'])
            if definition['id'] in {
                'corrupted', 'mark', 'nazar',
                'centipede_head', 'desert_centipede_head', 'evil_centipede_head',
            }:
                self.assertFalse(definition.get('art'), definition['id'])
            for key in ('texture', 'decoration'):
                relative = definition[key]
                if not relative:
                    continue
                path = ROOT / 'static' / relative.removeprefix('/static/')
                # 所有共享目录资源必须位于 static 内，不能逃逸到工作区外。
                self.assertTrue(path.is_file(), relative)
                svg = ET.parse(path).getroot()
                self.assertTrue(svg.attrib.get('viewBox'), relative)


class PlayerSkinRenderingContractTests(unittest.TestCase):
    def test_all_player_pages_load_shared_catalog_and_styles(self):
        for relative, renderer in (
            ('templates/index.html', 'game.js'),
            ('templates/story.html', 'story.js'),
            ('templates/minigame_suika.html', 'minigame_suika.js'),
            ('templates/feedback_center.html', 'feedback_center.js'),
            ('templates/adminpage.html', 'admin.js'),
            ('templates/admin_stats.html', 'admin.js'),
        ):
            page = (ROOT / relative).read_text(encoding='utf-8')
            self.assertIn('/static/css/player-skins.css', page, relative)
            self.assertLess(page.index('/static/js/player-skins.js'), page.index(f'/static/js/{renderer}'), relative)
        index = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
        self.assertIn('id="skin-preset-list"', index)
        self.assertIn('role="radiogroup"', index)

    @unittest.skipIf(NODE is None, 'Node is required for the shared face renderer')
    def test_classic_face_geometry_is_shared_by_all_visible_presets_in_both_shells(self):
        subprocess.run([NODE, '-'], cwd=ROOT, check=True, text=True, input=r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const window = { document: { documentElement: { dataset: {} } } };
vm.runInNewContext(fs.readFileSync('static/js/player-skins.js', 'utf8'), { window });
const skins = window.GTNPlayerSkins;
const { eye, mouth } = skins.faceGeometry('oval', 'original');
assert.deepEqual([eye.width, eye.height, eye.top, eye.inset], [14.5, 27.2, 25.9, 27.75]);
assert.deepEqual([mouth.top, mouth.stroke, mouth.scaleX, mouth.scaleY], [65.25, 6.6, 1.06, 1.02]);
for (const uiShell of ['standard', 'experimental']) {
    window.document.documentElement.dataset.uiShell = uiShell;
    for (const id of ['classic', 'ghost', 'right_angle', 'brain_damage', 'mark', 'corrupted']) {
        const markup = skins.renderSkinAvatarMarkup(skins.normalizeSkinConfig({ skin_id: id }));
        assert.ok(markup.includes(`skin-preset-${id}`));
        assert.ok(markup.includes(`--skin-eye-width:${eye.width}%;--skin-eye-height:${eye.height}%;--skin-eye-top:${eye.top}%;--skin-eye-inset:${eye.inset}%;`));
        assert.ok(markup.includes(`--skin-mouth-top:${mouth.top}%;--skin-mouth-stroke:${mouth.stroke};`));
        assert.ok(markup.includes(skins.skinMouthPathAt(0)));
    }
}
assert.equal(skins.get('right_angle').faceRotate, -90);
assert.equal(skins.get('brain_damage').faceRotate, 18);
assert.ok(skins.get('corrupted').fixedColor);
for (const [id, filename] of [
    ['ghost', 'ghost-body.svg'], ['faceless', 'faceless-body.svg'],
    ['right_angle', 'right-angle-body.svg'], ['brain_damage', 'brain-damage-body.svg'],
]) {
    const [_, encodedArt] = skins.textureUrl(id).split(',');
    const standalone = fs.readFileSync(`static/assets/player-avatars/${filename}`, 'utf8');
    for (const svg of [decodeURIComponent(encodedArt), standalone]) {
        const size = Number(svg.match(/viewBox="0 0 (\S+) /)[1]);
        const stroke = Number(svg.match(/stroke-width="([^"]+)"/)[1]);
        assert.ok(Math.abs(stroke / size * 100 - skins.SKIN_RIM_PERCENT) < 0.005, id);
        if (id === 'ghost') {
            assert.equal([...svg.matchAll(/opacity="[^"]+"/g)].length, 1);
            assert.ok(svg.includes('<g opacity=".1">'));
        }
    }
}
for (const id of ['cat', 'smirk', 'angry']) {
    const svg = fs.readFileSync(`static/assets/mouth-styles/${id}.svg`, 'utf8');
    const stroke = Number(svg.match(/stroke-width="([^"]+)"/)[1]);
    assert.ok(Math.abs(stroke - mouth.stroke * mouth.scaleY) < 0.005, id);
    assert.equal(skins.faceGeometry('oval', id).mouth.stroke, mouth.stroke);
}
''')

    def test_fixed_color_skins_use_original_palette(self):
        self.assertEqual(PLAYER_SKINS_JS.count('fixedColor: true'), 11)
        self.assertIn('get(selected).fixedColor', GAME_JS)
        self.assertNotIn('get(selected).bodyArt', GAME_JS)
        self.assertIn('renderLayers(skin.skin_id, { mainColor, borderColor: border }', PLAYER_SKINS_JS)
        self.assertIn('window.GTNPlayerSkins.textureUrl', SUIKA_JS)

    def test_main_renderer_preserves_dynamic_face_and_battle_states(self):
        renderer = source_between(GAME_JS, 'function renderSkinAvatar', 'function renderSkinPresetList')
        for marker in ('renderSkinAvatarMarkup', 'damageMood', 'is-defeated'):
            self.assertIn(marker, renderer)
        for marker in ('skinLayers', 'skin-eye-left', 'skin-mouth-line', 'is-corrupted'):
            self.assertIn(marker, PLAYER_SKINS_JS)
        self.assertIn('renderSkinAvatarMarkup(skin, {', STORY_JS)
        self.assertIn('renderSkinAvatarMarkup(seatSkin)', STORY_JS)
        self.assertIn("setAttribute('d', skinMouthPathAt(amount))", STORY_JS)
        texture = SUIKA_JS.index('target.drawImage(playerSkinTexture')
        face = SUIKA_JS.index('drawSkinFace(', texture)
        decoration = SUIKA_JS.index('target.drawImage(playerSkinDecoration', face)
        self.assertLess(texture, face)
        self.assertLess(face, decoration)

    def test_eyeless_and_mouthless_skins_hide_dynamic_face(self):
        for skin_id in (
            'faceless', 'nazar', 'centipede_head', 'desert_centipede_head', 'evil_centipede_head',
            'tower_curse_ironclad', 'tower_curse_silent', 'tower_curse_defect',
            'tower_curse_necrobinder', 'tower_curse_regent',
        ):
            self.assertIn(f"id: '{skin_id}'", PLAYER_SKINS_JS)
        self.assertEqual(PLAYER_SKINS_JS.count('hideEyes: true'), 10)
        self.assertEqual(PLAYER_SKINS_JS.count('hideMouth: true'), 10)
        self.assertIn('skin-hide-eyes', PLAYER_SKINS_CSS)
        self.assertIn('skin-hide-mouth', PLAYER_SKINS_CSS)
        self.assertIn('rotate(var(--skin-look-rotate', PLAYER_SKINS_CSS)
        self.assertIn('if (!definition?.hideEyes || !definition?.hideMouth)', SUIKA_JS)
        self.assertIn('!definition?.hideEyes, !definition?.hideMouth', SUIKA_JS)
        self.assertIn('function lookRotation', PLAYER_SKINS_JS)
        self.assertIn('setAvatarLook(avatar, { x: dx, y: dy });', STORY_JS)

    def test_centipede_textures_are_calibrated_to_face_mouse(self):
        for skin_id in ('centipede_head', 'desert_centipede_head', 'evil_centipede_head'):
            self.assertRegex(PLAYER_SKINS_JS, rf"id: '{skin_id}',[\s\S]{{0,700}}?textureRotate: 90")
        self.assertEqual(PLAYER_SKINS_JS.count('textureRotate: 90'), 3)
        self.assertIn('--skin-texture-rotate', PLAYER_SKINS_JS)
        self.assertIn('transform: rotate(var(--skin-texture-rotate', PLAYER_SKINS_CSS)
        self.assertIn('const textureRotate = Number(definition?.textureRotate)', SUIKA_JS)

    @unittest.skipIf(NODE is None, 'Node is required for the avatar turn timing test')
    def test_centipede_turn_eases_across_the_angle_wrap_and_respects_reduced_motion(self):
        subprocess.run([NODE, '-'], cwd=ROOT, check=True, text=True, input=r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let now = 0;
let nextId = 0;
let reduced = false;
const frames = new Map();
const window = { GTNMotion: { isReduced: () => reduced } };
vm.runInNewContext(fs.readFileSync('static/js/player-skins.js','utf8'), {
    window, performance: { now: () => now },
    requestAnimationFrame: (fn) => { frames.set(++nextId, fn); return nextId; },
    cancelAnimationFrame: (id) => frames.delete(id),
});
const skins = window.GTNPlayerSkins;
const before = {x: -1, y: 0.017};
const after = {x: -1, y: -0.017};
for (const id of ['centipede_head', 'desert_centipede_head', 'evil_centipede_head']) {
    const classes = skins.layerClass(id).trim().split(/\s+/);
    classes.contains = (value) => classes.includes(value);
    const initial = skins.lookRotation(before, id);
    const style = new Map([['--skin-look-rotate', `${initial}deg`]]);
    const avatar = { classList: classes, dataset: {}, isConnected: true, style: {
        getPropertyValue: (name) => style.get(name),
        setProperty: (name, value) => style.set(name, value),
    } };
    const angle = () => parseFloat(style.get('--skin-look-rotate'));
    function advance(ms) {
        now += ms;
        const scheduled = Array.from(frames.values());
        frames.clear();
        for (const frame of scheduled) frame(now);
    }
    skins.setAvatarLook(avatar, after);
    assert.equal(angle(), initial);
    advance(60);
    assert.ok(angle() > initial && angle() < 226);
    advance(220);
    assert.ok(Math.abs(angle() - (skins.lookRotation(after,id) + 360)) < 0.05);
    assert.equal(frames.size, 0);
    reduced = true;
    skins.setAvatarLook(avatar, {x: 1, y: 0});
    assert.equal(angle(), 45);
    assert.equal(frames.size, 0);
    reduced = false;
}
''')

    def test_corruption_only_recolors_the_worn_skin(self):
        # 腐化 = 只把可改色皮肤的主色换成腐化色；固定色皮肤不参与任何腐化表现。
        renderer = source_between(GAME_JS, 'function renderSkinAvatar', 'function renderSkinPresetList')
        self.assertIn("const SKIN_CORRUPTION_COLOR = '#BF2D29';", GAME_JS)
        self.assertIn('const corruptionRecolor = corrupted && !isPhelren && !skinDefinition?.fixedColor;', renderer)
        self.assertIn('corruptionRecolor ? SKIN_CORRUPTION_COLOR : skin.primary_color', renderer)
        # 固定色皮肤连 is-corrupted 类都不加，任何旧样式都不会命中。
        self.assertIn(
            "corrupted: corrupted && (isPhelren || corruptionRecolor)",
            renderer,
        )
        # 旧的整块红底、白五官、光环与入场动画全部移除，只保留 Phelren 的透明帧规则。
        self.assertNotIn('.skin-avatar.is-corrupted,', STYLE_CSS)
        self.assertNotIn('.skin-avatar.is-corrupted.skin-has-body-art', STYLE_CSS)
        self.assertNotIn('skin-corruption-animate', STYLE_CSS)
        self.assertNotIn('@keyframes skinCorruption', STYLE_CSS)
        self.assertIn('.skin-avatar.phelren-avatar.is-corrupted {', STYLE_CSS)

    def test_corruption_field_tints_the_whole_screen(self):
        # 任意玩家装备并激活腐化时，整个战斗界面叠浅红遮罩，对所有皮肤生效。
        render = source_between(GAME_JS, 'function renderGame(data)', 'function renderGameOver(data)')
        self.assertIn("document.body.classList.toggle('has-corruption-field'", render)
        self.assertIn('.some(player => playerHasCorruptionEquipment(player))', render)
        self.assertIn("document.body.classList.remove('has-corruption-field');", GAME_JS)
        overlay = source_between(STYLE_CSS, 'body.has-corruption-field::after {', '}')
        self.assertIn('position: fixed;', overlay)
        self.assertIn('ellipse farthest-corner at 50% 50%', overlay)
        self.assertIn('rgba(191, 45, 41, 0.250) 0%', overlay)
        self.assertIn('rgba(191, 45, 41, 0.700) 100%', overlay)
        self.assertNotIn('opacity:', overlay)
        self.assertIn('pointer-events: none;', overlay)

    def test_css_keeps_texture_below_face_and_decoration_above_it(self):
        self.assertIn('.skin-avatar .skin-texture-layer', PLAYER_SKINS_CSS)
        self.assertIn('.skin-avatar .skin-decoration-layer', PLAYER_SKINS_CSS)
        self.assertIn('z-index: 1;', source_between(PLAYER_SKINS_CSS, '.skin-avatar .skin-texture-layer {', '}'))
        face = source_between(PLAYER_SKINS_CSS, '.skin-avatar .skin-face {', '}')
        self.assertIn('z-index: 2;', face)
        self.assertIn('.skin-avatar .skin-decoration-layer {\n  z-index: 3;', PLAYER_SKINS_CSS)


    def test_eyeless_skins_rotate_towards_the_cursor(self):
        # 所有藏眼睛的皮肤（包括整身贴图的塔之诅咒系列）都要随鼠标转向；
        # 不能按 skin-has-body-art 排除，否则整类皮肤都会失去旋转。
        selector = '.skin-avatar.skin-hide-eyes {'
        self.assertIn(selector, PLAYER_SKINS_CSS)
        self.assertNotIn(':not(.skin-has-body-art)', PLAYER_SKINS_CSS)
        rule = source_between(PLAYER_SKINS_CSS, selector, '}')
        self.assertIn('rotate(var(--skin-look-rotate, 0deg))', rule)
        self.assertIn('transform-origin: 50% 50%;', rule)


    def test_only_centipede_skins_shift_the_rotation_origin(self):
        # 常规头像 0° 就是正右方；只有横着画的蜈蚣系列补 45°，让默认视线回到正位。
        self.assertIn('function lookRotation(look, skinValue)', PLAYER_SKINS_JS)
        self.assertIn('const offset = Number(get(skinValue).lookRotateOffset) || 0;', PLAYER_SKINS_JS)
        self.assertIn('Math.atan2(y, x) * 180 / Math.PI + offset;', PLAYER_SKINS_JS)
        self.assertNotIn('* 180 / Math.PI + 45;', PLAYER_SKINS_JS)
        for skin_id in ('centipede_head', 'desert_centipede_head', 'evil_centipede_head'):
            self.assertIn('lookRotateOffset: 45,', skin_block(skin_id))
        # 塔之诅咒五款整身立绘以「鼠标正上方 = 立正」为正位，补 90°。
        for skin_id in ('tower_curse_ironclad', 'tower_curse_silent', 'tower_curse_defect',
                        'tower_curse_necrobinder', 'tower_curse_regent'):
            self.assertIn('lookRotateOffset: 90,', skin_block(skin_id))
        # 其余「藏眼睛」皮肤（无脸、邪眼）同样以正上方为 0°。
        for skin_id in ('faceless', 'nazar'):
            self.assertIn('lookRotateOffset: 90,', skin_block(skin_id))
        self.assertIn('skinLookCssVars(look, mirrorX, skin.skin_id, !!eyeArt)', PLAYER_SKINS_JS)
        self.assertIn('setAvatarLook(avatar, look);', GAME_JS)
        self.assertIn('lookRotation(PLAYER_LOOK, playerSkin.skin_id)', SUIKA_JS)

if __name__ == '__main__':
    unittest.main()
