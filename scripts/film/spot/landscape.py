"""Art direction for the film set. Geometry is shared between colour and depth passes."""

import random
from math import cos, pi, sin, tau

import garden as g
import numpy as np
from garden import Vector, b, mat, mesh, scene


def erase_object(o):
    if o and o.type == "MESH":
        b.data.objects.remove(o, do_unlink=True)


def daylight():
    sky = g.world.node_tree
    g.ramp.color_ramp.elements[0].color = (2.03, 2.54, 2.97, 1)
    g.ramp.color_ramp.elements[1].position = 0.76
    g.ramp.color_ramp.elements[1].color = (0.073, 0.314, 0.954, 1)
    g.ramp.color_ramp.elements.new(0.20).color = (0.54, 1.10, 1.98, 1)
    tc = sky.nodes.new("ShaderNodeVectorMath")
    tc.operation = "MULTIPLY"
    tc.inputs[1].default_value = (2, 2, 7)
    sky.links.new(g.coord.outputs["Normal"], tc.inputs[0])
    turb = sky.nodes.new("ShaderNodeTexNoise")
    turb.inputs["Scale"].default_value = 3.0
    turb.inputs["Detail"].default_value = 5.8
    turb.inputs["Roughness"].default_value = 0.62
    turb.inputs["Distortion"].default_value = 0.43
    sky.links.new(tc.outputs[0], turb.inputs[0])
    m = sky.nodes.new("ShaderNodeMapRange")
    m.inputs[1].default_value = 0.49
    m.inputs[2].default_value = 0.74
    m.inputs[4].default_value = 0.55
    sky.links.new(turb.outputs[0], m.inputs[0])
    q = sky.nodes.new("ShaderNodeMixRGB")
    q.inputs[2].default_value = (2.34, 2.46, 2.55, 1)
    sky.links.new(m.outputs[0], q.inputs[0])
    sky.links.new(g.ramp.outputs[0], q.inputs[1])
    sky.links.new(q.outputs[0], g.mix.inputs[2])
    g.sun.energy = 8.0
    g.sun.color = (1.0, 0.797, 0.59)
    g.sun.angle = 0.027
    g.mix.inputs[1].default_value = (0.623, 0.789, 1.044, 1)
    g.bg.inputs["Strength"].default_value = 1.42
    scene.view_settings.exposure = -0.89
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.adaptive_threshold = 0.062
    scene.cycles.sample_clamp_indirect = 4.8


def coast():
    # Replace the simple distant skyline with layered, eroded peninsulas.
    for o in list(scene.objects):
        if o.type != "MESH":
            continue
        if o.name.startswith("Hills") or o.active_material == g.water:
            erase_object(o)
    sea = mat("Adriatic", (0.008, 0.14, 0.18), 0.12, 0.32)
    tree = sea.node_tree
    node = tree.nodes.new
    link = tree.links.new
    bs = tree.nodes.get("Principled BSDF")
    bs.inputs["IOR"].default_value = 1.34
    tc = node("ShaderNodeTexCoord")
    mult = node("ShaderNodeVectorMath")
    mult.operation = "MULTIPLY"
    mult.inputs[1].default_value = (0.62, 1, 1)
    link(tc.outputs["Object"], mult.inputs[0])
    noise = node("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 2.7
    noise.inputs["Roughness"].default_value = 0.57
    noise.inputs["Detail"].default_value = 3
    link(mult.outputs[0], noise.inputs["Vector"])
    bump = node("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.36
    bump.inputs["Distance"].default_value = 0.069
    link(noise.outputs[0], bump.inputs["Height"])
    link(bump.outputs[0], bs.inputs["Normal"])
    depth = node("ShaderNodeCameraData")
    taper = node("ShaderNodeMapRange")
    taper.inputs[1].default_value = 17
    taper.inputs[2].default_value = 135
    link(depth.outputs["View Distance"], taper.inputs[0])
    tint = node("ShaderNodeMixRGB")
    tint.inputs[1].default_value = (0.005, 0.141, 0.140, 1)
    tint.inputs[2].default_value = (0.010, 0.074, 0.10, 1)
    link(taper.outputs[0], tint.inputs[0])
    link(tint.outputs[0], bs.inputs["Base Color"])
    fog = node("ShaderNodeMixRGB")
    fog.inputs[1].default_value = (0.0, 0.024, 0.04, 1)
    fog.inputs[2].default_value = (0.26, 0.53, 0.73, 1)
    link(taper.outputs[0], fog.inputs[0])
    link(fog.outputs[0], bs.inputs["Emission Color"])
    bs.inputs["Emission Strength"].default_value = 0.8
    g.box(0, 0, -6.32, 950, 950, 0.12, sea, 0)
    rng = random.Random(223)
    for j in range(4):
        clr = [(0.93, 1.29, 1.71), (0.42, 0.742, 0.965), (0.141, 0.39, 0.56), (0.056, 0.22, 0.28)][j]
        land = mat(
            "Coast",
            (0.016 + 0.003 * j, 0.030 + 0.009 * j, 0.029 + 0.006 * j),
            0,
            0.96,
            (1.1, 0.31, 0.32, (1.0, 0.78, 0.4)),
        )
        bs = land.node_tree.nodes.get("Principled BSDF")
        bs.inputs["Emission Color"].default_value = (*clr, 1)
        bs.inputs["Emission Strength"].default_value = 1
        r0 = [266, 187, 133, 87][j]
        vs = []
        fs = []
        strands = 14
        for i in range(1551):
            a = -3.7 + i * 0.0037
            phase = a + j * 0.46
            detail = sum((0.41**m) * sin((2.7**m) * a * 4.61 + 1 + j * 4 + m * 0.54) for m in range(6))
            levels = [
                0.088 + 0.045 * detail + 0.021 * cos(6 * phase - 1.0),
                0.055 + 0.040 * detail + 0.026 * cos(5 * phase + 0.5),
                -0.022 + 0.108 * cos(3.4 * a + 1.08) + 0.019 * detail,
                -0.041 + 0.104 * cos(3.98 * a - 3.26) + 0.021 * detail,
            ]
            z = r0 * max(0.0, levels[j])
            shift = (
                0.070 * sin(8 * phase)
                + 0.065 * sin(a * 10.5 + j * 0.61)
                + 0.033 * detail
                + 0.004 * sin(a * 43.3)
            )
            for l in range(strands):
                u = l / (strands - 1)
                r = r0 * (
                    0.90 + shift + u * 0.25 + 0.021 * sin(8 * u + phase * 14) + 0.0023 * rng.random()
                )
                height = -6.44 + z * (u**0.74) * (
                    1
                    + 0.13
                    * (sin(phase * 15 - 3 * u) + 0.51 * sin(7 * u + 35 * a) + 0.3 * sin(13 * u + 88 * a))
                    * (1 - u)
                )
                height += z * (rng.random() - 0.5) * 0.024
                vs.append((r * cos(a), r * sin(a), height))
                if i and l:
                    k = i * strands + l
                    fs.append((k - strands - 1, k - 1, k, k - strands))
        mesh("Rocky coast", vs, fs, land)


def wood():
    # Overlap closed branch ends. A lobed cross section catches grazing sunlight.
    erase_object(b.data.objects.get("Branches"))
    rng = random.Random(81)
    vv = []
    ff = []
    for start in range(0, len(g.bv), 16):
        pairs = g.bv[start : start + 16]
        p = sum((Vector(x) for x in pairs[::2]), Vector()) / 8
        q = sum((Vector(x) for x in pairs[1::2]), Vector()) / 8
        a = (Vector(pairs[0]) - p).length
        z = (Vector(pairs[1]) - q).length
        d = (q - p).normalized()
        axis = d.orthogonal().normalized()
        side = d.cross(axis)
        count = 24 if a > 0.07 else 10
        loops = 10 if a > 0.07 else 3
        phase = rng.random() * pi
        first = len(vv)
        for h in range(loops + 1):
            u = h / loops
            mid = p.lerp(q, u) + d * (0.44 * z * (u**3) - 0.56 * a * ((1 - u) ** 3))
            mid += axis * (a * 0.065 * sin(u * pi) * cos(phase + u * 4))
            radius = a * (1 - u) + z * u
            if h in (loops, 0):
                radius *= 0.72
            for k in range(count):
                angle = tau * k / count
                t = angle + 0.29 * u
                r = radius * (
                    1 + 0.10 * cos(4 * t + phase) + 0.05 * sin(7 * t + phase * 2) + 0.022 * cos(10 * t)
                )
                vv.append(tuple(mid + (cos(angle) * axis + sin(angle) * side) * r))
                if h:
                    i = first + h * count + k
                    j = first + h * count + (k + 1) % count
                    ff.append((i - count, j - count, j, i))
        ff.append(tuple(first + i for i in reversed(range(count))))
        ff.append(tuple(first + loops * count + i for i in range(count)))
    bark = g.rough("Weathered olive", (0.114, 0.064, 0.030), 13, 0.69, 0.02, (1.7, 1.7, 0.31))
    mesh("Olive and cypress wood", vv, ff, bark)
    # Small brass fasteners and plugs make the scale of the two benches readable.
    for x, y, s in [(4.73, 1.92, 1), (-3.79, 2.03, -1)]:
        for end in (-0.82, 0.82):
            for j in range(4):
                mid = x + (0.209 + 0.019 * j) * s
                h = 0.492 + 0.101 * j + 0.046
                g.rod(
                    (mid - 0.026 * s, y + end, h), (mid - 0.032 * s, y + end, h), 0.0073, g.brass, 0.0008
                )
            for j in range(6):
                g.cyl(x - 0.23 + 0.09 * j, y + end, 0.439, 0.442, 0.0056, g.brass, 0.00032)


def flowers():
    # Thin leaves with a small transmitted component. Pollen lands on the centre
    # of each rosette, so flowers remain legible at the start of the walk.
    planting = b.data.objects["Garden planting"].data
    coords = np.empty(3 * len(planting.vertices), dtype="f")
    planting.vertices.foreach_get("co", coords)
    x, y, z = coords.reshape(-1, 3).T
    keep = (x > 4.68) & (x < 5.24) & (y > 0.60) & (y < 3.28) & (z < 1.12)
    x[keep] = 5.085 + 0.28 * (x[keep] - 4.68)
    planting.vertices.foreach_set("co", coords)
    planting.update()
    for i, m in enumerate(g.leaves):
        tree = m.node_tree
        bs = tree.nodes.get("Principled BSDF")
        out = tree.nodes.get("Material Output")
        bs.inputs["Roughness"].default_value = 0.60
        trans = tree.nodes.new("ShaderNodeBsdfTranslucent")
        trans.inputs[0].default_value = tuple(bs.inputs["Base Color"].default_value)
        mix = tree.nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = 0.16 if i not in (9, 10, 11, 12, 13, 14) else 0.27
        tree.links.new(bs.outputs[0], mix.inputs[1])
        tree.links.new(trans.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], out.inputs[0])
    centers = {}
    for i in range(0, len(g.lv), 5):
        if g.lm[i * 4 // 5] not in (9, 10, 11, 12, 13, 14):
            continue
        p = tuple(g.lv[i])
        centers[p] = centers.get(p, 0) + 1
    vv = []
    ff = []
    for (x, y, z), n in centers.items():
        if n < 4:
            continue
        if 4.68 < x < 5.24 and 0.60 < y < 3.28 and z < 1.12:
            x = 5.085 + 0.28 * (x - 4.68)
        k = len(vv)
        r = 0.010
        for j in range(8):
            vv.append((x + r * cos(j * pi / 4), y + r * sin(j * pi / 4), z + 0.006))
        vv.append((x, y, z + 0.017))
        for j in range(8):
            ff.append((k + j, k + (j + 1) % 8, k + 8))
    if vv:
        mesh("Flower centres", vv, ff, mat("Pollen", (0.95, 0.52, 0.047), 0, 0.64))
    print("Flower centres", len(ff) // 8, flush=True)


def style():
    daylight()
    coast()
    wood()
    flowers()
