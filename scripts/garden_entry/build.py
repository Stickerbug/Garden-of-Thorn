"""Regenerate the SVG geometry and button coordinates with this script.

Run python3 scripts/garden_entry/build.py from the checkout. The committed
SVG files supply the painted scenery. All furniture and button faces are
projected again from mesh.py, with no runtime dependency on the generator.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from mesh import SETUPS, Stage, render

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / 'static/assets/entry'
SCRIPT = ROOT / 'static/js/experimental-entry.js'
STYLE = ROOT / 'static/css/experimental-entry.css'
NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', NS)


def q(tag):
    return f'{{{NS}}}{tag}'


def add(parent, tag, **attributes):
    return ET.SubElement(parent, q(tag), {k.replace('_', '-'): str(v) for k, v in attributes.items()})


# The clip keeps the landscape window and excludes the old desk, frames and signs.
WINDOW = {
    'wide': 'M463 0H870V51H544L528 49L485 48L463 78L468 92L469 176L459 215L488 224V301H250V137L323 40Z',
    'portrait': 'M0 0H214L283 14L315 66V221L288 246L297 293H57L0 341Z',
}

HILLS = {
    'wide': [
        ('#50a197', 'M0 202L125 138L237 190L467 103L584 174L751 116L960 158V370H0Z'),
        ('#407e62', 'M0 228Q82 190 156 209L321 225L486 246L548 167L648 196L771 130L960 141V400H0Z'),
        ('#366b4a', 'M0 237Q69 212 146 218Q181 205 240 221L491 263Q515 220 562 224Q578 193 625 204Q657 160 694 187Q727 149 765 183Q798 154 824 171Q878 137 908 166Q933 139 960 150V403H0Z'),
        ('#4c8147', 'M0 256Q70 229 124 246Q142 212 180 230L277 275L474 306L517 298Q557 270 599 280Q634 257 667 282Q695 245 736 264Q760 240 795 256Q820 230 850 248Q890 220 925 248Q944 230 960 243V410H0Z'),
        ('#679241', 'M0 282Q38 258 77 266Q94 240 143 254Q162 251 188 271L471 318L586 326Q618 306 642 320Q668 287 699 311Q743 289 772 309Q813 280 853 300Q902 268 937 292L960 281V427H0Z'),
    ],
    'portrait': [
        ('#4d9398', 'M0 206L109 143L196 195L290 150L420 185L600 127V375H0Z'),
        ('#477d5d', 'M0 225Q41 197 98 210Q158 186 221 225L290 203L415 163L515 198L600 187V378H0Z'),
        ('#488049', 'M0 247Q42 226 73 240Q108 219 151 232Q200 210 268 239Q300 215 318 209Q346 185 377 195Q399 181 419 193Q468 176 502 204Q536 182 557 195Q583 178 600 184V410H0Z'),
        ('#698c45', 'M0 290Q39 261 79 274Q149 246 200 264L275 269Q310 254 341 247Q375 227 411 242Q447 219 470 231Q512 214 538 235Q574 223 600 233V430H0Z'),
        ('#4f693c', 'M0 650H600V800H0Z'),
        ('#6b7d42', 'M0 733Q74 689 134 732Q170 706 217 740Q263 727 306 763Q370 730 425 746Q477 716 518 733Q556 714 600 731V800H0Z'),
    ],
}

def points(camera, world):
    return ' '.join(f'{sx:.2f},{sy:.2f}' for sx, sy in map(camera.project, world))


def draw_arbor(svg, name):
    camera = SETUPS[name]['camera']
    frame = add(svg, 'g', id='arbor', stroke='#623920', stroke_width=1.45, stroke_linejoin='round')

    def face(coords, fill):
        add(frame, 'polygon', points=points(camera, coords), fill=fill)

    def block(x0, x1, y0, y1, z0, z1):
        plane_y = y0 if y0 > camera.eye_height else y1
        if y0 > camera.eye_height or y1 < camera.eye_height:
            face([(x0,plane_y,z0),(x1,plane_y,z0),(x1,plane_y,z1),(x0,plane_y,z1)], '#9e592b')
        if x0 * x1 > 0:
            x = x0 if x0 > 0 else x1
            face([(x,y0,z0),(x,y0,z1),(x,y1,z1),(x,y1,z0)], '#8d4a24')
        face([(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0)], '#cb7835')

    if name == 'wide':
        z = 3.57
        block(-1.90,-1.76,-.22,1.07,z,z+.115)
        block(-1.29,-1.14,-.22,1.07,z,z+.115)
        block(-2.16,-.30,1.01,1.14,z,z+.165)
        face([(-1.15,.65,z),(-.81,1.012,z),(-.70,1.012,z),(-1.15,.52,z)], '#c57633')
        face([(-1.15,.52,z),(-.70,1.012,z),(-.68,1.012,z+.07),(-1.15,.52,z+.07)], '#8b4a24')
        block(-1.30,-1.14,1.015,1.137,z-.46,z)
    else:
        z = 4.44
        block(.225,.397,-.28,1.46,z,z+.13)
        block(.22,1.89,1.39,1.53,z,z+.15)
        p = lambda x,y: points(camera, [(x,y,z)])
        curve = (f'M{p(-.46,1.51)} L{p(-.25,1.51)} '
            f'C{p(.12,1.41)} {p(.286,1.218)} {p(.393,1.005)} L{p(.266,.985)} '
            f'C{p(.156,1.20)} {p(-.079,1.40)} {p(-.46,1.51)}Z')
        add(frame, 'path', d=curve, fill='#d78735')


def masonry(svg, name):
    """Lay masonry joints on a vertical world plane before projection."""
    camera = SETUPS[name]['camera']
    wall = add(svg, 'g', id='garden-wall', stroke='#736650', stroke_width=1.1, stroke_linejoin='round')
    x0, x1, low, high, z, cols, rows = {
        'wide': (-2.16,-1.20,-.10,.29,3.88,5,3),
        'portrait': (.42,2.15,.00,1.53,4.70,6,8),
    }[name]
    add(wall, 'polygon', points=points(camera, [(x0,low,z),(x1,low,z),(x1,high,z),(x0,high,z)]),fill='#777064')
    step_x, step_y = (x1-x0)/cols, (high-low)/rows
    shades = ('#968b75','#a39881','#908574','#877f70','#aca18b')
    for j in range(rows):
        y = low + j*step_y
        for i in range(cols+1):
            x = x0 + (i-(j%2)*.48)*step_x
            left, right = max(x0,x), min(x+step_x,x1)
            if left >= right:
                continue
            paths = [(left+.006,y+.006,z),(right-.006,y+.006,z),
                     (right-.006,y+step_y-.006,z),(left+.006,y+step_y-.006,z)]
            add(wall,'polygon',points=points(camera,paths),fill=shades[(13*i+7*j)%len(shades)])


def join_scenery(svg, name):
    layer = add(svg, 'g', id='scenery-edges')
    if name == 'wide':
        for fill, d in [
            ('#307451', 'M828 0H960V63Q945 76 925 61Q908 78 882 63Q864 77 837 66Q813 67 800 50Q834 32 828 0Z'),
            ('#669232', 'M865 0H960V20Q949 33 931 22Q922 43 900 33Q890 51 869 38Q859 40 833 31Q850 23 865 0Z'),
            ('#2e7774','M490 63L508 113L503 112L522 158L514 155L534 188L474 210L442 189L459 172L453 174L478 124L469 129Z'),
            ('#388455','M485 157Q515 143 527 169Q544 161 559 188Q575 178 585 204Q554 230 530 223Q507 241 463 221Q478 207 467 193Q458 170 485 157Z'),
            ('#487e44','M480 199Q504 184 522 197Q545 187 559 211Q585 204 596 239Q576 248 562 246Q545 266 511 248Q483 267 462 247Q448 243 446 232Q454 218 480 199Z'),
            ('#528b42','M476 237Q500 226 514 247Q522 232 541 244Q556 242 567 261Q590 249 598 278L585 320H466Q470 310 448 302Q439 292 452 281Q440 272 458 260Q445 249 476 237Z'),
            ('#6b983e','M456 281Q475 276 486 289Q493 272 512 276Q532 267 542 287Q565 280 581 294L570 313H454Q451 299 456 281Z'),
        ]:
            add(layer,'path',d=d,fill=fill)
    else:
        for fill, d in [
            ('#879077','M143 774Q171 751 236 748Q257 752 256 768Q215 784 180 784Q161 782 143 774Z'),
            ('#969a81','M234 733Q265 712 322 714Q365 711 379 733Q367 751 309 753Q256 755 234 733Z'),
            ('#8d927c','M278 781Q318 753 367 757Q393 759 410 779L401 799H267Z'),
        ]:
            add(layer,'path',d=d,fill=fill,stroke='#5f6952',stroke_width=1.4)

VINES = {
    'wide': (
        'M-15 372C62 354 22 298 50 258C94 195 109 186 68 146C26 109 24 52 22-13 M55 241Q94 242 129 211 M79 157Q107 136 146 129 M36 86Q23 68-10 56 M69 66Q105 39 152 26Q171 15 205 9',
        [(19,348,-66),(37,337,43),(59,320,94),(29,304,-88),(49,288,38),(52,269,-64),
         (67,257,104),(84,243,73),(116,218,37),(45,237,-71),(62,210,-53),(84,199,45),
         (95,181,85),(67,161,-59),(83,155,123),(106,140,66),(131,134,82),(49,125,-38),
         (43,100,124),(32,80,-68),(26,66,171),(48,65,71),(73,58,95),(82,45,122),
         (105,37,88),(123,33,130),(146,24,168),(179,19,143),(194,13,124)]),
    'portrait': (
        'M592 22Q547 35 512 24Q470 15 440-5 M586 105Q560 84 530 88 M342 55Q389 39 405 13',
        [(588,23,125),(567,29,151),(541,27,195),(512,23,120),(488,21,152),(467,12,188),
         (585,104,113),(557,90,186),(538,90,-70),(345,54,116),(372,43,164),(395,28,83)]),
}

PALETTE = ('#5d8b2c', '#7fa13a', '#47732d', '#719935', '#9eac3a')


def leaf(parent, x, y, angle, size, color):
    """Bake each leaf scale into its silhouette and keep the stroke width uniform."""
    s = size
    group = add(parent, 'g', transform=f'translate({x:.2f} {y:.2f}) rotate({angle:.2f})')
    add(group, 'path', d=f'M0 0C{-13*s:.2f} {-6*s:.2f} {-18*s:.2f} {-23*s:.2f} {-1*s:.2f} {-36*s:.2f}C{13*s:.2f} {-27*s:.2f} {15*s:.2f} {-10*s:.2f} 0 0Z',
        fill=color, stroke='#3b6127', stroke_width=1.32, stroke_linejoin='round')
    add(group, 'path', d=f'M0 {-3*s:.2f}Q{-2*s:.2f} {-13*s:.2f} {-1*s:.2f} {-27*s:.2f}',
        fill='none', stroke='#50762c', stroke_width=1.05, stroke_linecap='round')


def daisy(parent, x, y, size):
    group = add(parent, 'g', transform=f'translate({x:.2f} {y:.2f}) scale({size:.2f})')
    add(group, 'path', d='M-3-4C-12-11-4-17 0-12L2-5C7-14 15-10 12-4L6 0C15 0 14 10 8 10L2 4C5 13-5 16-8 9L-5 3C-15 6-17-4-10-5Z',
        fill='#fff2d6', stroke='#ad8547', stroke_width=1.18, stroke_linejoin='round')
    add(group, 'circle', r=3.8, fill='#eeb336', stroke='#ab7525', stroke_width=.9)


def draw_vine(root, name):
    stem, leaves = VINES[name]
    vine = add(root, 'g', id='arbor-vines')
    add(vine, 'path', d=stem, fill='none', stroke='#76541f', stroke_width=5.5, stroke_linecap='round')
    for i, (x, y, angle) in enumerate(leaves):
        leaf(vine, x, y, angle, (.66, .81, .97, .77)[i % 4], PALETTE[i % len(PALETTE)])
    if name == 'wide':
        daisy(vine, 29, 334, .9)
        daisy(vine, 62, 312, .82)
    else:
        daisy(vine, 548, 42, .82)
        daisy(vine, 575, 80, .68)


def draw_planter(fragment, geometry, name):
    anchor = geometry.get('planter')
    growth = fragment.find(".//*[@id='planter-growth']")
    if not anchor or growth is None:
        return
    x, y = anchor['soil']
    hx, hy = anchor['canopy']
    w = anchor['width']
    if name == 'wide':
        # The left side of this plant borders the story page.
        spread = [(0,.08),(.13,-.02),(.24,-.08),(.39,-.12),(.53,.01)]
        angles = [(28,43,58),(61,22,77),(19,54,105)]
    else:
        hy += 15
        spread = [(-.48,.11),(-.27,-.04),(0,-.1),(.3,-.07),(.49,.09)]
        angles = [(-75,-49,19,57,90),(64,45,-64,-54,-37),(-87,-82,51,82,104)]
    for i, (dx, dy) in enumerate(spread):
        tx, ty = hx+dx*w, hy+dy*w
        cx, cy = x+dx*w*.23, ty+.32*w
        add(growth, 'path', d=f'M{x:.2f} {y:.2f}Q{cx:.2f} {cy:.2f} {tx:.2f} {ty:.2f}',
            fill='none', stroke='#59712c', stroke_width=2.15, stroke_linecap='round')
        branch_angles = [row[i % len(row)] for row in angles]
        for t, angle, size, shade in zip((1,.72,.51), branch_angles,
                                          (.33+w*.0044,.28+w*.0041,.27+w*.004),
                                          ((i+1)%5,(i+3)%5,(i+4)%5)):
            a, b, c = (1-t)**2, 2*t*(1-t), t*t
            leaf(growth,a*x+b*cx+c*tx,a*y+b*cy+c*ty,angle,size,PALETTE[shade])
    if name == 'portrait':
        for dx, dy in [(-.3,.05),(.02,-.055),(.29,.03)]:
            daisy(growth, hx+dx*w, hy+dy*w, max(.59, w*.009))


def build(name, geometry, fragment, landscape):
    w, h = geometry['width'], geometry['height']
    svg = ET.Element(q('svg'), {
        'viewBox': f'0 0 {w} {h}', 'width': str(w), 'height': str(h), 'preserveAspectRatio': 'none',
    })
    add(svg, 'title').text = '荆棘花园 · ' + ('横屏' if name =='wide' else '竖屏')
    add(svg, 'rect', width=w, height=h, fill='#76bce4')
    for color, d in HILLS[name]:
        add(svg, 'path', d=d, fill=color)
    defs = add(svg, 'defs')
    mask = add(defs, 'clipPath', id='landscape-only')
    add(mask, 'path', d=WINDOW[name])
    layer = add(svg, 'g', clip_path='url(#landscape-only)', id='landscape')
    layer.extend(deepcopy(list(landscape)))
    join_scenery(svg, name)
    masonry(svg, name)
    draw_arbor(svg, name)
    draw_vine(svg, name)
    draw_planter(fragment, geometry, name)
    svg.append(fragment)
    return ET.ElementTree(svg)


def rebuild():
    artifacts = {}
    config = {}
    styles = STYLE.read_text(encoding='utf-8')
    for name in SETUPS:
        asset = ASSETS / f'garden-perspective-{name}.svg'
        landscape = ET.parse(asset).getroot().find(".//*[@id='landscape']")
        if landscape is None:
            raise ValueError(f'Missing landscape layer in {asset}')
        stage = Stage(name)
        geometry = render(stage)
        ET.indent(stage.root)
        tree = build(name, geometry, stage.root, landscape)
        data = ET.tostring(tree.getroot(), encoding='utf-8', xml_declaration=True)
        artifacts[asset] = data
        config[name] = {key: geometry[key] for key in ('width', 'height', 'controls', 'avatar')}
        version = hashlib.sha256(data).hexdigest()[:8]
        url = f'/static/assets/entry/{asset.name}'
        styles, count = re.subn(re.escape(url) + r'(?:[?]v=[a-f0-9]+)?', f'{url}?v={version}', styles)
        if count != 1:
            raise ValueError(f'Expected one stylesheet reference to {url}, found {count}')

    start = '    // BEGIN generated scene geometry\n'
    end = '\n    // END generated scene geometry'
    js = SCRIPT.read_text(encoding='utf-8')
    before, after = js.split(start, 1)
    _, after = after.split(end, 1)
    anchors = json.dumps(config, ensure_ascii=False, separators=(',', ':'))
    js = before + start + f'    const geometry = {anchors};' + end + after
    artifacts[SCRIPT] = js.encode('utf-8')
    artifacts[STYLE] = styles.encode('utf-8')
    for path, data in artifacts.items():
        path.write_bytes(data)


if __name__ == '__main__':
    rebuild()
