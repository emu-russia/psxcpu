#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deroute_entities.py - build Deroute entities from scan JSON.

Accepts two scan formats:
* deroute_scan.py  (crop mode):  segments {track,x0,x1}, grid {pitch,phase}, origin;
* deroute_run_map.py (global mode): segments {x0,x1,y}, vias {x,y}, origin [0,0].

Conventions validated on Deroute tasks #1/#2 (user review fixed v2):

* one WireInterconnect per straight segment; the segment spans the METAL
  TIPS: presence runs stop at the dark rounded cap, so every free end is
  extended by --ext (3 px) to the physical tip. A wire must reach THROUGH
  its end vias - user examples: wire spans tip..tip, vias sit at the tips
  (e.g. e3 wire 410.5..476.5 with vias at 410.8/476.5). v1 stopped the wire
  at the presence edge and hung the via 1 px beyond the end - wrong.
* a dogleg jog is a separate vertical WireInterconnect of ~1 track pitch
  connecting the earlier-ending segment's end to the later-starting
  segment's start on the adjacent track; the jog-connected wire end
  extends to the jog x (not --ext). Both jog directions are paired (v1
  missed up-jogs).
* vias sit only on m2 wires:
    - mid-wire: dark blobs from scan via_candidates;
    - end caps: EVERY free wire end that is dark (tip region mean <
      --cap-dark 160) gets a via AT THE TIP (= the wire endpoint).
      Boundary ends (wire continues off the image) are excluded; bright
      ends are T-joins/rail merges - no via, wire still extended;
    - dedup within --dedup px on the same track.

API key is taken from --key or $DEROUTE_KEY (never hardcode it).
Bodies are sent as UTF-8 from Python: posting Cyrillic through git-bash
curl -d stores cp1251 mojibake (U+FFFD) in the server, permanently.
"""
import argparse
import json
import os
import sys
import urllib.request


def main():
    ap = argparse.ArgumentParser(description='scan JSON -> Deroute entities')
    ap.add_argument('--scan', required=True, help='deroute_scan/run_map JSON')
    ap.add_argument('--image', required=True, help='source image (cap darkness check)')
    ap.add_argument('--lambda-px', type=float, default=6.0, help='image px per lambda')
    ap.add_argument('--jog-gap', type=int, default=6, help='max x-gap for a dogleg jog')
    ap.add_argument('--ext', type=float, default=3.0, help='wire tip extension, px')
    ap.add_argument('--cap-dark', type=float, default=160.0, help='end-cap via darkness')
    ap.add_argument('--dedup', type=float, default=7.0, help='min via spacing on a track')
    ap.add_argument('--out', default=None, help='write entities JSON here')
    args = ap.parse_args()

    scan = json.load(open(args.scan, encoding='utf-8'))
    segs_raw = scan.get('segments')
    if segs_raw is None:
        segs_raw = [s for w in scan['wires'] for s in w['segments']]
    global_mode = bool(segs_raw) and 'y' in segs_raw[0]

    if global_mode:
        W, Hs = scan['size']
        ox = oy = 0
        segs = sorted(({'x0': s['x0'], 'x1': s['x1'], 'yc': float(s['y'])}
                       for s in segs_raw), key=lambda s: (s['yc'], s['x0']))
        mid_vias = [(float(v['x']), float(v['y'])) for v in scan['vias']]
    else:
        ox, oy = scan['origin']
        W, Hs = scan.get('size', [None, None])
        pitch, phase = scan['grid']['pitch'], scan['grid']['phase']
        segs = sorted(({'x0': s['x0'], 'x1': s['x1'],
                        'yc': oy + phase + s['track'] * pitch}
                       for s in segs_raw), key=lambda s: (s['yc'], s['x0']))
        mid_vias = [(float(v['x']) + ox, oy + phase + v['track'] * pitch)
                    for v in scan['via_candidates']]

    def lx(x):
        return round((ox + x) / args.lambda_px, 5)

    def ly(yc):
        return round((oy + yc) / args.lambda_px, 5)

    import cv2
    g = cv2.imread(args.image, cv2.IMREAD_GRAYSCALE)   # uint8, 0.5 GB - do NOT astype(float)

    # --- dogleg jogs: adjacent tracks (|dy| ~ pitch), small gap, small overlap
    # A jog entity is ~1 pitch (5.712 px = 0.95 lambda) long - DeleteGarbage()
    # (RemoveSmallWires, < 1.0 lambda) DELETES such wires on every load, so each
    # jog is stretched by JOG_PAD at both ends to stay above 1.05 lambda.
    JOG_PAD = 1.2    # px per end: jog must exceed 1.0 lambda or DeleteGarbage eats it
    jogs = []
    jog_ends = {}   # id(seg) side -> jog x
    buckets = {}
    for i, s in enumerate(segs):
        buckets.setdefault(int(round(s['yc'] / 5.712)), []).append(i)
    for i, a in enumerate(segs):
        kb = int(round(a['yc'] / 5.712))
        for kb2 in (kb - 1, kb, kb + 1):
            for j in buckets.get(kb2, ()):
                b = segs[j]
                if j <= i:
                    continue
                dy = abs(b['yc'] - a['yc'])
                # adjacent track = pitch 5.712; tile phase noise +-1.5 px.
                # |dy| < 4.6 is a half-pitch cross-tile mismatch (unrelated
                # tracks -> bogus jog), |dy| > 6.8 is 2 tracks away.
                if dy < 4.6 or dy > 6.8:
                    continue
                lo, hi = (a, b) if a['x1'] <= b['x1'] else (b, a)
                gap = hi['x0'] - lo['x1']
                ov = min(a['x1'], b['x1']) - max(a['x0'], b['x0'])
                if not (-args.jog_gap <= gap <= args.jog_gap and ov <= args.jog_gap):
                    continue
                jx = (lo['x1'] + hi['x0']) / 2.0
                if any(abs(gx - jx) < 3 and abs(ga - a['yc']) < 3 for gx, ga, _ in jogs):
                    continue
                jogs.append((jx, a['yc'], b['yc']))
                jog_ends[(id(lo), 'R')] = jx
                jog_ends[(id(hi), 'L')] = jx

    # --- wire endpoints: metal tips (jog ends extend to the jog x)
    spans = []
    for s in segs:
        x0 = jog_ends.get((id(s), 'L'), s['x0'] - args.ext)
        x1 = jog_ends.get((id(s), 'R'), s['x1'] + args.ext)
        if x1 - x0 < 6.5:
            # double-jog stubs: both ends pinned to jog x can shrink below
            # 1 lambda and DeleteGarbage() would eat the wire on load
            c = (x0 + x1) / 2.0
            x0, x1 = c - 3.25, c + 3.25
        spans.append((s, x0, x1))

    # --- vias: mid-wire blobs + dark end caps (at the tip)
    vias = list(mid_vias)
    ncaps = 0
    for s, x0, x1 in spans:
        yc = int(round(s['yc'])) - 1
        ends = [('L', x0, slice(yc - 1, yc + 4), slice(max(0, int(x0) - 3), int(x0) + 1)),
                ('R', x1, slice(yc - 1, yc + 4), slice(int(x1), int(x1) + 4))]
        for side, cx, rws, cls in ends:
            if cx <= 1 or (W is not None and cx >= W - 1):
                continue
            if (id(s), side) in jog_ends:
                continue
            if g[rws, cls].mean() >= args.cap_dark:
                continue
            vias.append((float(cx), float(s['yc'])))
            ncaps += 1
    vias.sort(key=lambda v: (v[1], v[0]))
    dedup = []
    grid = {}          # spatial hash: (y//2, x//16) -> kept vias (vias is O(n^2) otherwise)
    cell = 16.0
    for v in vias:
        key = (int(v[1] // 2), int(v[0] // cell))
        clash = False
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for u in grid.get((key[0] + dy, key[1] + dx), ()):
                    if abs(v[1] - u[1]) < 1.0 and abs(v[0] - u[0]) < args.dedup:
                        clash = True
                        break
                if clash:
                    break
            if clash:
                break
        if not clash:
            dedup.append(v)
            grid.setdefault(key, []).append(v)
    vias = dedup

    entities = []
    for s, x0, x1 in spans:
        entities.append({'type': 'WireInterconnect',
                         'lambdaX': lx(x0), 'lambdaY': ly(s['yc']),
                         'lambdaEndX': lx(x1), 'lambdaEndY': ly(s['yc'])})
    for jx, ya, yb in jogs:
        if yb < ya:
            ya, yb = yb, ya
        entities.append({'type': 'WireInterconnect',
                         'lambdaX': lx(jx), 'lambdaY': ly(ya - JOG_PAD),
                         'lambdaEndX': lx(jx), 'lambdaEndY': ly(yb + JOG_PAD)})
    for vx, vy in vias:
        entities.append({'type': 'ViasConnect',
                         'lambdaX': lx(vx), 'lambdaY': ly(vy),
                         'lambdaWidth': 1, 'lambdaHeight': 1})

    print('segments %d, jogs %d, vias %d (mid %d, cap %d) -> %d entities'
          % (len(segs), len(jogs), len(vias), len(mid_vias), ncaps, len(entities)))
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(entities, f, indent=1)
        print('written %s' % args.out)


if __name__ == '__main__':
    main()
