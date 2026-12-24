"""Bots play the whole game without Blender.   python tests/test_core.py"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import etw_core as c

DT = 1 / 30


def bot(seed, defend=True, sprint=False, limit=3600, layout=None):
    """Walk to the nearest dark lamp, light it, repeat, leave by the door."""
    g = c.Game(seed, layout)
    log = []
    while g.state != "ended" and g.clock < limit:
        i = c.Input()
        if g.state in ("play", "void"):
            if g.state == "void":
                tx, ty = -g.x, 5.0
            elif g.door_open:
                tx, ty = g.rel(0, 0)
                if abs(tx) > .4 and abs(ty) < 6:        # line up with the door first
                    ty += -6 if ty > 0 else 6
            else:
                l = min((l for l in g.lamps if not l.lit), key=lambda l: math.hypot(*g.rel(l.x, l.y)))
                tx, ty = g.rel(l.x, l.y)
                i.use = g.focus is l
            i.fwd = 0 if i.use else 1
            want = math.atan2(-tx, ty)
            i.sprint = sprint
            threat = [s for s in g.scours if s.active and math.hypot(*g.rel(s.x, s.y)) < 10]
            if defend and threat and g.state == "play" and g.battery > .05:
                s = min(threat, key=lambda s: math.hypot(*g.rel(s.x, s.y)))
                dx, dy = g.rel(s.x, s.y)
                want = math.atan2(-dx, dy)
                i.fwd, i.use = 0, False
                i.toggle = not g.light
            elif g.light:
                i.toggle = True
            else:   # steer round whatever we are stuck on
                if math.hypot(g.vx, g.vy) > 1 and math.hypot(g.x - g.px, g.y - g.py) < .3 * c.WALK * DT:
                    g.jam = 25
                g.jam = max(0, getattr(g, "jam", 0) - 1)
                if g.jam and i.fwd:
                    i.side = 1
            i.dyaw = max(-.2, min(.2, c.angdiff(want, g.yaw)))
            i.dpitch = -g.pitch * .1
        g.px, g.py = g.x, g.y
        for e in g.update(DT, i):
            log.append((g.clock, *e))
        assert g.col_dist >= c.COLOSSUS_MIN, "the colossus must never arrive"
        assert 0 <= g.battery <= 1
        assert not (g.door_open and g.peak < 10)
        assert g.peak or not any(s.active for s in g.scours), "Scours before the first lamp"
    return g, log


def main():
    # the map closes on itself, in height as well as position
    for k in range(200):
        x, y = k * 7.3 - 400, k * 3.1 - 200
        assert abs(c.ground(x, y) - c.ground(x + c.SIZE, y)) < 1e-6
        assert abs(c.ground(x, y) - c.ground(x, y - c.SIZE)) < 1e-6
    empty = {"lamps": c.make_layout()["lamps"], "marks": [], "trees": [], "rocks": []}
    g = c.Game(1, empty)
    g.x = 40.0
    for _ in range(int(c.SIZE / c.WALK / DT) + 12):
        g.update(DT, c.Input(fwd=1))
    dx, dy = g.rel(40.0, -19.0)
    assert g.y > 470 and math.hypot(dx, dy) < 6, "walking 500 m must return you to the start"

    layout = c.make_layout()
    for name, kw in (("defends", dict()), ("defends+sprints", dict(sprint=True)), ("never defends", dict(defend=False))):
        won, caught, mins = 0, 0, []
        for seed in range(6):
            g, log = bot(seed, layout=layout, limit=2400, **kw)
            names = [e[1] for e in log]
            if g.state == "ended":
                won += 1
                mins.append(g.clock / 60)
                assert names.count("event_begin") == 1 and names.count("giant_land") == 1
                assert names.count("door_open") == 1 and g.peak == 10
                assert [e[2] for e in log if e[1] == "chime"][-1] == 10
                assert names.index("door_open") < names.index("enter_void") < names.index("ended")
            caught += g.caught
        print(f"{name:16s} won {won}/6  caught {caught / 6:.1f} per run  "
              f"minutes {', '.join('%.1f' % m for m in mins)}")
        if kw.get("defend", True):
            assert won == 6
    print("all core checks passed")


if __name__ == "__main__":
    main()
