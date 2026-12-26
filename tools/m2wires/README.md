# m2 wires -> Deroute: validated workflow (Deroute task #1, 2026-12-26)

How wires and vias were extracted from `netlist/m2_Fused.jpg` and pushed into the
Deroute app (canvas markup). Result was usable but not perfect - known gaps are
listed at the end. Scripts: `deroute_scan.py` (two-level wire scan),
`deroute_entities.py` (entities builder + API poster). Session artifacts live in
`temp/deroute_task1/` (gitignored): `final.json`, `entities.json`,
`entities_preview.png`, zoom QC tiles.

## Dataset constants (m2_Fused)

| constant | value |
|---|---|
| canvas | 22814 x 22860 px, `netlist/m2_Fused.jpg` |
| lambda | 6 px per lambda (all Deroute entity coords are lambda) |
| m2 track pitch | 5.712 px, global constant |
| phase | **fit per region**, never reuse globally (fused mosaic drifts; task #1 crop fitted phase = 5.554) |
| task #1 crop origin | px (6645, 18536), size 680x655, = lambda rect x=1107.57 y=3089.31 w=113.33 h=109.17 |

Track j center y in crop px = `phase + j * 5.712`; lambda Y = `(origin_y + that) / 6`.

## Recipe

1. Task area lambda -> px: multiply by 6.
2. Fit phase on the crop: `python -I tools/m2wires/deroute_scan.py --input netlist/m2_Fused.jpg --crop X,Y,W,H --fit-phase --prefix ...`
3. Scan with the two-level rule (defaults are the validated ones), eyeball the
   `.png` preview plus 3-4x zoom tiles of: user-example areas, dense buses,
   dogleg joints, region edges.
4. Build entities and dry-run: `python -I tools/m2wires/deroute_entities.py --scan ... --image netlist/m2_Fused.jpg --out entities.json`
5. POST: same command with `--post --key $DEROUTE_KEY --agent ZCode --task <id>`.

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

## Via conventions (from the user's 8 example vias)

* A via can only sit ON an m2 wire (user's explicit rule).
* Free wire ends carry a via. In this design style an m2 wire ends either with a
  via-down or at a dogleg turn - nothing else was observed. All 6 non-jog,
  non-boundary example ends had vias (e1/e2/e4/e8/e11/e12).
* Mid-wire vias exist (e9 at x=476 on e7, e10 at x=237 on e5) - dark pads break
  the interior; the scanner records them as candidates.
* Cap-via placement: run presence starts ~2 px after the physical rounded cap,
  so put the cap via ~1 px OUTSIDE the run edge (`x0-1` / `x1+1`).
* Exclusions: jog-connected ends (the metal turns, no pad), region-boundary ends
  (wire continues outside the crop), bright ends (T-join into a rail/wire fails
  the darkness check, `--cap-dark 155`).
* Dedup: mid and cap candidates within 7 px on the same track -> keep one.
* **Open ambiguity:** regular ~20 px-spaced dark marks on wires (e.g. track 35,
  x 165..370, ~11 marks) may be real via pads OR m1 verticals showing through
  the thin metal. Valley-darkness discriminator (dark line in inter-wire gaps?)
  was inconclusive: measured -20..-23 below-track vs +4 control. Task #1 marked
  them as vias per the user's rule. If the user rejects them, filter mid-wire
  candidates by spacing regularity.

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
~1-2 px. Area quality: dense per-track bus in the middle third (all tracks
covered), power band clean, dense packed staircase bottom-left recovered by the
loose rule.

## Known imperfections

* Up-jogs missed in the delivered markup (see bug above) - fixed in
  `deroute_entities.py` but the completed task keeps 6 jogs.
* Regular dark marks on wires were all marked as vias (ambiguity above) - count
  may be high if some are m1 show-through.
* Loose rule (contrast >= 18) may admit marginal segments in noisier regions;
  task #1 crop did not show flooding, but re-check `.png` preview per region.
* End-cap vias assume "every free dark end is a via" - true for all examples,
  but wires ending under a via array or at a pad frame were not exercised.
