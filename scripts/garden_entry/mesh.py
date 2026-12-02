"""The front of the garden, in a shared world coordinate system.

X is across the desk, Y is vertical, and Z runs towards the back of the garden.
Y=0 is the finished desk surface. Wear and trim are inset in the actual faces.
"""
from dataclasses import dataclass
from math import ceil, cos, pi, radians, sin, sqrt
from xml.etree import ElementTree as ET


def dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def add(left, right):
    return tuple(a + b for a, b in zip(left, right))


def scale(vector, factor):
    return tuple(factor * component for component in vector)


@dataclass(frozen=True)
class Camera:
    width: int
    height: int
    focal_length: float
    eye_height: float
    pitch: float
    yaw: float

    @property
    def eye(self):
        return (0, self.eye_height, 0)

    @property
    def basis(self):
        yaw, pitch = radians(self.yaw), radians(self.pitch)
        right = (cos(yaw), 0, -sin(yaw))
        horizontal = (sin(yaw), 0, cos(yaw))
        forward = (sin(yaw) * cos(pitch), -sin(pitch), cos(yaw) * cos(pitch))
        up = (horizontal[0] * sin(pitch), cos(pitch), horizontal[2] * sin(pitch))
        return right, up, forward

    def project(self, point):
        right, up, forward = self.basis
        distance = (point[0], point[1] - self.eye_height, point[2])
        depth = dot(distance, forward)
        if depth <= .01:
            raise ValueError(f'Point behind camera: {point}')
        s = self.focal_length / depth
        return (self.width / 2 + s * dot(distance, right), self.height / 2 - s * dot(distance, up))

    def unproject(self, x, y, height=0):
        right, up, forward = self.basis
        ray = add(add(forward, scale(right, (x - self.width / 2) / self.focal_length)),
                  scale(up, (self.height / 2 - y) / self.focal_length))
        distance = (height - self.eye_height) / ray[1]
        if distance <= 0:
            raise ValueError(f'Point above horizon: {(x, y)}')
        return add(self.eye, scale(ray, distance))

    def vanishing_point(self, direction):
        right, up, forward = self.basis
        depth = dot(direction, forward)
        if abs(depth) < 1e-9:
            return None
        s = self.focal_length / depth
        return [self.width / 2 + s * dot(direction, right), self.height / 2 - s * dot(direction, up)]


SETUPS = {
    'wide': {
        'camera': Camera(960, 540, 1030, 1.10, 15, -4.7),
        'desk_rear': 303, 'desk_front': 505, 'desk_left': -2.18, 'desk_right': 1.82,
        'book_xy': (695, 386), 'book_size': (.95, .51), 'book_tilt': 45,
        'case_xy': (533, 473), 'case_size': (.58, .25, .38),
        'planter_xy': (854, 459), 'pot_radius': .145, 'pot_height': .29, 'plaque_width': .43, 'plaque_offset': (-.108, -.22),
        'sign_xy': (716, 310), 'sign_width': 1.41, 'sign_bottom': .439, 'sign_height': .426,
        'avatar_xy': (287, 409), 'avatar_width': 121,
    },
    'portrait': {
        'camera': Camera(600, 800, 825, 1.16, 22, 2.0),
        'desk_rear': 296, 'desk_front': 562, 'desk_left': -1.16, 'desk_right': 1.18,
        'book_xy': (348, 346), 'book_size': (1.043, .57), 'book_tilt': 53,
        'case_xy': (209, 514), 'case_size': (.55, .292, .36),
        'planter_xy': (436, 465), 'pot_radius': .135, 'pot_height': .25, 'plaque_width': .414, 'plaque_offset': (-.138, -.33),
        'sign_width': 1.07, 'sign_bottom': -.335, 'sign_height': .314,
        'avatar_xy': (148, 368), 'avatar_width': 104,
    },
}

WOOD = {'top': '#ed963f', 'front': '#b3632e', 'side': '#9b4d26',
        'pale': '#f8af56', 'detail': '#c77838', 'deep': '#743f26', 'line': '#653b28'}
CASE = {'top': '#498e96', 'front': '#2d7581', 'side': '#215866', 'deep': '#1d4a56',
        'line': '#203f4a', 'shine': '#95b9a9', 'brass': '#eeb443', 'goldline': '#875426'}
CLAY = {'rim': '#e58958', 'front': '#d67548', 'shade': '#aa5538', 'line': '#703d2d',
        'soil': '#64412e', 'ivory': '#f9e1b6', 'back': '#c3a27b', 'highlight': '#fff0d0'}
SVG = 'http://www.w3.org/2000/svg'


def n(value):
    return f'{value:.2f}'.rstrip('0').rstrip('.')


def fmt(points):
    return ' '.join(f'{n(x)},{n(y)}' for x, y in points)


def box_corners(x0, x1, y0, y1, z0, z1):
    return {'lf': (x0, y0, z0), 'rf': (x1, y0, z0), 'rb': (x1, y0, z1), 'lb': (x0, y0, z1),
            'tlf': (x0, y1, z0), 'trf': (x1, y1, z0), 'trb': (x1, y1, z1), 'tlb': (x0, y1, z1)}


def xy_at(camera, px, py):
    x, _, z = camera.unproject(px, py)
    return x, z


def axis_plane(x0, x1, y0, y1, z):
    return [(x0, y1, z), (x1, y1, z), (x1, y0, z), (x0, y0, z)]


def chamfered(face, chamfer):
    # Inset cuts follow the local (u,v) axes of the actual plane.
    a, b, c, d = face
    def lerp(p, q, alpha):
        return add(p, scale(tuple(y - x for x, y in zip(p, q)), alpha))
    return [lerp(a,b,chamfer),lerp(b,a,chamfer),lerp(b,c,chamfer),lerp(c,b,chamfer),
            lerp(c,d,chamfer),lerp(d,c,chamfer),lerp(d,a,chamfer),lerp(a,d,chamfer)]


class Stage:
    def __init__(self, name):
        self.name = name
        self.setup = SETUPS[name]
        self.camera = self.setup['camera']
        self.root = ET.Element('g', {'xmlns': SVG, 'id': 'projected-foreground'})
        self.controls = {}
        self.meta = {}
        self.line_width = 1.75 if name == 'wide' else 1.6

    def prop(self, name, parent=None):
        return ET.SubElement(self.root if parent is None else parent, 'g', {'id': name})

    def polygon(self, group, points, fill, stroke=None, width=None):
        attrs = {'points': fmt(map(self.camera.project, points)), 'fill': fill}
        if stroke:
            attrs.update({'stroke': stroke, 'stroke-width': n(width or self.line_width), 'stroke-linejoin': 'round'})
        ET.SubElement(group, 'polygon', attrs)

    def curve(self, group, points, stroke, width=1, opacity=1):
        attrs = {'points': fmt(map(self.camera.project, points)), 'fill': 'none', 'stroke': stroke,
                 'stroke-width': n(width), 'stroke-linecap': 'round', 'stroke-linejoin': 'round'}
        if opacity != 1:
            attrs['opacity'] = n(opacity)
        ET.SubElement(group, 'polyline', attrs)

    def path_points(self, group, points, fill, stroke=None, width=None):
        attrs = {'d': points, 'fill': fill}
        if stroke:
            attrs.update({'stroke': stroke, 'stroke-width': n(width or self.line_width), 'stroke-linejoin': 'round'})
        ET.SubElement(group, 'path', attrs)

    def store(self, key, points):
        self.controls[key] = [list(map(lambda x: round(x, 2), self.camera.project(p))) for p in points]

    def cuboid(self, group, x0, x1, y0, y1, z0, z1, colors, outline=None):
        points = box_corners(x0, x1, y0, y1, z0, z1)
        # Which side faces the eye is determined by its position in world space.
        if x0 >= 0:
            side = 'lf lb tlb tlf'
        elif x1 <= 0:
            side = 'rf rb trb trf'
        else:
            side = None
        faces = [('front', ('lf', 'rf', 'trf', 'tlf'))]
        if side:
            faces.insert(0, ('side', side.split()))
        if y1 < self.camera.eye_height:
            faces.append(('top', ('tlf', 'trf', 'trb', 'tlb')))
        for color, face in faces:
            self.polygon(group, [points[key] for key in face], colors[color])
        if outline:
            edges = []
            for _, face in faces:
                for a, b in zip(face, [*face[1:], face[0]]):
                    edge = tuple(sorted((a, b)))
                    if edge not in edges:
                        edges.append(edge)
            for a, b in edges:
                self.curve(group, [points[a],points[b]], outline, self.line_width)
        return points

    def shad(self, group, points, fill='#b46a3b'):
        self.polygon(group, [(x + .46 * y, .0002, z + .37 * y) for x, y, z in points], fill)

    def disk(self, group, center, ru, rv, in_xz, fill, stroke=None, width=None):
        # Project an actual planar circle. Four cubic arcs take their handles from the projected tangents.
        points = self.ring_path(center, ru, rv, in_xz, 0, 2*pi)
        self.path_points(group, points + 'Z', fill, stroke, width)

    def ring_path(self, center, ru, rv, in_xz, start, end, move=True):
        pieces = []
        steps = max(1, ceil(abs(start-end)/(pi/2)))
        span = (end-start)/steps

        def point(theta):
            return add(center, (ru*cos(theta), 0, rv*sin(theta)) if in_xz else (ru*cos(theta), rv*sin(theta), 0))

        def tangent(theta):
            return (-ru*sin(theta), 0, rv*cos(theta)) if in_xz else (-ru*sin(theta), rv*cos(theta), 0)

        for i in range(steps):
            a, b = start+i*span, start+(i+1)*span
            p0, p1 = point(a), point(b)
            k = 4/3 * sin(span/2) / (1+cos(span/2))
            c0 = add(p0, scale(tangent(a), k))
            c1 = add(p1, scale(tangent(b), -k))
            if not pieces and move:
                pieces.append('M' + fmt([self.camera.project(p0)]))
            curve = fmt(map(self.camera.project, (c0, c1, p1)))
            pieces.append('C' + curve)
        return ''.join(pieces)


def trim_face(stage, group, x0,x1,y0,y1,z, main_color, rim_color, inset=.014):
    face = axis_plane(x0, x1, y0, y1, z)
    stage.polygon(group, chamfered(face, .051), rim_color, WOOD['line'])
    mid = axis_plane(x0+inset, x1-inset, y0+inset, y1-inset, z-.001)
    edge = chamfered(mid, .043)
    stage.polygon(group, edge, main_color)
    stage.curve(group, edge[:2], '#e6a161', 1.15)
    return mid


def table_mesh(stage):
    setup, camera = stage.setup, stage.camera
    rear = xy_at(camera, camera.width/2, setup['desk_rear'])[1]
    front = xy_at(camera, camera.width/2, setup['desk_front'])[1]
    x0, x1 = setup['desk_left'], setup['desk_right']
    top = [(x0,0,rear), (x1,0,rear), (x1,0,front), (x0,0,front)]
    stage.meta['tabletop'] = [[round(x,2),round(y,2)] for x,y in map(camera.project, top)]
    table = stage.prop('projected-table')
    stage.polygon(table, top, WOOD['top'])
    # The actual tabletop is divided into planks running along its width.
    for index in range(1, 7):
        depth = front + (rear-front) * index/7
        stage.curve(table, [(x0,0,depth), (x1,0,depth)], WOOD['detail'], 1.15)
    stage.curve(table, top[:2], WOOD['line'], 1.55)
    stage.curve(table, [top[0], top[3]], WOOD['line'], 1.65)
    stage.curve(table, [top[1], top[2]], WOOD['line'], 1.65)
    fascia = stage.prop('desk-fascia')
    height = .365 if stage.name == 'portrait' else .235
    if stage.name == 'portrait':
        # Bolted braces are joined to each front leg and leave the original path visible.
        leg_positions = [xy_at(camera, x, setup['desk_front'])[0] for x in (46, 556)]
        for index, x in enumerate(leg_positions):
            stage.cuboid(fascia, x-.071, x+.071, -.92, -.28, front+.006, front+.13, WOOD, WOOD['line'])
            x_inner = x+.21 if index == 0 else x-.21
            stage.polygon(fascia, [(x-.04,-.74,front+.04), (x+.04,-.74,front+.04),
                                    (x_inner+.04,-.33,front+.04), (x_inner-.04,-.33,front+.04)],
                          '#cb7737', WOOD['line'])
        stage.polygon(fascia, axis_plane(leg_positions[0]-.055, leg_positions[1]+.055, -.405,-.339, front+.035),
                      '#9a522c', WOOD['line'])
    stage.polygon(fascia, axis_plane(x0, x1, -height, 0, front), WOOD['front'], WOOD['line'])
    stage.polygon(fascia, axis_plane(x0, x1, -.072, -.014, front-.001), '#d18848')
    stage.curve(fascia, [top[3], top[2]], WOOD['pale'], 2)
    if stage.name == 'portrait':
        center = xy_at(camera, 302, setup['desk_front'])[0]
        w = setup['sign_width']
        b = setup['sign_bottom']
        h = setup['sign_height']
        multiplayer = stage.prop('table-multiplayer-sign')
        trim_face(stage,multiplayer,center-w/2,center+w/2,b,b+h,front-.025,'#8c432c','#773e2c')
        for x in (center-w/2+.046,center+w/2-.046):
            for y in (b+.045,b+h-.045):
                stage.disk(multiplayer, (x,y,front-.026), .012,.012,False,'#e3a95c','#784921',1)
        stage.store('multiplayer', axis_plane(center-w*.39, center+w*.39, b+h*.17, b+h*.83, front-.026))
    return front,rear


def sign_mesh(stage):
    s, c = stage.setup, stage.camera
    x, z = xy_at(c,*s['sign_xy'])
    w, b = s['sign_width'], s['sign_bottom']
    h = s['sign_height']
    group = stage.prop('timber-multiplayer-sign')
    for px in (x-w*.39, x+w*.39):
        stage.shad(group, [(px-.078,0,z-.16), (px+.075,0,z-.16),
                            (px+.055,.18,z-.010), (px-.06,.18,z-.010)])
        stage.cuboid(group, px-.055,px+.055,0,b+h+.08,z-.107,z+.005,WOOD,WOOD['line'])
        stage.cuboid(group, px-.082,px+.082,0,.043,z-.152,z+.014,WOOD,WOOD['line'])
    trim_face(stage,group,x-w/2,x+w/2,b,b+h,z,'#964d2c','#794129',.019)
    for frac in (.09,.9):
        px=x-w/2+w*frac
        for py in (b+.064,b+h-.064):
            stage.disk(group,(px,py,z-.002),.014,.014,False,'#d29750','#724621',1)
    for motif in ((-.43,.11,.27),(.34,.09,.33),(-.40,.065,.79),(.30,.089,.77)):
        xf,d,yf=motif
        stage.curve(group,[(x+w*xf,b+h*yf,z-.002),(x+w*xf+d,b+h*yf,z-.002)],
                    '#ad663c',1.12)
    stage.store('multiplayer',axis_plane(x-w*.39,x+w*.39,b+h*.20,b+h*.80,z-.002))


def case_mesh(stage):
    s, c = stage.setup, stage.camera
    x,z = xy_at(c,*s['case_xy'])
    w, h, d = s['case_size']
    a,b=x-w/2,x+w/2
    group = stage.prop('training-case')
    stage.shad(group, [(a,.008,z), (b,.008,z), (b,h,z), (b,h,z+d), (a,h,z+d), (a,0,z+d)], '#a75a33')
    stage.cuboid(group,a,b,.002,h,z,z+d,CASE,CASE['line'])
    seam=h*.72
    stage.curve(group,[(a,seam,z),(b,seam,z)],CASE['deep'],1.3)
    if a >= 0 or b <= 0:
        edge = a if a >= 0 else b
        stage.curve(group,[(edge,seam,z),(edge,seam,z+d)],CASE['deep'],1.3)
    stage.curve(group,[(a+.018,h-.014,z-.001),(b-.018,h-.014,z-.001)],CASE['shine'],1.1)
    plate = axis_plane(a+.043,b-.043,.025,seam-.024,z-.002)
    plate_edge = chamfered(plate,.082)
    stage.polygon(group,plate_edge,CASE['brass'],CASE['goldline'])
    stage.curve(group,[add(p,(0,-.006,-.001)) for p in plate_edge[:2]], '#ffdc80',1.15)
    for px in (a+.066,b-.066):
        stage.disk(group,(px,seam*.49,z-.004),.009,.009,False,'#f8ce67',CASE['goldline'],.85)
    stage.store('training', axis_plane(a+.080,b-.080,.032,seam-.027,z-.005))


def book_mesh(stage):
    s, camera = stage.setup, stage.camera
    center,z = xy_at(camera,*s['book_xy'])
    w,h=s['book_size']
    tilt=radians(s['book_tilt'])
    run,rise=h*cos(tilt),h*sin(tilt)
    y=.069
    left,right = center-w/2,center+w/2
    group = stage.prop('open-story-book')
    stage.shad(group, [(left-.05,0,z-.055),(right+.07,0,z-.055),
                        (right+.04,y+rise,z+run),(left-.05,y+rise,z+run)], '#a06239')
    # The easel is held by two solid feet. The tips touch the back of the book
    # rather than its projected artwork.
    for x in (left+.055,right-.055):
        stage.cuboid(group,x-.035,x+.035,0,y-.018,z-.060,z+run+.21,WOOD,WOOD['line'])
        stage.polygon(group,[(x-.033,.045,z+.113),(x+.033,.045,z+.113),
                             (x+.033,y+rise-.08,z+run-.052),(x-.033,y+rise-.08,z+run-.052)],
                      '#a35c2d', WOOD['line'])
        stage.polygon(group,[(x+.033,.045,z+.113),(x+.033,.045,z+run+.19),
                             (x+.033,y+rise-.08,z+run-.052)], '#7b452b', WOOD['line'])
    stage.cuboid(group,left-.035,right+.035,0,y-.018,z-.045,z+.034,WOOD,WOOD['line'])

    def on_page(u,v, offset=0):
        # Equal page widths, and the very same fold line shared by both polygons.
        # Slight paper camber lifts the outside of either page by the same amount.
        sx = center + u*w
        curve = .028 * (2*abs(u))**1.45
        return (sx, y+rise*v+curve+offset, z+run*v)
    page_corners = ((-.5,1),(.5,1),(.5,0),(-.5,0))
    stage.polygon(group,[on_page(u,v,-.021) for u,v in page_corners],'#925235','#613e2d')
    stage.polygon(group,[on_page(u,v,-.010) for u,v in page_corners],'#c9a984','#744e3e')
    stage.polygon(group,[on_page(-.5,1),on_page(0,1),on_page(.5,1),on_page(.5,0),
                         on_page(0,0),on_page(-.5,0)], '#fce8c3','#775641')
    stage.polygon(group,[on_page(-.494,.994),on_page(0,.994),on_page(0,.007),on_page(-.494,.007)],
                  '#f6dfb6')
    stage.curve(group,[on_page(0,0),on_page(0,1)], '#886748',1.62)
    for fraction in (.19,.77):
        stage.curve(group,[on_page(-.021,fraction),on_page(.021,fraction)], '#9b6337',1.55)
    for px in (left+.038,right-.038):
        stage.cuboid(group,px-.018,px+.018,.025,y+.022,z-.065,z+.008,WOOD,WOOD['line'])
    stage.store('story',[on_page(.037,.891),on_page(.475,.891),on_page(.475,.129),on_page(.037,.129)])


def planter_mesh(stage):
    s,c=stage.setup,stage.camera
    x,z=xy_at(c,*s['planter_xy'])
    r,h=s['pot_radius'],s['pot_height']
    group=stage.prop('herb-planter')
    stage.shad(group, [(x-r,0,z-r*.6),(x+r,0,z-r*.8),(x+r,h,z-r*.3),
                       (x+r,h,z+r*.9),(x-r,h,z+r),(x-r,0,z+r*.5)], '#af633b')
    stage.disk(group,(x,.014,z),r*1.01,r*1.01,True,'#b47951',CLAY['line'])
    stage.disk(group,(x,.029,z),r*.94,r*.94,True,'#e19a66',CLAY['line'],1.25)
    stage.disk(group,(x,.030,z),r*.79,r*.79,True,'#ae673e')
    rb=r*.66
    high, low=(x,h-.052,z),(x,.033,z)
    upper = stage.ring_path(high,r*.94,r*.94,True,pi,2*pi)
    lower = stage.ring_path(low,rb,rb,True,0,-pi,move=False)
    edge_low = fmt([c.project((x+rb,.033,z))])
    stage.path_points(group,upper+'L'+edge_low+lower+'Z',CLAY['front'],CLAY['line'])
    side = [c.project((x+r*.75,h-.059,z-r*.53)), c.project((x+r*.60,.035,z-r*.26)),
            c.project((x+r*.33,.033,z-r*.56)), c.project((x+r*.49,h-.055,z-r*.70))]
    ET.SubElement(group,'polygon',{'points':fmt(side),'fill':CLAY['shade']})
    stage.disk(group,(x,h,z),r,r,True,CLAY['rim'],CLAY['line'])
    stage.disk(group,(x,h-.004,z),r*.843,r*.843,True,CLAY['soil'])
    stage.prop('planter-growth',group)
    upper = stage.ring_path((x,h,z),r,r,True,pi,2*pi)
    lower = stage.ring_path((x,h-.052,z),r*.94,r*.94,True,0,-pi,move=False)
    edge_low = fmt([c.project((x+r*.94,h-.052,z))])
    stage.path_points(group,upper+'L'+edge_low+lower+'Z',CLAY['rim'],CLAY['line'])
    stage.path_points(group,stage.ring_path((x,h-.024,z),r*.987,r*.987,True,pi,2*pi),'none','#f4aa70',1.13)
    stage.meta['planter'] = {
        'soil': [round(k,2) for k in c.project((x,h-.003,z))],
        'canopy': [round(k,2) for k in c.project((x,h+.19,z+.014))],
        'width': round(c.project((x+r*.98,h,z))[0] - c.project((x-r*.98,h,z))[0],2),
    }


def leisure_mesh(stage):
    s,c=stage.setup,stage.camera
    x,z=xy_at(c,*s['planter_xy'])
    dx,dz=s['plaque_offset']
    x,z=x+dx,z+dz
    w=s['plaque_width']
    group=stage.prop('leisure-plaque')
    front, back=z,z+.08

    def face(u,v):
        return (x+u*w, .025+.188*v, front+(back-front)*v)
    f=(face(-.5,1),face(.5,1),face(.5,0),face(-.5,0))
    foot=z+.157
    stage.shad(group,[(x-w/2,0,z),(x+w/2,0,z),(x+w/2,.213,back),(x+w/2,0,foot)],'#ae6639')
    stage.polygon(group,[(x-w/2,0,foot),(x+w/2,0,foot),f[1],f[0]],CLAY['back'],CLAY['line'])
    stage.polygon(group,[(x+w/2,0,foot),f[1],f[2]],'#b59b78',CLAY['line'])
    stage.polygon(group,[(x-w/2-.012,.001,z-.015),(x+w/2+.012,.001,z-.015),
                         (x+w/2+.012,.001,z+.027),(x-w/2-.012,.001,z+.027)], '#cb8d4d',CLAY['line'])
    stage.polygon(group, chamfered(f,.052), CLAY['ivory'], '#815b3f')
    stage.curve(group,[face(-.437,.943),face(.437,.943)],CLAY['highlight'],1.21)
    stage.store('leisure',[face(-.449,.877),face(.449,.877),face(.449,.128),face(-.449,.128)])


def render(stage):
    c=stage.camera
    table_mesh(stage)
    if stage.name == 'wide':
        sign_mesh(stage)
    book_mesh(stage)
    mesh_order = sorted((('case',case_mesh),('planter',planter_mesh)), key=lambda obj: -xy_at(c,*stage.setup[obj[0]+'_xy'])[1])
    for _,fn in mesh_order:
        fn(stage)
    leisure_mesh(stage)
    x,ground = stage.setup['avatar_xy']
    w=stage.setup['avatar_width']
    def vp(direction):
        p=c.vanishing_point(direction)
        return [round(k,2) for k in p] if p else None
    return {
        'width': c.width, 'height': c.height, 'controls': stage.controls,
        'avatar': {'x':x,'y':round(ground-w*.475,2),'ground':ground,'width':w},
        'vanishingPoints': {'width':vp((1,0,0)),'depth':vp((0,0,1)),'vertical':vp((0,1,0))},
        'camera': {'focalLength':c.focal_length,'eyeHeight':c.eye_height,'pitch':c.pitch,'yaw':c.yaw},
        **stage.meta,
    }
