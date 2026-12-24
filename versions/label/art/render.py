"""Render the label version's still lifes with Blender's Cycles.

    pip install bpy pillow        (Python 3.13)
    python render.py <screens-as-png-dir> <out-dir> [scene ...] [--draft]

Each scene is lit by the same studio and rendered on transparency with a soft contact shadow,
so the object sits straight on whatever band colour is behind it.
"""
import math
import sys
from pathlib import Path

import bpy

args = [a for a in sys.argv[1:] if not a.startswith('--')]
TEX, OUT = Path(args[0]), Path(args[1])
DRAFT = '--draft' in sys.argv


def lin(hex_):
    c = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c] + [1]


def mat(name, color, rough=0.5, metal=0.0, coat=0.0, glass=0.0, glow=0.0, grain=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    p = n['Principled BSDF']
    p.inputs['Base Color'].default_value = lin(color)
    p.inputs['Roughness'].default_value = rough
    p.inputs['Metallic'].default_value = metal
    p.inputs['Coat Weight'].default_value = coat
    p.inputs['Transmission Weight'].default_value = glass
    if glow:
        p.inputs['Emission Color'].default_value = lin(color)
        p.inputs['Emission Strength'].default_value = glow
    if grain:  # (scale, bump strength, colour variation)
        co = n.new('ShaderNodeTexCoord')
        tex = n.new('ShaderNodeTexNoise')
        tex.inputs['Scale'].default_value = grain[0]
        tex.inputs['Detail'].default_value = 8
        l.new(co.outputs['Object'], tex.inputs['Vector'])
        bump = n.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value = grain[1]
        bump.inputs['Distance'].default_value = 0.02
        l.new(tex.outputs['Fac'], bump.inputs['Height'])
        l.new(bump.outputs['Normal'], p.inputs['Normal'])
        ramp = n.new('ShaderNodeValToRGB')
        base = lin(color)
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.3, 0.7
        ramp.color_ramp.elements[0].color = [c * (1 - grain[2]) for c in base[:3]] + [1]
        ramp.color_ramp.elements[1].color = [min(1, c * (1 + grain[2])) for c in base[:3]] + [1]
        l.new(tex.outputs['Fac'], ramp.inputs['Fac'])
        l.new(ramp.outputs['Color'], p.inputs['Base Color'])
    return m


def picture(name, glow=0.0, rough=0.45):
    m = bpy.data.materials.new('pic-' + name)
    m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    img = n.new('ShaderNodeTexImage')
    img.image = bpy.data.images.load(str((TEX / f'{name}.png').resolve()))
    p = n['Principled BSDF']
    l.new(img.outputs['Color'], p.inputs['Base Color'])
    p.inputs['Roughness'].default_value = rough
    if glow:  # a lit screen: mostly its own light, a little of the room
        p.inputs['Base Color'].default_value = (0, 0, 0, 1)
        l.remove(p.inputs['Base Color'].links[0])
        l.new(img.outputs['Color'], p.inputs['Emission Color'])
        p.inputs['Emission Strength'].default_value = glow
        p.inputs['Specular IOR Level'].default_value = 0.15
    return m


def finish(o, m, parent=None, bevel=0.0, seg=4):
    o.data.materials.append(m)
    if bevel:
        b = o.modifiers.new('bevel', 'BEVEL')
        b.width, b.segments, b.limit_method = bevel, seg, 'ANGLE'
        for f in o.data.polygons:
            f.use_smooth = True
    if parent:
        o.parent = parent
    return o


def box(size, loc, m, parent=None, bevel=0.02, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(o, m, parent, bevel)


def cyl(r, h, loc, m, parent=None, rot=(0, 0, 0), bevel=0.01, verts=64):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=h, location=loc, rotation=rot, vertices=verts)
    return finish(bpy.context.object, m, parent, bevel, 3)


def face(w, h, loc, m, parent=None, rot=(math.pi / 2, 0, 0)):
    """A flat picture; by default it stands upright and faces the camera (-Y)."""
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.scale = (w, h, 1)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(o, m, parent)


def slab(w, h, t, r, m, parent=None):
    """An upright rounded rectangle (screen bodies), centred, facing -Y."""
    o = box((w, t, h), (0, 0, 0), m, parent, 0)
    b = o.modifiers.new('corners', 'BEVEL')
    b.width, b.segments, b.limit_method = r, 10, 'WEIGHT'
    w8 = o.data.attributes.new('bevel_weight_edge', 'FLOAT', 'EDGE')
    for e in o.data.edges:
        a, c = (o.data.vertices[i].co for i in e.vertices)
        if abs(a.y - c.y) > t / 2:
            w8.data[e.index].value = 1
    s = o.modifiers.new('soft', 'BEVEL')
    s.width, s.segments, s.limit_method = min(0.02, t / 4), 3, 'ANGLE'
    for f in o.data.polygons:
        f.use_smooth = True
    return o


def group(loc=(0, 0, 0), turn=0.0, tilt=0.0, parent=None):
    e = bpy.data.objects.new('group', None)
    bpy.context.collection.objects.link(e)
    e.location, e.rotation_euler = loc, (math.radians(tilt), 0, math.radians(turn))
    e.parent = parent
    return e


def studio(cam, look, lens, size):
    sc = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=60, location=(0, 0, 0))
    bpy.context.object.is_shadow_catcher = True
    for loc, power, s, col in [((-5, -5, 8), 900, 4, '#fff4e6'), ((7, -4, 4), 260, 5, '#e6eeff'), ((2, 6, 6), 520, 3, '#ffffff')]:
        bpy.ops.object.light_add(type='AREA', location=loc)
        a = bpy.context.object
        a.data.energy, a.data.size, a.data.color = power, s, lin(col)[:3]
        t = a.constraints.new('TRACK_TO')
        t.target, t.track_axis, t.up_axis = target(look), 'TRACK_NEGATIVE_Z', 'UP_Y'
    w = bpy.data.worlds.new('w')
    sc.world = w
    w.use_nodes = True
    w.node_tree.nodes['Background'].inputs[0].default_value = lin('#e9ecf2')
    w.node_tree.nodes['Background'].inputs[1].default_value = 0.55
    bpy.ops.object.camera_add(location=cam)
    c = bpy.context.object
    t = c.constraints.new('TRACK_TO')
    t.target, t.track_axis, t.up_axis = target(look), 'TRACK_NEGATIVE_Z', 'UP_Y'
    c.data.lens = lens
    sc.camera = c
    sc.render.engine = 'CYCLES'
    sc.cycles.samples = 24 if DRAFT else 72
    sc.cycles.use_denoising = True
    sc.cycles.film_transparent_glass = False
    sc.render.film_transparent = True
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.render.resolution_percentage = 40 if DRAFT else 100
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'
    sc.render.image_settings.color_mode = 'RGBA'


def target(p):
    e = bpy.data.objects.new('target', None)
    bpy.context.collection.objects.link(e)
    e.location = p
    return e


# Materials are made per scene, since each scene starts from an empty file
def kit():
    return {
        'kraft': mat('kraft', '#c39a69', 0.85, grain=(26, 0.25, 0.10)),
        'tape': mat('tape', '#dcc194', 0.25, coat=0.6),
        'alu': mat('alu', '#c4c7ce', 0.32, 0.85),
        'steel': mat('steel', '#aeb2bb', 0.28, 1.0),
        'dark': mat('dark', '#15161d', 0.38, coat=0.25),
        'rubber': mat('rubber', '#1b1c24', 0.7),
        'grey': mat('grey', '#7d828d', 0.42),
        'pale': mat('pale', '#dfe1e4', 0.45),
        'orange': mat('orange', '#ff5a26', 0.35, coat=0.4),
        'cover': mat('cover', '#ffb366', 0.04, glass=0.94, coat=0.4),
        'lamp': mat('lamp', '#ff8a5c', 0.4, glow=3.0),
    }


def scene_box():
    k = kit()
    g = group(turn=-32)
    box((2.7, 2.2, 1.75), (0, 0, 0.875), k['kraft'], g, 0.025)
    box((2.705, 0.012, 0.012), (0, 0, 1.752), k['rubber'], g, 0)          # the seam between the flaps
    box((2.71, 0.42, 0.008), (0, 0, 1.757), k['tape'], g, 0.002)
    box((0.008, 0.42, 0.5), (1.354, 0, 1.51), k['tape'], g, 0.002)
    box((0.008, 0.42, 0.5), (-1.354, 0, 1.51), k['tape'], g, 0.002)
    face(1.42, 1.05, (-0.38, -1.106, 0.92), picture('box'), g)
    face(0.78, 0.286, (1.356, -0.62, 1.28), picture('priority'), g, (math.pi / 2, 0, math.pi / 2))
    studio((0.2, -9.5, 4.6), (0, 0, 0.8), 78, (1500, 1300))


def bag(k, g):
    b = box((1.15, 0.62, 1.65), (0, 0, 0.825), k['kraft'], g, 0)
    s = b.modifiers.new('cut', 'SUBSURF')
    s.subdivision_type, s.levels, s.render_levels = 'SIMPLE', 5, 5
    bpy.context.view_layer.objects.active = b
    bpy.ops.object.modifier_apply(modifier='cut')
    for v in b.data.vertices:  # full at the belly, pinched flat at the top
        t = (v.co.z + 0.825) / 1.65
        belly = 1 + 0.16 * math.sin(math.pi * min(1, t * 1.25)) if t < 0.8 else 1
        pinch = 1 if t < 0.62 else 1 - 0.9 * ((t - 0.62) / 0.38) ** 1.3
        v.co.y *= belly * max(0.08, pinch)
        v.co.x *= 1 + 0.035 * math.sin(math.pi * t)
    tex = bpy.data.textures.new('crumple', 'CLOUDS')
    tex.noise_scale = 0.35
    d = b.modifiers.new('crumple', 'DISPLACE')
    d.texture, d.strength = tex, 0.055
    for f in b.data.polygons:
        f.use_smooth = True
    box((1.12, 0.12, 0.2), (0, -0.03, 1.62), k['kraft'], g, 0.03)
    box((0.62, 0.02, 0.05), (0, -0.1, 1.62), k['orange'], g, 0.01)
    face(0.72, 0.64, (0, -0.405, 0.78), picture('petfood'), g)


def scene_omp():
    k = kit()
    g = group((-0.45, 0.25, 0), 14)
    s = group((0, 0, 1.95), parent=g)
    slab(4.1, 2.42, 0.14, 0.08, k['dark'], s)
    face(3.94, 2.265, (0, -0.0725, 0), picture('omp', 0.95), s)
    box((0.62, 0.1, 1.3), (0, 0.16, 0.7), k['alu'], g, 0.04)
    box((1.5, 0.95, 0.06), (0, 0.1, 0.03), k['alu'], g, 0.028)
    bag(k, group((2.35, -0.75, 0), -14))
    studio((0.6, -11.5, 3.1), (0.55, 0, 1.52), 64, (1700, 1150))


def scene_formlabs():
    k = kit()
    g = group((-1.15, 0.1, 0), 24)
    box((1.9, 1.75, 0.86), (0, 0, 0.43), k['grey'], g, 0.07)
    box((1.96, 1.81, 0.05), (0, 0, 0.885), k['pale'], g, 0.02)
    face(0.62, 0.36, (0, -0.8765, 0.46), mat('glass', '#0d0e14', 0.12, coat=1), g)
    box((0.3, 0.004, 0.03), (-0.08, -0.879, 0.53), k['lamp'], g, 0)
    box((0.18, 0.004, 0.03), (-0.14, -0.879, 0.46), k['pale'], g, 0)
    box((1.5, 1.35, 0.14), (0, 0, 0.98), k['dark'], g, 0.03)                 # resin tank
    box((0.5, 0.16, 1.62), (0, 0.6, 1.72), k['dark'], g, 0.02)               # tower
    cyl(0.045, 1.5, (0, 0.46, 1.72), k['steel'], g)
    box((0.86, 0.72, 0.1), (0, -0.02, 1.98), k['alu'], g, 0.02)              # build platform
    box((0.24, 0.4, 0.2), (0, 0.3, 2.1), k['alu'], g, 0.02)
    lat = box((0.56, 0.56, 0.56), (0, -0.05, 1.65), k['pale'], g, 0)         # the printed lattice
    c = lat.modifiers.new('cut', 'SUBSURF')
    c.subdivision_type, c.levels, c.render_levels = 'SIMPLE', 2, 2
    wf = lat.modifiers.new('wire', 'WIREFRAME')
    wf.thickness = 0.045
    shell = box((1.82, 1.67, 1.72), (0, 0, 1.77), k['cover'], g, 0.05)
    sh = shell.modifiers.new('shell', 'SOLIDIFY')
    sh.thickness = 0.035
    # parts bin
    b = group((1.45, -0.55, 0), -12)
    w, d, h, t = 1.9, 1.3, 0.98, 0.06
    box((w, d, t), (0, 0, t / 2), k['dark'], b, 0.01)
    for x in (-1, 1):
        box((t, d, h), (x * (w - t) / 2, 0, h / 2), k['dark'], b, 0.015)
    box((w, t, h), (0, -(d - t) / 2, h / 2), k['dark'], b, 0.015)
    box((w, t, h), (0, (d - t) / 2, h / 2), k['dark'], b, 0.015)
    face(1.24, 0.648, (0, -d / 2 - 0.004, 0.5), picture('bin'), b)
    cyl(0.33, 0.18, (-0.5, 0.05, 1.02), k['steel'], b, (1.25, 0.2, 0.3), 0.02)
    cyl(0.12, 0.2, (-0.5, 0.05, 1.02), k['dark'], b, (1.25, 0.2, 0.3), 0.01)
    box((0.42, 0.34, 0.6), (0.02, 0.2, 0.98), k['pale'], b, 0.04, (0.15, 0.2, 0.3))
    cyl(0.1, 1.0, (0.38, 0.0, 1.0), k['alu'], b, (0.25, 0.5, 0), 0.01)
    cyl(0.17, 0.2, (0.6, 0.0, 1.38), k['orange'], b, (0.25, 0.5, 0), 0.02)
    box((0.5, 0.3, 0.32), (0.6, 0.2, 0.93), k['grey'], b, 0.05, (0.2, -0.2, 0.4))
    box((1.7, 1.1, 0.5), (0, 0, 0.55), k['rubber'], b, 0.05)
    studio((0.3, -11.5, 4.0), (0.1, 0, 1.2), 68, (1700, 1150))


def scene_deloitte():
    k = kit()
    g = group((0, 0, 0), -16)
    box((3.5, 2.4, 0.12), (0, 0, 0.07), k['alu'], g, 0.05)
    box((3.05, 1.1, 0.01), (0, 0.38, 0.132), k['rubber'], g, 0.02)
    for r in range(5):
        for c in range(14):
            box((0.185, 0.175, 0.035), (-1.4 + c * 0.2155, 0.8 - r * 0.21, 0.145), k['dark'], g, 0.012)
    box((1.2, 0.72, 0.006), (0, -0.68, 0.132), k['grey'], g, 0.02)
    lid = group((0, 1.16, 0.13), 0, -17, g)
    s = group((0, 0, 1.14), parent=lid)
    slab(3.5, 2.28, 0.075, 0.09, k['alu'], s)
    face(3.36, 2.14, (0, -0.0385, 0), k['dark'], s)
    face(3.2, 2.027, (0, -0.041, 0), picture('deloitte', 0.95), s)
    p = group((2.25, -0.75, 0.075), 62)                                      # the pen that signed it
    cyl(0.072, 1.0, (0, 0, 0), k['dark'], p, (0, math.pi / 2, 0), 0.02)
    cyl(0.075, 0.07, (0.12, 0, 0), k['orange'], p, (0, math.pi / 2, 0), 0.01)
    cyl(0.06, 0.45, (0.7, 0, 0), k['alu'], p, (0, math.pi / 2, 0), 0.02)
    bpy.ops.mesh.primitive_cone_add(radius1=0.055, radius2=0.008, depth=0.26, location=(1.05, 0, 0), rotation=(0, math.pi / 2, 0))
    finish(bpy.context.object, k['steel'], p)
    studio((0.2, -11.0, 4.3), (0.25, 0.1, 1.0), 70, (1700, 1150))


def scene_schindler():
    k = kit()
    g = group((-0.35, -0.1, 0), 13)
    s = group((0, 0, 1.36), 0, -14, g)
    slab(3.3, 2.44, 0.12, 0.2, k['dark'], s)
    face(3.0, 2.135, (0, -0.0625, 0), picture('schindler', 0.95), s)
    box((1.6, 0.9, 0.07), (0, 0.28, 0.035), k['alu'], g, 0.03)
    box((1.3, 0.07, 1.2), (0, 0.5, 0.55), k['alu'], g, 0.03, (-0.5, 0, 0))
    box((2.2, 0.26, 0.1), (0, -0.28, 0.09), k['alu'], g, 0.03)
    e = group((2.1, -0.45, 0), -16)                                          # the lift's call panel
    box((1.0, 0.7, 0.1), (0, 0, 0.05), k['dark'], e, 0.03)
    box((0.86, 0.16, 2.0), (0, 0, 1.08), k['steel'], e, 0.03)
    for z, up in ((1.42, 1), (0.78, -1)):
        cyl(0.24, 0.07, (0, -0.1, z), k['dark'], e, (math.pi / 2, 0, 0), 0.02)
        cyl(0.19, 0.08, (0, -0.115, z), k['alu'], e, (math.pi / 2, 0, 0), 0.02)
        bpy.ops.mesh.primitive_cylinder_add(radius=0.1, depth=0.02, vertices=3, location=(0, -0.16, z), rotation=(math.pi / 2, 0, 0))
        tri = bpy.context.object
        if up < 0:
            tri.rotation_euler[1] = math.pi
        finish(tri, k['lamp'] if up > 0 else k['orange'], e)
    studio((0.3, -11.5, 3.3), (0.25, 0, 1.28), 70, (1700, 1150))


def scene_education():
    k = kit()
    cloth, gold = mat('cloth', '#17181f', 0.8, grain=(60, 0.15, 0.08)), mat('gold', '#e2a93b', 0.24, 1.0)
    maroon, cord = mat('maroon', '#8a2b3a', 0.6), mat('cord', '#e2a93b', 0.55)
    g = group((-0.55, 0.2, 0), 24)
    cyl(0.98, 0.72, (0, 0, 0.36), cloth, g, bevel=0.06)
    b = group((0, 0, 0.8), 0, 7, g)
    box((2.75, 2.75, 0.07), (0, 0, 0), cloth, b, 0.02)
    cyl(0.1, 0.07, (0, 0, 0.06), k['dark'], b, bevel=0.03)
    box((0.035, 1.42, 0.03), (0, -0.7, 0.05), cord, b, 0.012)                # tassel cord, over the front edge
    box((0.035, 0.035, 0.2), (0, -1.4, -0.05), cord, b, 0.012)
    cyl(0.07, 0.1, (0, -1.4, -0.19), gold, b, bevel=0.02)
    cyl(0.09, 0.3, (0, -1.4, -0.37), cord, b, bevel=0.03)
    m = group((1.95, -1.05, 0.06), -14)                                      # the medal and its ribbon
    cyl(0.62, 0.1, (0, 0, 0), gold, m, bevel=0.03, verts=96)
    cyl(0.5, 0.03, (0, 0, 0.055), mat('gold2', '#c98d25', 0.35, 1.0), m, bevel=0.01, verts=96)
    for i in range(5):
        a = math.pi / 2 + i * 2 * math.pi / 5
        bpy.ops.mesh.primitive_cone_add(vertices=3, radius1=0.13, radius2=0.0, depth=0.3, location=(0.19 * math.cos(a), 0.19 * math.sin(a), 0.075), rotation=(0, math.pi / 2, a), scale=(0.35, 1, 1))
        finish(bpy.context.object, gold, m)
    cyl(0.09, 0.05, (0, 0.68, 0), gold, m, bevel=0.02)
    for x, turn in ((-0.27, 24), (0.27, -24)):
        r = group((x, 1.2, -0.02), turn, 0, m)
        box((0.36, 1.15, 0.03), (0, 0, 0), maroon, r, 0.012)
        box((0.07, 1.151, 0.032), (0, 0, 0.001), k['pale'], r, 0)
    d = group((-0.15, -2.1, 0.2), -9)                                        # the rolled degree
    cyl(0.2, 2.1, (0, 0, 0), k['pale'], d, (0, math.pi / 2, 0), 0.01)
    cyl(0.13, 2.12, (0, 0, 0), mat('hollow', '#a9abb0', 0.8), d, (0, math.pi / 2, 0), 0)
    cyl(0.212, 0.2, (0, 0, 0), maroon, d, (0, math.pi / 2, 0), 0.01)
    studio((0.3, -11.0, 6.0), (0.25, -0.25, 0.45), 76, (1700, 1150))


SCENES = {n[6:]: f for n, f in list(globals().items()) if n.startswith('scene_')}
OUT.mkdir(parents=True, exist_ok=True)
for name in args[2:] or SCENES:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    SCENES[name]()
    bpy.context.scene.render.filepath = str((OUT / f'{name}.png').resolve())
    bpy.ops.render.render(write_still=True)
    print('rendered', name, flush=True)
