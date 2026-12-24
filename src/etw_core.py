"""Escape The Watcher - game rules. No Blender calls in here, so it can be tested alone.

Coordinates: the field is a 500 x 500 m torus. yaw 0 looks along +Y.
Tune the game with the constants below.
"""
import math
import random

# ---------------------------------------------------------------- tuning
SIZE = 500.0                # metres; walk this far in a straight line and you are back
HALF = SIZE / 2
LAMP_COUNT = 10
EVENT_AT = 5                # lamps lit when the eye opens
SEED = 11                   # change for a different field (then rebuild the .blend)

EYE_HEIGHT = 1.7
WALK, SPRINT = 3.6, 6.6     # m/s
STAMINA_TIME = 6.0          # seconds of sprint
LIGHT_HOLD = 1.6            # seconds holding E to light a lamp
LAMP_REACH = 3.0

BATTERY_LIFE = 75.0         # seconds of light on a full battery
BATTERY_TRICKLE = 210.0     # seconds to refill while switched off
BATTERY_LAMP = 14.0         # seconds to refill beside a lit lamp
LAMP_SAFE = 6.0             # Scours will not step inside this radius of a lit lamp

SCOURS_BY_LAMPS = (0, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6)
SCOUR_MAX = 6
SCOUR_SPAWN = (52.0, 78.0)  # metres from the player
SCOUR_LOST = 115.0          # farther than this and it re-appears closer
SCOUR_CATCH = 1.6
BURN_RANGE = 9.0            # how close you must be for the flashlight to work on one
BURN_ANGLE = math.radians(13)
BURN_TIME = 0.8
LOSE_LAMP_ON_CATCH = True   # being caught puts out the last lamp you lit

COLOSSUS_AZ = math.radians(24)      # where it hangs, relative to north
COLOSSUS_FAR = 500.0
COLOSSUS_HANG_Z = 62.0
COLOSSUS_BY_LAMPS = {5: 390.0, 6: 345.0, 7: 300.0, 8: 258.0, 9: 220.0, 10: 188.0}
COLOSSUS_MIN = 180.0                # it never gets closer than this
STEP_PERIOD = 3.1                   # seconds per colossal footstep

VOID_GATE_Y = 98.0          # the maze entrance, metres down the void path


# ---------------------------------------------------------------- helpers
def wrap(d):
    """Shortest signed distance on the looping map."""
    return (d + HALF) % SIZE - HALF


def tdist(ax, ay, bx, by):
    return math.hypot(wrap(ax - bx), wrap(ay - by))


def clamp(v, a=0.0, b=1.0):
    return a if v < a else b if v > b else v


def smooth(t, a=0.0, b=1.0):
    t = clamp((t - a) / (b - a))
    return t * t * (3 - 2 * t)


def angdiff(a, b):
    return (a - b + math.pi) % (2 * math.pi) - math.pi


_K = 2 * math.pi / SIZE
_WAVES = ((2, 1, .5, 2.0), (-1, 3, 1.7, 1.7), (5, 2, 4.0, .9), (3, -6, 2.2, .7),
          (11, 7, 0.0, .28), (-9, 13, 1.0, .24), (17, -4, 2.0, .16))


def ground_raw(x, y, sin=math.sin):
    """Rolling terrain made only of whole waves per 500 m, so the edges join up."""
    h = 0.0
    for a, b, p, amp in _WAVES:
        h = h + amp * sin(_K * (a * x + b * y) + p)
    return h


GROUND0 = ground_raw(0.0, 0.0)


def ground(x, y):
    """Terrain height, flattened around the door."""
    f = smooth(tdist(x, y, 0, 0), 7, 34)
    return GROUND0 * (1 - f) + ground_raw(x, y) * f


def maze_rise(y):
    """The maze climbs toward the horizon, so its plan shows from the landing."""
    return 120.0 * max(0.0, y / 290.0) ** 1.6


def void_ground(y):
    """Floor of the void path: a landing, a long descent, then the plaza."""
    return 25.0 * (1 - smooth(y, 8, 80))


# ---------------------------------------------------------------- layout
def make_layout(seed=SEED):
    """Where everything stands. Shared by the scene builder and the game."""
    rng = random.Random(seed)

    def far(x, y, pts, d):
        return all(tdist(x, y, p[0], p[1]) >= d for p in pts)

    need = 125.0
    lamps = []
    while len(lamps) < LAMP_COUNT:
        lamps = []
        for _ in range(4000):
            x, y = rng.uniform(-HALF, HALF), rng.uniform(-HALF, HALF)
            if tdist(x, y, 0, 0) > 85 and far(x, y, lamps, need):
                lamps.append((x, y))
                if len(lamps) == LAMP_COUNT:
                    break
        need *= 0.985
    keep = [(0.0, 0.0)] + lamps

    # landmarks: (kind, x, y, rotation)
    marks = []
    for kind, n in (("chain", 4), ("wall", 5), ("poles", 3)):
        for _ in range(n):
            for _ in range(500):
                x, y = rng.uniform(-HALF, HALF), rng.uniform(-HALF, HALF)
                if far(x, y, keep, 30) and far(x, y, marks and [(m[1], m[2]) for m in marks], 60):
                    marks.append((kind, x, y, rng.uniform(0, math.tau)))
                    break
    clear = keep + [(m[1], m[2]) for m in marks]

    trees = []                      # (x, y, scale, rotation, variant)
    groves = [(rng.uniform(-HALF, HALF), rng.uniform(-HALF, HALF)) for _ in range(9)]
    for i in range(9000):
        if len(trees) >= 270:
            break
        if rng.random() < 0.6:
            g = rng.choice(groves)
            x = wrap(g[0] + rng.gauss(0, 26))
            y = wrap(g[1] + rng.gauss(0, 26))
        else:
            x, y = rng.uniform(-HALF, HALF), rng.uniform(-HALF, HALF)
        if far(x, y, clear, 12) and tdist(x, y, 0, 0) > 26 and far(x, y, trees, 4.5):
            trees.append((x, y, rng.uniform(.75, 1.45), rng.uniform(0, math.tau), rng.randrange(6)))

    rocks = []
    for i in range(4000):
        if len(rocks) >= 190:
            break
        x, y = rng.uniform(-HALF, HALF), rng.uniform(-HALF, HALF)
        if far(x, y, clear, 9) and far(x, y, trees, 2.5) and far(x, y, rocks, 5):
            rocks.append((x, y, 0.35 + 1.5 * rng.random() ** 2.6, rng.uniform(0, math.tau), rng.randrange(5)))
    return {"lamps": lamps, "marks": marks, "trees": trees, "rocks": rocks}


def mark_circles(kind, x, y, r):
    """Collision circles for a landmark, in world space."""
    c, s = math.cos(r), math.sin(r)
    if kind == "wall":
        pts = [(u * .8 - 4.4, 0, .5) for u in range(12) if u not in (6, 7)]
    elif kind == "chain":
        pts = [(u * 2.6 - 9.1, math.sin(u * 1.1) * 1.2, 1.0) for u in range(8)]
    else:
        pts = [(u * 17.0 - 25.5, 0, .3) for u in range(4)]
    return [(x + c * a - s * b, y + s * a + c * b, q) for a, b, q in pts]


class Colliders:
    CELL = 10.0
    N = int(SIZE / CELL)

    def __init__(self, layout):
        self.grid = {}
        for x, y, sc, _, _ in layout["trees"]:
            self.add(x, y, .30 * sc)
        for x, y, sc, _, _ in layout["rocks"]:
            if sc > .55:
                self.add(x, y, sc * .85)
        for x, y in layout["lamps"]:
            self.add(x, y, .30)
        for m in layout["marks"]:
            for c in mark_circles(*m):
                self.add(*c)
        for sx in (-1, 1):
            self.add(sx * 3.75, 0, .75)     # lowest glyph stones
            self.add(sx * .92, 0, .26)      # door posts

    def key(self, x, y):
        return int((x % SIZE) / self.CELL) % self.N, int((y % SIZE) / self.CELL) % self.N

    def add(self, x, y, r):
        self.grid.setdefault(self.key(x, y), []).append((x, y, r))

    def push(self, x, y, rad, extra=()):
        i, j = self.key(x, y)
        near = list(extra)
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                near += self.grid.get(((i + a) % self.N, (j + b) % self.N), ())
        for cx, cy, r in near:
            dx, dy = wrap(x - cx), wrap(y - cy)
            d = math.hypot(dx, dy)
            m = r + rad
            if d < m:
                if d < 1e-5:
                    dx, dy, d = 1.0, 0.0, 1.0
                x += dx / d * (m - d)
                y += dy / d * (m - d)
        return x, y


DOOR_SHUT = tuple((u * .3 - .6, 0.0, .22) for u in range(5))


# ---------------------------------------------------------------- entities
class Input:
    """One frame of player input."""
    __slots__ = ("fwd", "side", "sprint", "use", "dyaw", "dpitch", "toggle")

    def __init__(self, fwd=0, side=0, sprint=False, use=False, dyaw=0., dpitch=0., toggle=False):
        self.fwd, self.side, self.sprint, self.use = fwd, side, sprint, use
        self.dyaw, self.dpitch, self.toggle = dyaw, dpitch, toggle


class Scour:
    def __init__(self, idx):
        self.idx = idx
        self.x = self.y = 0.0
        self.active = False
        self.wait = 1e9         # seconds until it appears
        self.warp_in = 3.0      # seconds until the next warp
        self.click_in = 4.0
        self.burn = 0.0         # 0..1, 1 = gone
        self.pose = 0
        self.since_warp = 9.0
        self.pitch = 1.0


class Lamp:
    def __init__(self, idx, x, y):
        self.idx, self.x, self.y = idx, x, y
        self.lit = False
        self.progress = 0.0


class Game:
    """The whole game state. Call update(dt, Input) each frame, then read self.events."""

    def __init__(self, seed=None, layout=None):
        self.rng = random.Random(seed)
        self.layout = layout or make_layout()
        self.col = Colliders(self.layout)
        self.lamps = [Lamp(i, x, y) for i, (x, y) in enumerate(self.layout["lamps"])]
        self.scours = [Scour(i) for i in range(SCOUR_MAX)]
        for s in self.scours:
            s.pitch = 0.82 + 0.09 * s.idx
        self.state = "play"         # play | cinematic | dead | void | ended
        self.t = 0.0                # time in the current state
        self.clock = 0.0            # total play time
        self.x, self.y = 0.0, -19.0
        self.yaw, self.pitch = 0.0, 0.10
        self.vx = self.vy = 0.0
        self.stamina = 1.0
        self.winded = False
        self.stride = 0.0
        self.battery = 1.0
        self.light = False
        self.order = []             # lamps in the order they were lit
        self.peak = 0
        self.door_open = False
        self.caught = 0
        self.killer = None
        self.event_done = False
        self.focus = None           # lamp in reach
        self.eye = 0.0              # how far open the eye is
        self.eye_target = 0.0
        self.colossus = "hang"      # hang | strain | fall | land | walk
        self.col_t = 0.0
        self.col_dist = COLOSSUS_FAR
        self.col_z = COLOSSUS_HANG_Z
        self.col_phase = 0.0
        self.shake = 0.0
        self.orbit = None           # used while the cinematic moves the player
        self.answer = []            # queued replies to Scour clicks
        self.danger = 0.0           # 0..1, closeness of the nearest Scour
        self.events = []

    # -- small queries
    @property
    def lit(self):
        return len(self.order)

    def z(self):
        return void_ground(self.y) if self.state in ("void", "ended") else ground(self.x, self.y)

    def forward(self):
        return -math.sin(self.yaw), math.cos(self.yaw)

    def rel(self, x, y):
        """Vector from the player to a map point, the short way round."""
        return wrap(x - self.x), wrap(y - self.y)

    def in_lamp_light(self, x, y, r=LAMP_SAFE):
        return any(l.lit and tdist(x, y, l.x, l.y) < r for l in self.lamps)

    def emit(self, *e):
        self.events.append(e)

    # -- frame
    def update(self, dt, inp):
        self.events = []
        dt = min(dt, 0.1)
        self.t += dt
        self.shake = max(0.0, self.shake - dt * 0.9 * (0.4 + self.shake))
        if self.state in ("play", "cinematic", "dead"):
            self.clock += dt
            self._colossus(dt)
        getattr(self, "_" + self.state)(dt, inp)
        return self.events

    def _enter(self, state):
        self.state, self.t = state, 0.0

    # -- playing
    def _look(self, inp):
        self.yaw = (self.yaw + inp.dyaw) % math.tau
        self.pitch = clamp(self.pitch + inp.dpitch, -1.45, 1.45)

    def _move(self, dt, inp, top=1.0):
        fx, fy = self.forward()
        mx = fx * inp.fwd + fy * inp.side
        my = fy * inp.fwd - fx * inp.side
        n = math.hypot(mx, my)
        run = inp.sprint and n > 0 and inp.fwd > 0 and not self.winded
        if run:
            self.stamina -= dt / STAMINA_TIME
            if self.stamina <= 0:
                self.stamina, self.winded = 0.0, True
                self.emit("winded")
        else:
            self.stamina = min(1.0, self.stamina + dt / 7.0)
            if self.stamina > .35:
                self.winded = False
        speed = (SPRINT if run else WALK) * top
        tx, ty = (mx / n * speed, my / n * speed) if n else (0.0, 0.0)
        k = 1 - math.exp(-dt * 11)
        self.vx += (tx - self.vx) * k
        self.vy += (ty - self.vy) * k
        d = math.hypot(self.vx, self.vy) * dt
        self.stride += d
        gap = 2.3 if run else 1.75
        if self.stride > gap:
            self.stride -= gap
            self.emit("step", run)
        return self.x + self.vx * dt, self.y + self.vy * dt

    def _play(self, dt, inp):
        self._look(inp)
        nx, ny = self._move(dt, inp)
        nx, ny = self.col.push(nx, ny, .32, () if self.door_open else DOOR_SHUT)
        side = wrap(self.y)
        # The player's own coordinates are never wrapped: the world is moved around
        # them instead, so crossing an edge is seamless.
        self.x, self.y = nx, ny

        if self.door_open:
            dx, dy = wrap(self.x), wrap(self.y)
            if abs(dx) < .72 and (abs(dy) < .25 or (side * dy < 0 and abs(dy) < 2)):
                self._enter_void()
                return
        self._flashlight(dt, inp)
        self._lamps(dt, inp)
        if self.state == "play":
            self._scours(dt)

    def _flashlight(self, dt, inp):
        if inp.toggle:
            if self.light:
                self.light = False
                self.emit("light_off")
            elif self.battery > .04:
                self.light = True
                self.emit("light_on")
            else:
                self.emit("light_dead")
        if self.light:
            self.battery -= dt / BATTERY_LIFE
            if self.battery <= 0:
                self.battery, self.light = 0.0, False
                self.emit("light_dead")
        else:
            self.battery = min(1.0, self.battery + dt / BATTERY_TRICKLE)
        if self.in_lamp_light(self.x, self.y, LAMP_SAFE + 1):
            self.battery = min(1.0, self.battery + dt / BATTERY_LAMP)

    def _lamps(self, dt, inp):
        fx, fy = self.forward()
        self.focus = None
        for l in self.lamps:
            if l.lit:
                continue
            dx, dy = self.rel(l.x, l.y)
            d = math.hypot(dx, dy)
            if d < LAMP_REACH and (d < 1.2 or (dx * fx + dy * fy) / d > .45):
                self.focus = l
            if self.focus is l and inp.use:
                if l.progress == 0:
                    self.emit("lamp_start", l.idx)
                l.progress += dt / LIGHT_HOLD
                if l.progress >= 1:
                    self._light_lamp(l)
            else:
                l.progress = max(0.0, l.progress - dt * 2)

    def _light_lamp(self, l):
        l.lit, l.progress = True, 0.0
        self.order.append(l.idx)
        n = self.lit
        self.peak = max(self.peak, n)
        self.emit("lamp_lit", l.idx)
        self.emit("chime", n)
        if n == 1:
            self.emit("first_lamp")
        for s in self.scours[:SCOURS_BY_LAMPS[self.peak]]:
            if not s.active and s.wait > 100:
                s.wait = self.rng.uniform(4, 9)
        if n >= LAMP_COUNT and not self.door_open:
            self.door_open = True
            self.emit("door_open")
        if n >= EVENT_AT and not self.event_done:
            self.event_done = True
            self.light = False
            for s in self.scours:
                if s.active:
                    self._reset_scour(s, 2, 6)
            self._enter("cinematic")
            self.emit("event_begin")

    # -- the Scours
    def _reset_scour(self, s, a=11.0, b=20.0):
        s.active, s.burn = False, 0.0
        s.wait = self.rng.uniform(a, b)

    def _place_scour(self, s, lo=None, hi=None):
        """Put it at a distance, a little more often ahead of the player than behind."""
        lo, hi = lo or SCOUR_SPAWN[0], hi or SCOUR_SPAWN[1]
        for _ in range(12):
            a = self.yaw + self.rng.gauss(0, 1.5)
            d = self.rng.uniform(lo, hi)
            x, y = self.x - math.sin(a) * d, self.y + math.cos(a) * d
            if not self.in_lamp_light(x, y):
                break
        s.x, s.y = self.col.push(x, y, .5)
        s.active, s.burn, s.since_warp = True, 0.0, 9.0
        s.pose = 0
        s.warp_in = self.rng.uniform(3, 5)
        s.click_in = self.rng.uniform(.5, 2.5)

    def _scours(self, dt):
        lvl = self.peak / LAMP_COUNT
        fx, fy = self.forward()
        near = 1e9
        for s in self.scours[:SCOURS_BY_LAMPS[self.peak]]:
            if not s.active:
                s.wait -= dt
                if s.wait <= 0:
                    self._place_scour(s)
                    self.emit("scour_appear", s.idx)
                continue
            s.since_warp += dt
            dx, dy = self.rel(s.x, s.y)
            d = math.hypot(dx, dy)
            near = min(near, d)
            if d > SCOUR_LOST:
                self._place_scour(s)
                continue

            # flashlight, up close
            lit = False
            if self.light and d < BURN_RANGE:
                ang = math.acos(clamp((dx * fx + dy * fy) / max(d, 1e-6), -1, 1))
                lit = ang < BURN_ANGLE + .35 / max(d, .6) and abs(self.pitch) < .7
            if lit:
                if s.burn == 0:
                    self.emit("burn", s.idx)
                s.burn += dt / BURN_TIME
                self.battery = max(0.0, self.battery - dt * .05)
                if s.burn >= 1:
                    self.emit("banish", s.idx, s.x, s.y)
                    self._reset_scour(s)
                continue            # frozen while the light is on it
            s.burn = max(0.0, s.burn - dt * .8)

            # clicking to one another
            s.click_in -= dt
            if s.click_in <= 0:
                self.emit("click", s.idx, s.x, s.y, s.pitch)
                s.click_in = self.rng.uniform(6, 13) * (1 - .35 * lvl)
                others = [o for o in self.scours if o.active and o is not s]
                if others:
                    o = self.rng.choice(others)
                    self.answer.append([self.rng.uniform(.6, 1.4), o.idx])
                    o.click_in = max(o.click_in, 3.0)

            # warping closer
            s.warp_in -= dt
            if s.warp_in <= 0:
                step = self.rng.uniform(1.6, 2.8) + 1.9 * lvl
                gap = self.rng.uniform(2.0, 3.4) * (1 - .52 * lvl)
                if d < 11:
                    step, gap = min(step, 2.2), max(.75, gap * .62)
                step = min(step, max(0.0, d - 1.2))
                a = math.atan2(-dy, -dx) + self.rng.gauss(0, .22 if d > 9 else .05)
                wx, wy = self.col.push(s.x + math.cos(a) * step, s.y + math.sin(a) * step, .35)
                s.warp_in = gap
                if not self.in_lamp_light(wx, wy):
                    s.x, s.y = wx, wy
                    s.since_warp = 0.0
                    new = self.rng.choice([p for p in range(4) if p != s.pose])
                    s.pose = 3 if d < 6 else new if new != 3 else 1
                    self.emit("warp", s.idx, s.x, s.y)
                    d = math.hypot(*self.rel(s.x, s.y))
            if d < SCOUR_CATCH and not self.in_lamp_light(self.x, self.y):
                self._catch(s)
                return

        for a in self.answer:
            a[0] -= dt
            if a[0] <= 0:
                o = self.scours[a[1]]
                if o.active:
                    self.emit("click", o.idx, o.x, o.y, o.pitch * 1.12)
        self.answer = [a for a in self.answer if a[0] > 0]
        self.danger += (clamp(1 - (near - 3) / 24) - self.danger) * (1 - math.exp(-dt * 3))

    def _catch(self, s):
        self.caught += 1
        self.killer = s.idx
        self.light = False
        self.focus = None
        self._enter("dead")
        self.emit("caught", s.idx)

    def _dead(self, dt, inp):
        if self.t < 4.2:
            return
        if LOSE_LAMP_ON_CATCH and self.order and not self.door_open:
            i = self.order.pop()
            self.lamps[i].lit = False
            self.emit("lamp_lost", i)
        for s in self.scours:
            if s.active:
                self._reset_scour(s, 9, 17)
        self.answer = []
        self.x, self.y = 0.0, -9.0
        self.yaw, self.pitch, self.vx, self.vy = 0.0, 0.05, 0.0, 0.0
        self.battery = max(self.battery, .6)
        self.stamina, self.winded, self.danger = 1.0, False, 0.0
        self._enter("play")
        self.emit("respawn")

    # -- the eye and the colossus
    CINE = 27.0

    def _cinematic(self, dt, inp):
        t, was = self.t, self.t - dt
        self.vx = self.vy = 0.0
        # stagger round to the far side of the lamp, so nothing stands between you and it
        l = self.lamps[self.order[-1]]
        if t < 3.4:
            dx, dy = self.rel(l.x, l.y)
            if was <= 0 or self.orbit is None:
                self.orbit = (math.atan2(-dy, -dx), max(1.0, math.hypot(dx, dy)))
            a0, r0 = self.orbit
            k = smooth(t, .5, 3.2)
            a = a0 + angdiff(COLOSSUS_AZ + math.pi / 2, a0) * k
            r = r0 + (3.4 - r0) * k
            nx, ny = self.x + dx + math.cos(a) * r, self.y + dy + math.sin(a) * r
            self.stride += math.hypot(nx - self.x, ny - self.y)
            self.x, self.y = nx, ny
            if self.stride > 1.1:
                self.stride = 0.0
                self.emit("step", False)

        def at(mark):
            return was < mark <= t

        eye_el, giant_el, walk_el = 0.90, 0.42, 0.36
        el = eye_el if t < 11.0 else giant_el if t < 17.5 else walk_el
        k = 1 - math.exp(-dt * (1.5 * smooth(t, .8, 2.5) + .01))
        if t < self.CINE - 1.0:
            self.yaw += angdiff(COLOSSUS_AZ, self.yaw) * k
            self.pitch += (el - self.pitch) * k
        if at(3.4):
            self.emit("eye_open")
        if t > 3.4:
            self.eye_target = 1.0 if t < 20 else .62
            self.eye += (self.eye_target - self.eye) * (1 - math.exp(-dt * (.35 + .9 * smooth(t, 4.5, 7))))
            self.shake = max(self.shake, .10 * (1 - smooth(t, 6, 9)))
        if at(10.6):
            self.colossus, self.col_t = "strain", 0.0
            self.emit("chain_strain")
        if at(13.4):
            self.colossus, self.col_t = "fall", 0.0
            self.shake = .35
            self.emit("chain_snap")
        if t >= self.CINE:
            self.yaw %= math.tau
            self._enter("play")
            self.emit("event_end")

    def _colossus(self, dt):
        """Hangs, breaks loose, falls, rises, then walks. It never arrives."""
        self.col_t += dt
        if self.state != "cinematic" and self.event_done:
            self.eye += (self.eye_target - self.eye) * (1 - math.exp(-dt))
        c = self.colossus
        if c == "fall":
            self.col_z = max(0.0, COLOSSUS_HANG_Z - 13.5 * self.col_t ** 2)
            if self.col_z <= 0:
                self.colossus, self.col_t = "land", 0.0
                self.shake = 1.0
                self.emit("giant_land")
        elif c == "land":
            if self.col_t > 4.6:
                self.colossus, self.col_t = "walk", 0.0
                self.col_phase = 0.0
        elif c == "walk":
            was = int(self.col_phase * 2)
            self.col_phase += dt / (2 * STEP_PERIOD)
            goal = COLOSSUS_BY_LAMPS.get(max(EVENT_AT, min(self.lit, LAMP_COUNT)), COLOSSUS_MIN)
            if self.col_dist > goal:
                rate = 11.0 if self.state == "cinematic" else 2.4
                self.col_dist = max(goal, COLOSSUS_MIN, self.col_dist - rate * dt)
            if int(self.col_phase * 2) != was:
                near = clamp(1 - (self.col_dist - COLOSSUS_MIN) / 320)
                self.shake = max(self.shake, .12 + .30 * near)
                self.emit("giant_step", near)

    # -- beyond the door
    def _enter_void(self):
        self.light = False
        self.danger = 0.0
        for s in self.scours:
            s.active = False
        self.x, self.y, self.yaw, self.pitch = 0.0, 1.5, 0.0, -0.12
        self.vx = self.vy = self.shake = 0.0
        self._enter("void")
        self.emit("enter_void")

    def _void(self, dt, inp):
        self._look(inp)
        x, y = self._move(dt, inp, .95)
        half = 1.5 if y < 82 else 6.0 if y < VOID_GATE_Y - 2.5 else 1.6
        self.x = clamp(x, -half, half)
        was, self.y = self.y, max(1.0, y)
        if was < 62 <= self.y:
            self.emit("void_whisper")
        if self.y >= VOID_GATE_Y:
            self._enter("ended")
            self.emit("ended")

    def _ended(self, dt, inp):
        self.y += .9 * dt * (1 - smooth(self.t, 2, 5))
        self.pitch *= math.exp(-dt)
        self.x *= math.exp(-dt)
        self.yaw -= angdiff(self.yaw, 0) * (1 - math.exp(-dt * 1.5))


# ---------------------------------------------------------------- colossus posing
def _mixpose(a, b, k):
    return {n: tuple(p + (q - p) * k for p, q in zip(a.get(n, (0, 0, 0)), b.get(n, (0, 0, 0)))) for n in {**a, **b}}


# Joint angles in radians about the body's own X (pitch), Y (roll), Z (twist) axes.
# +X bows the trunk forward and swings a limb back. chain1 is the chain at its nape.
HANG = {"head": (.95, .34, .1), "arm.L": (.04, -.10, 0), "arm.R": (-.03, .12, 0), "fore.L": (-.10, 0, 0),
        "fore.R": (-.16, 0, 0), "thigh.L": (-.03, .04, 0), "thigh.R": (.05, -.05, 0), "shin.L": (.10, 0, 0),
        "shin.R": (.06, 0, 0), "foot.L": (1.05, 0, .1), "foot.R": (.95, 0, -.15)}
GRAB = {"head": (-.25, .10, 0), "arm.L": (-2.45, -.42, 0), "arm.R": (-2.40, .42, 0), "fore.L": (-1.05, .30, 0),
        "fore.R": (-1.10, -.30, 0), "thigh.L": (-.42, 0, 0), "thigh.R": (-.12, 0, 0), "shin.L": (.7, 0, 0),
        "shin.R": (.35, 0, 0), "foot.L": (.9, 0, 0), "foot.R": (.8, 0, 0), "chest": (-.08, 0, 0)}
DROP = {"head": (.3, .3, 0), "arm.L": (-2.0, -.9, 0), "arm.R": (-2.3, .8, 0), "fore.L": (-.4, 0, 0),
        "fore.R": (-.3, 0, 0), "thigh.L": (-.35, 0, 0), "thigh.R": (-.1, 0, 0), "shin.L": (.5, 0, 0),
        "shin.R": (.4, 0, 0), "foot.L": (.5, 0, 0), "foot.R": (.5, 0, 0), "chain1": (-.5, 0, 0), "chain2": (-.6, .3, 0)}
CROUCH = {"root": (.30, 0, 0), "spine": (.42, 0, 0), "chest": (.35, 0, 0), "neck": (.3, 0, 0), "head": (.6, .3, 0),
          "arm.L": (-1.15, -.25, 0), "arm.R": (-1.05, .35, 0), "fore.L": (-.15, 0, 0), "fore.R": (-.3, 0, 0),
          "thigh.L": (-1.75, -.10, 0), "thigh.R": (-1.45, .10, 0), "shin.L": (2.05, 0, 0), "shin.R": (1.95, 0, 0),
          "foot.L": (-.6, 0, 0), "foot.R": (-.7, 0, 0), "chain1": (-2.0, .2, 0), "chain2": (-.6, .1, 0)}


def walk_pose(phase):
    w = 2 * math.pi * phase
    s, c = math.sin(w), math.cos(w)
    lag = math.sin(w - .7)
    lift = lambda a: max(0.0, math.sin(a)) ** 1.3
    return {"root": (.05, .045 * s, .10 * c), "spine": (.10, -.05 * s, -.07 * c), "chest": (.13, -.03 * s, -.08 * c),
            "neck": (.16, 0, 0), "head": (.42 + .07 * math.sin(2 * w - .9), .52 + .10 * lag, 0),
            "arm.L": (-.22 + .30 * lag, -.06, 0), "arm.R": (-.22 - .30 * lag, .06, 0),
            "fore.L": (-.18 + .12 * math.sin(w - 1.4), 0, 0), "fore.R": (-.18 - .12 * math.sin(w - 1.4), 0, 0),
            "thigh.L": (-.08 - .40 * c, 0, 0), "thigh.R": (-.08 + .40 * c, 0, 0),
            "shin.L": (.10 + .85 * lift(w + math.pi), 0, 0), "shin.R": (.10 + .85 * lift(w), 0, 0),
            "foot.L": (-.05 + .4 * lift(w + math.pi - .5), 0, 0), "foot.R": (-.05 + .4 * lift(w - .5), 0, 0),
            "chain1": (-2.75, .25 * lag, 0), "chain2": (-.25, .30 * math.sin(w - 1.6), 0)}


def colossus_pose(state, t, phase):
    """Returns (joint angles, how far to drop the hips so the lowest foot touches down)."""
    if state == "hang":
        return HANG, 0.0
    if state == "strain":
        p = _mixpose(HANG, GRAB, smooth(t, .2, 1.9))
        k = smooth(t, 1.7, 2.2)
        j = .035 * k * math.sin(t * 47)
        p["spine"] = (j, j * .6, 0)
        p["head"] = tuple(a + j for a in p["head"])
        return p, 0.0
    if state == "fall":
        return _mixpose(GRAB, DROP, smooth(t, 0, .8)), 0.0
    if state == "land":
        p = _mixpose(DROP, CROUCH, smooth(t, 0, .28))
        p = _mixpose(p, walk_pose(0), smooth(t, 1.3, 4.5))
        return p, _hips(p) * smooth(t, 0, .2)
    p = walk_pose(phase)
    return p, _hips(p)


def _hips(p):
    r = p.get("root", (0, 0, 0))[0]
    ext = []
    for s in "LR":
        a = r + p[f"thigh.{s}"][0]
        ext.append(54 * math.cos(a) + 53 * math.cos(a + p[f"shin.{s}"][0]))
    return max(ext) - 107.0
