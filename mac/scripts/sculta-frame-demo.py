#!/usr/bin/env python3
"""Historical experiment — Sculta is NOT part of the active pipeline.

Kept for reference only (user decision 2026-12-15): the Mac web viewer plus
openSkp SKP export from the same shared model replaces the Sculta idea.

Write a Sculta-Pipe framing script from a site.json.

Takes the tree whose platform is *measured* and emits trunk, post, beam and a
pitched rafter — every dimension read from site.json (platform radius, platform
height, ground z, tree centre). Pipe it to Sculta:

    python3 mac/scripts/sculta-frame-demo.py site.json > framing.pipe
    sculta eval --scene --render framing.png --out framing.glb < framing.pipe

The trunk is a cylinder at the measured platform radius. That is the
simplification this demo makes; a real post would follow the per-slice profile.
"""
import json, sys

site = json.load(open(sys.argv[1]))
tree = next(t for t in site["trees"] if t.get("platform", {}).get("measured"))
R = tree["platform"]["radius_m"]
H = tree["platform"]["height_m"]
gz = tree["ground_z"]
cx, cy = tree["centre"]
top = gz + H
post = 0.20
depth = 0.18
width = 0.12
span = 2.4
pitch = 28.0
px = cx + R + post / 2 - 0.02          # post centre
dx = cx - px                            # trunk centre in the post's local x

print(f'''# site.json -> Sculta: tree {tree['id']}, trunk r {R} m at {H} m, ground z {gz} m
trunk = cyl({R:.3f}, {H + 1.5:.2f}, segs=48, at=({cx:.3f}, {cy:.3f}, {gz + (H + 1.5) / 2 - 1.5:.3f}))
  | mat("bark", color=(0.35, 0.27, 0.22), roughness=0.9)

post = box({post}, {post}, {H})
  | cut(cyl({R + 0.02:.3f}, {H + 1.0}, segs=48), at=({dx:.3f}, 0, 0))
  | move({px:.3f}, {cy:.3f}, {gz + H / 2:.3f})
  | mat("timber", color=(0.72, 0.55, 0.36), roughness=0.7)

beam = box({post}, {span}, {depth})
  | cut(cyl({R + 0.02:.3f}, {depth + 0.4}, segs=48), at=({dx:.3f}, 0, 0))
  | move({px:.3f}, {cy:.3f}, {top + depth / 2:.3f})
  | mat("timber", color=(0.72, 0.55, 0.36), roughness=0.7)

# rafter, pitched, with a birdsmouth notch cut out of its underside
rafter = box({width}, {span}, {depth})
  | rot({pitch:.1f}, 0, 0)
  | cut(box({width + 0.05:.3f}, {depth * 0.9:.3f}, {depth * 0.9:.3f}), at=({width / 2:.3f}, {depth * 0.1:.3f}, -{depth * 0.35:.3f}))
  | move({px:.3f}, {cy:.3f}, {top + depth + depth / 2 + 0.02:.3f})
  | mat("timber", color=(0.80, 0.62, 0.42), roughness=0.7)
''')
