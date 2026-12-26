#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deroute_xml.py - pack Deroute entities JSON into a canvas file the app opens.

Bulk alternative to POST /entities: the Agent API accepts one entity per
request (~17/s measured), so a whole-chip markup (~300k entities) would take
hours and dies on an app reboot. Deroute's native canvas file is a ZIP
(named <any>.xmlz) containing one <m2.xml> with <ArrayOfEntity><Entity>...
hierarchies; the app opens it via File -> Open.

This script wraps entities (deroute_entities.py output) into 4 Layer
entities - the chip parts 00..03 - and writes the zip. Part assignment by
the work-split cross taken from the user's own 'Vias Part 02' canvas file:
x < 14307 px, y < 11440 px = Part 00 (MDEC, BUS); Part 01 (CPU Core) right
top; Part 02 (GTE) left bottom; Part 03 (SIO) right bottom.

Schema (mirrors a real saved canvas):
  ArrayOfEntity -> Entity*
  Entity: Label, LambdaWidth, LambdaHeight, LambdaX, LambdaY, LambdaEndX,
          LambdaEndY, Type, ColorOverride, LabelAlignment, Priority,
          PathPoints, WidthOverride, Children, TraverseBlackList
"""
import argparse
import json
import zipfile
from xml.sax.saxutils import escape

FIELDS = ('Label', 'LambdaWidth', 'LambdaHeight', 'LambdaX', 'LambdaY',
          'LambdaEndX', 'LambdaEndY', 'Type', 'ColorOverride',
          'LabelAlignment', 'Priority', 'PathPoints', 'WidthOverride')


def entity_xml(e, indent='    '):
    t = e.get('type', '')
    x = e.get('lambdaX', 0.0)
    y = e.get('lambdaY', 0.0)
    ex = e.get('lambdaEndX', 0.0)
    ey = e.get('lambdaEndY', 0.0)
    wh_default = 0.0 if t == 'Layer' else 1.0
    w = e.get('lambdaWidth', wh_default)
    h = e.get('lambdaHeight', wh_default)
    color = e.get('colorOverride', 'Black') if t != 'Layer' else ''
    prio = e.get('priority', 3 if t.startswith('Vias') else 2)
    lines = [indent + '<Entity>']
    vals = {
        'Label': escape(e.get('label', '') or ''),
        'LambdaWidth': ('%g' % w),
        'LambdaHeight': ('%g' % h),
        'LambdaX': str(round(x, 5)) if x else '0',
        'LambdaY': str(round(y, 5)) if y else '0',
        'LambdaEndX': str(round(ex, 5)) if ex else '0',
        'LambdaEndY': str(round(ey, 5)) if ey else '0',
        'Type': t,
        'ColorOverride': escape(color or ''),
        'LabelAlignment': 'GlobalSettings',
        'Priority': str(prio),
        'PathPoints': '',
        'WidthOverride': '0',
    }
    for f in FIELDS:
        lines.append(indent + '  <%s>%s</%s>' % (f, vals[f], f))
    children = e.get('children') or []
    if children:
        lines.append(indent + '  <Children>')
        for c in children:
            lines.append(entity_xml(c, indent + '    '))
        lines.append(indent + '  </Children>')
    else:
        lines.append(indent + '  <Children />')
    lines.append(indent + '  <TraverseBlackList />')
    lines.append(indent + '</Entity>')
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description='entities JSON -> Deroute canvas file')
    ap.add_argument('--entities', required=True)
    ap.add_argument('--out', required=True, help='output .xmlz path')
    ap.add_argument('--x-mid', type=float, default=14307.0,
                    help='part split x, image px')
    ap.add_argument('--y-mid', type=float, default=11440.0,
                    help='part split y, image px')
    ap.add_argument('--lambda-px', type=float, default=6.0)
    ap.add_argument('--names', default='Part 00 MDEC BUS,Part 01 CPU Core,Part 02 GTE,Part 03 SIO')
    ap.add_argument('--only', type=int, default=None, choices=[0, 1, 2, 3],
                    help='emit ONLY this part (one Layer), useful to keep file sizes '
                         'loadable - the 4-part file was ~350 MB xml and failed to open')
    args = ap.parse_args()

    ents = json.load(open(args.entities, encoding='utf-8'))
    parts = {i: {'label': n, 'children': []} for i, n in enumerate(args.names.split(','))}
    for e in ents:
        px = e['lambdaX'] * args.lambda_px
        py = e['lambdaY'] * args.lambda_px
        idx = (1 if px >= args.x_mid else 0) + (2 if py >= args.y_mid else 0)
        e.pop('children', None)
        parts[idx]['children'].append(e)

    top = []
    emit = sorted(parts) if args.only is None else [args.only]
    for i in emit:
        top.append({'type': 'Layer', 'label': parts[i]['label'],
                    'lambdaWidth': 0, 'lambdaHeight': 0, 'priority': 0,
                    'children': parts[i]['children']})

    body = ['<?xml version="1.0"?>', '<ArrayOfEntity xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">']
    for e in top:
        body.append(entity_xml(e, '  '))
    body.append('</ArrayOfEntity>')
    xml = '\n'.join(body)
    with open(args.out, 'wb') as z:
        with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('m2.xml', xml)
    for i in emit:
        n = len(parts[i]['children'])
        wv = sum(1 for c in parts[i]['children'] if c['type'] == 'WireInterconnect')
        print('%s: %d entities (%d wires, %d vias)' % (parts[i]['label'], n, wv, n - wv))
    print('written %s (xml %.1f MB)' % (args.out, len(xml) / 1e6))


if __name__ == '__main__':
    main()
