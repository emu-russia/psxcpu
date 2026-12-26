---
name: m2-wires
description: Extract and vectorize horizontal m2 metal wires from PSX CPU die photos (netlist/m2_Fused.jpg and crops of it). Use whenever the user wants to recognize/extract m2 wires, doglegs, vias, or convert die-photo metal layers into vector format (JSON/SVG), preview extractions, fit the track grid (pitch/phase), or run wire extraction on strips of the big fused map.
---

# m2 wire extraction (PSX CPU netlist)

Tools live in `tools/m2wires/` (Python 3, numpy + OpenCV, no other deps):

- `tools/m2wires/m2_wires.py` — single-region extraction CLI
- `tools/m2wires/m2_run_map.py` — strip-by-strip driver for the big map
- `tools/m2wires/deroute_scan.py` — two-level presence rule (packed/dim wires)
  + `island_phase`: parity-correct track phase from bright-interior islands
  + coherence r (detects tiles with no 5.712 px grid)
- `tools/m2wires/deroute_run_map.py` — whole-map driver: 680x750 tiles,
  island phase r>=0.3 / brightness-vote parity 0.2..0.3 / skip r<0.2
- `tools/m2wires/deroute_entities.py` — scan JSON -> Deroute entities
  (wire tips, dogleg jogs both directions, cap vias at tips)
- `tools/m2wires/deroute_xml.py` — entities -> Deroute canvas .xmlz with 4
  chip-part Layers (bulk alternative to POST /entities)
- `tools/m2wires/README.md` — full tasks #1-#2 writeup: measured threshold
  failures, phase tiers, via/jog conventions, chip part cross (x=14307,
  y=11440), API pitfalls (encoding, canvas reboot, 17 POST/s ceiling)

## Physical model (validated on this dataset)

- m2 wires are horizontal "stadiums": bright interior (~200–220 gray) between two
  dark edges (~80–130 gray), about one track pitch wide, rounded end caps.
- Wires lie on a horizontal track grid: `y(track j) = phase + j * pitch`.
  For the m2_Fused dataset: **pitch = 5.712 px** (pitch is a global constant).
- Dense regions pack wires on adjacent tracks; a "dogleg" joins tracks j and j±1
  at the wire ends. Half-track jogs do not exist.
- `netlist/m2_Fused.jpg` is a fused mosaic: local vertical drift exceeds ±1 track
  half-pitch between regions, so **fit the phase per region/strip**, never reuse
  one global phase for the whole map.
- Regular dark blobs on a wire are via pads (m2→m1). They break the interior
  brightness but not the edges; the tool bridges such gaps and records them as
  `via_candidates`.

## Detection principle

Per track and column, over sub-pixel shifts −1.5..+1.5 px (absorbs mosaic drift):
a wire is present where the interior band (rows center−1..+1) is bright
(`--int-min`, default 170) AND contrasts with both edge bands (rows center−4..−2
and +2..+4) by at least `--c-th` gray levels (default 45). The contrast test is
what rejects "phantom" tracks between two packed wires — their edge bands are
dark but their interior is dark too. Segments shorter than `--min-len` (20) are
dropped; gaps up to `--gap-bridge` (14 px, via-sized) are bridged; near-touching
segments on adjacent tracks (overlap ≤ `JOG_MAX` 16 px, ends sticking out both
sides) are grouped into one dogleg wire.

## Workflow

### 1. Fit the track pitch (once per dataset / per photo)

Use a clean representative crop (dense logic area, like `temp/m2wires/crop_orig.png`):

```
python -I tools/m2wires/m2_wires.py --input <crop>.png --prefix <out>/fit --fit-grid
```

Prints `pitch=... phase=...`. Expect pitch ≈ 5.71 ± 0.01 for m2_Fused. If it
returns something far off (e.g. 6.1), the crop has packed-edge regions confusing
the pairing fit — pick another crop. The pairing fit also gives a reliable phase
for that crop.

### 2. Single region / user-provided crop

```
python -I tools/m2wires/m2_wires.py --input crop.png --prefix out/result \
    --pitch 5.712 --phase <phase>        # or --fit-phase to fit phase only
```

Optional: `--crop x,y,w,h` to cut a region out of a big image in one step,
`--y0/--y1` are not supported here (use the map driver).

### 3. Big map (netlist/m2_Fused.jpg, 22814x22860)

Always run through the strip driver with per-strip phase refit:

```
python -I tools/m2wires/m2_run_map.py --input netlist/m2_Fused.jpg \
    --outdir temp/m2wires_out --strip-h 1500 --refit-phase
```

- Decodes the JPEG once (~2 GB RAM), writes `strip_<y>.json/.svg/.png/_shift.png`
  per 1500-px strip, ~4 s per strip including decode.
- `--y0/--y1` to process a sub-range; `--no-previews` for JSON-only speed.
- Strip track ranges partition the height (no duplicates across strips).

## Outputs

- `.json` — `{"grid": {pitch, phase}, "origin": [x,y] (map mode),
  "excluded_regions": [...], "wires": [{"id", "segments": [{"track": j, "x0": a,
  "x1": b}, ...]}], "via_candidates": [{"track", "x"}]}`. Absolute wire center y
  in region coords = `phase + track*pitch`. Map mode stores exclude rects
  (full-map coords) under `excluded_regions_map`.
- `.svg` — vector preview: one thin polyline per wire (stroke-width 4, blue), via
  candidates as black circles. Valid SVG 1.1, opens in a browser.
- `.png` — reconstruction over dimmed source. Wires are drawn as **thin blue
  outlines** (height `--wire-w` 4 px < pitch) so adjacent packed tracks stay
  visually separated and the photo under/inside each wire remains visible for
  checking. Raster preview for the chat.
- `_shift.png` — QC map of the winning sub-pixel shift; color steps = mosaic
  seams. If a band shows saturated shifts, drift exceeded ±1.5 px there → use
  smaller strips.

Show the user the `.png` preview and the wire/via counts from stdout. To visually
verify alignment, draw segment rectangles from the JSON over the source crop in
blue and eyeball a few zoomed tiles.

## Excluding regions

To suppress wire search in rectangular areas (pads, via arrays, cells, known-bad
zones), pass one or more `--exclude x,y,w,h` (region-local coords) or
`--exclude-file rects.json`, where `rects.json` is a list of `[x,y,w,h]` or
`{"x":..,"y":..,"w":..,"h":..}` entries (optionally under an `"exclude"` key):

```json
[[0, 0, 22814, 120], [500, 9000, 300, 200]]
```

Tracks whose center falls in a rect's y-range lose that x-range, so wires are cut
at the rect boundary (stubs outside the rect survive if long enough). Via
candidates inside are suppressed with their segments. The driver
(`m2_run_map.py`) takes the same options but interprets rects in **full-map
coordinates** and converts them per strip; they are stored in each strip JSON as
`excluded_regions_map`.

## Tuning

| Symptom | Fix |
|---|---|
| Faint/dim wires missed | lower `--c-th` to 35–40 (watch pad/via-array false positives) |
| Thin wires with interior 160–169 missed (JPEG softening: only ~2 bright rows, 3-row mean dips under `--int-min`) | lower `--int-min` to 150 (task #1: user's own example wires were missed at 170) |
| Real wires packed against a neighbour missed (shared valley 128–150 → one-sided contrast 15–30); lowering `--c-th` to 35 does NOT fix and adds phantom full-width rows | use `deroute_scan.py`: strict rule (int≥170, c≥45) OR loose rule (int≥158, c≥18); gap interiors ~100–130 and bright-band edges still rejected |
| Vias overcounted on dim wires (interior < `INT_MIN` 170 flagged as one giant blob) | `deroute_scan.py --via-int 150` (via threshold must sit under wire interior, over pad darkness) |
| False positives on via arrays / pads (dotted texture) | raise `--c-th` to 45–50 |
| Wires broken every ~40 px | raise `--gap-bridge` (wires crossing many vias) |
| Dogleg not merged (two segments, adjacent tracks, same end x) | it is a jog with a gap > `GAP_JOINT` (4 px); raise JOG_MAX/GAP_JOINT in code |
| Wrong track parity (wires detected between tracks) | refit phase (`--fit-phase`), it resolves parity by detection score |
| Wires lost in one band of a strip | mosaic drift > 1.5 px; reduce `--strip-h` |

## Caveats

- The detector is horizontal-only by design (m2 in this dataset is a horizontal
  layer). Vertical m1 in standard-cell areas produces almost no false positives
  at `--c-th 45`; dotted via arrays and pad frames can — keep `--c-th ≥ 45`.
- Regular ~20 px-spaced dark marks ON wires can be via pads OR m1 verticals
  showing through the thin metal; the valley-darkness discriminator was
  inconclusive (task #1). Default to marking them as vias — vias can only sit on
  m2 wires — but flag the ambiguity to the user.
- `--fit-grid` (pairing-based) is accurate for pitch but can fail on strips with
  fully packed wires; pitch is constant per photo — fit it once, then only use
  `--fit-phase` / `--refit-phase`.
- Python must run with `-I` (isolated) when invoked from data directories.
- For Deroute-app markup tasks (entities, vias-on-wires, dogleg jogs, API
  pitfalls like cp1251 mojibake and canvas wipe on reboot) follow
  `tools/m2wires/README.md` — it documents the validated task #1 workflow.
