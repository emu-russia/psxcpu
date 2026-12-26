#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
m2_wires.py - extract horizontal m2 wires from a die photo into vector format.

Model
-----
* m2 wires lie on horizontal tracks:  y(track j) = phase + j * pitch
* a wire segment is a bright strip (interior) between two dark edges,
  about one track pitch wide, with rounded (stadium) end caps
* dense regions pack wires on adjacent tracks; a "dogleg" joins tracks j and j+/-1
* via pads (dark blobs on the wire) interrupt the interior -> recorded as via candidates,
  gaps they leave are bridged

Outputs
-------
* <prefix>.json  - grid + wires (per-track segments) + via candidates
* <prefix>.svg   - vector preview (rounded polylines)
* <prefix>.png   - preview: reconstruction over dimmed source
* <prefix>_shift.png - QC: per-column winning sub-pixel shift (shows mosaic seams)

Usage
-----
python m2_wires.py --input crop.png --prefix out/crop
python m2_wires.py --input big.jpg --crop 0,4000,22814,1200 --pitch 5.712 --phase 1.023
"""

import argparse
import json
import os
import sys

import numpy as np
import cv2

# --- default model parameters (PSX CPU netlist/m2_Fused.jpg dataset) -----------
PITCH = 5.712        # track pitch, px
PHASE = 1.023        # y of track 0 center, px
DARK = 150           # edge darkness threshold (fraction)
INT_MIN = 170        # interior absolute brightness
C_TH = 45            # interior-minus-edge contrast, gray levels
SHIFT_RANGE = 1.5    # sub-pixel shift search, +/- px (mosaic seams / drift)
SHIFT_STEP = 0.5
MIN_LEN = 20         # drop segments shorter than this
GAP_BRIDGE = 14      # bridge interior gaps up to this (via blobs)
JOG_MAX = 16         # max overlap for a dogleg joint
GAP_JOINT = 4        # max x-gap between dogleg joint segments
WIRE_W = 4.0         # rendered wire height, px (thin: adjacent tracks must not merge)
WIRE_COLOR = (255, 0, 0)   # BGR blue: outline rendering keeps the photo visible
SVG_COLOR = '#1040c0'


def load_gray(path, crop=None):
    img = cv2.imread(path)
    if img is None:
        sys.exit('cannot read %s' % path)
    if crop:
        x0, y0, w, h = crop
        img = img[y0:y0 + h, x0:x0 + w]
    return img, cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)  # uint8


def fit_phase(g, pitch):
    """Robust phase fit from the row-darkness profile.

    Wire edges are symmetric about the wire center, so the doubled-angle
    circular mean of dark-row positions gives the center phase mod pitch/2.
    The track-parity ambiguity (phi vs phi+pitch/2) is resolved by scoring
    both candidates with the wire detector on a column-subsampled copy.
    """
    dark = (255.0 - g.astype(np.float32)).sum(axis=1)
    thr = np.quantile(dark, 0.85)
    ys = np.where(dark > thr)[0].astype(np.float64)
    v = np.exp(4j * np.pi * ys / pitch).mean()
    ph = float(np.angle(v) * pitch / (4 * np.pi) % (pitch / 2))
    gs = np.ascontiguousarray(g[:, ::4])
    best = None
    for cand in (ph, ph + pitch / 2):
        pres, _, _ = profile_tracks(gs, pitch, cand)
        score = float(pres.sum())
        if best is None or score > best[0]:
            best = (score, cand)
    return best[1]


def fit_grid(g, pitch_lo=5.2, pitch_hi=6.2):
    """Estimate track pitch & phase from wire center positions (edge-pair midpoints)."""
    centers = []
    H, W = g.shape
    for x in range(0, W, 4):
        col = g[:, x] < DARK
        runs = []
        y = 0
        while y < H:
            if col[y]:
                y0 = y
                while y < H and col[y]:
                    y += 1
                runs.append(((y0 + y - 1) / 2.0, y - y0))
            else:
                y += 1
        i = 0
        while i < len(runs) - 1:
            (c1, l1), (c2, l2) = runs[i], runs[i + 1]
            gap = c2 - c1 - l1 / 2 - l2 / 2
            if 0.5 < gap < 5.5 and l1 <= 6 and l2 <= 6:
                centers.append((c1 + c2) / 2)
                i += 2
            else:
                i += 1
    centers = np.array(centers)
    if len(centers) < 100:
        sys.exit('grid fit failed: too few wire centers found (%d)' % len(centers))

    def coherence(P):
        """|circular mean| of center phases + implied phase"""
        m = centers % P
        hist, _ = np.histogram(m, bins=128, range=(0, P))
        k = hist.argmax()
        sel = m[np.abs(((m - (k + 0.5) * P / 128 + P / 2) % P) - P / 2) < 0.8]
        v = np.exp(2j * np.pi * sel / P).mean()
        return abs(v), float(np.angle(v) * P / (2 * np.pi) % P)

    best = None
    for P in np.arange(pitch_lo, pitch_hi, 0.002):
        r, ph = coherence(P)
        if best is None or r > best[0]:
            best = (r, P, ph)
    return best[1], best[2], len(centers)


def profile_tracks(g, pitch, phase, dark=DARK, int_min=INT_MIN, c_th=C_TH):
    """Per track/column: is there a wire? best sub-pixel shift, interior level."""
    H, W = g.shape
    ntr = max(0, int((H - phase) / pitch))
    shifts = np.arange(-SHIFT_RANGE, SHIFT_RANGE + 1e-9, SHIFT_STEP)
    best_score = np.full((ntr, W), -1.0, np.float32)
    best_shift = np.zeros((ntr, W), np.float32)
    best_inter = np.zeros((ntr, W), np.float32)
    ys = [np.arange(H) for _ in range(3)]
    for j in range(ntr):
        yc = phase + j * pitch
        for s in shifts:
            t, b = int(round(yc + s - 4)), int(round(yc + s - 2))
            t2, b2 = int(round(yc + s + 2)), int(round(yc + s + 4))
            ti, bi = int(round(yc + s - 1)), int(round(yc + s + 1))
            if t < 0 or b2 >= H:
                continue
            eL = g[t:b + 1].mean(axis=0)
            eR = g[t2:b2 + 1].mean(axis=0)
            inter = g[ti:bi + 1].mean(axis=0)
            score = np.where(inter > int_min,
                             np.minimum(inter - eL, inter - eR), -1.0)
            upd = score > best_score[j]
            best_score[j][upd] = score[upd]
            best_shift[j][upd] = s
            best_inter[j][upd] = inter[upd]
    return best_score > c_th, best_shift, best_inter


def runs_from_bool(arr, min_len=MIN_LEN, bridge=GAP_BRIDGE):
    out = []
    x, n = 0, len(arr)
    while x < n:
        if arr[x]:
            x1 = x
            gap = 0
            while x1 + 1 < n and gap <= bridge:
                gap = 0 if arr[x1 + 1] else gap + 1
                x1 += 1
            end = x1 - gap + 1
            if end - x >= min_len:
                out.append([int(x), int(end)])
            x = x1 + 1
        else:
            x += 1
    return out


def find_vias(best_inter, segs):
    """dark blobs inside wire runs (edges present, interior dark) -> via candidates"""
    vias = []
    for j, rr in segs.items():
        for (x0, x1) in rr:
            bad = np.where(best_inter[j, x0:x1] < INT_MIN)[0]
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
                    vias.append({'track': int(j), 'x': int(x0 + (gr[0] + gr[-1]) / 2)})
    return vias


def group_wires(segs, pitch):
    """Union segments into wires: dogleg = near-touching segments on adjacent tracks."""
    items = []  # (track, x0, x1)
    for j, rr in sorted(segs.items()):
        for (x0, x1) in rr:
            items.append((j, x0, x1))
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, k):
        parent[find(i)] = find(k)

    by_track = {}
    for i, it in enumerate(items):
        by_track.setdefault(it[0], []).append(i)
    for i, (j, x0, x1) in enumerate(items):
        for jt in (j - 1, j + 1):
            for k in by_track.get(jt, ()):
                _, u0, u1 = items[k]
                ov = min(x1, u1) - max(x0, u0)
                if ov > JOG_MAX or ov < -GAP_JOINT:
                    continue
                # ends must stick out on opposite sides (else it's a parallel pair)
                if (x0 <= u0 and u1 >= x1) or (u0 <= x0 and x1 >= u1):
                    union(i, k)
    wires = {}
    for i, it in enumerate(items):
        wires.setdefault(find(i), []).append(it)
    out = []
    for seg_list in wires.values():
        seg_list.sort()
        out.append([{'track': int(s[0]), 'x0': int(s[1]), 'x1': int(s[2])} for s in seg_list])
    out.sort(key=lambda w: (w[0]['track'], w[0]['x0']))
    return out


def write_svg(wires, vias, pitch, phase, W, H, path, width=WIRE_W, color=SVG_COLOR):
    lines = ['<?xml version="1.0"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
             '<rect width="100%" height="100%" fill="white"/>',
             '<g stroke="%s" stroke-width="%f" fill="none" stroke-linecap="round" stroke-linejoin="round">' % (color, width)]
    for w in wires:
        pts = []
        for s in w:
            y = phase + s['track'] * pitch
            pts.append((s['x0'], y))
            pts.append((s['x1'], y))
        d = 'M ' + ' L '.join('%d %f' % (x, y) for (x, y) in pts)
        lines.append('<path d="%s"/>' % d)
    lines.append('</g>')
    lines.append('<g fill="black">')
    for v in vias:
        lines.append('<circle cx="%d" cy="%f" r="1.6"/>' % (v['x'], phase + v['track'] * pitch))
    lines.append('</g></svg>')
    with open(path, 'w') as f:
        f.write('\n'.join(lines))


def write_preview(img, wires, vias, pitch, phase, path, wire_w=WIRE_W):
    """Blue outline rendering: adjacent tracks stay visually separated and the
    photo under the wire remains visible for checking."""
    prev = (img * 0.45 + 255 * 0.55).astype(np.uint8)
    hw = int(round(wire_w / 2))
    for w in wires:
        centers = []
        for s in w:
            y = int(round(phase + s['track'] * pitch))
            cv2.rectangle(prev, (s['x0'], y - hw), (s['x1'], y + hw), WIRE_COLOR, 1, cv2.LINE_AA)
            centers.append((s['x0'], s['x1'], y))
        # dogleg joint: small outline rect bridging adjacent-track segments
        for (x0a, x1a, ya), (x0b, x1b, yb) in zip(centers, centers[1:]):
            jx0 = min(max(x0a, x0b) - 3, x1a, x1b)
            jx1 = max(min(x1a, x1b) + 3, x0a, x0b)
            cv2.rectangle(prev, (jx0, min(ya, yb) - hw), (jx1, max(ya, yb) + hw),
                          WIRE_COLOR, 1, cv2.LINE_AA)
    for v in vias:
        cv2.circle(prev, (v['x'], int(round(phase + v['track'] * pitch))), 2, (0, 0, 0), -1)
    cv2.imwrite(path, prev)


def write_shiftmap(shift, path, ds=4):
    """QC map of winning sub-pixel shift (mosaic seams show as color steps)."""
    m = ((shift + SHIFT_RANGE) / (2 * SHIFT_RANGE) * 255).clip(0, 255).astype(np.uint8)
    m = cv2.applyColorMap(m, cv2.COLORMAP_JET)
    if ds > 1:
        m = cv2.resize(m, (m.shape[1] // ds, m.shape[0] // ds), interpolation=cv2.INTER_AREA)
    cv2.imwrite(path, m)


def load_rects(specs=None, json_path=None):
    """Exclude rectangles, region-local coords, [x,y,w,h].
    specs: list of 'x,y,w,h' strings; json_path: file with a JSON list of
    [x,y,w,h] or {'x':..,'y':..,'w':..,'h':..} entries (optionally under an
    'exclude'/'excluded_regions' key)."""
    out = []
    for s in specs or []:
        v = [int(t) for t in s.split(',')]
        if len(v) != 4:
            sys.exit('--exclude expects x,y,w,h, got %r' % s)
        out.append(v)
    if json_path:
        with open(json_path) as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get('exclude', data.get('excluded_regions', []))
        for r in data:
            if isinstance(r, dict):
                out.append([r['x'], r['y'], r['w'], r['h']])
            else:
                out.append([int(t) for t in r])
    return out


def apply_excludes(pres, pitch, phase, rects):
    """Zero wire presence inside rectangles (tracks whose center falls in the
    rect's y-range lose their x-range)."""
    H, W = pres.shape
    for (x, y, w, h) in rects:
        j0 = max(0, int(np.ceil((y - phase) / pitch - 0.5)))
        j1 = min(H, int(np.floor((y + h - phase) / pitch + 0.5)) + 1)
        x0, x1 = max(0, x), min(W, x + w)
        if x1 <= x0:
            continue
        n = 0
        for j in range(j0, j1):
            yc = phase + j * pitch
            if y <= yc <= y + h:
                pres[j, x0:x1] = False
                n += 1
        if n == 0:
            print('warning: exclude rect %s covers no tracks' % ([x, y, w, h],))
    return pres


def extract_region(img, g, pitch, phase, min_len=MIN_LEN, gap_bridge=GAP_BRIDGE,
                   int_min=INT_MIN, c_th=C_TH, excludes=None, want_shift=False):
    """Full pipeline on one region; returns (wires, vias[, shift])."""
    pres, shift, inter = profile_tracks(g, pitch, phase, int_min=int_min, c_th=c_th)
    if excludes:
        pres = apply_excludes(pres, pitch, phase, excludes)
    segs = {j: runs_from_bool(pres[j], min_len=min_len, bridge=gap_bridge) for j in range(pres.shape[0])}
    nseg = sum(len(v) for v in segs.values())
    wires = group_wires(segs, pitch)
    vias = find_vias(inter, segs)
    ndog = sum(1 for w in wires if len(w) > 1)
    H, W = g.shape
    print('region %dx%d tracks %d: segments %d -> wires %d (%d doglegs), vias %d'
          % (W, H, pres.shape[0], nseg, len(wires), ndog, len(vias)))
    if want_shift:
        return wires, vias, shift
    return wires, vias


def main():
    ap = argparse.ArgumentParser(description='extract horizontal m2 wires to vector format')
    ap.add_argument('--input', required=True)
    ap.add_argument('--prefix', default='m2wires_out')
    ap.add_argument('--crop', default=None, help='x,y,w,h')
    ap.add_argument('--pitch', type=float, default=PITCH)
    ap.add_argument('--phase', type=float, default=PHASE)
    ap.add_argument('--fit-grid', action='store_true', help='auto-fit pitch+phase (overrides --pitch/--phase)')
    ap.add_argument('--fit-phase', action='store_true', help='fit phase only, using given pitch')
    ap.add_argument('--min-len', type=int, default=MIN_LEN)
    ap.add_argument('--gap-bridge', type=int, default=GAP_BRIDGE)
    ap.add_argument('--c-th', type=float, default=C_TH, help='min interior-edge contrast')
    ap.add_argument('--int-min', type=float, default=INT_MIN, help='min interior brightness')
    ap.add_argument('--exclude', action='append', default=[],
                    help='skip wires in rect, region-local x,y,w,h (repeatable)')
    ap.add_argument('--exclude-file', default=None,
                    help='JSON file with a list of [x,y,w,h] exclude rects')
    ap.add_argument('--wire-w', type=float, default=WIRE_W,
                    help='rendered wire height (thin so packed tracks stay separated)')
    args = ap.parse_args()

    excludes = load_rects(args.exclude, args.exclude_file)

    crop = tuple(int(v) for v in args.crop.split(',')) if args.crop else None
    img, g = load_gray(args.input, crop)
    H, W = g.shape

    pitch, phase = args.pitch, args.phase
    if args.fit_grid:
        pitch, phase, nsamp = fit_grid(g)
        print('fitted grid: pitch=%.3f phase=%.3f (%d centers)' % (pitch, phase, nsamp))
    elif args.fit_phase:
        phase = fit_phase(g, pitch)
        print('fitted phase: %.3f (pitch %.3f)' % (phase, pitch))

    wires, vias, shift = extract_region(img, g, pitch, phase, min_len=args.min_len,
                                        gap_bridge=args.gap_bridge, int_min=args.int_min,
                                        c_th=args.c_th, excludes=excludes, want_shift=True)

    os.makedirs(os.path.dirname(os.path.abspath(args.prefix)), exist_ok=True)
    data = {
        'grid': {'pitch': pitch, 'phase': phase},
        'source': {'input': args.input, 'crop': crop, 'size': [W, H]},
        'excluded_regions': excludes,
        'wires': [{'id': i, 'segments': w} for i, w in enumerate(wires)],
        'via_candidates': vias,
    }
    with open(args.prefix + '.json', 'w') as f:
        json.dump(data, f, indent=1)
    write_svg(wires, vias, pitch, phase, W, H, args.prefix + '.svg', width=args.wire_w)
    write_preview(img, wires, vias, pitch, phase, args.prefix + '.png', wire_w=args.wire_w)
    write_shiftmap(shift, args.prefix + '_shift.png')
    print('written: %s.json .svg .png _shift.png' % args.prefix)


if __name__ == '__main__':
    main()
