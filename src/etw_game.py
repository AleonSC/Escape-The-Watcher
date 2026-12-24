"""Escape The Watcher - the part that runs inside Blender.

Drives the open 3D view as the player's eyes: a modal operator reads keys and mouse,
etw_core.Game decides what happens, View moves the scene, Audio and Hud do the rest.
Everything the game touches is put back when you quit."""
import math
import os
import random
import sys
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Euler, Vector

if "etw_core.py" in bpy.data.texts:
    core = bpy.data.texts["etw_core.py"].as_module()
else:
    import etw_core as core

FOG, FOG_RED, FOG_VOID = (.0125, .0155, .0215), (.0150, .0074, .0082), (.0070, .0076, .0100)
FOGK, FOGK_VOID = .0135, .0042
AMBER, CYAN = (1.0, .50, .17), (.36, .74, .88)
VOID_Z = -600.0
HIDDEN_Z = -3000.0
FOV = 82.0
POSES = ("Scour_stand", "Scour_reach", "Scour_crouch", "Scour_lunge")
SESSION = None                  # the running game, if any


def lerp(a, b, k):
    return a + (b - a) * k


def mix3(a, b, k):
    return tuple(lerp(p, q, k) for p, q in zip(a, b))


def pose_rig(rig, angles):
    """Apply {bone: (x, y, z)} rotations given about the body's axes, not each bone's own."""
    for pb in rig.pose.bones:
        r = angles.get(pb.name)
        if r is None:
            continue
        rest = pb.bone.matrix_local.to_quaternion()
        pb.rotation_quaternion = rest.inverted() @ Euler(r).to_quaternion() @ rest


# =============================================================== sound
class Audio:
    """Positional sound through Blender's own audio engine. Silent if there is no device."""

    def __init__(self, volume):
        self.volume = volume
        self.dev = None
        self.beds = {}
        self.pos = {}
        try:
            import aud
            self.dev = aud.Device()
            self.dev.distance_model = aud.DISTANCE_MODEL_INVERSE_CLAMPED
            self.snd = self.load(aud)
        except Exception as e:
            print("Escape The Watcher: no sound -", e)
            self.dev = None

    @staticmethod
    def load(aud):
        """Decode every packed sound into memory. (Sound.factory is None until a sound has
        been used on a timeline, so it cannot be relied on here.)"""
        snd = {}
        for s in bpy.data.sounds:
            if s.packed_file:
                path = os.path.join(bpy.app.tempdir, "etw_" + s.name + ".ogg")
                with open(path, "wb") as f:
                    f.write(s.packed_file.data)
            else:
                path = bpy.path.abspath(s.filepath)
            snd[s.name] = aud.Sound.file(path).cache()
        if not snd:
            raise RuntimeError("this .blend holds no sounds")
        return snd

    def play(self, name, vol=1.0, pitch=1.0, at=None, ref=6.0, loop=False):
        if not self.dev or name not in self.snd:
            return None
        try:
            s = self.snd[name]
            self.dev.lock()
            try:
                h = self.dev.play(s)
                h.volume = vol * self.volume
                h.pitch = pitch
                if loop:
                    h.loop_count = -1
                if at is not None:
                    h.relative = False
                    h.location = at
                    h.distance_reference = ref
                    h.attenuation = 1.0
            finally:
                self.dev.unlock()
            return h
        except Exception as e:
            print("Escape The Watcher: could not play", name, "-", e)
            return None

    def bed(self, name, target, rate=.5, at=None, ref=6.0):
        """Keep a looping sound at a target volume, fading toward it."""
        b = self.beds.get(name)
        if b is None:
            if target <= 0:
                return
            b = self.beds[name] = [self.play(name, 0.0, 1.0, at, ref, loop=True), 0.0, 0.0, rate]
        b[2], b[3] = target, rate
        if at is not None and b[0]:
            try:
                b[0].location = at
            except Exception:
                pass

    def update(self, dt, loc, quat):
        if not self.dev:
            return
        for b in self.beds.values():
            if b[1] != b[2]:
                step = b[3] * dt
                b[1] = min(b[2], b[1] + step) if b[1] < b[2] else max(b[2], b[1] - step)
                try:
                    b[0].volume = b[1] * self.volume
                except Exception:
                    pass
        try:
            self.dev.listener_location = tuple(loc)
            self.dev.listener_orientation = tuple(quat)
        except Exception:
            pass

    def mute(self, on):
        if self.dev:
            try:
                self.dev.volume = 0.0 if on else 1.0
            except Exception:
                pass

    def stop(self):
        self.mute(False)
        if self.dev:
            try:
                self.dev.stopAll()
            except Exception:
                pass
        self.dev = None


# =============================================================== the scene
class View:
    """Copies the game state onto the Blender scene, and puts the scene back afterwards."""

    def __init__(self, shadows=True, grass=True):
        O = bpy.data.objects
        self.scene = bpy.context.scene
        self.rng = random.Random()
        self.saved = []
        self.save_scene()
        self.tiles = [[o, o["etw_x"], o["etw_y"]] for o in O if "etw_x" in o]
        self.lamps = [(O[f"Lamp_{i:02d}"], O[f"Lamp_{i:02d}_glass"], O[f"Lamp_{i:02d}_halo"], O[f"Lamp_{i:02d}_light"]) for i in range(core.LAMP_COUNT)]
        self.glow = [0.0] * core.LAMP_COUNT
        self.glyphs = [O[f"Glyph_{i:02d}"] for i in range(core.LAMP_COUNT)]
        self.gglow = [0.0] * core.LAMP_COUNT
        self.scours = [O[f"Scour_{i}"] for i in range(core.SCOUR_MAX)]
        self.flash = [(O["Flash"], O["Flash"].data.energy), (O["FlashSpill"], O["FlashSpill"].data.energy), (O["FlashFar"], O["FlashFar"].data.energy)]
        self.flash_k = -1.0
        self.aim = None
        self.swing = 0.0            # door leaf angle
        self.pulse = 0.0            # glyph flash, passed on to the beam
        self.red = 0.0
        self.landed = 1e9
        self.snapped = 1e9
        self.posed = 0.0
        self.gaze = Vector((0, 0, 0))
        self.gaze_to = Vector((0, 0, 0))
        self.gaze_t = 0.0
        self.pupil = .2
        self.blink = 12.0
        self.lampflick = 0.0
        self.in_void = False
        self.t = 0.0
        self.warm = True
        self.shown = {}             # shader values last sent
        self.clock_in = 0.0
        self.upper = O["ColossusChain"].location.copy()
        self.leaf = O["Door_leaf"]
        # Show everything once behind the black title card, so no shader has to compile mid-game.
        for n in ("Eye", "Dust", "Door_portal", "Door_beam"):
            O[n].hide_viewport = False
        for n in ("World", "Sky", "Scours", "Player", "Void"):
            bpy.data.collections[n].hide_viewport = False
        for o in self.scours:
            o.location.z = HIDDEN_Z
        self.scene.eevee.use_shadows = shadows
        if not grass:
            for o in O:
                if o.name.startswith("Grass_"):
                    o.hide_viewport = True

    # -- save and restore
    def save_scene(self):
        s = self.scene
        self.props = {k: (list(s[k]) if hasattr(s[k], "to_list") else s[k]) for k in s.keys() if k.startswith("etw_") and k in s}
        self.shad = s.eevee.use_shadows
        for o in bpy.data.objects:
            pose = [(b, b.rotation_quaternion.copy()) for b in o.pose.bones] if o.pose else None
            self.saved.append((o, o.location.copy(), o.rotation_euler.copy(), o.scale.copy(), tuple(o.color), o.hide_viewport,
                               o.data if o.type == "MESH" else None, o.data.energy if o.type == "LIGHT" else None, pose))
        self.cols = [(c, c.hide_viewport) for c in bpy.data.collections]

    def restore(self):
        for o, loc, rot, sc, col, hid, data, energy, pose in self.saved:
            try:
                if o.location != loc:
                    o.location = loc
                if o.rotation_euler != rot:
                    o.rotation_euler = rot
                if o.scale != sc:
                    o.scale = sc
                if tuple(o.color) != col:
                    o.color = col
                if o.hide_viewport != hid:
                    o.hide_viewport = hid
                if data and o.data != data:
                    o.data = data
                if energy is not None and o.data.energy != energy:
                    o.data.energy = energy
                for b, q in pose or ():
                    b.rotation_quaternion = q
            except ReferenceError:
                pass
        for c, h in self.cols:
            c.hide_viewport = h
        for k, v in self.props.items():
            self.scene[k] = v
        self.scene.eevee.use_shadows = self.shad

    def warmed(self):
        self.warm = False
        for n in ("Eye", "Dust", "Door_portal", "Door_beam"):
            bpy.data.objects[n].hide_viewport = True
        bpy.data.collections["Void"].hide_viewport = True

    def shader(self, **values):
        """Send values to every material that reads them. Blender does not notice a custom
        property changing, so touch a real one when, and only when, something moved."""
        dirty = False
        for k, v in values.items():
            old = self.shown.get(k)
            new = tuple(v) if hasattr(v, "__len__") else (v,)
            if old is None or max(abs(a - b) for a, b in zip(old, new)) > 1e-4:
                self.shown[k] = new
                self.scene["etw_" + k] = list(v) if hasattr(v, "__len__") else v
                dirty = True
        if dirty:
            vs = self.scene.view_settings
            vs.exposure = vs.exposure

    # -- events from the rules
    def on(self, e, g):
        O = bpy.data.objects
        k = e[0]
        if k == "event_begin":
            self.lampflick = 3.2
            O["Eye"].hide_viewport = False
        elif k == "chain_snap":
            self.snapped = 0.0
            O["Dust"].hide_viewport = False
        elif k == "giant_land":
            self.landed = 0.0
        elif k == "event_end":
            O["Dust"].hide_viewport = True
        elif k == "door_open":
            O["Door_portal"].hide_viewport = False
        elif k == "enter_void":
            self.in_void = True
            for n, on in (("World", False), ("Sky", False), ("Scours", False), ("Void", True)):
                bpy.data.collections[n].hide_viewport = not on

    # -- every frame
    def sync(self, g, dt, eye, rot):
        self.t += dt
        self.clock_in -= dt
        # Each push costs a few ms, so batch them: 30 a second in the cinematic, fewer otherwise.
        self.push = self.clock_in <= 0
        if self.push:
            self.clock_in = .033 if g.state == "cinematic" else .05 if g.door_open or g.eye > 0 else .15
        self._flash(g, dt, eye, rot)
        if self.in_void:
            if self.push:
                self.shader(time=self.t, fog=FOG_VOID, fogk=FOGK_VOID)
            return
        wrap = core.wrap
        for t in self.tiles:
            o, x, y = t
            cx, cy = o.location.x, o.location.y
            # a little slack stops far tiles flipping back and forth at the seam
            if abs(cx - g.x) > 256 or abs(cy - g.y) > 256:
                o.location.x, o.location.y = g.x + wrap(x - g.x), g.y + wrap(y - g.y)
        self._lamps(g, dt)
        self._door(g, dt)
        self._scours(g, dt)
        self._sky(g, dt, rot)

    def _flash(self, g, dt, eye, rot):
        q = rot.to_quaternion()
        self.aim = q if self.aim is None else self.aim.slerp(q, 1 - math.exp(-dt * 16))
        r = bpy.data.objects["FlashRoot"]
        k = 0.0
        if g.light:
            k = 1.0
            weak = core.clamp(1 - g.battery / .16)
            if weak and self.rng.random() < .30 * weak:
                k = self.rng.uniform(.05, .6)
            if g.danger > .72 and self.rng.random() < .10:
                k *= self.rng.uniform(.3, .8)
            k *= lerp(1, .55, weak)
        if k or self.flash_k:
            r.location = eye
            r.rotation_euler = self.aim.to_euler()
        if k != self.flash_k:
            self.flash_k = k
            for o, e in self.flash:
                o.data.energy = e * k

    def _lamps(self, g, dt):
        self.lampflick = max(0.0, self.lampflick - dt)
        for i, (root, glass, halo, lite) in enumerate(self.lamps):
            l = g.lamps[i]
            v = self.glow[i]
            if l.lit:
                v = min(1.0, v + dt * 1.1)
                b = v if v >= 1 else v * self.rng.choice((.25, .8, 1, 1.2))
                b *= 1 + .05 * math.sin(self.t * 9 + i) * math.sin(self.t * 5.3 + 2 * i)
                if self.lampflick > 0:
                    b *= self.rng.choice((.08, .3, 1, 1))
            else:
                v = max(0.0, v - dt * 1.5)
                b = v
                if l.progress > 0:
                    b = max(b, l.progress * self.rng.uniform(.05, .5))
            self.glow[i] = v
            d = math.hypot(*g.rel(l.x, l.y))
            ember = .035 + .018 * math.sin(self.t * 1.7 + i * 2.1)
            glass.color = (*mix3((1, .30, .07), AMBER, b), max(ember, b * 1.1))
            halo.color = (1, .46, .15, ember * 1.6 + b * .55)
            sc = lerp(.55, 1.75, min(1, b * 1.4)) * (1 + d * (.008 + .012 * min(1, b)))
            if abs(halo.scale.x - sc) > .01:
                halo.scale = (sc, sc, sc)
            e = round(b * 2300, 1)
            if lite.data.energy != e:
                lite.data.energy = e

    def _door(self, g, dt):
        n = g.lit if not g.door_open else 10
        for i, o in enumerate(self.glyphs):
            v, on = self.gglow[i], i < n
            if (on and v < 1) or (not on and v > 0):
                v = min(1.0, v + dt * .55) if on else max(0.0, v - dt)
                self.gglow[i] = v
                flash = 1 + 5 * math.exp(-((v - .35) / .12) ** 2) if on else 1
                o.color = (*mix3((.30, .62, .70), CYAN, v), .004 + .32 * v * flash)
                for m in ("Door_light", "Door_light_back"):
                    bpy.data.objects[m].data.energy = 9 + sum(self.gglow) * 6 + (flash - 1) * 40 * on
                self.pulse = (flash - 1) * on
        bm = bpy.data.objects["Door_beam"]
        lit = sum(self.gglow)
        a = 0.0 if g.state == "cinematic" else round(.014 * lit + .010 * self.pulse, 4)
        if bm.hide_viewport and lit and not self.warm:
            bm.hide_viewport = False
        if abs(bm.color[3] - a) > 5e-4:
            bm.color = (.42, .74, 1, a)
        if g.door_open and self.swing < 1:
            self.swing = min(1.0, self.swing + dt / 4.5)
            self.leaf.rotation_euler.z = -math.radians(118) * core.smooth(self.swing)
            for m in ("Door_light", "Door_light_back"):
                bpy.data.objects[m].data.energy = 69 + 120 * core.smooth(self.swing)

    def _scours(self, g, dt):
        for o, s in zip(self.scours, g.scours):
            if g.state == "dead" and g.killer == s.idx:
                continue                # the operator is holding it up to the camera
            if not s.active:
                if o.location.z != HIDDEN_Z:
                    o.location.z = HIDDEN_Z
                    o.color = (0, 0, 0, 1)
                continue
            dx, dy = g.rel(s.x, s.y)
            x, y = g.x + dx, g.y + dy
            me = bpy.data.meshes[POSES[s.pose]]
            if o.data != me:
                o.data = me
            a = math.atan2(-dy, -dx) + math.pi / 2
            if s.burn > 0:
                a += self.rng.uniform(-.06, .06)
                x += self.rng.uniform(-.03, .03)
            loc = (x, y, core.ground(x, y) - .03)
            if tuple(o.location) != loc:
                o.location = loc
            if abs(core.angdiff(o.rotation_euler.z, a)) > .002:
                o.rotation_euler.z = a
            k = core.smooth(s.since_warp, 0, .13)
            sc = (lerp(.15, 1, k), lerp(.4, 1, k), lerp(1.35, 1, k))
            if tuple(o.scale) != sc:
                o.scale = sc
            if o.color[0] != s.burn:
                o.color = (s.burn, 0, 0, 1)

    def _sky(self, g, dt, rot):
        O = bpy.data.objects
        O["SkyRoot"].location = (g.x, g.y, 0)
        want = 0.0 if not g.event_done else core.smooth(g.t, 3.4, 12) if g.state == "cinematic" else .8
        self.red += (want - self.red) * (1 - math.exp(-dt * 1.2))
        send = {"red": round(self.red, 3), "fog": mix3(FOG, FOG_RED, round(self.red, 3)), "fogk": FOGK}

        # the colossus
        az, d = core.COLOSSUS_AZ, g.col_dist
        root, rig = O["ColossusRoot"], O["ColossusRig"]
        if g.colossus != "hang":
            ang, drop = core.colossus_pose(g.colossus, g.col_t, g.col_phase)
            self.posed += dt
            if self.posed > .045 or g.state == "cinematic":
                self.posed = 0.0
                pose_rig(rig, ang)
            root.location = (-math.sin(az) * d, math.cos(az) * d, g.col_z + drop)
            self.snapped += dt
            t = self.snapped
            if t < 40:
                up = O["ColossusChain"]
                up.location = self.upper + Vector((0, 0, 46 * (1 - math.exp(-t * 5)) * (1 + .5 * math.exp(-t * 1.1) * math.cos(t * 7))))
                up.rotation_euler = (.035 * math.exp(-t * .1) * math.sin(t * 1.1), .05 * math.exp(-t * .1) * math.sin(t * .83), az)
        if self.landed < 7:
            self.landed += dt
            t = self.landed
            k = 1 - math.exp(-t * .9)
            O["Dust"].scale = (60 + 290 * k, 60 + 290 * k, 18 + 60 * k)
            O["Dust"].color = (1, 1, 1, .95 * core.smooth(t, 0, .25) * (1 - core.smooth(t, 1.5, 6.8)))

        # the eye
        if g.eye > 0:
            seen = rot.to_quaternion() @ Vector((0, 0, -1))
            q = O["Eye"].location.normalized()
            looked = seen.dot(q) > .88
            self.gaze_t -= dt
            if g.state == "cinematic":
                t = g.t
                self.gaze_to = Vector((-.30, .02, 0)) if 6.2 < t < 7.4 else Vector((.28, .05, 0)) if 7.4 <= t < 8.6 else Vector((0, -.05, 0))
            elif looked:
                self.gaze_to = Vector((0, -.06, 0))
            elif self.gaze_t < 0:
                self.gaze_t = self.rng.uniform(.8, 3.2)
                self.gaze_to = Vector((self.rng.uniform(-.24, .24), self.rng.uniform(-.09, .02), 0))
            self.gaze = self.gaze.lerp(self.gaze_to, 1 - math.exp(-dt * 9))
            self.blink -= dt
            lid = 1.0
            if self.blink < .5 and g.state != "cinematic":
                lid = abs(self.blink - .2) / .3 if self.blink > -.1 else 1.0
                if self.blink < -.1:
                    self.blink = self.rng.uniform(7, 19)
            pup = .75 if g.state == "cinematic" and 4 < g.t < 8.8 else .10 if looked else .4
            self.pupil = lerp(self.pupil, pup, 1 - math.exp(-dt * 4))
            send.update(eye=round(g.eye * core.clamp(lid), 3), gaze=(round(self.gaze.x, 3), round(self.gaze.y, 3), 0.0), pupil=round(self.pupil, 2))
        if self.push:
            self.shader(time=self.t, **send)


# =============================================================== the screen
VERT = "void main(){ uv = pos; gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }"
FRAG = """
float h(vec2 p){ vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
void main(){
  vec2 c = (uv - 0.5) * vec2(1.15, 1.0);
  float r = dot(c, c) * 2.2;
  float vig = clamp(smoothstep(0.18, 1.0, r) * fx.z, 0.0, 1.0);
  float n = h(floor(uv * size / 2.0) + floor(fx.x * 24.0) * 17.13);
  float tear = step(0.985, h(vec2(floor(uv.y * 90.0), floor(fx.x * 18.0)))) * fx.w;
  float dark = vig + (1.0 - vig) * fx.y * (0.5 + r) * n;       // film grain only ever darkens
  float snow = clamp(fx.w * fx.w + tear * 0.4, 0.0, 1.0) * n;    // static, when something is wrong
  // composite in premultiplied colour: grain, then static, then the fade
  vec3 col = vec3(0.55, 0.56, 0.6) * snow * (1.0 - fade.a) + fade.rgb * fade.a;
  float a = 1.0 - (1.0 - dark) * (1.0 - snow) * (1.0 - fade.a);
  fragColor = vec4(col / max(a, 0.0001), a);
}"""


class Hud:
    def __init__(self):
        i = gpu.types.GPUShaderCreateInfo()
        i.push_constant("VEC4", "fade")
        i.push_constant("VEC4", "fx")
        i.push_constant("VEC2", "size")
        i.vertex_in(0, "VEC2", "pos")
        f = gpu.types.GPUStageInterfaceInfo("etw_iface")
        f.smooth("VEC2", "uv")
        i.vertex_out(f)
        i.fragment_out(0, "VEC4", "fragColor")
        i.vertex_source(VERT)
        i.fragment_source(FRAG)
        self.shader = gpu.shader.create_from_info(i)
        self.quad = batch_for_shader(self.shader, "TRI_STRIP", {"pos": ((0, 0), (1, 0), (0, 1), (1, 1))})
        self.flat = gpu.shader.from_builtin("UNIFORM_COLOR")

    def rect(self, x, y, w, h, col):
        gpu.state.blend_set("ALPHA")        # drawing text turns it off
        b = batch_for_shader(self.flat, "TRI_STRIP", {"pos": ((x, y), (x + w, y), (x, y + h), (x + w, y + h))})
        self.flat.uniform_float("color", col)
        b.draw(self.flat)

    def text(self, s, x, y, size, col, spread=0.0, center=True):
        """spread adds letter spacing, in ems."""
        blf.size(0, size)
        gap = spread * size
        w = sum(blf.dimensions(0, c)[0] + gap if c != " " else size * .35 + gap for c in s) - gap if spread else blf.dimensions(0, s)[0]
        x = x - w / 2 if center else x
        blf.color(0, *col)
        if not spread:
            blf.position(0, x, y, 0)
            blf.draw(0, s)
            return
        for c in s:
            blf.position(0, x, y, 0)
            blf.draw(0, c)
            x += (blf.dimensions(0, c)[0] if c != " " else size * .35) + gap

    def draw(self, S, W, H):
        g, u = S.game, H / 1080
        gpu.state.blend_set("ALPHA")
        sh = self.shader
        sh.bind()
        fade = S.fade
        sh.uniform_float("fade", fade)
        d = g.danger if g.state == "play" else 0.0
        sh.uniform_float("fx", (time.perf_counter() % 100, .30 + .35 * d, .85 + .25 * d, S.static + max(0, d - .6) * .35))
        sh.uniform_float("size", (W, H))
        self.quad.draw(sh)
        pale = lambda a: (.80, .82, .84, a)
        cx = W / 2

        if S.mode == "title":
            a = core.smooth(S.age, .6, 2.6)
            self.text("ESCAPE THE WATCHER", cx, H * .60, 74 * u, pale(a), .34)
            a = core.smooth(S.age, 1.8, 3.6)
            for k, s in enumerate(("Light all ten lamps. The door will open.", "They come after the first one.")):
                self.text(s, cx, H * .53 - k * 38 * u, 25 * u, pale(a * .75))
            rows = (("W A S D", "walk"), ("SHIFT", "run"), ("MOUSE", "look"), ("F  or  CLICK", "flashlight - up close, it drives them off"),
                    ("HOLD E", "light a lamp"), ("ESC", "pause / quit"))
            for k, (key, what) in enumerate(rows):
                y = H * .37 - k * 34 * u
                blf.size(0, 20 * u)
                w = blf.dimensions(0, key)[0]
                self.text(key, cx - 24 * u - w, y, 20 * u, (.95, .72, .40, a), center=False)
                self.text(what, cx + 8 * u, y, 20 * u, pale(a * .8), center=False)
            if not S.view.warm:
                self.text("press SPACE", cx, H * .08, 24 * u, pale(a * (.55 + .35 * math.sin(S.age * 3))), .12)
        elif S.mode == "play" and g.state in ("play", "void"):
            if g.state == "play":
                self.battery(S, g, W, H, u)
                if g.focus:
                    p = g.focus.progress
                    self.text("hold E", cx, H * .36, 24 * u, pale(.8))
                    if p > 0:
                        self.rect(cx - 70 * u, H * .345, 140 * u, 3 * u, (1, 1, 1, .15))
                        self.rect(cx - 70 * u, H * .345, 140 * u * p, 3 * u, (1, .66, .30, .95))
            if S.msg_t > 0 and S.msg:
                a = min(1, S.msg_t) * core.smooth(S.msg_age, 0, .6)
                self.text(S.msg, cx, H * .22, 27 * u, pale(a * .9), .05)
            if S.count_t > 0:
                a = min(1, S.count_t)
                for i in range(core.LAMP_COUNT):
                    on = i < g.lit
                    self.rect(cx + (i - 4.5) * 26 * u - 5 * u, H * .90, 10 * u, 10 * u, (.45, .85, 1, a) if on else (1, 1, 1, .13 * a))
        elif S.mode == "play" and g.state == "ended" and g.t > 4:
            a = core.smooth(g.t, 4, 6.5)
            self.text("YOU ESCAPED THE WATCHER", cx, H * .56, 58 * u, pale(a), .28)
            a = core.smooth(g.t, 6.5, 8.5)
            self.text("Something built this place to be lost in.", cx, H * .48, 26 * u, pale(a * .75))
            a = core.smooth(g.t, 9, 11)
            m = int(g.clock)
            self.text(f"{m // 60}:{m % 60:02d}     caught {g.caught}x", cx, H * .38, 22 * u, pale(a * .6))
            self.text("ENTER  play again          ESC  quit", cx, H * .10, 20 * u, pale(a * .6))
        if S.mode == "paused":
            self.rect(0, 0, W, H, (0, 0, 0, .72))
            self.text("PAUSED", cx, H * .56, 46 * u, pale(1), .3)
            self.text("ESC  resume          Q  quit", cx, H * .47, 23 * u, pale(.75))
        gpu.state.blend_set("NONE")

    def battery(self, S, g, W, H, u):
        x, y, w, h = W - 150 * u, 48 * u, 92 * u, 20 * u
        b = g.battery
        a = .85 if g.light else .42
        low = b < .16
        col = (1, .28, .18, a if not low or int(S.age * 4) % 2 else a * .35) if low else (.85, .87, .80, a)
        t = 2 * u
        for r in ((x, y, w, t), (x, y + h - t, w, t), (x, y, t, h), (x + w - t, y, t, h), (x + w, y + h * .28, 5 * u, h * .44)):
            self.rect(*r, col)
        self.rect(x + 5 * u, y + 5 * u, (w - 10 * u) * b, h - 10 * u, col)
        if g.stamina < .98:
            self.rect(x, y - 12 * u, w * g.stamina, 3 * u, (1, .3, .2, .6) if g.winded else (.7, .75, .8, .4))


# =============================================================== one play session
class Session:
    def __init__(self, op):
        self.set = bpy.context.scene.etw
        self.game = core.Game()
        self.view = View(self.set.shadows, self.set.grass)
        self.audio = Audio(self.set.volume)
        self.hud = Hud()
        self.mode = "title"         # title | play | paused
        self.age = 0.0
        self.last = time.perf_counter()
        self.keys = set()
        self.dx = self.dy = 0.0
        self.toggle = False
        self.msg, self.msg_t, self.msg_age = "", 0.0, 0.0
        self.count_t = 0.0
        self.static = 0.0
        self.fade = (0, 0, 0, 1)
        self.black = 1.0            # fade level of fade_rgb, eased toward black_to
        self.black_to, self.black_rate = 0.0, .5
        self.fade_rgb = (0, 0, 0)
        self.heart = 0.0
        self.bob = 0.0
        self.roll = 0.0
        self.fov = FOV
        self.eye = Vector()
        self.rot = Euler((math.pi / 2, 0, 0))
        self.rng = random.Random()
        self.fps = 60.0

    def say(self, s, secs=4.5):
        self.msg, self.msg_t, self.msg_age = s, secs, 0.0

    # -- events from the rules become sound and text
    def handle(self, e):
        g, A = self.game, self.audio
        self.view.on(e, g)
        k = e[0]
        here = self.eye

        def at(x, y, up=1.8):
            dx, dy = g.rel(x, y)
            return (g.x + dx, g.y + dy, core.ground(x, y) + up)
        if k == "step":
            A.play(f"step{self.rng.randrange(4)}", .34 if e[1] else .20, self.rng.uniform(.88, 1.12))
        elif k in ("light_on", "light_off"):
            A.play("switch", .5, 1.0 if k == "light_on" else .85)
        elif k == "light_dead":
            A.play("switch_dead", .5)
        elif k == "winded":
            A.play("breath", .5)
        elif k == "lamp_lit":
            l = g.lamps[e[1]]
            A.play("ignite", .8, 1, at(l.x, l.y, 3.8), 8)
            self.count_t = 7.0
        elif k == "chime":
            # heard from anywhere: a quiet bell in your head, a louder one from the door
            A.play(f"chime{e[1]:02d}", .34)
            A.play(f"chime{e[1]:02d}", .9, 1, at(0, 0, 3), 55)
            if e[1] not in (1, core.EVENT_AT, core.LAMP_COUNT):
                self.say(f"Somewhere, the door answers.   {e[1]} / {core.LAMP_COUNT}")
        elif k == "first_lamp":
            self.say("Something out there clicks.", 6)
        elif k == "lamp_lost":
            A.play("lamp_out", .7)
            self.count_t = 7.0
        elif k == "respawn":
            self.black, self.black_to, self.black_rate = 1.0, 0.0, .5
            self.say("One of your lights has gone out." if core.LOSE_LAMP_ON_CATCH and not g.door_open else "Again.", 6)
        elif k == "click":
            A.play(f"click{(e[1] * 2 + self.rng.randrange(2)) % 6}", .95, e[4] * self.rng.uniform(.95, 1.05), at(e[2], e[3], 2.3), 17)
        elif k == "scour_appear":
            s = g.scours[e[1]]
            A.play("warp", .35, .6, at(s.x, s.y), 12)
        elif k == "warp":
            A.play("warp", .55, self.rng.uniform(.8, 1.2), at(e[2], e[3]), 7)
        elif k == "banish":
            A.play("banish", .75, self.rng.uniform(.9, 1.1), at(e[2], e[3]), 9)
            self.static = .22
        elif k == "caught":
            A.play("scare", 1.0)
            self.static = .5
            self.keys.discard("E")
        elif k == "event_begin":
            self.msg_t = 0
            A.play("lamp_out", .6, .6)
        elif k == "eye_open":
            A.play("eye_open", 1.0)
        elif k == "chain_strain":
            A.play("chain_strain", .85, .8)
        elif k == "chain_snap":
            A.play("chain_snap", 1.0, .85)
        elif k == "giant_land":
            A.play("giant_land", 1.0)
            self.static = .10
        elif k == "event_end":
            self.say("It sees you. Keep lighting them.", 6)
        elif k == "giant_step":
            a, d = core.COLOSSUS_AZ, 40
            A.play("giant_step", .40 + .45 * e[1], self.rng.uniform(.94, 1.04), (here.x - math.sin(a) * d, here.y + math.cos(a) * d, here.z), 40)
        elif k == "door_open":
            A.play("door_open", .55)
            A.play("door_open", 1.0, 1, at(0, 0), 50)
            self.say("The door is open. Run.", 7)
        elif k == "enter_void":
            self.fade_rgb, self.black, self.black_to, self.black_rate = (.86, .92, 1.0), 1.0, 0.0, .32
            A.play("ending", .55)
            self.msg_t = 0
        elif k == "void_whisper":
            A.play("whisper", .7)
            A.play("click3", .8, .7, (0, core.VOID_GATE_Y + 25, VOID_Z + 5), 14)
        elif k == "ended":
            self.fade_rgb, self.black_to, self.black_rate = (0, 0, 0), 1.0, .30
            A.play("chime01", .5, .5)

    # -- one frame
    def tick(self):
        now = time.perf_counter()
        dt = min(now - self.last, .1)
        self.last = now
        self.fps = lerp(self.fps, 1 / max(dt, 1e-3), .05)
        if self.mode == "paused":
            return
        g = self.game
        self.age += dt
        if self.view.warm and self.age > 3.0:
            self.view.warmed()
        self.msg_t, self.msg_age, self.count_t = self.msg_t - dt, self.msg_age + dt, self.count_t - dt
        if self.mode == "play":
            K = self.keys
            k = self.set.sensitivity * .0021
            i = core.Input(("W" in K or "UP_ARROW" in K) - ("S" in K or "DOWN_ARROW" in K),
                           ("D" in K or "RIGHT_ARROW" in K) - ("A" in K or "LEFT_ARROW" in K),
                           bool(K & {"LEFT_SHIFT", "RIGHT_SHIFT"}), "E" in K,
                           -self.dx * k, self.dy * k * (-1 if self.set.invert else 1), self.toggle)
            for e in g.update(dt, i):
                self.handle(e)
        self.dx = self.dy = 0.0
        self.toggle = False
        self.camera(g, dt)
        self.view.sync(g, dt, self.eye, self.rot)
        if g.state == "dead":
            self.jumpscare(g)
        self.sounds(g, dt)
        self.screen(g, dt)

    def camera(self, g, dt):
        v = math.hypot(g.vx, g.vy) if self.mode == "play" and g.state in ("play", "void") else 0.0
        self.bob += dt * (1.2 + v * 1.55)
        amp = .008 + .011 * min(v, 7) / 3.6
        t = self.age
        sh = g.shake
        j = lambda f, p: math.sin(t * f + p) * math.sin(t * f * .37 + p * 2)
        side = (g.vx * math.cos(g.yaw) + g.vy * math.sin(g.yaw)) if v else 0.0
        self.roll = lerp(self.roll, -side * .0035, 1 - math.exp(-dt * 7))
        z = g.z() + (VOID_Z if self.view.in_void else 0.0)
        c, s = math.cos(g.yaw), math.sin(g.yaw)
        sway = math.cos(self.bob * 1.0) * amp * 1.1
        self.eye = Vector((g.x + c * sway + j(31, 1) * sh * .10, g.y + s * sway + j(27, 2) * sh * .10,
                           z + core.EYE_HEIGHT + abs(math.sin(self.bob)) * amp * 2.4 + j(37, 3) * sh * .16))
        self.rot = Euler((math.pi / 2 + g.pitch + .004 * math.sin(t * .9) + j(33, 4) * sh * .022,
                          self.roll * 0, g.yaw + .003 * math.sin(t * .61) + j(29, 5) * sh * .020))
        self.rot = (self.rot.to_matrix() @ Euler((0, 0, self.roll + j(23, 6) * sh * .02)).to_matrix()).to_euler()
        fov = FOV + (7 if v > 5 else 0)
        if g.state == "cinematic":
            fov = FOV - 6 * core.smooth(g.t, 1, 4) - 20 * core.smooth(g.t, 11, 14) * (1 - core.smooth(g.t, 15.2, 18))
        self.fov = lerp(self.fov, fov, 1 - math.exp(-dt * 5))

    def jumpscare(self, g):
        O = bpy.data.objects
        o = self.view.scours[g.killer]
        if g.t < 1.45:
            me = bpy.data.meshes["Scour_lunge"]
            if o.data != me:
                o.data = me
            q = self.rot.to_matrix()
            f = q @ Vector((0, 0, -1))
            f.z = 0
            f.normalize()
            k = core.smooth(g.t, 0, .16)
            d = lerp(1.7, .44, k) + self.rng.uniform(-.015, .015)
            face = self.eye + f * d
            j = .02 * (1 + g.t)
            o.location = (face.x + f.x * .50 + self.rng.uniform(-j, j), face.y + f.y * .50 + self.rng.uniform(-j, j), self.eye.z - 1.99 + self.rng.uniform(-j, j))
            o.rotation_euler = (self.rng.uniform(-.012, .012), self.rng.uniform(-.018, .018), math.atan2(-f.y, -f.x) + math.pi / 2)
            o.scale, o.color = (1, 1, 1), (0, 0, 0, 1)
            r = O["FlashRoot"]
            r.location = self.eye
            r.rotation_euler = self.rot
            on = 1.0 if self.rng.random() < .8 else .1
            O["FlashSpill"].data.energy = 26 * on
            self.view.flash_k = -1
            g.pitch *= .8
        elif o.location.z != HIDDEN_Z:
            o.location.z = HIDDEN_Z
            for l, _ in self.view.flash:
                l.data.energy = 0

    def sounds(self, g, dt):
        A = self.audio
        void = g.state in ("void", "ended")
        calm = g.state == "dead" and g.t > 1.4
        A.bed("wind", 0 if void or calm else .40 if g.state != "cinematic" else .15, .3)
        A.bed("drone", 0 if void or calm else .20 + .02 * g.peak, .2)
        A.bed("dread", .34 if g.event_done and not void and g.state != "cinematic" else 0, .12)
        A.bed("void", .55 if void else 0, .25)
        A.bed("burn", .6 if any(s.burn > 0 and s.active for s in g.scours) and g.state == "play" else 0, 6)
        if not void:
            for name, lit, vol in (("lamp_hum", True, .5), ("ember", False, .55)):
                ls = [l for l in g.lamps if l.lit == lit]
                if ls:
                    l = min(ls, key=lambda l: core.tdist(g.x, g.y, l.x, l.y))
                    dx, dy = g.rel(l.x, l.y)
                    A.bed(name, vol, .5, (g.x + dx, g.y + dy, core.ground(l.x, l.y) + 3.8), 2.6)
                elif name in A.beds:
                    A.bed(name, 0, 1)
        self.heart -= dt
        if g.danger > .30 and g.state == "play" and self.heart <= 0:
            self.heart = lerp(1.15, .48, g.danger)
            A.play("heart", .25 + .6 * g.danger)
        A.update(dt, self.eye, self.rot.to_quaternion())

    def screen(self, g, dt):
        self.static = max(0.0, self.static - dt * .28)
        if self.view.warm:
            pass
        elif self.black < self.black_to:
            self.black = min(self.black_to, self.black + self.black_rate * dt)
        else:
            self.black = max(self.black_to, self.black - self.black_rate * dt)
        rgb, a = self.fade_rgb, core.smooth(self.black)
        if self.mode == "title":
            a = 1.0 if self.view.warm else max(a, .35)
        if self.mode == "play" and g.state == "dead":
            rgb, a = (0, 0, 0), 1.0 if g.t > 1.45 else (.35 if self.rng.random() < .12 else 0.0)
            if g.t < .07:
                rgb, a = (.5, .02, .02), .5
        if g.state == "play" and self.black_to == 0 and self.black == 0:
            self.fade_rgb = (0, 0, 0)
        self.fade = (*rgb, a)

    def close(self):
        self.audio.stop()
        self.view.restore()


# =============================================================== operators
def find_view(window):
    areas = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    if not areas:
        return None, None
    a = max(areas, key=lambda a: a.width * a.height)
    return a, next(r for r in a.regions if r.type == "WINDOW")


class ETW_OT_play(bpy.types.Operator):
    """Play Escape The Watcher in the 3D view"""
    bl_idname = "etw.play"
    bl_label = "Play"

    @classmethod
    def poll(cls, context):
        return SESSION is None and not bpy.app.background

    def execute(self, context):
        win = context.window or context.window_manager.windows[0]
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        area, region = find_view(win)
        if not area:
            area = max(win.screen.areas, key=lambda a: a.width * a.height)
            area.type = "VIEW_3D"
            area, region = find_view(win)
        full = win.screen.show_fullscreen
        if context.scene.etw.fullscreen and not full:
            # no region here: it is freed when the area is maximised, and Blender 4.3 then crashes
            with context.temp_override(window=win, area=area):
                bpy.ops.screen.screen_full_area(use_hide_panels=True)
            try:
                with context.temp_override(window=win):
                    bpy.ops.wm.window_fullscreen_toggle()
            except Exception:
                pass

        def start():        # one beat later, so the new layout has settled
            a, r = find_view(win)
            with bpy.context.temp_override(window=win, screen=win.screen, area=a, region=r):
                bpy.ops.etw.run("INVOKE_DEFAULT", restore_area=context_full(full))
        context_full = lambda f: bpy.context.scene.etw.fullscreen and not f
        bpy.app.timers.register(start, first_interval=.35)
        return {"FINISHED"}


class ETW_OT_run(bpy.types.Operator):
    bl_idname = "etw.run"
    bl_label = "Escape The Watcher"
    bl_options = {"INTERNAL", "GRAB_CURSOR", "BLOCKING"}

    restore_area: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    KEYS = {"W", "A", "S", "D", "E", "LEFT_SHIFT", "RIGHT_SHIFT", "UP_ARROW", "DOWN_ARROW", "LEFT_ARROW", "RIGHT_ARROW"}

    def invoke(self, context, event):
        global SESSION
        if SESSION or not context.area or context.area.type != "VIEW_3D":
            return {"CANCELLED"}
        self.win, self.area, self.region = context.window, context.area, context.region
        self.space = self.area.spaces.active
        self.setup()
        try:
            self.S = SESSION = Session(self)
        except Exception:
            self.teardown()
            raise
        bpy.app.driver_namespace["etw_session"] = SESSION
        self.mx, self.my = event.mouse_x, event.mouse_y
        self.draw_h = bpy.types.SpaceView3D.draw_handler_add(self.paint, (), "WINDOW", "POST_PIXEL")
        self.timer = context.window_manager.event_timer_add(1 / 60, window=self.win)
        self.win.cursor_modal_set("NONE")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def setup(self):
        sp, r3 = self.space, self.space.region_3d
        self.old = (sp.shading.type, sp.overlay.show_overlays, sp.show_gizmo, sp.lens, sp.clip_start, sp.clip_end,
                    sp.show_region_header, sp.show_region_toolbar, sp.show_region_ui, r3.view_perspective, r3.view_matrix.copy(), r3.view_distance)
        self.contin = bpy.context.preferences.inputs.use_mouse_continuous
        bpy.context.preferences.inputs.use_mouse_continuous = True
        sp.overlay.show_overlays = sp.show_gizmo = False
        sp.show_region_toolbar = sp.show_region_ui = False
        sp.shading.type = "RENDERED"
        sp.clip_start, sp.clip_end = .05, 6000
        r3.view_perspective = "PERSP"
        r3.view_distance = 1.0

    def teardown(self):
        global SESSION
        SESSION = None
        bpy.app.driver_namespace.pop("etw_session", None)
        bpy.context.preferences.inputs.use_mouse_continuous = self.contin
        try:
            sp, r3 = self.space, self.space.region_3d
            (sp.shading.type, sp.overlay.show_overlays, sp.show_gizmo, sp.lens, sp.clip_start, sp.clip_end,
             sp.show_region_header, sp.show_region_toolbar, sp.show_region_ui, persp, mat, dist) = self.old
            r3.view_distance = dist
            r3.view_matrix = mat
            r3.view_perspective = persp
        except (ReferenceError, AttributeError):
            pass

    def finish(self, context):
        context.window_manager.event_timer_remove(self.timer)
        bpy.types.SpaceView3D.draw_handler_remove(self.draw_h, "WINDOW")
        self.win.cursor_modal_restore()
        self.S.close()
        self.teardown()
        if self.restore_area:
            win = self.win

            def back():
                try:
                    with bpy.context.temp_override(window=win):
                        bpy.ops.wm.window_fullscreen_toggle()
                    a, r = find_view(win)
                    with bpy.context.temp_override(window=win, area=a):
                        bpy.ops.screen.screen_full_area(use_hide_panels=True)   # toggles back
                except Exception as e:
                    print("Escape The Watcher: could not restore the layout -", e)
            bpy.app.timers.register(back, first_interval=.1)
        self.win.workspace.status_text_set(None)
        return {"FINISHED"}

    def paint(self):
        if bpy.context.area == self.area and SESSION:
            self.S.hud.draw(self.S, self.region.width, self.region.height)

    def modal(self, context, event):
        S = self.S
        t, v = event.type, event.value
        try:
            if t == "TIMER":
                S.tick()
                self.apply()
                return {"RUNNING_MODAL"}
            if t in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE"):
                S.dx += event.mouse_x - self.mx
                S.dy += event.mouse_y - self.my
                self.mx, self.my = event.mouse_x, event.mouse_y
                return {"RUNNING_MODAL"}
            if t == "WINDOW_DEACTIVATE":
                S.keys.clear()
                if S.mode == "play" and S.game.state != "ended":
                    S.mode = "paused"
                    S.audio.mute(True)
                return {"RUNNING_MODAL"}
            if t in self.KEYS:
                (S.keys.add if v == "PRESS" else S.keys.discard if v == "RELEASE" else id)(t)
            if v != "PRESS" or event.is_repeat:
                return {"RUNNING_MODAL"}
            over = S.game.state == "ended" and S.game.t > 7
            if t == "ESC":
                if S.mode == "title" or over:
                    return self.finish(context)
                S.mode = "paused" if S.mode == "play" else "play"
                S.audio.mute(S.mode == "paused")
                S.keys.clear()
                S.dx = S.dy = 0.0
            elif t == "Q" and S.mode == "paused":
                return self.finish(context)
            elif S.mode == "title" and not S.view.warm and t in ("SPACE", "RET", "LEFTMOUSE", "NUMPAD_ENTER"):
                S.mode, S.age = "play", 0.0
                S.say("Find a lamp. Look for the embers.", 7)
            elif over and t in ("RET", "NUMPAD_ENTER"):
                S.close()
                self.S = globals()["SESSION"] = Session(self)
                bpy.app.driver_namespace["etw_session"] = self.S
            elif S.mode == "play" and t in ("F", "LEFTMOUSE"):
                S.toggle = True
        except Exception:
            import traceback
            traceback.print_exc()
            self.finish(context)
            self.report({"ERROR"}, "Escape The Watcher stopped: " + str(sys.exc_info()[1]))
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def apply(self):
        """Point the 3D view through the player's eyes."""
        S = self.S
        m = S.rot.to_matrix().to_4x4()
        m.translation = S.eye
        sp = self.space
        sp.region_3d.view_matrix = m.inverted()
        w, h = self.region.width, self.region.height
        half = math.tan(math.radians(S.fov / 2))
        # lens is measured across the longer side of the view
        sp.lens = 36 / (half * max(1.0, h / max(w, 1)))
        self.area.tag_redraw()


# =============================================================== settings and buttons
class ETW_Settings(bpy.types.PropertyGroup):
    sensitivity: bpy.props.FloatProperty(name="Mouse sensitivity", default=1.0, min=.1, max=5)
    volume: bpy.props.FloatProperty(name="Volume", default=.9, min=0, max=1, subtype="FACTOR")
    invert: bpy.props.BoolProperty(name="Invert mouse Y", default=False)
    fullscreen: bpy.props.BoolProperty(name="Fullscreen", default=True)
    shadows: bpy.props.BoolProperty(name="Shadows", default=True, description="Turn off if the game runs slowly")
    grass: bpy.props.BoolProperty(name="Grass", default=True, description="Turn off if the game runs slowly")


class ETW_PT_panel(bpy.types.Panel):
    bl_label = "Escape The Watcher"
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", "Watcher"

    def draw(self, context):
        c = self.layout.column()
        c.scale_y = 1.8
        c.operator("etw.play", icon="PLAY")
        c = self.layout.column()
        for k in ("fullscreen", "shadows", "grass", "invert", "sensitivity", "volume"):
            c.prop(context.scene.etw, k)


def topbar(self, context):
    if context.region.alignment != "RIGHT":
        self.layout.separator()
        self.layout.operator("etw.play", text="PLAY  Escape The Watcher", icon="PLAY")


CLASSES = (ETW_Settings, ETW_OT_play, ETW_OT_run, ETW_PT_panel)


def unregister():
    old = bpy.app.driver_namespace.pop("etw_unregister", None)
    if old:
        old()


def register():
    unregister()
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.etw = bpy.props.PointerProperty(type=ETW_Settings)
    bpy.types.TOPBAR_MT_editor_menus.append(topbar)

    def undo():
        bpy.types.TOPBAR_MT_editor_menus.remove(topbar)
        for c in reversed(CLASSES):
            try:
                bpy.utils.unregister_class(c)
            except RuntimeError:
                pass
    bpy.app.driver_namespace["etw_unregister"] = undo
    if "--play" in sys.argv and not bpy.app.background:
        sys.argv.remove("--play")
        bpy.app.timers.register(lambda: bpy.ops.etw.play() and None, first_interval=1.0)


# Blender imports this text as "etw_game" when the file opens; Run Script calls it "__main__".
if __name__ in {"__main__", "etw_game", "etw_game.py"}:
    register()
