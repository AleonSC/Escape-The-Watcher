# Escape The Watcher

A first-person horror game that runs inside Blender. Light ten lamps, open the door, get out.

![The Watcher](docs/giant.png)

## Play

1. Open `Escape-The-Watcher.blend` in **Blender 4.3 or newer**.
2. If Blender asks about scripts, choose **Allow Execution**.
3. Click **PLAY** in the top bar. Headphones help.

Or from a terminal: `blender -y Escape-The-Watcher.blend -- --play`

| | |
|---|---|
| WASD / arrows | walk |
| Shift | run |
| Mouse | look |
| F or click | flashlight |
| Hold E | light a lamp |
| Esc | pause, then Q to quit |

Volume, mouse speed, fullscreen, shadows and grass are in the 3D view's side panel (press **N**, tab **Watcher**). Turn off shadows and grass if it runs slowly.

## How it works

- The field is 500 × 500 m and loops: walk off one edge and you arrive at the other.
- Unlit lamps hold a faint ember. Each one you light rings the door and lights one of its ten glyphs.
- After the first lamp, the **Scours** come. They click to each other and warp closer. Get within 9 m and hold the flashlight on one to send it away.
- The flashlight drains. It recharges slowly when off, quickly beside a lit lamp. Scours won't step into lamplight.
- If one catches you, you wake at the door and your last lamp has gone out.
- At five lamps, look up.

![The eye](docs/eye.png)

## Change it

- **Look:** edit anything in the `.blend`. The void and maze are in the hidden `Void` collection.
- **Rules:** speeds, distances, battery and Scour counts are constants at the top of `src/etw_core.py`.
- **Rebuild from code:** `blender -b --factory-startup --python tools/build_scene.py`. This overwrites the `.blend`, including edits made by hand.
- **Sounds:** `python tools/make_sounds.py` (needs numpy and ffmpeg), then rebuild.
- **Test the rules:** `python tests/test_core.py`. Bots play the game start to finish.

The `.blend` carries its own copy of the scripts, so rebuild after editing `src/`.
