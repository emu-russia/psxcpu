#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deroute_scan.py - two-level wire presence scan for packed m2 regions.

Stock m2_wires.py profile_tracks (interior >= int-min AND min-edge-contrast >= c-th)
misses two wire classes found in Deroute task #1 (crop px 6645,18536,680x655):

* thin wires whose 3-row interior mean is 160..169 (below INT_MIN 170) - the user's
  own example wires e3/e7 were missed at stock thresholds;
* wires packed against a neighbour on the adjacent track, where JPEG smear leaves
  the shared valley at 128..150 so the one-sided contrast drops to 15..30
  (contrast >= 35 does NOT recover them and adds phantom full-width rows).

This scanner marks a column as wire if EITHER rule passes:

  strict: interior >= --strict-int (170) and min-contrast >= --strict-c (45)
  loose:  interior >= --loose-int  (158) and min-contrast >= --loose-c  (18)

Gap interiors (~100..130) and wide-bright-band boundaries still fail both rules,
so power areas stay clean. Via detection uses --via-int (150) instead of the
tool's INT_MIN(170): dim-wire interiors must not read as via blobs.

Reuses m2_wires.runs_from_bool / group_wires / fit_phase.
"""
import argparse
import json
import os
import sys

import numpy as np
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m2_wires as mw  # noqa: E402


def presence(g, pitch, phase, strict_int, strict_c, loose_int, loose_c):
    """per track/column presence under strict OR loose rule + winning interior."""
    H, W = g.shape
    ntr = max(0, int((H - phase) / pitch))
    shifts = np.arange(-mw.SHIFT_RANGE, mw.SHIFT_RANGE + 1e-9, mw.SHIFT_STEP)
    pres = np.zeros((ntr, W), bool)
    inter = np.zeros((ntr, W), np.float32)
    for j in range(ntr):
        yc = phase + j * pitch
        b_score = np.full(W, -1.0, np.float32)
        b_inter = np.zeros(W, np.float32)
        for s in shifts:
            t, b = int(round(yc + s - 4)), int(round(yc + s - 2))
            t2, b2 = int(round(yc + s + 2)), int(round(yc + s + 4))
            ti, bi = int(round(yc + s - 1)), int(round(yc + s + 1))
            if t < 0 or b2 >= H:
                continue
            eL = g[t:b + 1].mean(axis=0)
            eR = g[t2:b2 + 1].mean(axis=0)
            it = g[ti:bi + 1].mean(axis=0)
            score = np.minimum(it - eL, it - eR)
            ok = ((it > strict_int) & (score > strict_c)) | \
                 ((it > loose_int) & (score > loose_c))
            upd = ok & (score > b_score)
            b_score[upd] = score[upd]
            b_inter[upd] = it[upd]
        pres[j] = b_score > 0
        inter[j] = b_inter
    return pres, inter


def find_vias(inter, segs, via_int):
    """dark blobs inside wire runs -> via candidates (via_int < tool INT_MIN)."""
    vias = []
    for j, rr in segs.items():
        for (a, b) in rr:
            bad = np.where(inter[j, a:b] < via_int)[0]
            if len(bad) == 0:
                continue
            groups = [[bad[0]]]
            for i in bad[1:]:
                if i - groups[-1][-1] <= 2:
                    groups[-1].append(i)
                else:
                    groups.append([i])
            for gr in groups:
                if len(gr) >= 2:
                    vias.append({'track': int(j), 'x': int(a + (gr[0] + gr[-1]) / 2)})
    return vias


def island_phase(g, pitch=mw.PITCH, bright=165.0, min_len=2, max_len=5, min_w=60):
    """Track-grid phase from BRIGHT ISLAND centers (parity-correct).

    Binarize rows at `bright`: wire interiors are bright islands 2..5 px wide
    centered on the wire center, while packed-wire gaps stay dark (<165), so
    unlike m2_wires.fit_grid / fit_phase (dark-run pairing, phase only mod
    pitch/2) this yields the phase mod pitch - the parity is fixed by
    construction. Returns (phase or None, coherence r in 0..1, island weight).
    r < ~0.35 means no coherent 5.712 px grid in the tile (megacell dot grids,
    custom blocks on a different pitch, pad ring) - such tiles must not be
    marked on the m2 track grid.
    """
    tot = 0j
    w = 0
    H, W = g.shape
    for x in range(0, W, 2):
        col = g[:, x] > bright
        y = 0
        while y < H:
            if col[y]:
                y0 = y
                while y < H and col[y]:
                    y += 1
                L = y - y0
                if min_len <= L <= max_len:
                    tot += L * np.exp(2j * np.pi * ((y0 + y - 1) / 2.0) / pitch)
                    w += L
            else:
                y += 1
    if w < min_w:
        return None, 0.0, w
    return (float(np.angle(tot) * pitch / (2 * np.pi)) % pitch,
            float(abs(tot) / w), int(w))


def solid_runs(pres_row, min_len=mw.MIN_LEN, bridge=mw.GAP_BRIDGE, solid_min=0.6):
    """runs_from_bool + solidity filter: a real wire's unbridged presence is
    continuous along the run (dips only at via pads), while periodic dot-grid
    textures (via arrays, memory dots) are present only at dot columns
    (~45% solid) yet get glued into long runs by gap bridging. Runs whose
    unbridged fraction < solid_min are dropped."""
    out = []
    for (a, b) in mw.runs_from_bool(pres_row, min_len=min_len, bridge=bridge):
        if pres_row[a:b].mean() >= solid_min:
            out.append((a, b))
    return out


def main():
    ap = argparse.ArgumentParser(description='two-level m2 wire scan (packed regions)')
    ap.add_argument('--input', required=True)
    ap.add_argument('--crop', default=None, help='x,y,w,h in image px')
    ap.add_argument('--prefix', default=None, help='write <prefix>.json/.png preview')
    ap.add_argument('--pitch', type=float, default=mw.PITCH)
    ap.add_argument('--phase', type=float, default=None)
    ap.add_argument('--fit-phase', action='store_true')
    ap.add_argument('--strict-int', type=float, default=170.0)
    ap.add_argument('--strict-c', type=float, default=45.0)
    ap.add_argument('--loose-int', type=float, default=158.0)
    ap.add_argument('--loose-c', type=float, default=18.0)
    ap.add_argument('--via-int', type=float, default=150.0)
    ap.add_argument('--min-len', type=int, default=mw.MIN_LEN)
    ap.add_argument('--gap-bridge', type=int, default=mw.GAP_BRIDGE)
    args = ap.parse_args()

    crop = tuple(int(v) for v in args.crop.split(',')) if args.crop else None
    img, g = mw.load_gray(args.input, crop)
    H, W = g.shape
    pitch, phase = args.pitch, args.phase
    if args.fit_phase:
        phase = mw.fit_phase(g, pitch)
        print('fitted phase: %.3f (pitch %.3f)' % (phase, pitch))
    if phase is None:
        phase = mw.PHASE

    pres, inter = presence(g, pitch, phase, args.strict_int, args.strict_c,
                           args.loose_int, args.loose_c)
    segs = {j: solid_runs(pres[j], min_len=args.min_len, bridge=args.gap_bridge)
            for j in range(pres.shape[0])}
    flat = [{'track': int(j), 'x0': int(a), 'x1': int(b)}
            for j, rr in sorted(segs.items()) for (a, b) in rr]
    wires = mw.group_wires(segs, pitch)
    vias = find_vias(inter, segs, args.via_int)
    ndog = sum(1 for w in wires if len(w) > 1)
    print('segments %d -> wires %d (%d doglegs), vias %d'
          % (len(flat), len(wires), ndog, len(vias)))

    data = {'grid': {'pitch': pitch, 'phase': phase},
            'origin': list(crop[:2]) if crop else [0, 0],
            'size': [W, H],
            'segments': flat,
            'wires': [{'id': i, 'segments': w} for i, w in enumerate(wires)],
            'via_candidates': vias}
    if args.prefix:
        d = os.path.dirname(os.path.abspath(args.prefix))
        os.makedirs(d, exist_ok=True)
        with open(args.prefix + '.json', 'w') as f:
            json.dump(data, f, indent=1)
        vis = img.copy()
        for s in flat:
            y = int(round(phase + s['track'] * pitch))
            cv2.rectangle(vis, (s['x0'], y - 2), (s['x1'], y + 2), mw.WIRE_COLOR, 1, cv2.LINE_AA)
        for v in vias:
            cv2.circle(vis, (v['x'], int(round(phase + v['track'] * pitch))), 2, (0, 0, 0), -1)
        cv2.imwrite(args.prefix + '.png', vis)
        print('written %s.json .png' % args.prefix)
    else:
        json.dump(data, sys.stdout, indent=1)


if __name__ == '__main__':
    main()
