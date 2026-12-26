#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deroute_entities.py - build Deroute entities from deroute_scan.py JSON.

Conventions validated on Deroute task #1 (see README.md):

* one WireInterconnect per straight segment (lambdaX/Y -> lambdaEndX/Y);
* a dogleg jog is a separate vertical WireInterconnect of ~1 track pitch
  connecting the earlier-ending segment's end to the later-starting
  segment's start on the adjacent track. Both jog directions (up/down)
  are paired - the first session build only emitted down-jogs and missed
  up-jogs like seg(track 18, 115..228) -> seg(track 17, 232..269);
* vias sit only on m2 wires:
    - mid-wire: dark blobs from scan via_candidates;
    - end caps: every free wire end that is dark (mean < --cap-dark) gets a
      via ~1 px outside the run edge. Jog-connected ends and region-boundary
      ends are excluded; bright ends (T-join / rail merge) fail the check;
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

PITCH, PHASE = 5.712, 5.554      # defaults, overridden by scan JSON grid


def main():
    ap = argparse.ArgumentParser(description='scan JSON -> Deroute entities')
    ap.add_argument('--scan', required=True, help='deroute_scan.py output JSON')
    ap.add_argument('--image', required=True, help='source image (cap darkness check)')
    ap.add_argument('--lambda-px', type=float, default=6.0, help='image px per lambda')
    ap.add_argument('--jog-gap', type=int, default=6, help='max x-gap for a dogleg jog')
    ap.add_argument('--cap-dark', type=float, default=155.0, help='end-cap via darkness')
    ap.add_argument('--dedup', type=float, default=7.0, help='min via spacing on a track')
    ap.add_argument('--out', default=None, help='write entities JSON here')
    ap.add_argument('--post', action='store_true', help='POST to the Deroute API')
    ap.add_argument('--url', default='http://127.0.0.1:43127/api/agent/v1')
    ap.add_argument('--key', default=os.environ.get('DEROUTE_KEY'))
    ap.add_argument('--agent', default='ZCode')
    ap.add_argument('--task', default='1')
    args = ap.parse_args()

    scan = json.load(open(args.scan, encoding='utf-8'))
    ox, oy = scan['origin']
    pitch, phase = scan['grid']['pitch'], scan['grid']['phase']
    segs = sorted(scan['segments'], key=lambda s: (s['track'], s['x0']))
    W = scan.get('size', [None])[0]

    import cv2
    g = cv2.imread(args.image, cv2.IMREAD_GRAYSCALE).astype(float)
    crop = g[oy:oy + scan['size'][1], ox:ox + scan['size'][0]]

    def lx(x):
        return round((ox + x) / args.lambda_px, 5)

    def ly(track):
        return round((oy + phase + track * pitch) / args.lambda_px, 5)

    # --- dogleg jogs: adjacent tracks, small gap, small overlap; both directions
    jogs = []
    jog_ends = set()
    for i, a in enumerate(segs):
        for b in segs[i + 1:]:
            if abs(b['track'] - a['track']) != 1:
                continue
            lo, hi = (a, b) if a['x1'] <= b['x1'] else (b, a)
            gap = hi['x0'] - lo['x1']
            ov = min(a['x1'], b['x1']) - max(a['x0'], b['x0'])
            if not (-args.jog_gap <= gap <= args.jog_gap and ov <= args.jog_gap):
                continue
            jx = (lo['x1'] + hi['x0']) / 2.0
            pair = tuple(sorted((lo['track'], hi['track'])))
            if any(abs(gx - jx) < 3 and tuple(sorted((gf, gt))) == pair
                   for gx, gf, gt in jogs):
                continue
            jogs.append((jx, lo['track'], hi['track']))
            jog_ends.add((id(lo), 'R'))
            jog_ends.add((id(hi), 'L'))

    # --- vias: mid-wire blobs + dark end caps
    vias = [(float(v['x']), v['track']) for v in scan['via_candidates']]
    for s in segs:
        yc = int(round(phase + s['track'] * pitch)) - 1
        ends = [('L', s['x0'], slice(yc - 1, yc + 4), slice(max(0, s['x0'] - 3), s['x0']), -1),
                ('R', s['x1'], slice(yc - 1, yc + 4), slice(s['x1'] + 1, s['x1'] + 4), 1)]
        for side, cx, rws, cls, off in ends:
            if cx <= 1 or (W is not None and cx >= W - 1):
                continue
            if (id(s), side) in jog_ends:
                continue
            if crop[rws, cls].mean() >= args.cap_dark:
                continue
            vias.append((float(cx) + off, s['track']))
    vias.sort(key=lambda v: (v[1], v[0]))
    dedup = []
    for v in vias:
        if any(v[1] == u[1] and abs(v[0] - u[0]) < args.dedup for u in dedup):
            continue
        dedup.append(v)
    vias = dedup

    entities = []
    for s in segs:
        entities.append({'type': 'WireInterconnect',
                         'lambdaX': lx(s['x0']), 'lambdaY': ly(s['track']),
                         'lambdaEndX': lx(s['x1']), 'lambdaEndY': ly(s['track'])})
    for jx, tf, tt in jogs:
        entities.append({'type': 'WireInterconnect',
                         'lambdaX': lx(jx), 'lambdaY': round((oy + phase + tf * pitch) / args.lambda_px, 5),
                         'lambdaEndX': lx(jx), 'lambdaEndY': round((oy + phase + tt * pitch) / args.lambda_px, 5)})
    for vx, vt in vias:
        entities.append({'type': 'ViasConnect',
                         'lambdaX': lx(vx), 'lambdaY': ly(vt),
                         'lambdaWidth': 1, 'lambdaHeight': 1})

    print('segments %d, jogs %d, vias %d (mid %d, cap %d) -> %d entities'
          % (len(segs), len(jogs), len(vias),
             len(scan['via_candidates']), len(vias) - len(scan['via_candidates']),
             len(entities)))
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(entities, f, indent=1)
        print('written %s' % args.out)

    if args.post:
        if not args.key:
            sys.exit('--post requires --key or $DEROUTE_KEY')
        hdr = {'Authorization': 'Bearer ' + args.key,
               'Content-Type': 'application/json',
               'X-Agent-Name': args.agent, 'X-Agent-Task': args.task}
        ok = fail = 0
        for k, e in enumerate(entities):
            req = urllib.request.Request(args.url + '/entities',
                                         data=json.dumps(e, ensure_ascii=False).encode('utf-8'),
                                         headers=hdr, method='POST')
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    ok += 1 if r.status in (200, 201) else 0
                    if r.status not in (200, 201):
                        fail += 1
                        print('HTTP %s %s' % (r.status, e))
            except Exception as ex:
                fail += 1
                print('ERR %s %s' % (ex, e))
            if (k + 1) % 50 == 0:
                print('posted %d/%d' % (k + 1, len(entities)))
        print('posted ok=%d fail=%d' % (ok, fail))


if __name__ == '__main__':
    main()
