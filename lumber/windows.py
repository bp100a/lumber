"""Derive storm-window cut pieces from opening measurements.

Each opening becomes two stiles plus top and bottom rails. A meeting rail is
included when ``parts.meeting_rail`` is set and the opening does not turn it
off. Stile, rail, and meeting-rail widths come from the file. Interior storms
(``type: interior-storm``) keep those widths as written; exterior storms still
fatten the larger opening in a 1/8" class. Frame size is opening minus
expansion; rails sit between the stiles. Also builds the per-window cut tables
and completion summary for shop reports.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from lumber.dimensions import parse_inches
from lumber.models import CutPiece, CutPlan, WindowOpening

_PART_LABELS = {
    "stile": "Stiles",
    "top_rail": "Top Rail",
    "meeting_rail": "Meeting rail",
    "bottom_rail": "Bottom rail",
}


@dataclass(frozen=True)
class StormParts:
    """Finished widths for stile, top rail, meeting rail, and bottom rail.

    ``meeting_rail`` is omitted when the opening has no middle rail.
    """
    stile: Fraction
    top_rail: Fraction
    meeting_rail: Fraction | None
    bottom_rail: Fraction


def stile_length(height: Fraction, expansion: Fraction) -> Fraction:
    """Stile length is opening height minus expansion."""
    return height - expansion


def rail_length(width: Fraction, expansion: Fraction, stile_width: Fraction) -> Fraction:
    """Rail sits between stiles; frame is opening minus expansion on each axis."""
    return width - expansion - 2 * stile_width


_EIGHTH = Fraction(1, 8)
_SIXTEENTH = Fraction(1, 16)


def _clusters(values: list[Fraction]) -> list[set[Fraction]]:
    """Group sizes that differ by 0 or exactly 1/8"."""
    unique = list(dict.fromkeys(values))
    neighbors: dict[Fraction, list[Fraction]] = {value: [] for value in unique}
    for index, left in enumerate(unique):
        for right in unique[index + 1 :]:
            if abs(left - right) == _EIGHTH:
                neighbors[left].append(right)
                neighbors[right].append(left)
    seen: set[Fraction] = set()
    groups: list[set[Fraction]] = []
    for value in unique:
        if value in seen:
            continue
        stack = [value]
        group: set[Fraction] = set()
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            group.add(node)
            stack.extend(neighbors[node])
        groups.append(group)
    return groups


def _class_minimum(clusters: list[set[Fraction]], value: Fraction) -> Fraction:
    for group in clusters:
        if value in group:
            return min(group)
    return value


def member_widths_for_windows(
    windows: list[WindowOpening],
    parts: StormParts,
) -> dict[str, StormParts]:
    """Base ``parts`` on the smaller opening; +1/16" on the larger in a 1/8" class."""
    width_clusters = _clusters([window.width for window in windows])
    height_clusters = _clusters([window.height for window in windows])
    by_id: dict[str, StormParts] = {}
    for window in windows:
        width_min = _class_minimum(width_clusters, window.width)
        height_min = _class_minimum(height_clusters, window.height)
        stile = parts.stile
        if window.width - width_min == _EIGHTH:
            stile = parts.stile + _SIXTEENTH
        top = parts.top_rail
        bottom = parts.bottom_rail
        if window.height - height_min == _EIGHTH:
            top = parts.top_rail + _SIXTEENTH
            bottom = parts.bottom_rail + _SIXTEENTH
        by_id[window.id] = StormParts(
            stile=stile,
            top_rail=top,
            meeting_rail=parts.meeting_rail,
            bottom_rail=bottom,
        )
    return by_id


def cuts_for_window(
    window: WindowOpening,
    parts: StormParts,
    expansion: Fraction,
) -> list[CutPiece]:
    """Two stiles, top and bottom rails, and a meeting rail when the opening has one."""
    length = stile_length(window.height, expansion)
    rail = rail_length(window.width, expansion, parts.stile)
    if length <= 0:
        raise ValueError(
            f"window {window.id!r} stile length is not positive "
            f"(height {window.height} − expansion {expansion})"
        )
    if rail <= 0:
        raise ValueError(
            f"window {window.id!r} rail length is not positive "
            f"(width {window.width} − expansion {expansion} − 2 × stile {parts.stile})"
        )
    prefix = window.id
    pieces = [
        CutPiece(
            name=f"{prefix} {_PART_LABELS['stile']}",
            width=parts.stile,
            length=length,
            quantity=2,
            window_id=prefix,
        ),
        CutPiece(
            name=f"{prefix} {_PART_LABELS['top_rail']}",
            width=parts.top_rail,
            length=rail,
            quantity=1,
            window_id=prefix,
        ),
    ]
    if window.meeting_rail:
        if parts.meeting_rail is None:
            raise ValueError(
                f"window {window.id!r} has a meeting rail but parts.meeting_rail.width is missing"
            )
        pieces.append(
            CutPiece(
                name=f"{prefix} {_PART_LABELS['meeting_rail']}",
                width=parts.meeting_rail,
                length=rail,
                quantity=1,
                window_id=prefix,
            )
        )
    pieces.append(
        CutPiece(
            name=f"{prefix} {_PART_LABELS['bottom_rail']}",
            width=parts.bottom_rail,
            length=rail,
            quantity=1,
            window_id=prefix,
        )
    )
    return pieces


def cuts_from_windows(
    windows: list[WindowOpening],
    parts: StormParts,
    expansion: Fraction,
) -> list[CutPiece]:
    """Expand every opening into cut pieces, in file order."""
    widths = member_widths_for_windows(windows, parts)
    cuts: list[CutPiece] = []
    for window in windows:
        cuts.extend(cuts_for_window(window, widths[window.id], expansion))
    return cuts


def _part_width(parts: dict[str, Any], key: str) -> Fraction:
    if key not in parts:
        raise ValueError(f"parts.{key} is required when windows are listed")
    item = parts[key]
    if isinstance(item, dict):
        if "width" not in item:
            raise ValueError(f"parts.{key}.width is required")
        return parse_inches(item["width"])
    return parse_inches(item)


def parse_parts(raw: dict[str, Any] | None, *, require_meeting: bool = True) -> StormParts:
    """Read ``parts:`` widths from the problem file.

    ``meeting_rail`` is required unless every window sets ``meeting_rail: false``.
    """
    if not raw:
        raise ValueError("parts is required when windows are listed")
    stile = _part_width(raw, "stile")
    top_rail = _part_width(raw, "top_rail")
    bottom_rail = _part_width(raw, "bottom_rail")
    meeting_rail = (
        _part_width(raw, "meeting_rail") if require_meeting or "meeting_rail" in raw else None
    )
    return StormParts(
        stile=stile,
        top_rail=top_rail,
        meeting_rail=meeting_rail,
        bottom_rail=bottom_rail,
    )


def _as_bool(item: dict[str, Any], key: str, default: bool) -> bool:
    if key not in item:
        return default
    value = item[key]
    if isinstance(value, bool):
        return value
    raise ValueError(f"windows[].{key} must be true or false")


EXTERIOR_STORM = "exterior-storm"
INTERIOR_STORM = "interior-storm"


def problem_kind(data: dict[str, Any]) -> str:
    """``type`` on the problem file. Omitted means an exterior storm."""
    kind = data.get("type", EXTERIOR_STORM)
    if kind not in (EXTERIOR_STORM, INTERIOR_STORM):
        raise ValueError(
            f"type must be {EXTERIOR_STORM!r} or {INTERIOR_STORM!r}, not {kind!r}"
        )
    return str(kind)


def _parts_raw(data: dict[str, Any]) -> dict[str, Any]:
    raw = data.get("parts")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("parts must be a mapping")
    return raw


def meeting_rail_default(data: dict[str, Any]) -> bool:
    """Whether openings include a middle rail when they do not say so.

    Exterior storms default to yes (the part width is then required). Interior
    storms follow the file: yes only when ``parts.meeting_rail`` is present.
    """
    if problem_kind(data) == INTERIOR_STORM:
        return "meeting_rail" in _parts_raw(data)
    return True


def parse_windows(
    items: list[dict[str, Any]],
    *,
    meeting_rail_default: bool = True,
) -> list[WindowOpening]:
    """Read ``windows:`` openings from the problem file."""
    windows: list[WindowOpening] = []
    for index, item in enumerate(items):
        meeting_raw = item.get("meeting")
        windows.append(
            WindowOpening(
                id=str(item.get("id") or f"window-{index + 1}"),
                height=parse_inches(item["height"]),
                width=parse_inches(item["width"]),
                meeting=parse_inches(meeting_raw) if meeting_raw is not None else None,
                meeting_rail=_as_bool(item, "meeting_rail", meeting_rail_default),
            )
        )
    return windows


def windows_from_problem_data(data: dict[str, Any]) -> list[WindowOpening]:
    """Openings from a problem mapping, including whether each has a middle rail."""
    return parse_windows(
        data.get("windows") or [],
        meeting_rail_default=meeting_rail_default(data),
    )


def cuts_from_problem_data(data: dict[str, Any]) -> list[CutPiece]:
    """Build the full cut list from a problem mapping that has ``windows:``.

    Stile, top, bottom, and meeting-rail widths are read from ``parts``.
    Interior storms use those widths as written. Exterior storms still fatten
    the larger opening in a 1/8" class.
    """
    expansion = parse_inches(data.get("expansion", "1/4"))
    windows = windows_from_problem_data(data)
    require_meeting = not windows or any(window.meeting_rail for window in windows)
    parts = parse_parts(data.get("parts"), require_meeting=require_meeting)
    if problem_kind(data) == INTERIOR_STORM:
        cuts: list[CutPiece] = []
        for window in windows:
            cuts.extend(cuts_for_window(window, parts, expansion))
        return cuts
    return cuts_from_windows(windows, parts, expansion)


@dataclass(frozen=True)
class WindowStatus:
    """How many planned pieces for one window are placed vs needed."""
    window_id: str
    placed: int
    needed: int

    @property
    def complete(self) -> bool:
        return self.placed >= self.needed and self.needed > 0


@dataclass(frozen=True)
class WindowCompletionSummary:
    """Per-window completion counts for the shop report header."""
    windows: tuple[WindowStatus, ...]

    @property
    def completed(self) -> int:
        return sum(1 for window in self.windows if window.complete)

    @property
    def total(self) -> int:
        return len(self.windows)


def summarize_window_completion(plan: CutPlan) -> WindowCompletionSummary | None:
    """How many window frames have every planned piece placed.

    Only applies when cuts carry ``window_id`` (derived from openings).
    """
    needed: dict[str, int] = defaultdict(int)
    placed: dict[str, int] = defaultdict(int)
    for placement in plan.placements:
        window_id = placement.cut.window_id
        if window_id:
            needed[window_id] += 1
            placed[window_id] += 1
    for cut in plan.unplaced:
        if cut.window_id:
            needed[cut.window_id] += 1
    if not needed:
        return None
    return WindowCompletionSummary(
        windows=tuple(
            WindowStatus(
                window_id=window_id,
                placed=placed.get(window_id, 0),
                needed=needed[window_id],
            )
            for window_id in sorted(needed)
        )
    )


def window_completion_lines(plan: CutPlan) -> list[str]:
    """Text lines: how many windows are complete, plus id lists."""
    summary = summarize_window_completion(plan)
    if summary is None:
        return []
    lines = [f"Windows completed: {summary.completed} of {summary.total}"]
    done = [w.window_id for w in summary.windows if w.complete]
    missing = [w.window_id for w in summary.windows if not w.complete]
    if done:
        lines.append("Complete: " + ", ".join(done))
    if missing:
        lines.append("Incomplete: " + ", ".join(missing))
    return lines


@dataclass(frozen=True)
class WindowCutRow:
    """One part line in a window table: name, length, width, quantity."""
    name: str
    length: Fraction
    width: Fraction
    quantity: int


@dataclass(frozen=True)
class WindowCutTable:
    """Opening size plus grouped parts for one window on the PDF."""
    window_id: str
    height: Fraction | None
    width: Fraction | None
    meeting: Fraction | None
    parts: tuple[WindowCutRow, ...]


@dataclass(frozen=True)
class UsedStockRow:
    """One used board on the PDF stock list: id and face dimensions."""
    id: str
    width: Fraction
    length: Fraction
    quantity: int


@dataclass(frozen=True)
class GlassLite:
    """One glass pane: upper or lower, rabbet face minus 1/16\" per side."""
    name: str
    width: Fraction
    height: Fraction


@dataclass(frozen=True)
class FrameAssembly:
    """Assembled storm frame: outer size, member widths, optional glass lites."""
    window_id: str
    outer_width: Fraction
    outer_height: Fraction
    stile: Fraction
    top_rail: Fraction
    meeting_rail: Fraction | None
    bottom_rail: Fraction
    meeting: Fraction | None
    glass: tuple[GlassLite, ...]
    expansion: Fraction = Fraction(0)


RABBET_FACE = Fraction(1, 4)
RABBET_DEPTH = Fraction(3, 8)
GLASS_CLEARANCE = Fraction(1, 16)


def _pane(span: Fraction) -> Fraction:
    """Fill the 1/4\" rabbet face, then leave 1/16\" per side for expansion."""
    return span + 2 * RABBET_FACE - 2 * GLASS_CLEARANCE


def used_stock_rows(plan: CutPlan) -> list[UsedStockRow]:
    """Boards that received cuts, in YAML stock order, with W × L."""
    return [
        UsedStockRow(
            id=stock.id,
            width=stock.width,
            length=stock.length,
            quantity=stock.quantity,
        )
        for stock in plan.used_stock
    ]


def _parts_by_name(table: WindowCutTable) -> dict[str, WindowCutRow]:
    return {row.name: row for row in table.parts}


def _glass_lites(
    opening: WindowOpening,
    expansion: Fraction,
    outer_height: Fraction,
    rail_len: Fraction,
    top: Fraction,
    meeting: Fraction,
    bottom: Fraction,
) -> tuple[GlassLite, ...]:
    """Upper and lower lights; empty when meeting height is missing."""
    if opening.meeting is None:
        return ()
    glass_width = _pane(rail_len)
    meeting_center = opening.meeting - expansion / 2
    meeting_bottom = meeting_center - meeting / 2
    meeting_top = meeting_center + meeting / 2
    lower_daylight = meeting_bottom - bottom
    upper_daylight = outer_height - top - meeting_top
    return (
        GlassLite(
            name="Upper",
            width=glass_width,
            height=_pane(upper_daylight),
        ),
        GlassLite(
            name="Lower",
            width=glass_width,
            height=_pane(lower_daylight),
        ),
    )


def _single_glass(
    outer_height: Fraction,
    rail_len: Fraction,
    top: Fraction,
    bottom: Fraction,
) -> tuple[GlassLite, ...]:
    """One lite filling the daylight between the top and bottom rails."""
    daylight = outer_height - top - bottom
    if daylight <= 0 or rail_len <= 0:
        return ()
    return (
        GlassLite(
            name="Glass",
            width=_pane(rail_len),
            height=_pane(daylight),
        ),
    )


def frame_assemblies(plan: CutPlan) -> list[FrameAssembly]:
    """Per-window outer frame and glass, in file order, from openings + cut tables."""
    tables = {table.window_id: table for table in window_cut_tables(plan)}
    if not tables:
        return []
    openings = {window.id: window for window in plan.windows}
    order = [window.id for window in plan.windows]
    for window_id in tables:
        if window_id not in order:
            order.append(window_id)

    assemblies: list[FrameAssembly] = []
    for window_id in order:
        table = tables.get(window_id)
        opening = openings.get(window_id)
        if table is None or opening is None:
            continue
        parts = _parts_by_name(table)
        stile = parts.get("Stiles")
        top = parts.get("Top Rail")
        meeting = parts.get("Meeting rail")
        bottom = parts.get("Bottom rail")
        if stile is None or top is None or bottom is None:
            continue
        if opening.meeting_rail and meeting is None:
            continue
        expansion = opening.height - stile.length
        if opening.meeting_rail and meeting is not None:
            meeting_width: Fraction | None = meeting.width
            meeting_pos = opening.meeting
            glass = (
                ()
                if plan.kind == INTERIOR_STORM
                else _glass_lites(
                    opening,
                    expansion,
                    stile.length,
                    top.length,
                    top.width,
                    meeting.width,
                    bottom.width,
                )
            )
        else:
            meeting_width = None
            meeting_pos = None
            glass = (
                ()
                if plan.kind == INTERIOR_STORM
                else _single_glass(stile.length, top.length, top.width, bottom.width)
            )
        assemblies.append(
            FrameAssembly(
                window_id=window_id,
                outer_width=opening.width - expansion,
                outer_height=stile.length,
                stile=stile.width,
                top_rail=top.width,
                meeting_rail=meeting_width,
                bottom_rail=bottom.width,
                meeting=meeting_pos,
                glass=glass,
                expansion=expansion,
            )
        )
    return assemblies


@dataclass(frozen=True)
class GlassOrderRow:
    """One unique pane size on the glass-to-order list."""
    width: Fraction
    height: Fraction
    quantity: int


def glass_order(plan: CutPlan) -> list[GlassOrderRow]:
    """Unique glass sizes and how many of each, largest height first."""
    counts: dict[tuple[Fraction, Fraction], int] = defaultdict(int)
    for frame in frame_assemblies(plan):
        for lite in frame.glass:
            counts[(lite.width, lite.height)] += 1
    rows = [
        GlassOrderRow(width=width, height=height, quantity=qty)
        for (width, height), qty in counts.items()
    ]
    rows.sort(key=lambda row: (-row.height, -row.width))
    return rows


_PART_RANK = {label: index for index, label in enumerate(_PART_LABELS.values())}


def _part_label(cut: CutPiece) -> str:
    if cut.window_id and cut.name.startswith(cut.window_id):
        return cut.name[len(cut.window_id) :].strip()
    return cut.name


def window_cut_tables(plan: CutPlan) -> list[WindowCutTable]:
    """Per-window bill of materials: opening size plus each part L × W × qty."""
    pieces: list[CutPiece] = [p.cut for p in plan.placements] + list(plan.unplaced)
    by_window: dict[str, list[CutPiece]] = defaultdict(list)
    for cut in pieces:
        if cut.window_id:
            by_window[cut.window_id].append(cut)
    if not by_window:
        return []

    openings = {window.id: window for window in plan.windows}
    order = [window.id for window in plan.windows]
    for window_id in sorted(by_window):
        if window_id not in order:
            order.append(window_id)

    tables: list[WindowCutTable] = []
    for window_id in order:
        cuts = by_window.get(window_id)
        if not cuts:
            continue
        counts: dict[tuple[str, Fraction, Fraction], int] = defaultdict(int)
        for cut in cuts:
            counts[(_part_label(cut), cut.length, cut.width)] += cut.quantity
        rows = [
            WindowCutRow(name=name, length=length, width=width, quantity=qty)
            for (name, length, width), qty in counts.items()
        ]
        rows.sort(key=lambda row: (_PART_RANK.get(row.name, 99), row.name, -row.length))
        opening = openings.get(window_id)
        tables.append(
            WindowCutTable(
                window_id=window_id,
                height=opening.height if opening else None,
                width=opening.width if opening else None,
                meeting=opening.meeting if opening is not None and opening.meeting_rail else None,
                parts=tuple(rows),
            )
        )
    return tables
