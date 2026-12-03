"""Regenerate the SVG geometry and button coordinates with this script.

Run python3 scripts/garden_entry/build.py from the checkout. The committed
SVG files supply the painted scenery. All furniture and button faces are
projected again from mesh.py, with no runtime dependency on the generator.
"""
from copy import deepcopy
import hashlib
import json
from math import cos, radians, sin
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
    frame = add(svg, 'g', id='arbor', stroke='#73492e', stroke_width=1.35, stroke_linejoin='round')

    def face(coords, fill, **style):
        add(frame, 'polygon', points=points(camera, coords), fill=fill, **style)

    def line(start, bends, z, color, width):
        p = lambda xy: points(camera, [(*xy, z)])
        d = f'M{p(start)}' + ''.join(f'Q{p(control)} {p(end)}' for control, end in bends)
        add(frame, 'path', d=d, fill='none', stroke=color, stroke_width=width, stroke_linecap='round')

    def block(x0, x1, y0, y1, z0, z1, upright=False):
        plane_y = y0 if y0 > camera.eye_height else y1
        if y0 > camera.eye_height or y1 < camera.eye_height:
            face([(x0,plane_y,z0),(x1,plane_y,z0),(x1,plane_y,z1),(x0,plane_y,z1)],
                 '#995b37' if plane_y == y0 else '#e0a360')
        if x0 * x1 > 0:
            x = x0 if x0 > 0 else x1
            face([(x,y0,z0),(x,y0,z1),(x,y1,z1),(x,y1,z0)], '#a3653d')
            if upright:
                grain_z = z0+(z1-z0)*.45
                add(frame, 'polyline', points=points(camera, [(x,y0+.12,grain_z),
                    (x,y0+(y1-y0)*.48,grain_z+.013),(x,y1-.08,grain_z)]),
                    stroke='#8d5637', stroke_width=.8, fill='none')
        face([(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0)], '#cc8646')
        if upright:
            edge = x0+(x1-x0)*.15
            line((edge,y0+.07), [((edge-.012,(y0+y1)*.5),(edge,y1-.02))],
                 z0,'#edab63',1.35)
            x = x0+(x1-x0)*.57
            line((x,y0+.20), [((x+.020,y0+.49),(x-.007,y0+.70)),
                 ((x-.029,y0+.87),(x+.005,y0+.98))], z0,'#b57340',.95)
            line((x+.016,y0+.37), [((x-.014,y0+.51),(x+.017,y0+.64))], z0,'#dda05a',.9)
        else:
            y = y0+(y1-y0)*.77
            x = x1-x0
            line((x0+.025,y), [((x0+x*.4,y+.012),(x0+x*.61,y-.005)),
                 ((x0+x*.79,y-.010),(x1-.018,y))], z0,'#edaa62',1.2)

    def peg(x, y, z):
        sx, sy = camera.project((x, y, z))
        add(frame, 'circle', cx=f'{sx:.2f}', cy=f'{sy:.2f}', r=2.3, fill='#a3653e', stroke_width=.8)
        add(frame, 'path', d=f'M{sx-1:.2f} {sy-.5:.2f}l1.4 -.7', fill='none',
            stroke='#e6aa65', stroke_width=.7, stroke_linecap='round')

    if name == 'wide':
        z = 3.57
        block(-1.90,-1.76,-.22,1.07,z,z+.23,upright=True)
        block(-1.29,-1.14,-.22,1.07,z,z+.24,upright=True)
        block(-2.16,-.30,1.01,1.14,z,z+.27)
        bottom, outer = (-1.15,.52), (-.70,1.012)
        face([(*bottom,z),(*outer,z),(*outer,z+.21),(*bottom,z+.21)], '#995632')
        face([(-1.15,.65,z),(-.81,1.012,z),(*outer,z),(*bottom,z)], '#d3914e')
        line((-1.139,.629), [((-.98,.792),(-.813,.994))], z,'#edae6a',1.25)
        peg(-1.112,.607,z)
        block(-1.30,-1.14,1.015,1.137,z-.46,z)
    else:
        z = 4.44
        block(.225,.397,-.28,1.46,z,z+.26,upright=True)
        block(.22,1.89,1.39,1.53,z,z+.29)
        p = lambda x,y,depth=z: points(camera, [(x,y,depth)])
        rear = z+.23
        add(frame, 'path', d=(f'M{p(.266,.985)} C{p(.156,1.20)} {p(-.079,1.40)} {p(-.46,1.51)} '
            f'L{p(-.46,1.51,rear)} C{p(-.079,1.40,rear)} {p(.156,1.20,rear)} {p(.266,.985,rear)}Z'),
            fill='#975831')
        curve = (f'M{p(-.46,1.51)} L{p(-.25,1.51)} '
            f'C{p(.12,1.41)} {p(.286,1.218)} {p(.393,1.005)} L{p(.266,.985)} '
            f'C{p(.156,1.20)} {p(-.079,1.40)} {p(-.46,1.51)}Z')
        add(frame, 'path', d=curve, fill='#d7944d')
        add(frame, 'path', d=f'M{p(-.27,1.493)} C{p(.04,1.403)} {p(.235,1.233)} {p(.339,1.042)}',
            fill='none', stroke='#efb56d', stroke_width=1.45, stroke_linecap='round')
        peg(.315,1.055,z)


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
            width = right-left
            if width < .06:
                continue
            a, b = left+.012, right-.012
            top, bottom = y+step_y-.012, y+.012
            add(wall, 'polygon', points=points(camera, [(a,bottom,z),(a,top,z),(b,top,z),
                (a+width*.67,top-.009,z),(a+.006,top-.012,z),(a+.005,bottom+step_y*.22,z)]),
                fill='#c8b89a', stroke='none', opacity=.33)
            if (i+2*j) % 3 == 0:
                add(wall, 'polygon', points=points(camera, [(a+width*.27,bottom+.007,z),
                    (b,bottom,z),(b,bottom+step_y*.36,z),(b-.017,bottom+.01,z)]),
                    fill='#615c50', stroke='none', opacity=.25)


def draw_garden_arch(layer):
    arch = layer.find("./*[@id='garden-arch']")
    if arch is not None:
        layer.remove(arch)
    arch = add(layer, 'g', id='garden-arch')

    # Both piers sit on the same rising trail. Continue its near edge through
    # the opening before laying the stone and its contact shadow over it.
    add(arch, 'path', d='M183 225Q198 224 207 222L291 195L298 199L211 229Q200 230 185 232Z', fill='#b78f57')
    add(arch, 'path', d='M181 225Q197 221 207 219L287 193Q291 192 295 194L297 197L209 225Q197 226 185 230Z', fill='#e8c18a')
    add(arch, 'path', d='M187 225Q198 223 207 222L288 196', fill='none', stroke='#f0d29c', stroke_width=.9, stroke_linecap='round')

    def ground(x):
        return 224 - (x-215)*.32

    # These contact marks are parallel to the ground edge rather than level.
    for left, right in ((211, 232), (263, 283)):
        add(arch, 'path', d=f'M{left} {ground(left)+.9:.1f}L{right} {ground(right)+.9:.1f} '
            f'L{right-1} {ground(right)+3.4:.1f}L{left-1} {ground(left)+2.5:.1f}Z', fill='#74694d')

    face = (f'M215 {ground(215):.1f}V163A32 33 0 0 1 279 163V{ground(279):.1f} '
            f'L268 {ground(268):.1f}V163A21 22 0 0 0 226 163V{ground(226):.1f}Z')
    add(arch, 'path', d=face, transform='translate(4 -1.3)', fill='#59665c', stroke='#4f5e51', stroke_width=1.1, stroke_linejoin='round')
    add(arch, 'path', d=face, fill='#848779', stroke='#536151', stroke_width=1.3, stroke_linejoin='round')
    add(arch, 'path', d='M216.5 160A30.5 31.5 0 0 1 246.3 131.6', fill='none', stroke='#a6a78e', stroke_width=1.1, stroke_linecap='round')
    joints = add(arch, 'g', stroke='#596659', stroke_width=1.1, stroke_linecap='round')
    for angle in (198, 220, 242, 264, 286, 308, 330, 350):
        ux, uy = cos(radians(angle)), sin(radians(angle))
        add(joints, 'line', x1=f'{247+21.4*ux:.2f}', y1=f'{163+22.4*uy:.2f}',
            x2=f'{247+31.6*ux:.2f}', y2=f'{163+32.6*uy:.2f}')
    for y in (174, 186, 198, 210):
        add(joints, 'line', x1=216, y1=y, x2=225, y2=y)
        if y < ground(278):
            add(joints, 'line', x1=269, y1=y, x2=278, y2=y)


def stepping_stones(layer):
    # The far flagstone has lower relief and a flatter profile than the slab
    # at the bottom of the frame. All faces share their adjoining edges.
    stones = (
        (306, 732, 1.36, .76, -3, '#a2a28a'),
        (199, 767, 1.10, .83, -12, '#929982'),
        (342, 792, 1.34, 1.16, 8, '#a3a389'),
    )
    for x, y, width, height, angle, color in stones:
        stone = add(layer, 'g', transform=f'translate({x} {y}) rotate({angle}) scale({width} {height})')
        add(stone, 'path', d='M-54 0Q-40 -9 12 -10L50 -1Q57 10 46 17Q7 25 -26 17L-50 10Z', fill='#435334', opacity=.66)
        add(stone, 'path', d='M-49 1L-33 -10L-9 -15L29 -13L46 -6L49 2L44 11L16 16L-21 14L-45 8Z',
            fill='#747c64', stroke='#54634e', stroke_width=1.2, stroke_linejoin='round')
        add(stone, 'path', d='M-49 1L-33 -10L-9 -15L29 -13L46 -6L49 2L15 9L-19 7L-42 4Z', fill=color)
        add(stone, 'path', d='M-33 -10L-9 -15L17 -12L10 -6L-17 -4L-42 4L-49 1Z', fill='#b4b397', opacity=.67)
        add(stone, 'path', d='M-42 4L-19 7L15 9L49 2M-7 -7L7 -6L16 -9',
            fill='none', stroke='#687661', stroke_width=.8, stroke_linecap='round', stroke_linejoin='round')


def paint_garden_floor(svg, name):
    """Continue the painted banks behind the desk beyond the old crop."""
    ground = add(svg, 'g', id='garden-floor')
    if name == 'portrait':
        banks = (
            ('#3e6949', 'M0 315Q20 303 48 305Q50 295 68 297Q88 285 106 291Q124 285 137 294L149 367H0Z'),
            ('#5f8245', 'M0 325Q13 312 35 318Q56 305 76 311Q99 292 119 299Q127 294 144 309L149 366H0Z'),
            ('#866e45', 'M0 341Q19 327 39 328Q64 317 88 323Q103 322 115 335Q73 327 38 347L0 370Z'),
            ('#af925a', 'M0 347Q28 327 57 329Q83 318 102 327Q67 331 40 347Q16 351 0 368Z'),
            ('#4b7043', 'M451 289Q479 277 509 286Q537 279 550 290Q577 279 600 286V463H507Z'),
            ('#729041', 'M494 309Q510 298 531 305Q554 292 569 305Q586 297 600 301V408H531Z'),
            ('#809b49', 'M533 331Q549 313 567 319L578 314Q591 304 600 309V341Q567 348 533 331Z'),
        )
        tufts = ((1,348,.93,1),(16,335,.72,0),(30,323,.53,0),(50,315,.42,1),
                 (517,314,.55,1),(555,334,.9,0),(587,320,.63,1),(581,360,1.14,0))
    else:
        banks = (
            ('#3d7155', 'M0 222Q16 217 32 219Q48 210 62 218Q78 212 98 223Q118 219 138 230Q158 221 175 233Q179 219 193 226Q211 214 224 233Q242 228 264 245L276 310H0Z'),
            ('#4d7f46', 'M0 244Q16 231 36 236Q52 223 71 231Q83 224 98 242Q116 239 135 249Q157 238 177 253Q201 244 223 256Q239 245 256 254L273 310H0Z'),
            ('#628b43', 'M0 264Q14 250 33 258Q46 245 68 254Q86 247 102 259Q125 253 139 267Q158 257 178 269Q200 256 215 268Q250 255 271 277L284 322H0Z'),
            ('#426944', 'M0 275Q21 264 45 271Q68 262 89 273Q108 263 127 275Q143 269 172 282Q199 270 220 281Q242 273 270 286L282 317H0Z'),
            ('#84a34b', 'M0 286Q20 277 35 282Q54 272 69 280Q54 284 47 292Q15 290 0 302Z'),
            ('#6d9144', 'M129 286Q147 279 174 289Q192 280 219 289Q246 283 272 293L283 311L200 315Z'),
        )
        tufts = ((4,283,.85,1),(19,264,.56,0),(34,279,.87,0),(58,268,.63,1),
                 (76,282,.67,0),(93,274,.50,0),(127,293,.78,0),(170,279,.52,1),
                 (197,287,.68,0),(232,280,.63,1),(247,291,.52,0))
    for tone, path in banks:
        add(ground, 'path', d=path, fill=tone)
    for x, y, size, warm in tufts:
        tuft = add(ground, 'g', transform=f'translate({x} {y}) scale({size})')
        add(tuft, 'path', d='M1 3Q-8-6-13-5Q-10-10-3-7Q-6-15-4-19Q2-15 3-8Q6-15 13-13Q10-8 5-4Q13-7 16-4Q12 2 1 3Z',
            fill='#507742' if warm else '#376747')
        add(tuft, 'path', d='M1 0Q-6-5-10-6Q-4-10 0-5Q-3-11-2-15Q1-12 2-6Q7-13 11-12Q8-6 4-2Z',
            fill='#abb055' if warm else '#7e9a50')
        if warm:
            add(tuft, 'path', d='M5-6Q4-12 8-18', fill='none', stroke='#7a8847', stroke_width=1.1)
            add(tuft, 'path', d='M7-15Q4-16 5-19Q8-19 9-22Q12-21 12-18Q10-15 7-15Z', fill='#ddbd69')
            add(tuft, 'path', d='M7-19Q9-22 11-20L9-17Z', fill='#f2d585')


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
        stepping_stones(layer)

VINES = {
    'wide': (
        (((-15,372),(62,354),(22,298),(50,258)), 4.6,
         ((.27,-69,.73),(.39,54,.74),(.51,-91,.93),(.61,88,.82),(.73,-56,.66),(.84,64,.88),(.97,-47,.74))),
        (((50,258),(94,195),(109,186),(68,146)), 4.0,
         ((.10,-79,.76),(.23,87,.89),(.34,-54,.79),(.47,65,.94),(.58,-85,.69),(.75,55,.87),(.91,-48,.69))),
        (((68,146),(26,109),(24,52),(22,-13)), 3.6,
         ((.16,-55,.78),(.31,79,.91),(.43,-81,.70),(.57,112,.94),(.70,-53,.70),(.83,124,.68))),
        (((62,241),(94,242),(115,226),(129,211)), 2.25,
         ((.34,39,.76),(.61,109,.62),(.83,18,.72),(.98,80,.55))),
        (((79,158),(100,147),(124,132),(146,129)), 2.05,
         ((.24,34,.66),(.53,87,.73),(.77,19,.56),(.96,72,.53))),
        (((32,87),(21,70),(8,66),(-10,56)), 1.9,
         ((.21,-86,.60),(.53,176,.61),(.80,-48,.65))),
        (((27,63),(101,41),(147,22),(205,9)), 2.65,
         ((.16,101,.78),(.30,-13,.67),(.43,127,.91),(.55,73,.61),(.67,157,.83),(.81,82,.70),(.98,134,.58))),
    ),
    'portrait': (
        (((606,21),(552,39),(500,26),(440,-5)), 4.0,
         ((.15,130,.69),(.30,161,.86),(.43,193,.76),(.58,141,.85),(.72,159,.70),(.87,149,.58))),
        (((609,130),(587,103),(559,82),(530,88)), 2.8,
         ((.20,106,.67),(.37,147,.83),(.57,184,.71),(.77,-24,.63),(.96,-66,.64))),
        (((341,56),(369,46),(390,41),(405,13)), 3.05,
         ((.08,116,.79),(.30,156,.93),(.56,93,.74),(.77,116,.67),(.95,82,.62))),
        (((556,29),(571,44),(580,58),(581,72)), 1.75,
         ((.44,80,.61),(.78,154,.62),(.96,62,.48))),
    ),
}

VINE_BLOOMS = {
    'wide': ((0,.43,-10,-10,.80),(0,.60,12,-9,.73)),
    'portrait': ((0,.40,-3,15,.78),(1,.61,6,-12,.66)),
}

# Silhouette, shaded half, a broken light patch and the midrib. The upper edges
# are deliberately asymmetric, as are the two sides of each blade.
LEAF_FORMS = (
    (
        'M0 1C-3-3 -11-5 -15-12Q-18-16 -17-20L-13-19Q-16-24 -11-29Q-6-34 1-39Q6-34 9-29L8-25Q15-24 13-17Q15-11 8-7Q3-4 0 1Z',
        'M0 1C-3-3 -11-5 -15-12Q-18-16 -17-20L-13-19Q-16-24 -11-29Q-6-34 1-39Q-2-26 -1-21Q-4-11 0 1Z',
        'M3-32Q7-29 7.5-26Q5-24 6-22Q11-20 10-17Q9-14 6.5-15Q3.5-16 4-20Q4.6-22 2.5-24Q2-26 3-32Z',
        'M0-1Q-4-13 -1-22Q0-30 1-35M-1-20Q-6-19 -10-23M-2-14Q3-14 8-19',
    ),
    (
        'M0 1C-8-3 -14-11 -11-19Q-11-26 -4-30Q1-33 8-38Q9-29 12-24Q15-16 9-9Q5-5 0 1Z',
        'M0 1C-8-3 -14-11 -11-19Q-11-26 -4-30Q1-33 8-38Q2-28 2-21Q-3-9 0 1Z',
        'M7-32Q7-26 10-23Q12-18 8-15Q6-14 5.2-17Q5-19 6.3-21Q6-23 4.5-24Q5-27 7-32Z',
        'M0-1Q-3-10 2-21Q3-28 7-33M0-15Q4-16 8-19M2-23Q-3-23 -7-25',
    ),
    (
        'M0 1C-5-4 -12-7 -14-16L-11-15Q-14-20 -11-26L-8-25Q-8-31 -3-35Q1-37 3-40Q4-34 9-29L6-29Q13-24 12-20L9-21Q15-15 11-10Q8-5 0 1Z',
        'M0 1C-5-4 -12-7 -14-16L-11-15Q-14-20 -11-26L-8-25Q-8-31 -3-35Q1-37 3-40Q0-28 1-23Q-3-12 0 1Z',
        'M3-32Q4.5-28 7-25Q8-23 6.8-21Q10-19 9.1-15Q8.3-12 7-12Q4-14 4.5-18Q5.2-21 2-23Q1.2-25 3-32Z',
        'M0-1Q-3-11 0-22Q1-29 2-35M0-13Q4-14 7-17M0-22Q-5-22 -8-25',
    ),
)

PALETTE = (
    ('#648d47','#3b6e44','#93a957','#bdba75'),
    ('#82a048','#537944','#acc052','#d3ce87'),
    ('#4d8252','#346649','#74995d','#a1ad72'),
    ('#789a46','#4c7943','#a4ac55','#c7c57c'),
    ('#5b8b49','#3a6f43','#8eaa58','#b5bc78'),
)


def leaf(parent, x, y, angle, size, color, form):
    midtone, shade, highlight, rib = color
    silhouette, shadow, light, vein = LEAF_FORMS[form]
    group = add(parent, 'g', transform=f'translate({x:.2f} {y:.2f}) rotate({angle:.1f}) scale({size:.2f})')
    add(group, 'path', d='M0 4Q-.5 1 0-3', fill='none', stroke='#526f39', stroke_width=1.35, stroke_linecap='round')
    add(group, 'path', d=silhouette, fill=midtone)
    add(group, 'path', d=shadow, fill=shade)
    add(group, 'path', d=light, fill=highlight)
    add(group, 'path', d=vein, fill='none', stroke=rib, stroke_width=.65, stroke_opacity=.58, stroke_linecap='round')


def daisy(parent, x, y, size):
    group = add(parent, 'g', transform=f'translate({x:.2f} {y:.2f}) scale({size:.2f})')
    add(group, 'path', d='M-3-4C-12-11-4-17 0-12L2-5C7-14 15-10 12-4L6 0C15 0 14 10 8 10L2 4C5 13-5 16-8 9L-5 3C-15 6-17-4-10-5Z',
        fill='#fff2d6', stroke='#ad8547', stroke_width=.8, stroke_linejoin='round')
    add(group, 'path', d='M-11-3Q-8-6 -4-3L-3 0Q-8 1 -11-3ZM6 3Q10 2 12 5L9 7Z', fill='#e6cc9c')
    add(group, 'circle', r=3.8, fill='#eeb336', stroke='#ab7525', stroke_width=.8)


def shoot_point(curve, t):
    p = 1-t
    weights = (p**3, 3*p*p*t, 3*p*t*t, t**3)
    return tuple(sum(value*weight for value, weight in zip(axis, weights)) for axis in zip(*curve))


def draw_vine(root, name):
    shoots = VINES[name]
    vine = add(root, 'g', id='arbor-vines')
    for curve, width, _ in shoots:
        start, first, second, end = (f'{x} {y}' for x, y in curve)
        d = f'M{start}C{first} {second} {end}'
        add(vine, 'path', d=d, fill='none', stroke='#5d5b34', stroke_width=width, stroke_linecap='round')
        add(vine, 'path', d=d, fill='none', stroke='#897349', stroke_width=width*.33, stroke_linecap='round')

    flowers = []
    for shoot, t, dx, dy, size in VINE_BLOOMS[name]:
        x, y = shoot_point(shoots[shoot][0], t)
        tx, ty = x+dx, y+dy
        add(vine, 'path', d=f'M{x:.2f} {y:.2f}Q{x:.2f} {ty:.2f} {tx:.2f} {ty:.2f}',
            fill='none', stroke='#687b42', stroke_width=1.25, stroke_linecap='round')
        flowers.append((tx, ty, size))

    for i, (curve, _, leaves) in enumerate(shoots):
        for j, (t, angle, size) in enumerate(leaves):
            x, y = shoot_point(curve, t)
            leaf(vine, x, y, angle, size, PALETTE[(i+2*j)%len(PALETTE)], (2*i+j)%len(LEAF_FORMS))
    for x, y, size in flowers:
        daisy(vine, x, y, size)


def draw_planter(fragment, geometry):
    anchor = geometry.get('planter')
    growth = fragment.find(".//*[@id='planter-growth']")
    if not anchor or growth is None:
        return
    x, y = anchor['soil']
    hx, hy = anchor['canopy']
    w = anchor['width']
    # Keep the same five stems and three blooms from either camera. Attach all
    # leaves and flowers to the stems and size them against the projected pot.
    stems = (
        (-.31,.08,(-61,54,-96),True), (-.14,-.035,(-34,-49,63),False),
        (.065,-.105,(32,55,-54),True), (.24,-.04,(48,-61,72),True),
        (.29,.075,(66,76,-46),False),
    )
    flowers = []
    for i, (dx, dy, angles, flower) in enumerate(stems):
        tx, ty = hx+(dx+.09)*w, hy+(dy+.1)*w
        cx, cy = x+dx*w*.29, ty+.31*w
        add(growth, 'path', d=f'M{x:.2f} {y:.2f}Q{cx:.2f} {cy:.2f} {tx:.2f} {ty:.2f}',
            fill='none', stroke='#59712c', stroke_width=2.15, stroke_linecap='round')
        nodes = zip((1,.73,.52), angles, (.34+w*.0037,.28+w*.0034,.25+w*.0032))
        for j, (t, angle, size) in enumerate(nodes):
            if t == 1 and flower:
                continue
            a, b, c = (1-t)**2, 2*t*(1-t), t*t
            leaf(growth, a*x+b*cx+c*tx, a*y+b*cy+c*ty, angle, size,
                 PALETTE[(i+2*j+1)%len(PALETTE)], (i+j)%len(LEAF_FORMS))
        if flower:
            flowers.append((tx, ty))
    for tx, ty in flowers:
        daisy(growth, tx, ty, max(.6,w*.0085))


def build(name, geometry, fragment, landscape):
    w, h = geometry['width'], geometry['height']
    svg = ET.Element(q('svg'), {
        'viewBox': f'0 0 {w} {h}', 'width': str(w), 'height': str(h), 'preserveAspectRatio': 'none',
    })
    add(svg, 'title').text = '荆棘花园 · ' + ('横屏' if name =='wide' else '竖屏')
    add(svg, 'rect', width=w, height=h, fill='#76bce4')
    for color, d in HILLS[name]:
        add(svg, 'path', d=d, fill=color)
    paint_garden_floor(svg, name)
    defs = add(svg, 'defs')
    mask = add(defs, 'clipPath', id='landscape-only')
    add(mask, 'path', d=WINDOW[name])
    layer = add(svg, 'g', clip_path='url(#landscape-only)', id='landscape')
    layer.extend(deepcopy(list(landscape)))
    if name == 'portrait':
        draw_garden_arch(layer)
    join_scenery(svg, name)
    masonry(svg, name)
    draw_arbor(svg, name)
    draw_vine(svg, name)
    draw_planter(fragment, geometry)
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
