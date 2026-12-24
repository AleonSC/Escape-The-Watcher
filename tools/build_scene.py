"""Builds Escape-The-Watcher.blend from nothing.

    blender -b --factory-startup --python tools/build_scene.py

Edit the .blend directly if you prefer; re-running this overwrites it."""
import importlib.util
import math
import os
import sys

import bpy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (HERE, os.path.join(ROOT, "src")):
    sys.path.insert(0, p)
import etw_core as core      # noqa: E402
import etw_meshes as gm      # noqa: E402

FOG = (0.0125, 0.0155, 0.0215)
FOG_K = 0.0135
SKY_R = 3400.0


# =============================================================== node helpers
class X:
    """A node socket you can do arithmetic on."""

    def __init__(self, b, sock):
        self.b, self.s = b, sock

    def __add__(self, o): return self.b.m("ADD", self, o)
    def __sub__(self, o): return self.b.m("SUBTRACT", self, o)
    def __mul__(self, o): return self.b.m("MULTIPLY", self, o)
    def __truediv__(self, o): return self.b.m("DIVIDE", self, o)
    def __pow__(self, o): return self.b.m("POWER", self, o)
    def __radd__(self, o): return self.b.m("ADD", o, self)
    def __rsub__(self, o): return self.b.m("SUBTRACT", o, self)
    def __rmul__(self, o): return self.b.m("MULTIPLY", o, self)
    def __rtruediv__(self, o): return self.b.m("DIVIDE", o, self)


class Nodes:
    def __init__(self, tree):
        self.t = tree
        self.cache = {}

    def put(self, sock, v):
        if isinstance(v, X):
            self.t.links.new(v.s, sock)
        elif v is not None:
            if sock.type == "RGBA" and len(v) == 3:
                v = (*v, 1.0)
            sock.default_value = v

    def n(self, kind, ins=(), **props):
        nd = self.t.nodes.new(kind)
        for k, v in props.items():
            setattr(nd, k, v)
        for k, v in (ins.items() if isinstance(ins, dict) else enumerate(ins)):
            self.put(nd.inputs[k], v)
        return nd

    def x(self, nd, out=0): return X(self, nd.outputs[out])

    def m(self, op, a, b=None, c=None, clamp=False):
        return self.x(self.n("ShaderNodeMath", (a, b, c)[:1 + (b is not None) + (c is not None)], operation=op, use_clamp=clamp))

    def abs(self, a): return self.m("ABSOLUTE", a)
    def sqrt(self, a): return self.m("SQRT", a)
    def exp(self, a): return self.m("EXPONENT", a)
    def sin(self, a): return self.m("SINE", a)
    def clamp(self, a): return self.m("ADD", a, 0.0, clamp=True)
    def max(self, a, b): return self.m("MAXIMUM", a, b)
    def min(self, a, b): return self.m("MINIMUM", a, b)
    def atan2(self, a, b): return self.m("ARCTAN2", a, b)

    def smooth(self, v, a, b, lo=0.0, hi=1.0):
        return self.x(self.n("ShaderNodeMapRange", {0: v, 1: a, 2: b, 3: lo, 4: hi}, interpolation_type="SMOOTHSTEP"))

    def geo(self, out):
        if "geo" not in self.cache:
            self.cache["geo"] = self.n("ShaderNodeNewGeometry")
        return self.x(self.cache["geo"], out)

    def xyz(self, v):
        nd = self.n("ShaderNodeSeparateXYZ", (v,))
        return self.x(nd, 0), self.x(nd, 1), self.x(nd, 2)

    def vec(self, x, y, z=0.0): return self.x(self.n("ShaderNodeCombineXYZ", (x, y, z)))
    def dot(self, a, b): return self.x(self.n("ShaderNodeVectorMath", (a, b), operation="DOT_PRODUCT"), 1)

    def noise(self, v, scale, detail=2.0, rough=.55, dist=0.0):
        nd = self.n("ShaderNodeTexNoise", {"Vector": v, "Scale": scale, "Detail": detail, "Roughness": rough, "Distortion": dist})
        return self.x(nd, 0)

    def mix(self, f, a, b, mode="MIX"):
        nd = self.n("ShaderNodeMix", data_type="RGBA", blend_type=mode)
        for i, v in ((0, f), (6, a), (7, b)):
            self.put(nd.inputs[i], v)
        return self.x(nd, 2)

    def scene(self, name, out="Fac"):
        """A custom property of the scene: how the game animates every shader at once."""
        nd = self.n("ShaderNodeAttribute", attribute_type="VIEW_LAYER", attribute_name=name)
        return X(self, nd.outputs[out])

    def attr(self, name, out="Fac"):
        return X(self, self.n("ShaderNodeAttribute", attribute_name=name).outputs[out])

    def obcol(self):
        """Object color R, G, B, A: per-object animation without touching the material."""
        nd = self.n("ShaderNodeObjectInfo")
        c = self.n("ShaderNodeSeparateColor", (X(self, nd.outputs["Color"]),))
        return X(self, nd.outputs["Color"]), self.x(c, 0), self.x(c, 1), self.x(c, 2), X(self, nd.outputs["Alpha"])

    def emit(self, col, k=1.0): return self.x(self.n("ShaderNodeEmission", (col, k)))
    def clear(self): return self.x(self.n("ShaderNodeBsdfTransparent"))
    def mixs(self, f, a, b): return self.x(self.n("ShaderNodeMixShader", (f, a, b)))
    def adds(self, a, b): return self.x(self.n("ShaderNodeAddShader", (a, b)))

    def bump(self, h, strength=.4, dist=.05):
        return self.x(self.n("ShaderNodeBump", {"Strength": strength, "Distance": dist, "Height": h}))

    def diffuse(self, col, normal=None):
        nd = self.n("ShaderNodeBsdfDiffuse", {"Color": col, "Roughness": 0.6})
        self.put(nd.inputs["Normal"], normal)
        return self.x(nd)

    def pbr(self, col, rough=.6, metal=0.0, normal=None, spec=.5):
        nd = self.n("ShaderNodeBsdfPrincipled", {"Base Color": col, "Roughness": rough, "Metallic": metal,
                                                 "Specular IOR Level": spec})
        self.put(nd.inputs["Normal"], normal)
        return self.x(nd)

    def tidy(self):
        """Columns by distance from the output, so the graph is readable in the editor."""
        depth = {}
        for nd in self.t.nodes:
            if not any(o.is_linked for o in nd.outputs):
                depth[nd] = 0
        for _ in range(60):
            moved = False
            for l in self.t.links:
                d = depth.get(l.to_node, 0) + 1
                if depth.get(l.from_node, -1) < d:
                    depth[l.from_node], moved = d, True
            if not moved:
                break
        rows = {}
        for nd in self.t.nodes:
            d = depth.get(nd, 0)
            nd.location = (-230 * d, -190 * rows.get(d, 0))
            rows[d] = rows.get(d, 0) + 1


def fog_group():
    g = bpy.data.node_groups.new("ETW Fog", "ShaderNodeTree")
    g.interface.new_socket("Shader", in_out="INPUT", socket_type="NodeSocketShader")
    g.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    b = Nodes(g)
    gi, go = b.n("NodeGroupInput"), b.n("NodeGroupOutput")
    d = b.x(b.n("ShaderNodeCameraData"), 1)
    f = 1 - b.exp(d * b.scene("etw_fogk") * -1.0)
    b.put(go.inputs[0], b.mixs(f, b.x(gi), b.emit(b.scene("etw_fog", "Color"))))
    b.tidy()
    return g


def material(name, fn, fog=True, blend=None, cull=False):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    b = Nodes(mat.node_tree)
    s = fn(b)
    if fog:
        g = b.n("ShaderNodeGroup", node_tree=bpy.data.node_groups["ETW Fog"])
        b.put(g.inputs[0], s)
        s = b.x(g)
    out = b.n("ShaderNodeOutputMaterial")
    b.put(out.inputs[0], s)
    b.tidy()
    if blend:
        mat.surface_render_method = blend
        if blend == "BLENDED":
            mat.show_transparent_back = False
    mat.use_backface_culling = cull
    return mat


# =============================================================== materials
def build_materials():
    M = {}

    def ground(b):
        q = b.x(b.n("ShaderNodeUVMap"))
        a = b.noise(q, 26, 3)
        c = b.noise(q, 420, 3, .65)
        col = b.mix(b.smooth(a, .42, .62), (.030, .027, .023), (.040, .043, .028))
        col = b.mix(b.smooth(c, .35, .75), col, (.085, .078, .066), "MIX")
        return b.diffuse(col, b.bump(c * .7 + b.noise(q, 1500, 1) * .3, .9, .14))
    M["ground"] = material("Ground", ground)

    def slab(b):
        p = b.x(b.n("ShaderNodeTexCoord"), 3)
        c = b.noise(p, 1.6, 4, .65)
        return b.pbr(b.mix(c, (.045, .045, .048), (.15, .15, .15)), .75, 0, b.bump(b.noise(p, 9, 4, .7), .6, .04), .3)
    M["stone"] = material("Stone", slab)

    def bark(b):
        p = b.x(b.n("ShaderNodeTexCoord"), 3)
        x, y, z = b.xyz(p)
        c = b.noise(b.vec(x * 7, y * 7, z * 1.1), 2, 3, .7)
        return b.diffuse(b.mix(c, (.014, .012, .011), (.075, .066, .058)), b.bump(c, .9, .05))
    M["bark"] = material("Dead bark", bark)

    M["grass"] = material("Dead grass", lambda b: b.diffuse(
        b.mix(b.x(b.n("ShaderNodeObjectInfo"), 5), (.050, .045, .028), (.105, .092, .062))))

    def iron(b):
        p = b.x(b.n("ShaderNodeTexCoord"), 3)
        c = b.noise(p, 11, 3, .7)
        return b.pbr(b.mix(b.smooth(c, .45, .7), (.012, .012, .013), (.075, .035, .018)), .52, .55, b.bump(c, .3, .01))
    M["iron"] = material("Rusted iron", iron)

    def wood(b):
        x, y, z = b.xyz(b.x(b.n("ShaderNodeTexCoord"), 3))
        c = b.noise(b.vec(x * 14, y * 14, z * .9), 1.6, 4, .7)
        return b.pbr(b.mix(c, (.022, .012, .008), (.10, .055, .034)), .6, 0, b.bump(c, .6, .015), .35)
    M["wood"] = material("Door wood", wood)

    # Object color drives these: rgb = colour, alpha = brightness
    def glow(b):
        col, *_, a = b.obcol()
        return b.emit(col, a * 12.0)
    M["glow"] = material("Glow", glow, fog=False)

    def halo(b):
        col, *_, a = b.obcol()
        d = b.clamp(b.dot(b.geo("Normal"), b.geo("Incoming")))
        r = b.sqrt(1 - d * d)
        k = (1 - r) ** 2.6 + b.exp(r * -9.0) * 1.6
        dist = b.x(b.n("ShaderNodeCameraData"), 1)
        front = 1 - b.geo("Backfacing")
        return b.adds(b.clear(), b.emit(col, k * a * front * b.exp(dist * -.0035)))
    M["halo"] = material("Halo", halo, fog=False, blend="BLENDED", cull=True)

    def beam(b):
        col, *_, a = b.obcol()
        d = b.abs(b.dot(b.geo("Normal"), b.geo("Incoming")))
        z = b.xyz(b.x(b.n("ShaderNodeTexCoord"), 0))[2]
        dist = b.x(b.n("ShaderNodeCameraData"), 1)
        n = b.noise(b.vec(0, 0, z * 9 - b.scene("etw_time") * .12), 1.5, 1)
        return b.adds(b.clear(), b.emit(col, d ** 3.0 * (1 - z) ** 2.2 * a * (.5 + n) * b.exp(dist * -.003)))
    M["beam"] = material("Beam", beam, fog=False, blend="BLENDED")

    def scour(b):
        *_, r, g, bl, a = b.obcol()     # r = burning away 0..1
        p = b.x(b.n("ShaderNodeTexCoord"), 3)
        n = b.noise(p, 34, 3, .6)
        pale = b.attr("pale")
        vein = b.smooth(b.abs(b.noise(p, 21, 2) - .5), 0.0, .035, 0, 1)
        skin = b.mix(vein, (.060, .022, .022), (.205, .180, .162))
        col = b.mix(pale * b.smooth(n, .2, .6, .30, 1.0), b.mix(b.smooth(n, .3, .7), (.0045, .004, .0045), (.020, .016, .016)), skin)
        s = b.pbr(col, b.smooth(n, .3, .7, .46, .85), 0, b.bump(n + b.noise(p, 150, 3, .7) * .6, .9, .010), .28)
        burn = r * 1.40 - .24
        e = b.noise(p, 9, 4, .62)
        e = b.smooth(e, .28, .72)
        s = b.mixs(b.smooth(e, burn + .01, burn + .16, 1, 0), s, b.emit((1.0, .30, .07), 9.0))
        return s, b.m("GREATER_THAN", e, burn), b
    M["scour"] = material("Scour skin", lambda b: _dissolve(b, *scour(b)[:2]), fog=False, blend="DITHERED")

    def eyepin(b):
        *_, r, g, bl, a = b.obcol()
        d = b.x(b.n("ShaderNodeCameraData"), 1)
        return b.emit((.75, .82, .72), (1 - r) * (1 - r) * (.07 + b.min(d * d * .010, 22.0)))
    M["pin"] = material("Scour eyes", eyepin, fog=False)

    # ---- sky: the whole dome is one emission shader, so the game can stain it red
    def direction(b):
        inc = b.n("ShaderNodeVectorMath", (b.geo("Incoming"),), operation="SCALE")
        inc.inputs["Scale"].default_value = -1.0
        return b.x(inc)

    giant = (-math.sin(core.COLOSSUS_AZ), math.cos(core.COLOSSUS_AZ))

    def sky_col(b, vec, z):
        fog = b.scene("etw_fog", "Color")
        red = b.scene("etw_red")
        zen = b.mix(red, (.0012, .0016, .0030), (.0050, .0009, .0012))
        base = b.mix(b.smooth(z, -.02, .75), fog, zen)
        x, y, _ = b.xyz(vec)
        cl = b.noise(b.vec(x / (z + .22), y / (z + .22), b.scene("etw_time") * .004), 1.7, 4, .6, .7)
        band = b.smooth(cl, .38, .78) * b.smooth(z, .02, .30)
        base = b.mix(band * .75, base, b.mix(red, (.011, .013, .018), (.026, .006, .005)))
        g = b.dot(vec, (giant[0] * .93, giant[1] * .93, .37))
        glow = b.clamp(g) ** 9.0
        return b.mix(1.0, base, b.mix(glow, (0, 0, 0), b.mix(red, (.024, .029, .036), (.036, .0085, .0075))), "ADD")

    def dome(b):
        v = direction(b)
        return b.emit(sky_col(b, v, b.xyz(v)[2]))
    M["sky"] = material("Sky", dome, fog=False)
    M["far"] = material("Far ground", lambda b: b.emit(b.scene("etw_fog", "Color")), fog=False)

    def silhouette(b):
        z = b.xyz(b.geo("Position"))[2]
        mist = b.exp(b.max(z + 4.0, 0.0) * -.022)
        dark = b.mix(b.scene("etw_red"), (.0009, .0011, .0016), (.0016, .0006, .0007))
        # just enough shape that it reads as a body, never as a face
        n = b.dot(b.geo("Normal"), (giant[1] * .8, -giant[0] * .8, .6))
        dark = b.mix(b.smooth(n, .2, 1.0) * .55, dark, (.0042, .0048, .0062))
        return b.emit(b.mix(mist, dark, b.scene("etw_fog", "Color")))
    M["silhouette"] = material("Colossus silhouette", silhouette, fog=False)

    def chainm(b):      # sky chains dissolve upward into the dark
        v = direction(b)
        z = b.xyz(v)[2]
        dark = b.mix(b.scene("etw_red"), (.0012, .0015, .0021), (.0020, .0008, .0009))
        return b.emit(b.mix(b.smooth(z, .42, .92), dark, sky_col(b, v, z)))
    M["skychain"] = material("Sky chain", chainm, fog=False)

    def dust(b):
        col, *_, a = b.obcol()
        z = b.xyz(b.x(b.n("ShaderNodeTexCoord"), 0))[2]
        n = b.noise(b.x(b.n("ShaderNodeTexCoord"), 3), 3.2, 4, .6)
        d = b.abs(b.dot(b.geo("Normal"), b.geo("Incoming")))
        f = b.smooth(n + d * .5 - z * .5, .42, 1.0) * a
        return b.mixs(f, b.clear(), b.emit(b.mix(.7, b.scene("etw_fog", "Color"), (.046, .036, .035))))
    M["dust"] = material("Dust", dust, fog=False, blend="BLENDED")

    M["eye"] = material("The Eye", eye_shader, fog=False, blend="BLENDED")

    # ---- the void
    def portal(b):
        x, _, z = b.xyz(b.x(b.n("ShaderNodeTexCoord"), 3))
        z = z - 1.15
        t = b.scene("etw_time")
        r = b.sqrt(x * x + z * z * .4)
        a = b.atan2(z, x)
        n = b.noise(b.vec(b.sin(a + r * 5 - t * .35), b.m("COSINE", a + r * 5 - t * .35), r * 2.2 - t * .22), 2.1, 4, .6, .6)
        edge = b.smooth(b.max(b.abs(x) / .66, b.abs(z) / 1.17), .72, 1.02)
        col = b.mix(b.smooth(n, .50, .82), (.0, .0, .0), (.085, .10, .15))
        return b.emit(b.mix(edge ** 2.0, col, (.42, .52, .75)), 1.0)
    M["portal"] = material("Portal", portal, fog=False)

    def ash(b):
        p = b.x(b.n("ShaderNodeTexCoord"), 3)
        x, y, z = b.xyz(p)
        c = b.noise(b.vec(x, y, z * .35), .9, 5, .68)
        return b.diffuse(b.mix(c, (.07, .07, .078), (.27, .27, .285)), b.bump(c + b.noise(p, 5, 3, .7) * .4, .7, .12))
    M["ash"] = material("Void stone", ash)
    M["pit"] = material("Maze floor", lambda b: b.diffuse((.012, .012, .014)))

    def vdome(b):
        v = direction(b)
        z = b.xyz(v)[2]
        st = b.smooth(b.noise(v, 260, 0), .80, .88) * b.smooth(z, .02, .35)
        neb = b.smooth(b.noise(v, 2.2, 5, .62, 1.0), .5, .85)
        base = b.mix(b.smooth(z, -.02, .30), b.scene("etw_fog", "Color"), (0, 0, 0))
        base = b.mix(neb * .8, base, (.010, .011, .018), "ADD")
        return b.emit(b.mix(st, base, (.30, .33, .40), "ADD"))
    M["voidsky"] = material("Void sky", vdome, fog=False)
    return M


def _dissolve(b, shader, keep):
    g = b.n("ShaderNodeGroup", node_tree=bpy.data.node_groups["ETW Fog"])
    b.put(g.inputs[0], shader)
    return b.mixs(keep, b.clear(), b.x(g))


def eye_shader(b):
    """One quad. Scene properties: etw_eye 0..1 open, etw_gaze (x, y), etw_pupil 0..1."""
    uv = b.x(b.n("ShaderNodeUVMap"))
    u, v, _ = b.xyz(uv)
    u, v = (u - .5) * 2.0, (v - .5) * 1.4
    o = b.scene("etw_eye")
    wob = (b.noise(b.vec(u * 3, 1.7, 0), 2.0, 2) - .5) * .07
    arch = b.max(1 - u * u * 1.18, 0.0)
    up = arch ** .85 * .47 * o + wob * o
    dn = arch ** 1.25 * -.37 * o + wob * o * .6
    inside = b.smooth(b.min(up - v, v - dn), 0.0, .022)
    lidshade = b.smooth(b.min((up - v) * 1.0, (v - dn) * 1.5), 0.0, .30)

    gx, gy, _ = b.xyz(b.scene("etw_gaze", "Vector"))
    x, y = u - gx, v - gy - .02
    r = b.sqrt(x * x + y * y)
    a = b.atan2(y, x)
    dirn = b.vec(b.m("COSINE", a) * 5.0, b.sin(a) * 5.0, r * 2.4)
    fib = b.noise(dirn, 3.4, 4, .72, .5)
    iris_r = .335
    rr = r / iris_r
    iris = b.mix(b.smooth(rr, .25, 1.0), (.80, .27, .035), (.26, .016, .006))
    iris = b.mix(1.0, iris, b.x(b.n("ShaderNodeCombineColor", (b.smooth(fib, .3, .7, .25, 1.5),) * 3)), "MULTIPLY")
    iris = b.mix(b.smooth(rr, .84, 1.0), iris, (.012, .002, .002))
    pw = .030 + b.scene("etw_pupil") * .10
    slit = b.sqrt((x / pw) * (x / pw) + (y / .255) * (y / .255))
    ragged = slit + (fib - .5) * .35
    iris = b.mix(b.smooth(ragged, .86, 1.12, 1.0, 0.0), iris, (.0, .0, .0))
    ring = b.exp(b.abs(ragged - 1.12) * -9.0)
    iris = b.mix(ring * .6, iris, (1.0, .55, .16), "ADD")

    q = b.vec(u * 2.2, v * 2.2, 0)
    vein = b.abs(b.noise(q, 3.2, 5, .62, 1.6) - .5)
    veins = b.smooth(vein, .0, .045, 1.0, 0.0) * b.smooth(b.abs(u) + b.abs(v) * .5, .22, .85)
    fine = b.smooth(b.abs(b.noise(q, 9.0, 3, .6, 2.0) - .5), 0, .05, .5, 0) * b.smooth(b.abs(u), .3, .9)
    white = b.mix(b.smooth(b.abs(u), .25, .95), (.150, .112, .066), (.085, .024, .014))
    stain = b.smooth(b.noise(q, 1.6, 4, .65), .32, .68, .30, 1.05)
    white = b.mix(1.0, white, b.x(b.n("ShaderNodeCombineColor", (stain, stain, stain))), "MULTIPLY")
    white = b.mix(b.clamp(veins + fine), white, (.105, .004, .003))
    ball = b.mix(b.smooth(r, iris_r - .006, iris_r + .010), iris, white)
    ball = b.mix(lidshade, (.003, .0005, .0005), ball)

    # folds of sky pulled back around it
    d_up = b.max(v - up, 0.0)
    d_dn = b.max(dn - v, 0.0)
    dl = d_up + d_dn
    fold = b.exp(b.abs(dl - .055 * o - .012) * -46.0) + b.exp(b.abs(dl - .13 * o - .02) * -34.0) * .55 + b.exp(b.abs(dl - .23 * o - .03) * -26.0) * .3
    fade = b.smooth(b.sqrt(u * u + v * v * 2.2), .55, .98, 1.0, 0.0)
    rim = fold * fade * b.smooth(o, 0.0, .12)
    skin = b.mix(rim, (.0025, .0007, .0009), (.050, .011, .007))
    glow = b.exp(dl * -5.5) * fade * o
    skin = b.mix(glow, skin, (.032, .005, .0025), "ADD")
    col = b.mix(inside, skin, ball)
    alpha = b.max(inside, b.clamp(rim * 1.1 + b.exp(dl * -7.0) * o * 1.1) * fade) * b.smooth(o, 0.0, .05)
    return b.mixs(alpha, b.clear(), b.emit(col, .55 + inside * .55))


# =============================================================== scene helpers
COL = {}


def collection(name, parent=None):
    c = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(c)
    COL[name] = c
    return c


def mesh(name, geo, mats=(), smooth=False, uv=None, attrs=None, mat_index=None):
    v, faces = geo
    faces = [np.asarray(f, np.int32) for f in faces if len(f)]
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", np.asarray(v, np.float32).ravel())
    loops = np.concatenate([f.ravel() for f in faces])
    sizes = np.concatenate([np.full(len(f), f.shape[1], np.int32) for f in faces])
    me.loops.add(len(loops))
    me.loops.foreach_set("vertex_index", loops)
    me.polygons.add(len(sizes))
    me.polygons.foreach_set("loop_start", np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int32))
    for m in mats:
        me.materials.append(m)
    if mat_index is not None:
        me.polygons.foreach_set("material_index", np.asarray(mat_index, np.int32))
    if uv is not None:
        me.uv_layers.new(name="UVMap").data.foreach_set("uv", np.asarray(uv, np.float32)[loops].ravel())
    for k, a in (attrs or {}).items():
        me.attributes.new(k, "FLOAT", "POINT").data.foreach_set("value", np.asarray(a, np.float32))
    me.update(calc_edges=True)
    me.validate()
    me.polygons.foreach_set("use_smooth", np.full(len(me.polygons), smooth))
    return me


def obj(name, data, col, parent=None, loc=(0, 0, 0), rot=(0, 0, 0), scale=1.0, color=None, shadow=True):
    o = bpy.data.objects.new(name, data)
    col.objects.link(o)
    o.location, o.rotation_euler = loc, rot
    o.scale = (scale,) * 3 if np.isscalar(scale) else scale
    if parent:
        o.parent = parent
    if color:
        o.color = color
    if not shadow and hasattr(o, "visible_shadow"):
        o.visible_shadow = False
    return o


def light(name, kind, col, parent=None, loc=(0, 0, 0), rot=(0, 0, 0), energy=0.0, color=(1, 1, 1), shadow=True, **kw):
    l = bpy.data.lights.new(name, kind)
    l.energy, l.color, l.use_shadow = energy, color, shadow
    for k, v in kw.items():
        setattr(l, k, v)
    return obj(name, l, col, parent, loc, rot)


def empty(name, col, parent=None, loc=(0, 0, 0), size=1.0, **props):
    o = obj(name, None, col, parent, loc)
    o.empty_display_size = size
    for k, v in props.items():
        o[k] = v
    return o


# =============================================================== the field
def build_field(M, L):
    root = collection("World")
    rng = np.random.default_rng(core.SEED)
    N, C = 5, core.SIZE / 5
    chunks = {}
    for i in range(N):
        for j in range(N):
            cx, cy = (i - 2) * C, (j - 2) * C
            col = collection(f"Chunk {i}{j}", root)
            e = empty(f"Chunk_{i}_{j}", col, loc=(cx, cy, 0), size=5, etw_x=cx, etw_y=cy)
            chunks[i, j] = (col, e, cx, cy)
            n = 51
            a = np.linspace(-C / 2, C / 2, n)
            x, y = [q.ravel() for q in np.meshgrid(a, a, indexing="ij")]
            wx, wy = x + cx, y + cy
            z = core.ground_raw(wx, wy, np.sin)
            f = np.clip((np.hypot(wx, wy) - 7) / 27, 0, 1)
            f = f * f * (3 - 2 * f)
            z = core.GROUND0 * (1 - f) + z * f
            v = np.stack([x, y, z], 1)
            uv = np.stack([wx / core.SIZE, wy / core.SIZE], 1)
            me = mesh(f"Ground_{i}{j}", (v, [gm.grid_faces(n, n)[:, ::-1]]), [M["ground"]], True, uv)
            if me.polygons[0].normal.z < 0:
                me.flip_normals()
            obj(f"Ground_{i}{j}", me, col, e)

    def chunk_at(x, y):
        x, y = core.wrap(x), core.wrap(y)
        i, j = int((x + core.HALF) // C) % N, int((y + core.HALF) // C) % N
        col, e, cx, cy = chunks[i, j]
        return col, e, x - cx, y - cy, core.ground(x, y)

    trees = [mesh(f"Tree_{k}", gm.tree(rng), [M["bark"]], True) for k in range(6)]
    rocks = [mesh(f"Rock_{k}", gm.rock(rng), [M["stone"]]) for k in range(5)]
    grass = [mesh(f"Grass_{k}", gm.grass_patch(rng), [M["grass"]]) for k in range(4)]
    for n, (x, y, s, r, k) in enumerate(L["trees"]):
        col, e, lx, ly, z = chunk_at(x, y)
        obj(f"Tree_{n:03d}", trees[k], col, e, (lx, ly, z), (0, 0, r), s)
    for n, (x, y, s, r, k) in enumerate(L["rocks"]):
        col, e, lx, ly, z = chunk_at(x, y)
        obj(f"Rock_{n:03d}", rocks[k], col, e, (lx, ly, z), (0, 0, r), s)
    count = 0
    for _ in range(6000):
        if count >= 520:
            break
        x, y = rng.uniform(-core.HALF, core.HALF, 2)
        if core.tdist(x, y, 0, 0) < 13.5 or math.sin(x * .05 + 1) * math.sin(y * .043 + 2) + rng.normal(0, .35) < 0:
            continue
        col, e, lx, ly, z = chunk_at(x, y)
        g = 2.0
        nx = (core.ground(x - g, y) - core.ground(x + g, y)) / (2 * g)
        ny = (core.ground(x, y - g) - core.ground(x, y + g)) / (2 * g)
        obj(f"Grass_{count:03d}", grass[count % 4], col, e, (lx, ly, z), (-ny, nx, 0), rng.uniform(.8, 1.2), shadow=False)
        count += 1

    # landmarks, so that a second lap is recognisable
    big = mesh("BigLink", gm.link(3.6, 2.1, .30, 28, 9), [M["iron"]], True)
    plank = mesh("Post", gm.tube([(0, 0, -.5), (.03, 0, 3), (.0, .04, 6.6)], [.13, .11, .08], 7), [M["bark"]], True)
    bar = mesh("Crossbar", gm.box(1.9, .1, .1), [M["bark"]])
    brick = [mesh(f"WallStone_{k}", gm.move(gm.rock(rng, 6), (0, 0, -.25), scale=(.62, .50, .62)), [M["stone"]]) for k in range(4)]
    for n, (kind, x, y, r) in enumerate(L["marks"]):
        c, s = math.cos(r), math.sin(r)

        def at(u, w, lift=0.0):
            wx, wy = x + c * u - s * w, y + s * u + c * w
            col, e, lx, ly, z = chunk_at(wx, wy)
            return col, e, (lx, ly, z + lift)
        if kind == "chain":
            for q in range(8):
                col, e, p = at(q * 2.6 - 9.1, math.sin(q * 1.1) * 1.2, (.28, .75)[q % 2])
                obj(f"FallenLink_{n}_{q}", big, col, e, p, (0 if q % 2 else math.pi / 2 + rng.normal(0, .12), math.pi / 2 + rng.normal(0, .10), r + rng.normal(0, .18)))
        elif kind == "wall":
            for q in range(12):
                for h in range(0 if q in (6, 7) else 2 + int(2.4 * abs(math.sin(q * 1.9 + n)))):
                    col, e, p = at(q * .8 - 4.4 + (h % 2) * .35, rng.normal(0, .05), .18 + h * .46)
                    obj(f"Wall_{n}_{q}_{h}", brick[(q + h) % 4], col, e, p, (0, 0, r + rng.normal(0, .15)), rng.uniform(.9, 1.1))
        else:
            for q in range(4):
                col, e, p = at(q * 17.0 - 25.5, 0)
                lean = rng.normal(0, .09, 2)
                o = obj(f"Pole_{n}_{q}", plank, col, e, p, (lean[0], lean[1], r + math.pi / 2))
                obj(f"Bar_{n}_{q}", bar, col, o, (0, 0, 6.0), (0, rng.normal(0, .12), 0))

    # ---- lamps
    lc = collection("Lamps", root)
    post, glass = mesh("LampPost", gm.lamp_post(), [M["iron"]], True), mesh("LampGlass", gm.lamp_glass(), [M["glow"]])
    ball = mesh("HaloSphere", gm.sphere(20, 32), [M["halo"]], True)
    for i, (x, y) in enumerate(L["lamps"]):
        e = empty(f"Lamp_{i:02d}", lc, None, (x, y, core.ground(x, y)), 1, etw_x=x, etw_y=y)
        e.rotation_euler.z = i * 1.3
        obj(f"Lamp_{i:02d}_post", post, lc, e, shadow=False)
        obj(f"Lamp_{i:02d}_glass", glass, lc, e, color=(1, .42, .12, .02), shadow=False)
        obj(f"Lamp_{i:02d}_halo", ball, lc, e, (0, 0, 3.85), scale=.6, color=(1, .40, .12, .05), shadow=False)
        light(f"Lamp_{i:02d}_light", "POINT", lc, e, (0, 0, 3.8), color=(1, .62, .30), shadow_soft_size=.12)

    # ---- the door
    dc = collection("Door", root)
    e = empty("DoorRoot", dc, None, (0, 0, core.GROUND0), 2, etw_x=0.0, etw_y=0.0)
    slab = gm.lathe([(5.6, -.4), (5.6, .02), (5.45, .07), (3.0, .085), (.001, .09)], 40)
    obj("Door_slab", mesh("DoorSlab", slab, [M["stone"]]), dc, e)
    fr = gm.join([gm.box(.20, .26, 2.62, (s * .80, 0, 1.31)) for s in (-1, 1)]
                 + [gm.box(1.98, .32, .22, (0, 0, 2.60)), gm.box(2.14, .38, .08, (0, 0, 2.75)), gm.box(1.5, .30, .10, (0, 0, .09))])
    obj("Door_frame", mesh("DoorFrame", fr, [M["wood"]]), dc, e)
    leaf = [gm.box(1.38, .07, 2.36, (.69, 0, 1.18))]
    for px, pz, w, h in ((.36, .56, .46, .74), (1.02, .56, .46, .74), (.36, 1.62, .46, 1.02), (1.02, 1.62, .46, 1.02)):
        for s in (-1, 1):
            leaf += [gm.box(w, .03, h, (px, s * .045, pz)), gm.box(w * .72, .03, h * .82, (px, s * .062, pz))]
    leaf = gm.join(leaf)
    knob = gm.join([gm.move(gm.sphere(8, 12, .045), (1.27, s * .10, 1.08)) for s in (-1, 1)] + [gm.tube([(1.27, -.1, 1.08), (1.27, .1, 1.08)], .018, 8)])
    nleaf = sum(len(f) for f in leaf[1])
    both = gm.join([leaf, knob])
    idx = np.zeros(sum(len(f) for f in both[1]), int)
    # join() groups by face size; every face here is a quad except sphere caps, which come after
    idx[nleaf:] = 1
    obj("Door_leaf", mesh("DoorLeaf", both, [M["wood"], M["iron"]], mat_index=idx), dc, e, (-.69, 0, .13))
    obj("Door_portal", mesh("DoorPortal", gm.box(1.40, .02, 2.36, (0, 0, 1.31)), [M["portal"]]), dc, e, shadow=False).hide_viewport = True
    for i in range(core.LAMP_COUNT):
        a = math.radians(171 - 18 * i)
        g = empty(f"GlyphStone_{i:02d}", dc, e, (3.78 * math.cos(a), 0, .30 + 3.78 * math.sin(a)), .4)
        g.rotation_euler.y = math.pi / 2 - a
        st = gm.move(gm.rock(rng, 8), (0, 0, -.25), scale=(.60, .30, .66))
        obj(f"Glyph_{i:02d}_stone", mesh(f"GlyphStone_{i:02d}", st, [M["stone"]]), dc, g)
        gl = gm.glyph(i)
        gl = gm.join([gm.move(gl, (0, -.285, 0)), gm.move(gl, (0, .285, 0))])
        obj(f"Glyph_{i:02d}", mesh(f"Glyph_{i:02d}", gl, [M["glow"]]), dc, g, color=(.30, .62, .70, .004), shadow=False)
    light("Door_light", "POINT", dc, e, (0, -2.2, 2.0), color=(.50, .82, 1.0), shadow_soft_size=.4, shadow=False)
    light("Door_light_back", "POINT", dc, e, (0, 2.2, 2.0), color=(.50, .82, 1.0), shadow_soft_size=.4, shadow=False)
    cyl = gm.lathe([(1, 0), (1, .5), (1, 1)], 20)
    b = obj("Door_beam", mesh("Beam", (cyl[0], cyl[1][:1]), [M["beam"]], True), dc, e, (0, 0, 4.4), scale=(.42, .42, 210), color=(.45, .75, 1, 0), shadow=False)
    b.hide_viewport = True


# =============================================================== hunters, sky, void
def build_scours(M):
    col = collection("Scours")
    names = ("stand", "reach", "crouch", "lunge")
    for p, n in enumerate(names):
        v, f, pale, eyes = gm.scour(n)
        ball = gm.sphere(6, 8, .0050)
        full = gm.join([(v, f)] + [gm.move(ball, e) for e in eyes])
        nf = sum(len(a) for a in f)
        idx = np.zeros(sum(len(a) for a in full[1]), int)
        idx[nf:] = 1
        me = mesh(f"Scour_{n}", full, [M["scour"], M["pin"]], True, attrs={"pale": np.concatenate([pale, np.zeros(len(full[0]) - len(v))])}, mat_index=idx)
        me.use_fake_user = True
    for i in range(core.SCOUR_MAX):
        o = obj(f"Scour_{i}", bpy.data.meshes[f"Scour_{names[i % 4]}"], col, None, (-6 + i * 2.2, -34, core.ground(-6 + i * 2.2, -34)), color=(0, 0, 0, 1))
        o["etw_edit"] = "Meshes Scour_stand / reach / crouch / lunge are its four poses."


def build_sky(M):
    col = collection("Sky")
    rng = np.random.default_rng(4)
    root = empty("SkyRoot", col, size=20)
    v, f = gm.sphere(24, 48, SKY_R)
    obj("SkyDome", mesh("SkyDome", (v, [a[:, ::-1] for a in f]), [M["sky"]], True), col, root, shadow=False)
    ring = gm.lathe([(170, -7), (SKY_R, -7)], 64)
    obj("FarGround", mesh("FarGround", (ring[0], ring[1][:1]), [M["far"]]), col, root, shadow=False)

    # empty chains, some still holding what they held it with
    count, LL, WW, R = 50, 26, 14, 2.6
    base = gm.chain(count, LL, WW, R, 12, 5)
    a = np.linspace(.5, 5.6, 22)
    hook = gm.tube(np.stack([15 * np.sin(a), 0 * a, -24 + 15 * np.cos(a)], 1), np.linspace(2.8, .6, 22), 6)
    a = np.linspace(0, 2 * np.pi, 27)[:-1]
    collar = gm.tube(np.stack([12.5 * np.cos(a), 12.5 * np.sin(a), -12 + 3 * np.sin(a)], 1), 2.6, 6, closed=True)
    halfcollar = gm.tube(np.stack([12.5 * np.cos(a[:15]), 12.5 * np.sin(a[:15]), -12 + 5 * np.sin(a[:15])], 1), 2.6, 6)
    kinds = [gm.join([base, x]) if x else base for x in (None, hook, collar, halfcollar)]
    kinds = [mesh(f"SkyChain_{n}", k, [M["skychain"]], True) for n, k in zip(("plain", "hook", "collar", "broken"), kinds)]
    n = 17
    for i in range(n):
        az = core.COLOSSUS_AZ + math.radians(20) + (i + rng.uniform(-.28, .28)) / n * math.radians(330)
        d = rng.uniform(430, 1050)
        z = d * math.tan(math.radians(rng.uniform(5, 21)))
        obj(f"SkyChain_{i:02d}", kinds[int(rng.integers(4))], col, root, (-math.sin(az) * d, math.cos(az) * d, z),
            (0, 0, rng.uniform(0, 3)), (d / 640) ** .5, shadow=False)

    # the colossus
    v, f, names, W = gm.colossus()
    me = mesh("Colossus", (v, f), [M["silhouette"]], True)
    croot = empty("ColossusRoot", col, root, size=60)
    az, D = core.COLOSSUS_AZ, core.COLOSSUS_FAR
    croot.location = (-math.sin(az) * D, math.cos(az) * D, core.COLOSSUS_HANG_Z)
    croot.rotation_euler.z = az
    arm = bpy.data.armatures.new("ColossusRig")
    rig = obj("ColossusRig", arm, col, croot)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for nme, (par, h, t) in gm.BONES.items():
        e = arm.edit_bones.new(nme)
        e.head, e.tail = h, t
        if par:
            e.parent = arm.edit_bones[par]
    bpy.ops.object.mode_set(mode="OBJECT")
    for pb in rig.pose.bones:
        pb.rotation_mode = "QUATERNION"
    body = obj("Colossus", me, col, rig, shadow=False)
    for i, nme in enumerate(names):
        g = body.vertex_groups.new(name=nme)
        w = W[:, i]
        lv = np.round(w * 20).astype(int)       # group equal weights: far fewer calls
        for q in range(1, 21):
            ids = np.nonzero(lv == q)[0]
            if len(ids):
                g.add(ids.tolist(), q / 20, "REPLACE")
    body.modifiers.new("Rig", "ARMATURE").object = rig

    # its chain, from where the lower links end up into the dark
    up = gm.chain(56, 26, 14, 2.7, 12, 5)
    top = up[0][:, 2].max()
    upper = obj("ColossusChain", mesh("ColossusChain", (up[0] - (0, 0, top), up[1]), [M["skychain"]], True), col, root, shadow=False)
    end = gm.CHAIN_TOP - 5.4
    upper.location = (croot.location.x + math.sin(-az) * 0, croot.location.y, core.COLOSSUS_HANG_Z + end + top)
    off = 9.0
    upper.location.x += -math.sin(az) * off
    upper.location.y += math.cos(az) * off
    upper.rotation_euler.z = az

    half = gm.sphere(20, 40, 1.0)
    obj("Dust", mesh("DustShell", half, [M["dust"]], True), col, root, (croot.location.x, croot.location.y, 0), scale=(200, 200, 60), color=(1, 1, 1, 0), shadow=False).hide_viewport = True

    # the eye
    E, el = 1900.0, .90
    w = 2 * E * math.tan(math.radians(34))
    p = np.array([[-.5, 0, -.35], [.5, 0, -.35], [.5, 0, .35], [-.5, 0, .35]]) * w
    q = obj("Eye", mesh("Eye", (p, [np.array([[0, 1, 2, 3]])]), [M["eye"]], uv=[(0, 0), (1, 0), (1, 1), (0, 1)]), col, root, shadow=False)
    q.location = (-math.sin(az) * math.cos(el) * E, math.cos(az) * math.cos(el) * E, math.sin(el) * E)
    q.rotation_euler = (el, 0, az)
    q.hide_viewport = True

    light("Moon", "SUN", col, None, (0, 0, 60), (math.radians(62), 0, math.pi + az), .11, (.62, .74, 1.0), shadow=False)


VOID_Z = -600.0


def build_void(M):
    col = collection("Void")
    rng = np.random.default_rng(21)
    root = empty("VoidRoot", col, loc=(0, 0, VOID_Z), size=5)
    v, f = gm.sphere(20, 40, 1500)
    obj("VoidDome", mesh("VoidDome", (v, [a[:, ::-1] for a in f]), [M["voidsky"]], True), col, root, shadow=False)
    slabs = []
    y = -1.5
    while y < 82:       # broken causeway
        L = rng.uniform(1.6, 2.6)
        t = rng.uniform(.5, 1.6)
        m = gm.box(4.1 + rng.uniform(-.3, .7), L - .10, t)
        slabs.append(gm.move(m, (rng.uniform(-.15, .15), y + L / 2, core.void_ground(y + L / 2) - t / 2), gm.rot("x", math.atan((core.void_ground(y + L) - core.void_ground(y)) / L)) @ gm.rot("z", rng.normal(0, .012))))
        y += L
    gy = core.VOID_GATE_Y
    slabs.append(gm.box(300, 17, 1.0, (0, gy - 8.5, -.52)))         # the plaza
    obj("VoidPath", mesh("VoidPath", gm.join(slabs), [M["ash"]]), col, root)
    rise = lambda v: v + np.stack([0 * v[:, 0], 0 * v[:, 0], [core.maze_rise(q) for q in v[:, 1]]], 1)
    a, b_ = np.meshgrid(np.linspace(0, 300, 40), np.linspace(-150, 150, 3), indexing="ij")
    floor = rise(np.stack([b_.ravel(), a.ravel(), 0 * a.ravel() - .02], 1))
    obj("MazeFloor", mesh("MazeFloor", (floor, [gm.grid_faces(40, 3)[:, ::-1]]), [M["pit"]]), col, root, (0, gy, 0))
    maze = gm.maze(rng)
    maze = (rise(maze[0]), maze[1])
    obj("Maze", mesh("Maze", maze, [M["ash"]]), col, root, (0, core.VOID_GATE_Y, 0))
    gate = [gm.box(3.4, 4.2, 25, (s * 5.0, 0, 12.5), .88) for s in (-1, 1)]
    gate += [gm.box(17, 4.8, 3.6, (0, 0, 26.4)), gm.box(20, 3.6, 1.5, (0, 0, 29.2)), gm.box(6.8, 3.0, 2.4, (0, .4, 21.0))]
    obj("MazeGate", mesh("MazeGate", gm.join(gate), [M["ash"]]), col, root, (0, core.VOID_GATE_Y - 1.2, 0))
    drift = [mesh(f"Drift_{k}", gm.rock(rng), [M["ash"]]) for k in range(3)]
    for i in range(64):
        s = rng.choice((-1, 1))
        obj(f"Drift_{i:02d}", drift[i % 3], col, root, (s * rng.uniform(11, 75), rng.uniform(6, 92), rng.uniform(-8, 50)),
            tuple(rng.uniform(0, 6, 3)), rng.uniform(.35, 2.1))
    e = empty("VoidDoor", col, root, (0, -.2, core.void_ground(0)), 1)
    for n in ("Door_frame", "Door_leaf"):
        o = obj("Void" + n, bpy.data.objects[n].data, col, e)
        if n == "Door_leaf":
            o.location = (-.69, 0, .13)
    light("VoidSun", "SUN", col, root, (0, 0, 60), (math.radians(38), math.radians(-34), 0), 1.5, (.72, .80, 1.0), angle=.03)
    light("VoidGateLight", "POINT", col, root, (0, core.VOID_GATE_Y + 9, 8), energy=2600, color=(.80, .88, 1.0), shadow_soft_size=1.0)


def build_player():
    col = collection("Player")
    e = empty("FlashRoot", col, loc=(0, -19, core.ground(0, -19) + core.EYE_HEIGHT))
    e.rotation_euler = (math.pi / 2 + .1, 0, 0)
    light("Flash", "SPOT", col, e, (.26, -.22, 0), energy=360, color=(1, .93, .80), spot_size=math.radians(44), spot_blend=.75, shadow_soft_size=.03)
    light("FlashSpill", "SPOT", col, e, (.26, -.22, 0), energy=38, color=(1, .90, .78), spot_size=math.radians(96), spot_blend=1.0, shadow_soft_size=.1, shadow=False)
    # starts behind the player and casts no shadow: carries the beam into the distance
    light("FlashFar", "SPOT", col, e, (0, 0, 6), energy=6500, color=(1, .93, .82), spot_size=math.radians(25), spot_blend=.8, shadow_soft_size=.05, shadow=False)
    cam = bpy.data.cameras.new("Camera")
    cam.lens, cam.clip_end, cam.clip_start = 21.5, 6000, .05
    c = obj("Camera", cam, col, None, (0, -19, core.ground(0, -19) + core.EYE_HEIGHT), (math.pi / 2 + .10, 0, 0))
    bpy.context.scene.camera = c


# =============================================================== settings, scripts, sounds
def settings():
    sc = bpy.context.scene
    ids = [e.identifier for e in sc.render.bl_rna.properties["engine"].enum_items]
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in ids else "BLENDER_EEVEE"
    ev = sc.eevee
    for k, v in (("taa_samples", 1), ("taa_render_samples", 16), ("use_raytracing", False), ("use_shadows", True),
                 ("shadow_ray_count", 1), ("shadow_step_count", 4), ("shadow_resolution_scale", .75),
                 ("use_taa_reprojection", True), ("use_shadow_jitter_viewport", False), ("light_threshold", .004)):
        if hasattr(ev, k):
            setattr(ev, k, v)
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Base Contrast"
    sc.view_settings.exposure = 1.1
    sc.render.resolution_x, sc.render.resolution_y = 1280, 720
    sc.unit_settings.system = "METRIC"
    w = sc.world or bpy.data.worlds.new("World")
    sc.world = w
    w.use_nodes = True
    w.node_tree.nodes.clear()
    b = Nodes(w.node_tree)
    out = b.n("ShaderNodeOutputWorld")
    b.put(out.inputs[0], b.x(b.n("ShaderNodeBackground", ((.50, .62, .90), .020))))
    for k, v in (("etw_fog", list(FOG)), ("etw_fogk", FOG_K), ("etw_red", 0.0), ("etw_time", 0.0), ("etw_eye", 0.0),
                 ("etw_gaze", [0.0, 0.0, 0.0]), ("etw_pupil", .2)):
        sc[k] = v


def embed():
    for f in ("etw_core.py", "etw_game.py"):
        t = bpy.data.texts.new(f)
        with open(os.path.join(ROOT, "src", f), encoding="utf-8") as h:
            t.write(h.read())
        t.use_module = f == "etw_game.py"       # "Register": runs when the file is opened
        t.use_fake_user = True
        t.cursor_set(0)
    folder = os.path.join(ROOT, "sounds")
    for f in sorted(os.listdir(folder)):
        s = bpy.data.sounds.load(os.path.join(folder, f))
        s.name = os.path.splitext(f)[0]
        s.pack()
        s.filepath = "//sounds/" + f
        s.use_fake_user = True


def pose_giant():
    spec = importlib.util.spec_from_file_location("etw_build", os.path.join(ROOT, "src", "etw_game.py"))
    game = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(game)       # any name but etw_game: loads it without registering
    game.pose_rig(bpy.data.objects["ColossusRig"], core.colossus_pose("hang", 0, 0)[0])


def interface():
    """Every 3D view opens on the start of the game, rendered, with no clutter."""
    for scr in bpy.data.screens:
        for ar in scr.areas:
            for sp in ar.spaces:
                if sp.type != "VIEW_3D":
                    continue
                if scr.name == "Layout":        # Blender turns "Rendered" views grey on opening; this one it keeps
                    sp.shading.type = "MATERIAL"
                    sp.shading.use_scene_lights = sp.shading.use_scene_world = True
                sp.clip_start, sp.clip_end = .05, 6000
                sp.lens = 24
                r = sp.region_3d
                if r and scr.name == "Layout":
                    r.view_perspective = "CAMERA"
                    sp.overlay.show_floor = sp.overlay.show_axis_x = sp.overlay.show_axis_y = False
                    sp.overlay.show_extras = sp.overlay.show_relationship_lines = sp.overlay.show_bones = False
                    sp.overlay.show_cursor = False


def main():
    bpy.ops.wm.read_factory_settings(use_empty=False)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    for c in list(bpy.data.collections):
        bpy.data.collections.remove(c)
    settings()
    fog_group()
    M = build_materials()
    L = core.make_layout()
    build_field(M, L)
    build_scours(M)
    build_sky(M)
    build_void(M)
    build_player()
    embed()
    pose_giant()
    for n in ("Void",):         # its sun would light the field; switch it on in the Outliner to edit it
        bpy.data.collections[n].hide_viewport = bpy.data.collections[n].hide_render = True
    interface()
    bpy.context.view_layer.objects.active = None
    for o in bpy.data.objects:
        o.select_set(False)
    bpy.context.view_layer.update()
    out = os.environ.get("ETW_OUT") or os.path.join(ROOT, "Escape-The-Watcher.blend")
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    print(f"saved {out}: {os.path.getsize(out) / 1e6:.1f} MB, {len(bpy.data.objects)} objects, "
          f"{sum(len(m.vertices) for m in bpy.data.meshes)} vertices, Blender {bpy.app.version_string}")


if __name__ == "__main__":
    main()
