"""Rip-to-width packer, with through-cut stations on long boards.

Default geometry: rip a board into strips of one width, then cross-cut each
strip (1D packing along length, 1D assignment of strips across width, kerf
between cuts).

When two or more of the longest piece fit on a stock length, pack that class
as station blanks plus a full-width remnant so a through cross-cut shortens
the rips. Those boards are recorded on the plan as through-cut layouts.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from lumber.layout import annotate_board_layouts, shrink_station_plan, station_plan
from lumber.models import CutPiece, CutPlan, Placement, Problem, StationPlan, StockPiece
from lumber.validate import expand_cuts, expand_stock


@dataclass
class _PackedStrip:
    """One rip-width strip packed along its length with same-width pieces."""
    width: Fraction
    pieces: list[CutPiece] = field(default_factory=list)
    used_length: Fraction = field(default_factory=lambda: Fraction(0))


@dataclass
class _BoardState:
    """Remaining width on a physical board, or on a virtual station/remnant blank."""
    stock: StockPiece
    used_width: Fraction = field(default_factory=lambda: Fraction(0))
    blank_length: Fraction | None = None
    length_offset: Fraction = field(default_factory=lambda: Fraction(0))

    @property
    def pack_length(self) -> Fraction:
        """Length available on this blank (station/remnant, or the full board)."""
        return self.stock.length if self.blank_length is None else self.blank_length


def _length_needed(used_length: Fraction, piece_length: Fraction, kerf: Fraction) -> Fraction:
    if used_length == 0:
        return piece_length
    return piece_length + kerf


def _pack_width_group(
    pieces: list[CutPiece],
    board_length: Fraction,
    kerf: Fraction,
) -> list[_PackedStrip]:
    """Best-fit decreasing along length: longest pieces first, tightest strip remnant."""
    ordered = sorted(pieces, key=lambda p: p.length, reverse=True)
    strips: list[_PackedStrip] = []

    for piece in ordered:
        best_index: int | None = None
        best_remnant: Fraction | None = None
        for index, strip in enumerate(strips):
            needed = _length_needed(strip.used_length, piece.length, kerf)
            remnant = board_length - strip.used_length - needed
            if remnant < 0:
                continue
            if best_remnant is None or remnant < best_remnant:
                best_index = index
                best_remnant = remnant

        if best_index is not None:
            strip = strips[best_index]
            strip.used_length += _length_needed(strip.used_length, piece.length, kerf)
            strip.pieces.append(piece)
            continue

        if piece.length <= board_length:
            strips.append(
                _PackedStrip(width=piece.width, pieces=[piece], used_length=piece.length)
            )

    return strips


def _width_needed(used_width: Fraction, strip_width: Fraction, kerf: Fraction) -> Fraction:
    if used_width == 0:
        return strip_width
    return strip_width + kerf


def _best_board(
    boards: list[_BoardState],
    strip: _PackedStrip,
    kerf: Fraction,
    lengths: set[Fraction] | None = None,
) -> _BoardState | None:
    """Tightest remaining-width fit among boards that can take this strip."""
    best: tuple[Fraction, _BoardState] | None = None
    for board in boards:
        if lengths is not None and board.stock.length not in lengths:
            continue
        if strip.used_length > board.pack_length:
            continue
        needed = _width_needed(board.used_width, strip.width, kerf)
        remnant = board.stock.width - board.used_width - needed
        if remnant < 0:
            continue
        if best is None or remnant < best[0]:
            best = (remnant, board)
    return best[1] if best else None


def _placements_for_strip(
    stock_id: str,
    rip_offset: Fraction,
    strip: _PackedStrip,
    kerf: Fraction,
    length_offset: Fraction = Fraction(0),
) -> list[Placement]:
    """Lay the strip's pieces along length, inserting kerf between them."""
    placements: list[Placement] = []
    cursor = length_offset
    for index, piece in enumerate(strip.pieces):
        if index > 0:
            cursor += kerf
        placements.append(
            Placement(
                stock_id=stock_id,
                cut=piece,
                rip_offset=rip_offset,
                length_offset=cursor,
            )
        )
        cursor += piece.length
    return placements


def _separated(left: Placement, right: Placement, kerf: Fraction) -> bool:
    """True when the rectangles keep at least ``kerf`` between them on one axis."""
    left_end = left.length_offset + left.cut.length
    right_end = right.length_offset + right.cut.length
    if left_end + kerf <= right.length_offset or right_end + kerf <= left.length_offset:
        return True
    left_width = left.rip_offset + left.cut.width
    right_width = right.rip_offset + right.cut.width
    return left_width + kerf <= right.rip_offset or right_width + kerf <= left.rip_offset


def _station_pieces(board: _BoardState, occupied: list[Placement]) -> list[Placement]:
    """Pieces already sitting on this station blank."""
    end = board.length_offset + board.pack_length
    return [
        placement
        for placement in occupied
        if placement.stock_id == board.stock.id
        and board.length_offset <= placement.length_offset < end
    ]


def _best_end_to_end(
    strip: _PackedStrip,
    boards: list[_BoardState],
    occupied: list[Placement],
    kerf: Fraction,
) -> tuple[_BoardState, Fraction] | None:
    """Park a strip after pieces already on a station, instead of opening a new blank.

    Different widths can share one cross-cut when they sit end to end. That keeps
    the rest of the board as one full-width offcut.
    """
    best: tuple[Fraction, _BoardState, Fraction] | None = None
    for board in boards:
        if board.blank_length is None or strip.width > board.stock.width:
            continue
        existing = _station_pieces(board, occupied)
        if not existing:
            continue
        end = max(placement.length_offset + placement.cut.length for placement in existing)
        start = end + kerf
        if start + strip.used_length > board.length_offset + board.pack_length:
            continue
        proposed = _placements_for_strip(
            board.stock.id, Fraction(0), strip, kerf, length_offset=start
        )
        if any(
            not _separated(piece, other, kerf) for piece in proposed for other in existing
        ):
            continue
        leftover = board.length_offset + board.pack_length - (start + strip.used_length)
        if best is None or leftover < best[0]:
            best = (leftover, board, start)
    if best is None:
        return None
    return best[1], best[2]


def _place_strips(
    strips: list[_PackedStrip],
    boards: list[_BoardState],
    kerf: Fraction,
    lengths: set[Fraction] | None,
    already: list[Placement] | None = None,
    prefer_length: bool = False,
) -> tuple[list[Placement], list[CutPiece]]:
    """Assign strips to boards. Pieces on strips that do not fit stay unplaced.

    When ``prefer_length`` is set, a strip that would open an empty station is
    laid end to end on a station that already has pieces, if the lengths fit.
    """
    strips = sorted(strips, key=lambda s: (s.width, s.used_length), reverse=True)
    placements: list[Placement] = []
    occupied = list(already or [])
    unplaced: list[CutPiece] = []
    for strip in strips:
        board = _best_board(boards, strip, kerf, lengths=lengths)
        end_to_end = (
            _best_end_to_end(strip, boards, occupied, kerf) if prefer_length else None
        )
        if end_to_end is not None and (board is None or board.used_width == 0):
            length_board, length_offset = end_to_end
            added = _placements_for_strip(
                length_board.stock.id,
                Fraction(0),
                strip,
                kerf,
                length_offset=length_offset,
            )
            placements.extend(added)
            occupied.extend(added)
            continue
        if board is None:
            unplaced.extend(strip.pieces)
            continue
        needed = _width_needed(board.used_width, strip.width, kerf)
        rip_offset = Fraction(0) if board.used_width == 0 else board.used_width + kerf
        board.used_width += needed
        added = _placements_for_strip(
            board.stock.id,
            rip_offset,
            strip,
            kerf,
            length_offset=board.length_offset,
        )
        placements.extend(added)
        occupied.extend(added)
    return placements, unplaced


def _partition_by_length(
    pieces: list[CutPiece],
    board_length: Fraction,
) -> tuple[list[CutPiece], list[CutPiece]]:
    """Split pieces that fit this stock length from those that are too long."""
    fit: list[CutPiece] = []
    too_long: list[CutPiece] = []
    for piece in pieces:
        if piece.length > board_length:
            too_long.append(piece)
        else:
            fit.append(piece)
    return fit, too_long


def _strips_for_pieces(
    pieces: list[CutPiece],
    board_length: Fraction,
    kerf: Fraction,
) -> list[_PackedStrip]:
    """Group pieces by width and pack each group into strips of ``board_length``."""
    by_width: dict[Fraction, list[CutPiece]] = defaultdict(list)
    for piece in pieces:
        by_width[piece.width].append(piece)
    strips: list[_PackedStrip] = []
    for width in sorted(by_width, reverse=True):
        strips.extend(_pack_width_group(by_width[width], board_length, kerf))
    return strips


def _virtual_blanks(
    boards: list[_BoardState],
    physical_length: Fraction,
    plan: StationPlan,
    kerf: Fraction,
) -> tuple[list[_BoardState], list[_BoardState]]:
    """Split matching boards into station blanks plus a remnant blank each."""
    stations: list[_BoardState] = []
    remnants: list[_BoardState] = []
    for board in boards:
        if board.stock.length != physical_length:
            continue
        offset = Fraction(0)
        for _ in range(plan.count):
            stations.append(
                _BoardState(
                    stock=board.stock,
                    blank_length=plan.station,
                    length_offset=offset,
                )
            )
            offset += plan.station + kerf
        remnants.append(
            _BoardState(
                stock=board.stock,
                blank_length=plan.remnant_length,
                length_offset=plan.remnant_start,
            )
        )
    return stations, remnants


def _mark_consumed(boards: list[_BoardState], stock_ids: set[str]) -> None:
    """Physical boards that received station pieces cannot take later strips."""
    for board in boards:
        if board.stock.id in stock_ids:
            board.used_width = board.stock.width


def _blanks_for(boards: list[_BoardState], stock_ids: set[str]) -> list[_BoardState]:
    """Keep only virtual blanks whose physical board already received a piece."""
    return [board for board in boards if board.stock.id in stock_ids]


def _used_station_count(
    placements: list[Placement],
    stock_id: str,
    plan: StationPlan,
    kerf: Fraction,
) -> int:
    """Highest occupied station index on one board, before the remnant."""
    unit = plan.station + kerf
    indexes = [
        int(placement.length_offset // unit)
        for placement in placements
        if placement.stock_id == stock_id and placement.length_offset < plan.remnant_start
    ]
    if not indexes:
        return 0
    return max(indexes) + 1


def _clamp_remnant_to_cuts(
    plan: StationPlan,
    placements: list[Placement],
    stock_id: str,
    kerf: Fraction,
    shrunk: bool,
) -> StationPlan:
    """Keep a full-width offcut when empty stations were given back to the remnant.

    Short parts stay at the start of that remnant. The ripped blank is only as
    long as those parts, so the tail is not sawn.
    """
    if not shrunk:
        return plan
    parts = [
        placement
        for placement in placements
        if placement.stock_id == stock_id and placement.length_offset >= plan.remnant_start
    ]
    if not parts:
        return plan
    used = max(placement.length_offset + placement.cut.length for placement in parts)
    used -= plan.remnant_start
    if plan.remnant_length - used <= kerf:
        return plan
    return StationPlan(
        station=plan.station,
        count=plan.count,
        remnant_start=plan.remnant_start,
        remnant_length=used,
    )


def _place_station_pack(
    pieces: list[CutPiece],
    boards: list[_BoardState],
    physical_length: Fraction,
    plan: StationPlan,
    kerf: Fraction,
) -> tuple[list[Placement], list[CutPiece], dict[str, StationPlan]]:
    """Pack a length class as station blanks plus a full-width remnant blank.

    Trailing stations with no piece are dropped so the cross-cuts stay at the
    end that is actually used, and the leftover stays one wide offcut.
    """
    if not pieces:
        return [], [], {}
    stations, _remnants = _virtual_blanks(boards, physical_length, plan, kerf)
    if not stations:
        return [], pieces, {}

    short_parts = [p for p in pieces if p.length <= plan.remnant_length]
    long_parts = [p for p in pieces if p.length > plan.remnant_length]
    placements: list[Placement] = []

    strips = _strips_for_pieces(long_parts, plan.station, kerf)
    placed, unplaced_long = _place_strips(
        strips, stations, kerf, lengths=None, already=placements, prefer_length=True
    )
    placements.extend(placed)

    board_plans: dict[str, StationPlan] = {}
    shrunk_ids: set[str] = set()
    for board in boards:
        if board.stock.length != physical_length:
            continue
        used_count = _used_station_count(placements, board.stock.id, plan, kerf)
        if used_count < 1:
            continue
        fitted = shrink_station_plan(plan, used_count, physical_length, kerf)
        board_plans[board.stock.id] = fitted
        if fitted.count < plan.count:
            shrunk_ids.add(board.stock.id)

    if board_plans:
        remnant_targets = [
            _BoardState(
                stock=board.stock,
                blank_length=board_plans[board.stock.id].remnant_length,
                length_offset=board_plans[board.stock.id].remnant_start,
            )
            for board in boards
            if board.stock.id in board_plans
        ]
        station_targets = [
            blank
            for blank in stations
            if blank.stock.id in board_plans
            and blank.length_offset < board_plans[blank.stock.id].remnant_start
        ]
    else:
        remnant_targets = []
        station_targets = stations

    overflow_short = short_parts
    if remnant_targets:
        pack_length = max(blank.pack_length for blank in remnant_targets)
        strips = _strips_for_pieces(overflow_short, pack_length, kerf)
        placed, overflow_short = _place_strips(
            strips, remnant_targets, kerf, lengths=None
        )
        placements.extend(placed)

    if overflow_short and station_targets:
        strips = _strips_for_pieces(overflow_short, plan.station, kerf)
        placed, overflow_short = _place_strips(
            strips,
            station_targets,
            kerf,
            lengths=None,
            already=placements,
            prefer_length=True,
        )
        placements.extend(placed)

    for stock_id, fitted in list(board_plans.items()):
        board_plans[stock_id] = _clamp_remnant_to_cuts(
            fitted,
            placements,
            stock_id,
            kerf,
            shrunk=stock_id in shrunk_ids,
        )

    _mark_consumed(boards, {p.stock_id for p in placements})
    return placements, unplaced_long + overflow_short, board_plans


def optimize(problem: Problem) -> CutPlan:
    """Assign cuts to stock by length class, longest boards first.

    Strips are packed to each distinct stock length so a pair of 62 1/4" stiles
    can share a 12' strip without blocking 10' boards that can only take one
    stile per strip.

    On a length class that fits one or more long stations, short parts go in
    the remnant blank so a through cross-cut shortens the rips. A 10' board
    with 62 1/4" stiles is one station plus leftover, not a 10' rip. Those
    boards get a stored through-cut layout.
    """
    stock = expand_stock(problem.stock)
    pending = expand_cuts(problem.cuts)
    kerf = problem.kerf

    plan = CutPlan(
        kerf=kerf,
        stock=stock,
        windows=list(problem.windows),
        kind=problem.kind,
    )
    if not stock:
        plan.unplaced = pending
        return plan

    boards = [_BoardState(stock=piece) for piece in stock]
    placements: list[Placement] = []
    remaining = pending
    recorded_stations: dict[str, StationPlan] = {}
    for length in sorted({piece.length for piece in stock}, reverse=True):
        if not remaining:
            break
        fit, remaining = _partition_by_length(remaining, length)
        if not fit:
            continue
        stations = station_plan(length, max(p.length for p in fit), kerf)
        if stations is not None:
            placed, overflow, board_plans = _place_station_pack(
                fit, boards, length, stations, kerf
            )
            recorded_stations.update(board_plans)
        else:
            strips = _strips_for_pieces(fit, length, kerf)
            placed, overflow = _place_strips(strips, boards, kerf, lengths={length})
        placements.extend(placed)
        remaining = overflow + remaining

    plan.placements = placements
    plan.unplaced = remaining
    annotate_board_layouts(plan, recorded_stations)
    return plan
