#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deroute_run_map.py - full-map m2 scan: tiles 680x750, two-level rule.

Lessons from the first full-map attempts (Deroute task #2 pilots):

* per-STRIP phase fit (m2_run_map style, full 22814 px width) picks a wrong
  parity on wide heterogeneous strips: flat yellow zones fire the detector at
  BOTH parities, so the parity vote is a coin flip (detection-count ratios
  1.00-1.14) -> half-pitch misfit -> tracks land between real wires (dense
  buses lost, flat zones flooded). Phase must come from ~680 px tiles.
* m2_wires.fit_phase returns the phase mod pitch/2 (dark-row symmetry), and
  dark-run pairing collects packed-wire gaps as well as wire interiors, so
  its parity is inherently a coin flip. deroute_scan.island_phase instead
  takes bright-interior islands (>=165: packed gaps stay dark) -> phase mod
  pitch with CORRECT parity, plus a coherence r that identifies tiles with
  no 5.712 px grid at all (megacell dot grids, custom blocks on a 12-15 px
  pitch, pad ring).
* heavily packed or dim areas still give r < 0.3 while containing real
  wires. For those: fit_phase candidates {ph, ph+pitch/2} are resolved by a
  BRIGHTNESS VOTE - mean gray of the 3-row band along each candidate track
  lattice; the true parity centers tracks on bright interiors and wins by
  30-45 gray levels (flat zones tie, where parity does not matter). Ties
  take the candidate nearest to the left/above tile's global phase.
* periodic dot-grid textures (via arrays, memory dots) produce ~5 px
  presence runs that GAP_BRIDGE=14 glues into bogus segments; the solidity
  filter (solid_runs, >=60% unbridged presence) kills them.

Segments are emitted in global image coords; adjacent-tile pieces of one
wire are merged, and strips dedup at boundaries.
"""
import argparse
import json
import os
import sys
import time

import numpy as np
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m2_wires as mw          # noqa: E402
import deroute_scan as ds      # noqa: E402

STRICT = (170.0, 45.0)
LOOSE = (158.0, 18.0)


def tile_brightness(g, pitch, ph):
    """mean gray of the 3-row interior band along every track of lattice ph."""
    H, W = g.shape
    sums = []
    j = 0
    while True:
        yc = ph + j * pitch
        r0, r1 = int(yc - 1), int(yc + 2)
        if r0 < 0 or r1 >= H:
            break
        sums.append(g[r0:r1, :].mean())
        j += 1
    return float(np.mean(sums)) if sums else 0.0


def main():
    ap = argparse.ArgumentParser(description='full-map two-level m2 scan, tile phase')
    ap.add_argument('--input', required=True)
    ap.add_argument('--outdir', required=True)
    ap.add_argument('--strip-h', type=int, default=750)
    ap.add_argument('--tile-w', type=int, default=680)
    ap.add_argument('--pitch', type=float, default=mw.PITCH)
    ap.add_argument('--y0', type=int, default=0)
    ap.add_argument('--y1', type=int, default=None)
    ap.add_argument('--exclude-file', default=None,
                    help='JSON list of [x,y,w,h] full-map rects to skip')
    ap.add_argument('--r-min', type=float, default=0.30,
                    help='island coherence above which the island phase is trusted')
    ap.add_argument('--r-skip', type=float, default=0.20,
                    help='island coherence below which a tile is skipped: no coherent '
                         '5.712 px grid there (megacell dot grids, custom blocks on a '
                         '12-15 px pitch, pad ring). Marking them on the m2 grid only '
                         'produces junk segments and floods via candidates (task #2: '
                         '62k junk vias in the right custom block)')
    ap.add_argument('--vote-min', type=float, default=6.0,
                    help='min interior-brightness difference that decides parity')
    ap.add_argument('--qc-scale', type=float, default=0.25)
    ap.add_argument('--tag', default='run')
    args = ap.parse_args()

    excludes = mw.load_rects(None, args.exclude_file) if args.exclude_file else []

    print('decoding %s ...' % args.input)
    t0 = time.time()
    img, g = mw.load_gray(args.input)
    H, W = g.shape
    print('decoded %dx%d in %.1fs' % (W, H, time.time() - t0))
    os.makedirs(args.outdir, exist_ok=True)

    def excluded(x, y):
        for (ex, ey, ew, eh) in excludes:
            if ex <= x < ex + ew and ey <= y < ey + eh:
                return True
        return False

    seg_out, via_out = [], []
    y = args.y0
    y_end = args.y1 if args.y1 is not None else H
    prev_strip_end = []       # last segments of previous strip for boundary dedup
    above_phases = {}         # tile x-index -> global lattice phase of the strip above
    while y < y_end:
        y1s = min(y + args.strip_h, y_end)
        t0 = time.time()
        gs = g[y:y1s]
        strip_segs, strip_vias, tile_phases = [], [], []
        nt1 = nt2 = nskip = 0
        prev_ph = None        # global lattice phase of the tile to the left
        for txi, tx in enumerate(range(0, W, args.tile_w)):
            tx1 = min(tx + args.tile_w, W)
            tile = np.ascontiguousarray(gs[:, tx:tx1])
            gft = tile.astype(np.float32)
            ph_i, r, w = ds.island_phase(gft, args.pitch, bright=155.0)
            anchor = prev_ph if prev_ph is not None else above_phases.get(txi)
            if ph_i is not None and r >= args.r_min:
                ph = ph_i
                nt1 += 1
                how = 'island%.2f' % r
            elif ph_i is None or r < args.r_skip:
                nskip += 1
                continue   # no coherent 5.712 grid: megacells / custom pitch / pads
            else:
                raw = mw.fit_phase(tile, args.pitch)
                cands = [raw, (raw + args.pitch / 2) % args.pitch]
                b = [tile_brightness(gft, args.pitch, c) for c in cands]
                if abs(b[0] - b[1]) >= args.vote_min:
                    ph = cands[0] if b[0] > b[1] else cands[1]
                    how = 'vote%+d' % int(b[0] - b[1])
                elif anchor is not None:
                    d0 = abs(((cands[0] - anchor + 2.856) % args.pitch) - 2.856)
                    d1 = abs(((cands[1] - anchor + 2.856) % args.pitch) - 2.856)
                    ph = cands[0] if d0 <= d1 else cands[1]
                    how = 'anchor%+d' % int(b[0] - b[1])
                else:
                    ph = cands[0]
                    how = 'raw'
                nt2 += 1
            # normalize to a global lattice phase so neighbors stay comparable
            ph_global = (y + ph) % args.pitch
            prev_ph = ph_global
            above_phases[txi] = ph_global
            pres, inter = ds.presence(tile, args.pitch, ph, *STRICT, *LOOSE)
            tile_phases.append({'x0': tx, 'phase': round(ph, 3), 'r': round(r, 3),
                                'how': how})
            for j in range(pres.shape[0]):
                yc_global = y + ph + j * args.pitch
                for (a, b) in ds.solid_runs(pres[j]):
                    gx0, gx1 = tx + a, tx + b
                    if excluded((gx0 + gx1) / 2, yc_global):
                        continue
                    strip_segs.append({'x0': int(gx0), 'x1': int(gx1),
                                       'y': round(yc_global, 2)})
            for v in ds.find_vias(inter, {j: ds.solid_runs(pres[j])
                                          for j in range(pres.shape[0])}, 150.0):
                gy = y + ph + v['track'] * args.pitch
                vx = tx + v['x']
                if excluded(vx, gy):
                    continue
                strip_vias.append({'x': int(vx), 'y': round(gy, 2)})
        # merge tile-adjacent pieces of the same wire (|dy| small, touching x)
        strip_segs.sort(key=lambda s: (s['y'], s['x0']))
        merged = []
        for s in strip_segs:
            if merged and abs(s['y'] - merged[-1]['y']) < 2.5 \
               and -3 <= s['x0'] - merged[-1]['x1'] <= 3:
                merged[-1]['x1'] = max(merged[-1]['x1'], s['x1'])
                merged[-1]['y'] = (merged[-1]['y'] + s['y']) / 2
            else:
                merged.append(dict(s))
        # drop duplicates at the strip boundary (re-detected by the next strip)
        kept = []
        for s in merged:
            if any(abs(s['y'] - p[2]) < 4 and abs(s['x0'] - p[0]) < 5
                   and abs(s['x1'] - p[1]) < 5 for p in prev_strip_end):
                continue
            kept.append(s)
        prev_strip_end = [(s['x0'], s['x1'], s['y']) for s in merged[-12:]]
        seg_out.extend(kept)
        via_out.extend(strip_vias)

        # QC preview
        prev = (img[y:y1s] * 0.45 + 255 * 0.55).astype(np.uint8)
        for s in merged:
            yy = int(round(s['y'])) - y
            cv2.rectangle(prev, (s['x0'], yy - 2), (s['x1'], yy + 2), (255, 0, 0), 1, cv2.LINE_AA)
        for v in strip_vias:
            cv2.circle(prev, (v['x'], int(round(v['y'])) - y), 2, (0, 0, 0), -1)
        small = cv2.resize(prev, (int(W * args.qc_scale), int((y1s - y) * args.qc_scale)),
                           interpolation=cv2.INTER_AREA)
        cv2.imwrite(os.path.join(args.outdir, 'strip_%s_%06d.png' % (args.tag, y)), small)
        with open(os.path.join(args.outdir, 'strip_%s_%06d.json' % (args.tag, y)), 'w') as f:
            json.dump({'segments': merged, 'vias': strip_vias, 'tile_phases': tile_phases}, f)
        print('strip %6d..%6d segs=%5d vias=%5d (island %d, vote/raw %d, skip %d) %.1fs'
              % (y, y1s, len(merged), len(strip_vias), nt1, nt2, nskip, time.time() - t0))
        y = y1s

    # global via dedup (tiles can double-report pads near tile edges)
    via_out.sort(key=lambda v: (v['y'], v['x']))
    ded = []
    for v in via_out:
        if ded and abs(v['y'] - ded[-1]['y']) < 3 and abs(v['x'] - ded[-1]['x']) < 5:
            continue
        ded.append(v)
    with open(os.path.join(args.outdir, 'full_%s.json' % args.tag), 'w') as f:
        json.dump({'grid': {'pitch': args.pitch}, 'size': [W, H],
                   'excluded': excludes,
                   'segments': seg_out, 'vias': ded}, f)
    print('TOTAL segments %d, vias %d -> full_%s.json'
          % (len(seg_out), len(ded), args.tag))


if __name__ == '__main__':
    main()
