# Lumber Cut Optimizer

Takes **stock lumber** and either **window openings** (exterior or interior storms) or a handwritten **cut list**, then generates a list of cuts to make on each board.

The shop workflow is **rip to width, then cross-cut to length**. Grain stays along the board; pieces are not rotated. All stock and cuts are **1" thick** (thickness is not an input). Kerf defaults to **1/8"** and is consumed on every extra rip and cross-cut.

The shop-facing deliverable is a **PDF**: instructions, board-face diagrams, windows completed, unused stock, and (when openings were used) a per-window cut table.

[docs/sample/storm_window.pdf](docs/sample/storm_window.pdf) is a frozen copy of that report. The figures below are crops from it; they do not update when you run `optimize` unless you regenerate them on purpose:

```bash
uv run --with pymupdf python scripts/refresh_sample.py
```

![Summary and cuts-by-window tables from the shop PDF](docs/sample/cuts-by-window.png)

![Board-a face diagram and through-cut sequence](docs/sample/board-a.png)

## Install

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11+. From the repo root:

```bash
uv sync
```

That creates `.venv`, installs the package in editable mode, and installs the `dev` group (pytest).

## Usage

```bash
uv run lumber optimize examples/storm_window.yaml
uv run lumber optimize examples/interior_storm.yaml --format pdf -o interior_storm.pdf
uv run lumber optimize examples/storm_window.yaml --format json
uv run lumber optimize examples/storm_window.yaml --format pdf -o storm_window.pdf
uv run lumber optimize examples/storm_window.yaml --format markdown -o storm_window.md
# Those files are local output (gitignored). The README figures live in docs/sample/.
uv run lumber optimize examples/storm_window.yaml --kerf 1/8 -o plan.txt
uv run python -m lumber optimize examples/storm_window.yaml
```

- **PDF** is the shop report (instructions + diagrams + per-window tables). `-o` is required.
- **Markdown** also writes one sibling `.svg` per used board.
- If `-o` is set and `--format` is omitted, the format is inferred from the suffix (`.pdf`, `.md`, `.json`, `.txt`).

Exit code is `0` when every piece is placed, `1` when stock is insufficient (unplaced pieces are listed as `INSUFFICIENT STOCK`).

## Problem file

YAML or JSON. Dimensions are fractional inches (`4 3/4`, `1 11/16`, `1/8`). List either `windows` or `cuts`, not both.

### Windows (usual for storm frames)

Openings expand into stiles and rails. Stiles run full height; rails sit between the stiles. Default expansion is **1/4"** under the opening on both axes:

```
stile_length = height − expansion
rail_length  = width − expansion − 2 × stile_width
```

```yaml
kerf: "1/8"
expansion: "1/4"

parts:
  stile: { width: "2 1/8" }
  top_rail: { width: "2 1/8" }
  meeting_rail: { width: "1 1/4" }
  bottom_rail: { width: "3 1/2" }

stock:
  - id: board-a
    width: "7 3/8"
    length: "144"      # 12'
    quantity: 1

windows:
  - id: dining-west
    height: "62 1/2"
    width: "20 7/8"
    meeting: "31 1/2"  # glazing later; not used for lumber lengths
```

### Interior storms

`type: interior-storm` uses the same `parts` fields. Stile, top rail, bottom rail, and the middle rail (`meeting_rail`) are whatever that file says. Omit `meeting_rail` for no middle rail. Openings that differ by 1/8" keep the widths from the file (no glass-class bump). Rails are still shortened by the two stile widths.

Interior storms have no rabbet and no glass. The frame is covered with **3 mil plastic film** held by double-sided tape. **1/2" wide × 1/4" thick** foam weatherstripping goes on the outer edge and compresses to about **1/8"**, so the frame is **1/4"** under the rough opening in both height and width (the `expansion` value).

```yaml
type: interior-storm
kerf: "1/8"
expansion: "1/4"

parts:
  stile: { width: "1 1/2" }
  top_rail: { width: "1 1/2" }
  bottom_rail: { width: "1 1/2" }
  # meeting_rail: { width: "1 1/2" }  # add for a middle rail

windows:
  - id: mbr-west
    height: "52 1/4"
    width: "35 1/8"
```

### Handwritten cuts

```yaml
kerf: "1/8"

stock:
  - id: board-a
    width: "4 3/4"
    length: "97 1/2"
    quantity: 1

cuts:
  - name: Stiles
    length: "62 1/4"
    width: "1 11/16"
    quantity: 4
```

## Examples

**Live job:** `examples/storm_window.yaml` (same data in `.json`) — seven openings (dining west/middle/east/side + living west/middle/east) and eight boards (12', 10', and 8'). Base stile/top-rail width is **2 1/8"**; living 21" / 42" stiles are **2 3/16"** so rails match dining (1/8" glass class). That derives **35 pieces**; all place; **7 of 7** windows complete; waste about **34%** on used boards. Used: board-a through board-e. Unused leftover: board-f, board-g, board-h.

**Shortage fixture:** `examples/storm_window.craftsmanblog.yaml` — three 8' boards and a handwritten 15-piece list. **14 of 15** place; the 38 1/4" top rail is unplaced. Tests for gang-rip, whole-board cross-cut-first, and `INSUFFICIENT STOCK` use this file.

**Interior storms:** `examples/interior_storm.yaml` — six bedroom openings, every member **1 1/2"**, no meeting rail, no glass. The frame is **1/4"** under the opening for foam weatherstripping, and the PDF calls out 3 mil film and double-sided tape. That derives **24 pieces**; all place on poplar boards PA, PB, and PC. PD, PE, and PF are leftover.

**Master bathroom:** `examples/master_bathroom.yaml` — one exterior opening, 32" × 20", no meeting rail, one glass lite. Of the three boards in the file, the plan uses board-g, the one with the least waste.

## How it works

1. Load the problem; if `windows` are listed, derive the cut list from `parts` (stile, top rail, bottom rail, and meeting rail when that entry is present). On an exterior storm, openings that differ by 1/8" share rail length: the larger opening gets 1/16" extra on each stile (or on top and bottom rails for height). An interior storm keeps the widths written in the file.
2. Pack by stock **length** (longest boards first). Strips of one width are packed along the blank, then assigned widest-first with the tightest remaining width (kerf between rips and cross-cuts). On a through-cut blank, pieces of different widths can sit end to end, and unused extra stations are dropped, so the rest of the board stays one full-width offcut.
3. On **12' and 10'** boards, through-cut 62 1/4" station blanks so rips are not full length (12': two stations + 19 1/4" leftover; 10': one station + 57 5/8" leftover). Small parts go in that leftover. **8'** stock stays rip-first / cross-cut-first / gang-rip.
4. Write shop instructions for each used board:
   - **Through-cut** when station blanks were packed
   - **Cross-cut first** when every piece on the board is the same length
   - **Gang-rip** when adjacent strips are same-length only
   - Otherwise **rip first**, then cross-cut
5. Report **board feet used** and waste in **bf** on used boards only, which windows are complete, and which stock was leftover. Stock sizes are largest face dimension first, then 1" thick. The PDF also lists each window’s height, width, and meeting-rail position (sill to centerline), used-board dimensions after the window tables, and assembled frames. Exterior frames include the glass lites and a glass-to-order list. Interior frames have no rabbet or glass; the sheet calls out 3 mil film and the foam weatherstripping.

Packing rules, formulas, and rebuild notes are in [`PLAN.md`](PLAN.md).

## Tests

```bash
uv run pytest
```
