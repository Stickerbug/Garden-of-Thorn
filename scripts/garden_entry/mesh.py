"""The front of the garden, in a shared world coordinate system.

X is across the desk, Y is vertical, and Z runs towards the back of the garden.
Y=0 is the finished desk surface. Wear and trim are inset in the actual faces.
"""
from dataclasses import dataclass
from math import acos, atan2, ceil, cos, hypot, pi, radians, sin, sqrt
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
        'book_xy': (714, 386), 'book_size': (.95, .51), 'book_tilt': 45,
        'case_xy': (533, 473), 'case_size': (.58, .25, .38),
        'planter_xy': (869, 459), 'leisure_xy': (830.97, 499.75), 'plaque_width': .43,
        'sign_xy': (683, 310), 'sign_width': 1.41, 'sign_bottom': .439, 'sign_height': .426,
        'avatar_xy': (273, 409), 'avatar_width': 121,
    },
    'portrait': {
        'camera': Camera(600, 800, 825, 1.16, 22, 2.0),
        'desk_rear': 296, 'desk_front': 562, 'desk_left': -1.16, 'desk_right': 1.18,
        'book_xy': (365, 346), 'book_size': (1.043, .57), 'book_tilt': 53,
        'case_xy': (209, 546), 'case_size': (.55, .292, .36),
        'planter_xy': (436, 465), 'leisure_xy': (408.78, 519.18), 'plaque_width': .414,
        'sign_x': 273, 'sign_width': 1.07, 'sign_bottom': -.335, 'sign_height': .314,
        'avatar_xy': (134, 346), 'avatar_width': 104,
    },
}

WOOD = {'top': '#ed963f', 'front': '#b3632e', 'side': '#9b4d26',
        'pale': '#f8af56', 'detail': '#c77838', 'deep': '#743f26', 'line': '#653b28'}
CASE = {'top': '#498e96', 'front': '#2d7581', 'side': '#215866', 'deep': '#1d4a56',
        'line': '#203f4a', 'shine': '#95b9a9', 'brass': '#eeb443', 'goldline': '#875426'}
CLAY = {'rim': '#e58958', 'front': '#d67548', 'shade': '#aa5538', 'line': '#703d2d',
        'soil': '#64412e', 'ivory': '#f9e1b6', 'back': '#c3a27b', 'highlight': '#fff0d0'}
PLANTER_SIZE = (.14, .27)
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


def tabletop_shadow(point):
    x, y, z = point
    return x + .46 * y, .0002, z + .37 * y


def avatar_geometry(stage):
    c, setup = stage.camera, stage.setup
    x, ground = setup['avatar_xy']
    width = setup['avatar_width']
    _, _, foot_z = c.unproject(x, ground)
    ray_x, _, ray_z = c.unproject(x, ground - width)
    # Intersect the ray through the top of the avatar with the foot's depth plane.
    fraction = foot_z / ray_z
    top = (ray_x * fraction, c.eye_height * (1 - fraction), foot_z)
    shadow_x, shadow_y = c.project(tabletop_shadow(top))
    return {
        'x': x, 'y': round(ground - width * .475, 2), 'ground': ground, 'width': width,
        'shadow': [round((x - shadow_x) / width, 4), round((ground - shadow_y) / width, 4)],
    }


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
        self.polygon(group, [tabletop_shadow(point) for point in points], fill)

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


def multiplayer_board(stage, group, x, z, width, bottom, height, label_inset):
    trim_face(stage, group, x-width/2, x+width/2, bottom, bottom+height,
              z, '#964d2c', '#794129', height*.045)
    for side in (-.418, .418):
        for level in (.15, .85):
            radius = height*.033
            stage.disk(group, (x+width*side, bottom+height*level, z-.002),
                       radius, radius, False, '#d29750', '#724621', 1)
    for start, length, level in ((-.43,.078,.27),(.34,.064,.33),(-.40,.046,.79),(.30,.063,.77)):
        y = bottom+height*level
        stage.curve(group, [(x+width*start,y,z-.002), (x+width*(start+length),y,z-.002)], '#ad663c', 1.12)
    stage.store('multiplayer', axis_plane(x-width*.39, x+width*.39,
                bottom+height*label_inset, bottom+height*(1-label_inset), z-.002))


def tabletop_finish(stage, table, x0, x1, front, rear):
    # Broad, tapered marks sit in the flat planks and recede with their joints.
    def point(x, z):
        return fmt([stage.camera.project((x0+x*(x1-x0), 0, front+z*(rear-front)))])

    marks = ((.08,.36,.11, .009),(.57,.89,.18,-.011),(.24,.51,.27, .010),
             (.10,.26,.38,-.011),(.66,.92,.44, .011),(.29,.54,.56,-.014),
             (.07,.30,.68, .009),(.54,.71,.77, .012),(.19,.49,.90,-.013),
             (.73,.95,.94, .008))
    for left, right, depth, bend in marks:
        a, b = left+(right-left)*.28, left+(right-left)*.69
        start, end = point(left,depth), point(right,depth)
        stage.path_points(table, f'M{start}C{point(a,depth+bend)} {point(b,depth-bend*.5)} {end}'
            f'C{point(b,depth+bend*.1)} {point(a,depth+bend*1.8)} {start}Z',
            '#f4a350' if bend > 0 else '#d68843')


def table_mesh(stage):
    setup, camera = stage.setup, stage.camera
    rear = xy_at(camera, camera.width/2, setup['desk_rear'])[1]
    front = xy_at(camera, camera.width/2, setup['desk_front'])[1]
    x0, x1 = setup['desk_left'], setup['desk_right']
    top = [(x0,0,rear), (x1,0,rear), (x1,0,front), (x0,0,front)]
    stage.meta['tabletop'] = [[round(x,2),round(y,2)] for x,y in map(camera.project, top)]

    frame = stage.prop('desk-fascia')
    portrait = stage.name == 'portrait'
    slab = .085 if portrait else .070
    height = .365 if portrait else .235
    frame_wood = {'front': '#a45e31', 'top': '#c58449', 'side': '#794522'}
    leg_wood = {'front': '#b8763d', 'top': '#d59551', 'side': '#925429'}

    def knee_brace(low, high, near, far):
        dx, dy = high[0] - low[0], high[1] - low[1]
        half = .046 / hypot(dx, dy)
        nx, ny = -dy * half, dx * half
        face = [(x+k*nx, y+k*ny, near) for (x,y),k in ((low,1),(high,1),(high,-1),(low,-1))]
        # Extrude the timber across depth and draw only the camera-facing ends and sides.
        for a, b in zip(face, face[1:] + face[:1]):
            edge_x, edge_y = b[0] - a[0], b[1] - a[1]
            if dot((-edge_y, edge_x), (-a[0], camera.eye_height - a[1])) > 0:
                stage.polygon(frame, [a,b,(b[0],b[1],far),(a[0],a[1],far)],
                              leg_wood['top'] if edge_x > 0 else frame_wood['side'], WOOD['line'], 1.1)
        stage.polygon(frame, face, '#b26a35', WOOD['line'], 1.2)
        stage.curve(frame, [(low[0]+dx*t+nx*.43, low[1]+dy*t+ny*.43, near-.001)
                            for t in (.28,.54,.69)], '#ce8a4f', 1.05)
        stage.disk(frame, (low[0]+dx*.72, low[1]+dy*.72, near-.002), .011, .011,
                   False, '#d9a660', '#774520', .95)

    if portrait:
        leg_positions = [xy_at(camera, x, setup['desk_front'])[0] for x in (46, 556)]
        near, far = front + .062, front + .233
        floor = -.817
        contact = stage.prop('desk-leg-contacts', frame)
        contact.set('opacity', '.22')
        # The runners recede beneath the tabletop from the two near legs.
        for x in leg_positions:
            stage.disk(contact, (x+.024,floor-.011,near+.12), .127,.13,True,'#40341f')
            stage.cuboid(frame, x-.043,x+.043,-.719,-.652,near+.065,rear-.13,frame_wood)
        for x, inward in zip(leg_positions, (1, -1)):
            knee_brace((x+inward*.025,-.720), (x+inward*.273,-.337), near+.033, near+.137)
            stage.cuboid(frame, x-.076,x+.076,floor-.005,floor+.029,near-.006,far+.006,frame_wood,WOOD['line'])
            stage.cuboid(frame, x-.070,x+.070,floor+.029,-slab+.009,near,far,leg_wood,WOOD['line'])
            for dx, start, stop in ((-.031,-.478,-.613),(.038,-.527,-.768)):
                stage.curve(frame, [(x+dx, start, near-.001), (x+dx-inward*.006, (start+stop)/2, near-.001),
                                    (x+dx-inward*.003, stop, near-.001)], '#96542d', 1.05)
            stage.disk(frame, (x+inward*.029,-.693,near-.002), .011,.011,False,'#d9a660','#774520',.95)

    apron_z = front + .045
    stage.cuboid(frame, x0+.03,x1-.03,-height,-slab+.008,apron_z,apron_z+.099,frame_wood,WOOD['line'])
    stage.polygon(frame, axis_plane(x0+.039,x1-.039,-slab-.027,-slab+.002,apron_z-.001), '#8f512c')
    stage.curve(frame, [(x0+.042,-height+.014,apron_z-.002),(x1-.042,-height+.014,apron_z-.002)], '#a56e43', 1.15)
    stage.polygon(frame, axis_plane(x0,x1,-slab,0,front), '#ca8245', WOOD['line'])
    stage.polygon(frame, axis_plane(x0+.008,x1-.008,-slab,-slab+.018,front-.001), '#a86234')
    stage.curve(frame, [(x0+.013,-.027,front-.002),(x1-.013,-.027,front-.002)], '#dda057', 1.15)

    table = stage.prop('projected-table')
    stage.polygon(table, top, WOOD['top'])
    tabletop_finish(stage, table, x0, x1, front, rear)
    # The actual tabletop is divided into planks running along its width.
    for index in range(1, 7):
        depth = front + (rear-front) * index/7
        stage.curve(table, [(x0,0,depth), (x1,0,depth)], WOOD['detail'], 1.15)
    stage.curve(table, top[:2], WOOD['line'], 1.55)
    stage.curve(table, [top[0], top[3]], WOOD['line'], 1.65)
    stage.curve(table, [top[1], top[2]], WOOD['line'], 1.65)
    stage.curve(table, [top[3], top[2]], WOOD['pale'], 2)
    if portrait:
        center = xy_at(camera, setup['sign_x'], setup['desk_front'])[0]
        multiplayer = stage.prop('table-multiplayer-sign')
        multiplayer_board(stage, multiplayer, center, front-.025, setup['sign_width'],
                          setup['sign_bottom'], setup['sign_height'], .17)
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
    multiplayer_board(stage, group, x, z, w, b, h, .20)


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
    r,h=PLANTER_SIZE
    group=stage.prop('herb-planter')
    stage.shad(group, [(x-r,0,z-r*.6),(x+r,0,z-r*.8),(x+r,h,z-r*.3),
                       (x+r,h,z+r*.9),(x-r,h,z+r),(x-r,0,z+r*.5)], '#af633b')
    stage.disk(group,(x,.014,z),r*1.01,r*1.01,True,'#b47951',CLAY['line'])
    stage.disk(group,(x,.029,z),r*.94,r*.94,True,'#e19a66',CLAY['line'],1.25)
    stage.disk(group,(x,.030,z),r*.79,r*.79,True,'#ae673e')

    def visible_arc(low, high):
        low_y, low_radius = low
        high_y, high_radius = high
        taper = (high_radius - low_radius) / (high_y - low_y)
        # Where the viewing ray is tangent to the tapered circular wall.
        edge = (high_radius + taper * (c.eye_height - high_y)) / hypot(x, z)
        half_angle = acos(max(-1, min(1, edge)))
        facing = atan2(-z, -x)
        return facing - half_angle, facing + half_angle

    def wall(low, high, angles, fill, stroke=None):
        low_y, low_radius = low
        high_y, high_radius = high
        start, end = angles
        top = stage.ring_path((x,high_y,z),high_radius,high_radius,True,start,end)
        join = c.project((x + low_radius * cos(end), low_y, z + low_radius * sin(end)))
        bottom = stage.ring_path((x,low_y,z),low_radius,low_radius,True,end,start,move=False)
        stage.path_points(group,top+'L'+fmt([join])+bottom+'Z',fill,stroke)

    base, neck, rim = (.033,r*.66), (h-.052,r*.94), (h,r)
    body_start, body_end = visible_arc(base, neck)
    wall(base, neck, (body_start, body_end), CLAY['front'], CLAY['line'])
    wall(base, neck, (body_end-.52, body_end-.09), CLAY['shade'])
    stage.disk(group,(x,h,z),r,r,True,CLAY['rim'],CLAY['line'])
    stage.disk(group,(x,h-.004,z),r*.843,r*.843,True,CLAY['soil'])
    stage.prop('planter-growth',group)
    rim_start, rim_end = visible_arc(neck, rim)
    wall(neck, rim, (rim_start, rim_end), CLAY['rim'], CLAY['line'])
    band_radius = r * (1 - .06 * .024 / .052)
    band = stage.ring_path((x,h-.024,z),band_radius,band_radius,True,rim_start+.06,rim_end-.06)
    stage.path_points(group,band,'none','#f4aa70',1.13)
    stage.meta['planter'] = {
        'soil': [round(k,2) for k in c.project((x,h-.003,z))],
        'canopy': [round(k,2) for k in c.project((x,h+.19,z+.014))],
        'width': round(c.project((x+r*.98,h,z))[0] - c.project((x-r*.98,h,z))[0],2),
    }


def leisure_mesh(stage):
    s,c=stage.setup,stage.camera
    x,z=xy_at(c,*s['leisure_xy'])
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
    def vp(direction):
        p=c.vanishing_point(direction)
        return [round(k,2) for k in p] if p else None
    return {
        'width': c.width, 'height': c.height, 'controls': stage.controls,
        'avatar': avatar_geometry(stage),
        'vanishingPoints': {'width':vp((1,0,0)),'depth':vp((0,0,1)),'vertical':vp((0,1,0))},
        'camera': {'focalLength':c.focal_length,'eyeHeight':c.eye_height,'pitch':c.pitch,'yaw':c.yaw},
        **stage.meta,
    }
