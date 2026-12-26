#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
m2_run_map.py - run m2 wire extraction over a huge die photo in horizontal strips.

The fused mosaic drifts locally by >1 track pitch/2, so each strip gets its own
phase fit (track parity resolved by detection score). Strip track ranges do not
overlap, so wires are not duplicated. A wire crossing a strip boundary (rare:
only a dogleg right at the cut) is written by the strip owning its first segment.

Outputs per strip: <outdir>/strip_<y>.{json,svg,png,_shift.png}
"""

import argparse
import json
import os
import sys

import numpy as np
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m2_wires as mw


def main():
    ap = argparse.ArgumentParser(description='extract m2 wires from a big map, strip by strip')
    ap.add_argument('--input', required=True)
    ap.add_argument('--outdir', required=True)
    ap.add_argument('--strip-h', type=int, default=1500)
    ap.add_argument('--pitch', type=float, default=mw.PITCH)
    ap.add_argument('--phase0', type=float, default=None, help='force phase for all strips')
    ap.add_argument('--refit-phase', action='store_true', help='fit phase per strip (recommended)')
    ap.add_argument('--y0', type=int, default=0)
    ap.add_argument('--y1', type=int, default=None)
    ap.add_argument('--exclude', action='append', default=[],
                    help='skip wires in rect, FULL-MAP x,y,w,h (repeatable)')
    ap.add_argument('--exclude-file', default=None,
                    help='JSON file with a list of [x,y,w,h] exclude rects (full-map coords)')
    ap.add_argument('--wire-w', type=float, default=mw.WIRE_W,
                    help='rendered wire height')
    ap.add_argument('--no-previews', action='store_true', help='skip .png/.svg (json only)')
    args = ap.parse_args()

    excludes_map = mw.load_rects(args.exclude, args.exclude_file)

    img, g = mw.load_gray(args.input)
    H, W = g.shape
    y1 = args.y1 if args.y1 is not None else H
    os.makedirs(args.outdir, exist_ok=True)
    print('map %dx%d, strips of %d from y=%d to y=%d' % (W, H, args.strip_h, args.y0, y1))

    y = args.y0
    while y < y1:
        y0s, y1s = y, min(y + args.strip_h, y1)
        gs = np.ascontiguousarray(g[y0s:y1s])
        imgs = img[y0s:y1s]
        if args.refit_phase:
            phase = mw.fit_phase(gs, args.pitch)
        else:
            phase = args.phase0 if args.phase0 is not None else mw.PHASE
        prefix = os.path.join(args.outdir, 'strip_%06d' % y0s)
        # convert full-map exclude rects to strip-local coords (skip others)
        excludes = [[x, y - y0s, w, h] for (x, y, w, h) in excludes_map
                    if y - y0s + h > 0 and y - y0s < (y1s - y0s)]
        try:
            wires, vias, shift = mw.extract_region(imgs, gs, args.pitch, phase,
                                                   excludes=excludes, want_shift=True)
        except SystemExit:
            print('strip %d: skipped (%s)' % (y0s, 'no tracks'))
            y = y1s
            continue
        data = {
            'grid': {'pitch': args.pitch, 'phase': phase},
            'origin': [0, y0s],
            'source': {'input': args.input, 'size': [W, H]},
            'excluded_regions_map': excludes_map,
            'wires': [{'id': i, 'segments': w} for i, w in enumerate(wires)],
            'via_candidates': vias,
        }
        with open(prefix + '.json', 'w') as f:
            json.dump(data, f)
        if not args.no_previews:
            mw.write_svg(wires, vias, args.pitch, phase, W, y1s - y0s, prefix + '.svg',
                         width=args.wire_w)
            mw.write_preview(imgs, wires, vias, args.pitch, phase, prefix + '.png',
                             wire_w=args.wire_w)
            mw.write_shiftmap(shift, prefix + '_shift.png')
        y = y1s
    print('done')


if __name__ == '__main__':
    main()
