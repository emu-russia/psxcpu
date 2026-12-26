# m2 wires -> Deroute: validated workflow (Deroute tasks #1-#2, 2026-12-26)

How wires and vias are extracted from `netlist/m2_Fused.jpg` and turned into
Deroute canvas markup. Task #1 = one 680x655 area (API entities); task #2 =
whole chip (XML canvas file). Not perfect - known gaps at the end.
Scripts: `deroute_scan.py` (two-level wire scan + island phase),
`deroute_run_map.py` (whole-map driver, tile phase tiers),
`deroute_entities.py` (scan JSON -> entities, v2 tip/via conventions),
`deroute_xml.py` (entities -> Deroute canvas .xmlz with part Layers).
Session artifacts live in `temp/deroute_task1/` and `temp/m2_full/` (gitignored).

## Dataset constants (m2_Fused)

| constant | value |
|---|---|
| canvas | 22814 x 22860 px, `netlist/m2_Fused.jpg` |
| lambda | 6 px per lambda (all Deroute entity coords are lambda) |
| m2 track pitch | 5.712 px, global constant |
| phase | **fit per ~680x750 tile**, never per strip/global (see below) |
| task #1 crop origin | px (6645, 18536), size 680x655, = lambda rect x=1107.57 y=3089.31 w=113.33 h=109.17 |
| chip part cross | x = 14307 px, y = 11440 px (see "Chip parts" below) |

Track center y = tile phase + j * 5.712 (tile-local); lambda = image px / 6.

## Recipe

Small area:
1. Task area lambda -> px: multiply by 6.
2. Scan: `python -I tools/m2wires/deroute_scan.py --input netlist/m2_Fused.jpg --crop X,Y,W,H --fit-phase --prefix out/result`
   (two-level rule + island phase; eyeball `result.png` plus 3-4x zoom tiles of
   example areas, dense buses, dogleg joints, region edges).
3. Entities: `python -I tools/m2wires/deroute_entities.py --scan out/result.json --image netlist/m2_Fused.jpg --out entities.json`

Whole chip:
1. `python -I tools/m2wires/deroute_run_map.py --input netlist/m2_Fused.jpg --outdir temp/m2_full --tag full`
   (tile phase tiers; QC the per-strip `strip_full_*.png` previews).
2. `python -I tools/m2wires/deroute_entities.py --scan temp/m2_full/full_full.json --image netlist/m2_Fused.jpg --out entities_full.json`
3. `python -I tools/m2wires/deroute_xml.py --entities entities_full.json --out m2_wires_full.xmlz`
   -> File -> Open in Deroute. Skip already-marked rects with
   `--exclude-file rects.json` (full-map x,y,w,h list).

## Why stock m2_wires.py thresholds fail (measured on task #1 crop)

Stock rule: interior(3-row mean) >= 170 AND min(interior - edgeTop, interior - edgeBottom) >= 45.

* **Interior 160..169 wires are real.** Thin wires have only ~2 bright rows; JPEG
  softening drags the 3-row mean under 170. The user's own example wires e3
  (track 29) and e7 (track 33) were missed at stock thresholds. `--int-min 150`
  recovers them.
* **One-sided contrast kills packed wires.** Two wires on adjacent tracks nearly
  touching leave a shared valley of 128..150; JPEG smear makes one edge band
  ~135..150, so min-contrast drops to 15..30. Real wire e7 (track 33, x 411..554)
  fails at `--c-th 45` AND at 35 (its min contrast is 15..27 per column).
  Lowering c-th to 35 globally also added suspicious full-width rows (tracks
  23/24/25/37/62) - not the fix.
* **Working rule = union of two levels** (`deroute_scan.py`):
  `strict: interior>=170 & min-contrast>=45` OR `loose: interior>=158 & min-contrast>=18`.
  Rejections that keep this safe: gap interiors are ~100..130 (< 158), and wide
  bright band (power bus) boundaries have a bright side (contrast <= 0 on that
  side). Power/yellow areas stayed clean in task #1.
* **Via blobs need their own threshold.** `m2_wires.find_vias` uses global
  `INT_MIN=170` - a recovered dim wire (interior ~160..170 constant) is flagged
  as one giant via. `deroute_scan.py --via-int 150` (well under wire interior,
  well above pad darkness) fixed this: 52 -> 86 sane candidates in task #1.

## Via conventions (v2, fixed after user review of task #1 markup)

* A via can only sit ON an m2 wire (user's explicit rule).
* **Wires span the METAL TIPS and vias sit AT THE TIPS.** Presence runs stop at
  the dark rounded cap, so a run 239..301 is physically 235.5..304.5
  (cap ~3 px each side). v1 emitted the run as-is and hung the cap via 1 px
  BEYOND the end -> user: "wires are cut off before the vias". v2
  (deroute_entities.py): wire endpoints = run edges extended by --ext 3 px,
  cap via at the tip (= the wire endpoint). User example: e3 wire 410.5..476.5,
  vias at 410.8/476.5.
* Free wire ends carry a via: an m2 wire ends with a via-down, a dogleg turn
  (extend to the jog x, no via) or a bright T-join/rail merge (extend --ext,
  no via; tip-region mean >= --cap-dark 160). Boundary ends (wire continues
  off the region/image) - no via, no extension beyond the image.
* Mid-wire vias exist (e9 at x=476 on e7, e10 at x=237 on e5) - dark pads break
  the interior; the scanner records them as candidates.
* Dedup: mid and cap candidates within 7 px on the same track -> keep one.
* **Open ambiguity:** regular ~20 px-spaced dark marks on wires may be real via
  pads OR m1 verticals showing through the thin metal. Valley-darkness
  discriminator was inconclusive (-20..-23 vs +4 control). Marked as vias per
  the user's rule. If rejected, filter mid-wire candidates by spacing regularity.

## Dogleg conventions

* One entity per straight segment; a jog is a separate vertical WireInterconnect
  of ~1 pitch (~6.2 px) connecting seg1 end -> seg2 start (example e6).
* Jog pairing (deroute_entities.py): adjacent tracks, x-gap in [-6, +6], overlap
  <= 6; dedup by (rounded jog x, track pair). Each adjacent pair is paired
  independently - a staircase (43 stub between two jogs) is legitimate.
* `m2_wires.group_wires` can cascade-merge chains of near-touching segments into
  one bogus "wire" (union-find transitiveness); harmless if you emit per-segment
  entities like deroute_entities.py does.
* **Bug found post-task:** the first session build paired only upper-end ->
  lower-start (down-jogs) and silently missed up-jogs (lower track ends -> upper
  track starts), e.g. seg(track 18, 115..228) -> seg(track 17, 232..269).
  `deroute_entities.py` pairs both directions; task #1 was completed with 6
  jogs, the true count is slightly higher.

## Whole-chip runs (task #2): tile phase tiers

`deroute_run_map.py` scans the map in 680x750 tiles. Phase per tile comes in
tiers - this is the hard-won part, do not simplify it back:

1. **Island phase** (`deroute_scan.island_phase`, bright>=155, island len 2..5):
   binarize rows, take bright-interior islands (packed-wire gaps stay dark!),
   circular mean of island centers = phase mod pitch with CORRECT parity, plus
   coherence r. r >= 0.30 -> trust it.
2. **Skip**: r < 0.20 -> the tile has no coherent 5.712 px grid: megacell dot
   grids, custom blocks on their own 12-15 px pitch, pad ring. Marking them on
   the m2 grid = junk segments + via floods (62k junk vias in the right custom
   block before this rule).
3. **Brightness vote** (0.20 <= r < 0.30, heavily packed/dim areas): fit_phase
   candidates {ph, ph+pitch/2}, take the mean gray of the 3-row band along each
   candidate track lattice; true parity centers tracks on bright interiors and
   wins by 30-45 gray (166 vs 120 measured). Ties (< 6) -> take the candidate
   nearest to the left/above tile's global lattice phase.

Why not simpler:
* per-STRIP fit (m2_run_map style, 22814 px wide) is a parity coin flip:
  flat yellow zones fire the detector at BOTH parities (detection-count ratios
  measured 1.00..1.14) -> half-pitch misfit -> tracks land between wires (dense
  buses lost, flat zones flooded).
* fit_phase alone is parity-ambiguous by construction: dark-run pairing collects
  packed-wire gaps as well as interiors (both look like "bright island between
  two dark runs").
* dot-grid textures produce ~5 px presence runs that GAP_BRIDGE=14 glues into
  full-width segments; solid_runs (>=60% unbridged presence) kills them.

## Chip parts 00..03 and the part cross

The user's own canvas file `netlist/m2.xmlz` contains a Layer "Vias Part 02"
with 10923 children (10172 ViasConnect + 751 WireInterconnect - their method
marks vias first, wires are auto-joined later by a Deroute script). Every child
satisfies x < 14307 px (sharp cut, 2384.5 lambda); y distribution = bottom half
(active area y ~1500..21500, dense below the y=11400 rail pair). Combined with
`cells/active_sequenced/active_map.png` (2x2 part layout) the part cross is:

| part | label | region |
|---|---|---|
| 00 | MDEC, BUS | x < 14307, y < 11440 |
| 01 | CPU Core | x >= 14307, y < 11440 |
| 02 | GTE | x < 14307, y >= 11440 |
| 03 | SIO | x >= 14307, y >= 11440 |

The vertical line x=14307 is NOT structural (no seam in the die there) - it is
the user's work split; keep it for layer consistency. y=11440 is the rail pair
11380..11500 (two thick yellow rails with a thin wire bundle between).

## Bulk delivery: XML canvas file, not POST

Opening a large canvas file in Deroute also needed app-side fixes (original
sources hang for minutes on a 200k-entity file; diagnosed with an instrumented
build, repro via the new command line):

* `FormMain.PopulateTree` was O(n^2): per entity it linear-scans
  `expandedList.Any(...)` and rebuilds ALL TreeNodes, then `rootNode.Expand()`
  materializes them -> 1.2-1.5 s PER CALL even for 6k entities, minutes for
  200k. Fixed: HashSet lookup + do not descend into containers with >2000
  children (node shows the count instead).
* `EntityBox.RemoveEntity` fired `OnEntityCountChanged` per deleted entity;
  `DeleteGarbage`/`RemoveSmallWires` delete ~1500 short wires one-by-one on
  every load -> ~1500 full tree rebuilds. Fixed: batch suppression flag, one
  event per batch.
* The tilemap image load also fires the event repeatedly; with the fix the
  event handler skips the rebuild when the entity count is unchanged.

Measured on Part 02 (200853 entities): total load pipeline 1.8 s
(deserialize 1.27 s, garbage silent, one PopulateTree 92 ms), UI responsive.


Agent API throughput measured ~17/s (4 parallel threads; 8/16 threads are
SLOWER - the server saturates). A whole-chip markup is ~400k entities = hours
of POSTs, and an app reboot wipes the canvas and restarts entity ids (the task
#1 markup was lost this way). Deroute's native file format is trivial: a ZIP
containing `m2.xml` = `ArrayOfEntity` of `Entity` elements with `Children`
hierarchies (mirror `netlist/m2.xmlz`). `deroute_xml.py` packs the entities
into 4 Layer trees (parts 00..03) -> open via File -> Open. ~400k entities is
heavy for the app UI - trim if needed (drop mid-wire vias etc.).

## Deroute API pitfalls

* Map: `GET /tasks?status=pending`, `POST /tasks/claim {"agent":...}`,
  `GET /tasks/{id}`, `POST /tasks/{id}/log|complete|fail|release`,
  `GET/POST /entities`, `PATCH/DELETE /entities/{id}`, `POST /selection`,
  `GET /canvas/image?taskId=..&maxSize=1600`, `GET /context`,
  `GET /journal?taskId=..&after=..&limit=..`. Full index: `GET <url>/`.
* Mutations need headers `X-Agent-Name` and `X-Agent-Task`.
* **Never send Cyrillic through git-bash `curl -d`:** the console re-encodes to
  cp1251, the server stores replacement chars (U+FFFD) permanently. A completed
  task's result is immutable - `fail` returns 409 ("Only an in_progress task can
  be failed"), no PATCH. Post JSON from Python (`urllib`,
  `json.dumps(..., ensure_ascii=False).encode('utf-8')`) and append a clean
  `/log` entry as compensation.
* **App reboot wipes the canvas:** task reverts to `pending`, ALL entities are
  lost, entity ids restart at `e1`. Re-claim and re-run the pipeline; keep
  local JSONs (`final.json`, `entities.json`) so nothing is re-derived.
* Entity schemas used: wire `{type, lambdaX, lambdaY, lambdaEndX, lambdaEndY}`,
  via `{type: ViasConnect, lambdaX, lambdaY, lambdaWidth: 1, lambdaHeight: 1}`.
  284 sequential POSTs are fine (~all succeed).

## Task #1 numbers

284 entities = 114 WireInterconnect (108 segments + 6 jogs) + 170 ViasConnect
(83 mid-wire + 87 cap). User's 4 example wires / 8 vias reproduced within
~1-2 px. v2 conventions (tips + cap vias at tips) came AFTER this markup - the
live canvas was cleared by the user; the v2 pipeline lives in
deroute_entities.py and is what task #2 shipped with.

## Task #2 numbers (whole chip)

Full scan (`temp/m2_full/full_full.json`): 171264 segments, 189398 mid vias,
~44% of tiles marked (island), rest skipped as non-grid. Entities (v2):
wires + jogs + mid/cap vias -> `entities_full.json` -> canvas file
`m2_wires_full.xmlz` with 4 part Layers (cross x=14307/y=11440).
QC: pad ring clean, dot grids clean, right custom block skipped, dense packed
areas (bottom bus, staircase areas) recovered by tier-2 brightness vote.

## Known imperfections

* Up-jogs were missed in the delivered task-1 markup (fixed in
  deroute_entities.py v2).
* Regular dark marks on wires were all marked as vias (ambiguity above) - count
  may be high if some are m1 show-through.
* Loose rule (contrast >= 18) may admit marginal segments in noisier regions;
  check the strip `.png` previews (`temp/m2_full/strip_full_*.png`) per region.
* End-cap vias assume "every free dark end is a via" - true for all examples,
  but wires ending under a via array or at a pad frame were not exercised.
* Right/lower custom block (x>16300, 13000<y<20500) has its own 12-15 px
  routing - deliberately NOT marked on the m2 grid (r-skip). Same for other
  low-coherence custom areas and the pad ring.
* Tier-2 tiles (0.20<=r<0.30) rely on the brightness vote; flat-heavy tiles
  tie and take the neighbor's parity - misalignment possible in long flat
  stretches (rare, only where real wires are absent).
