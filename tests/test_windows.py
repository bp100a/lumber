from collections import Counter
from pathlib import Path

import pytest

from lumber.dimensions import parse_inches
from lumber.io import load_problem
from lumber.packer import optimize
from lumber.pdf import write_pdf
from lumber.validate import expand_cuts
from lumber.windows import (
    StormParts,
    WindowOpening,
    cuts_from_windows,
    frame_assemblies,
    glass_order,
    rail_length,
    stile_length,
    summarize_window_completion,
    used_stock_rows,
    window_completion_lines,
    window_cut_tables,
)

from tests.examples import CRAFTSMANBLOG, INTERIOR, LIVE, MASTER_BATHROOM

CURRENT_PARTS = StormParts(
    stile=parse_inches("2 1/2"),
    top_rail=parse_inches("2 1/2"),
    meeting_rail=parse_inches("1 1/4"),
    bottom_rail=parse_inches("3 1/2"),
)
ORIGINAL_PARTS = StormParts(
    stile=parse_inches("1 11/16"),
    top_rail=parse_inches("1 11/16"),
    meeting_rail=parse_inches("1 1/4"),
    bottom_rail=parse_inches("2 9/16"),
)
EXPANSION = parse_inches("1/4")


def _dining_west() -> WindowOpening:
    return WindowOpening(
        id="dining-west",
        height=parse_inches("62 1/2"),
        width=parse_inches("20 7/8"),
        meeting=parse_inches("31 1/2"),
    )


def test_dining_west_lengths_with_current_stile_width() -> None:
    window = _dining_west()
    assert stile_length(window.height, EXPANSION) == parse_inches("62 1/4")
    assert rail_length(window.width, EXPANSION, CURRENT_PARTS.stile) == parse_inches(
        "15 5/8"
    )


def test_living_middle_rail_length() -> None:
    rail = rail_length(parse_inches("42"), EXPANSION, CURRENT_PARTS.stile)
    assert rail == parse_inches("36 3/4")


def test_seven_windows_produce_thirty_five_pieces() -> None:
    problem = load_problem(LIVE)
    pieces = expand_cuts(problem.cuts)
    assert len(pieces) == 35
    assert any(c.window_id == "dining-side" for c in problem.cuts)


def test_original_stile_width_matches_first_cut_list() -> None:
    dining_west = rail_length(
        parse_inches("20 7/8"), EXPANSION, ORIGINAL_PARTS.stile
    )
    dining_middle = rail_length(
        parse_inches("41 7/8"), EXPANSION, ORIGINAL_PARTS.stile
    )
    assert dining_west == parse_inches("17 1/4")
    assert dining_middle == parse_inches("38 1/4")
    assert stile_length(parse_inches("62 1/2"), EXPANSION) == parse_inches("62 1/4")


def test_handwritten_cut_list_still_loads() -> None:
    problem = load_problem(CRAFTSMANBLOG)
    pieces = expand_cuts(problem.cuts)
    assert len(pieces) == 15
    assert {c.name for c in problem.cuts} >= {
        "Stiles",
        "Top Rail",
        "Meeting rail",
        "Bottom rail",
    }


def test_yaml_and_json_examples_match() -> None:
    yaml_problem = load_problem(LIVE)
    json_problem = load_problem(LIVE.with_suffix(".json"))
    yaml_cuts = {(c.name, c.width, c.length, c.quantity) for c in yaml_problem.cuts}
    json_cuts = {(c.name, c.width, c.length, c.quantity) for c in json_problem.cuts}
    assert yaml_cuts == json_cuts


def test_cuts_from_windows_labels_include_window_id() -> None:
    cuts = cuts_from_windows([_dining_west()], CURRENT_PARTS, EXPANSION)
    names = {c.name for c in cuts}
    assert "dining-west Stiles" in names
    assert "dining-west Top Rail" in names
    stile = next(c for c in cuts if c.name.endswith("Stiles"))
    top = next(c for c in cuts if c.name.endswith("Top Rail"))
    assert stile.quantity == 2
    assert stile.length == parse_inches("62 1/4")
    assert top.length == parse_inches("15 5/8")
    assert top.width == parse_inches("2 1/2")


def test_windows_and_cuts_together_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "both.yaml"
    path.write_text(
        "\n".join(
            [
                "stock:",
                '  - {id: board-1, width: "8", length: "96"}',
                "parts:",
                '  stile: {width: "2 1/2"}',
                '  top_rail: {width: "2 1/2"}',
                '  meeting_rail: {width: "1 1/4"}',
                '  bottom_rail: {width: "3 1/2"}',
                "windows:",
                '  - {id: w1, height: "62 1/2", width: "20 7/8"}',
                "cuts:",
                '  - {name: Stiles, length: "62 1/4", width: "2 1/2"}',
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="both"):
        load_problem(path)


def test_live_stock_completes_all_seven_windows() -> None:
    plan = optimize(load_problem(LIVE))
    summary = summarize_window_completion(plan)
    assert summary is not None
    assert summary.total == 7
    assert summary.completed == 7
    assert plan.unplaced == []
    used = {p.stock_id for p in plan.placements}
    assert {"board-a", "board-b"} <= used
    lines = window_completion_lines(plan)
    assert lines[0] == "Windows completed: 7 of 7"
    assert plan.waste_percent < 35


def test_window_cut_tables_group_live_openings() -> None:
    plan = optimize(load_problem(LIVE))
    tables = window_cut_tables(plan)
    assert [t.window_id for t in tables] == [
        "dining-west",
        "dining-middle",
        "dining-east",
        "dining-side",
        "living-west",
        "living-middle",
        "living-east",
    ]
    dining_west = tables[0]
    assert dining_west.height == parse_inches("62 1/2")
    assert dining_west.width == parse_inches("20 7/8")
    assert dining_west.meeting == parse_inches("31 1/2")
    parts = {row.name: row for row in dining_west.parts}
    assert parts["Stiles"].length == parse_inches("62 1/4")
    assert parts["Stiles"].width == parse_inches("2 1/8")
    assert parts["Stiles"].quantity == 2
    assert parts["Top Rail"].length == parse_inches("16 3/8")
    assert parts["Top Rail"].width == parse_inches("2 1/8")
    assert parts["Top Rail"].quantity == 1
    assert parts["Meeting rail"].width == parse_inches("1 1/4")
    assert parts["Bottom rail"].width == parse_inches("3 1/2")
    living_middle = next(t for t in tables if t.window_id == "living-middle")
    assert living_middle.width == parse_inches("42")
    rails = {row.name: row for row in living_middle.parts}
    assert rails["Top Rail"].length == parse_inches("37 3/8")
    assert rails["Stiles"].width == parse_inches("2 3/16")
    dining_side = next(t for t in tables if t.window_id == "dining-side")
    side_parts = {row.name: row for row in dining_side.parts}
    assert dining_side.width == parse_inches("40")
    assert dining_side.meeting == parse_inches("32 3/4")
    assert side_parts["Top Rail"].length == parse_inches("35 1/2")
    assert side_parts["Stiles"].width == parse_inches("2 1/8")
    living_west = next(t for t in tables if t.window_id == "living-west")
    west_parts = {row.name: row for row in living_west.parts}
    assert living_west.meeting == parse_inches("32")
    assert west_parts["Top Rail"].length == parse_inches("16 3/8")
    assert west_parts["Stiles"].width == parse_inches("2 3/16")


def test_handwritten_cuts_have_no_window_completion() -> None:
    plan = optimize(load_problem(CRAFTSMANBLOG))
    assert summarize_window_completion(plan) is None
    assert window_completion_lines(plan) == []
    assert window_cut_tables(plan) == []


def test_live_twelve_foot_boards_park_small_rails_in_remnant() -> None:
    plan = optimize(load_problem(LIVE))
    remnant_start = parse_inches("124 3/4")
    remnant_len = parse_inches("19 1/4")
    for stock_id in ("board-a", "board-b"):
        placed = [p for p in plan.placements if p.stock_id == stock_id]
        remnant_parts = [p for p in placed if p.length_offset >= remnant_start]
        for piece in remnant_parts:
            assert piece.cut.length <= remnant_len
        long_rails = [
            p
            for p in placed
            if p.cut.length >= parse_inches("36")
        ]
        for piece in long_rails:
            assert piece.length_offset < remnant_start
            assert piece.cut.length > remnant_len


def test_used_stock_rows_are_used_boards_in_file_order() -> None:
    live = optimize(load_problem(LIVE))
    rows = used_stock_rows(live)
    assert [row.id for row in rows] == [
        "board-a",
        "board-b",
        "board-c",
        "board-d",
        "board-e",
    ]
    assert rows[0].width == parse_inches("7 3/8")
    assert rows[0].length == parse_inches("144")
    assert "board-f" not in {row.id for row in rows}

    fixture = optimize(load_problem(CRAFTSMANBLOG))
    assert used_stock_rows(fixture)
    assert all(row.id in {"board-a", "board-b", "board-c"} for row in used_stock_rows(fixture))


def test_frame_assemblies_dining_west_glass_and_living_west_width() -> None:
    plan = optimize(load_problem(LIVE))
    frames = {frame.window_id: frame for frame in frame_assemblies(plan)}
    assert list(frames) == [
        "dining-west",
        "dining-middle",
        "dining-east",
        "dining-side",
        "living-west",
        "living-middle",
        "living-east",
    ]
    dining = frames["dining-west"]
    assert dining.outer_width == parse_inches("20 5/8")
    assert dining.outer_height == parse_inches("62 1/4")
    assert dining.stile == parse_inches("2 1/8")
    assert dining.meeting == parse_inches("31 1/2")
    upper, lower = dining.glass
    assert upper.name == "Upper"
    assert lower.name == "Lower"
    assert upper.width == parse_inches("16 3/4")
    assert lower.width == parse_inches("16 3/4")
    assert upper.height == parse_inches("28 1/2")
    assert lower.height == parse_inches("27 5/8")

    living = frames["living-west"]
    assert living.stile == parse_inches("2 3/16")
    assert living.meeting == parse_inches("32")
    assert living.glass[0].width == dining.glass[0].width
    assert living.glass[0].height != dining.glass[0].height
    assert living.glass[1].height != dining.glass[1].height


def test_handwritten_cuts_have_no_frame_assemblies() -> None:
    plan = optimize(load_problem(CRAFTSMANBLOG))
    assert frame_assemblies(plan) == []
    assert glass_order(plan) == []


def test_meeting_rail_false_omits_the_piece_and_one_glass_lite(tmp_path: Path) -> None:
    path = tmp_path / "single.yaml"
    path.write_text(
        "\n".join(
            [
                'kerf: "1/8"',
                'expansion: "1/4"',
                "parts:",
                '  stile: {width: "2 1/8"}',
                '  top_rail: {width: "2 1/8"}',
                '  bottom_rail: {width: "3 1/2"}',
                "stock:",
                '  - {id: board-f, width: "4 3/4", length: "97 1/2"}',
                "windows:",
                '  - {id: master-bathroom, height: "32", width: "20", meeting_rail: false}',
            ]
        ),
        encoding="utf-8",
    )
    problem = load_problem(path)
    assert [cut.name for cut in problem.cuts] == [
        "master-bathroom Stiles",
        "master-bathroom Top Rail",
        "master-bathroom Bottom rail",
    ]
    stile, top, bottom = problem.cuts
    assert stile.quantity == 2
    assert stile.length == parse_inches("31 3/4")
    assert stile.width == parse_inches("2 1/8")
    assert top.length == parse_inches("15 1/2")
    assert top.width == parse_inches("2 1/8")
    assert bottom.length == parse_inches("15 1/2")
    assert bottom.width == parse_inches("3 1/2")
    assert problem.windows[0].meeting_rail is False

    plan = optimize(problem)
    assert plan.unplaced == []
    frame = frame_assemblies(plan)[0]
    assert frame.meeting_rail is None
    assert frame.meeting is None
    assert frame.outer_width == parse_inches("19 3/4")
    assert frame.outer_height == parse_inches("31 3/4")
    assert len(frame.glass) == 1
    glass = frame.glass[0]
    assert glass.name == "Glass"
    assert glass.width == parse_inches("15 7/8")
    assert glass.height == parse_inches("26 1/2")
    order = glass_order(plan)
    assert [(row.width, row.height, row.quantity) for row in order] == [
        (parse_inches("15 7/8"), parse_inches("26 1/2"), 1)
    ]
    table = window_cut_tables(plan)[0]
    assert table.meeting is None
    assert "Meeting rail" not in {row.name for row in table.parts}


def test_missing_meeting_rail_width_is_still_required(tmp_path: Path) -> None:
    path = tmp_path / "needs-meeting.yaml"
    path.write_text(
        "\n".join(
            [
                "parts:",
                '  stile: {width: "2 1/8"}',
                '  top_rail: {width: "2 1/8"}',
                '  bottom_rail: {width: "3 1/2"}',
                "stock:",
                '  - {id: board-f, width: "4 3/4", length: "97 1/2"}',
                "windows:",
                '  - {id: w1, height: "32", width: "20"}',
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="meeting_rail"):
        load_problem(path)


def test_master_bathroom_example_is_a_single_lite() -> None:
    problem = load_problem(MASTER_BATHROOM)
    assert [stock.id for stock in problem.stock] == [
        "board-i",
        "board-g",
        "board-h",
    ]
    assert {cut.name for cut in problem.cuts} == {
        "master-bathroom Stiles",
        "master-bathroom Top Rail",
        "master-bathroom Bottom rail",
    }
    plan = optimize(problem)
    assert plan.unplaced == []
    frame = frame_assemblies(plan)[0]
    assert frame.glass[0].width == parse_inches("15 7/8")
    assert frame.glass[0].height == parse_inches("26 1/2")


def test_glass_order_groups_shared_pane_sizes() -> None:
    plan = optimize(load_problem(LIVE))
    rows = glass_order(plan)
    by_size = {(row.width, row.height): row.quantity for row in rows}
    dining_upper = (parse_inches("16 3/4"), parse_inches("28 1/2"))
    dining_lower = (parse_inches("16 3/4"), parse_inches("27 5/8"))
    assert by_size[dining_upper] == 2
    assert by_size[dining_lower] == 2
    assert sum(row.quantity for row in rows) == 14
    heights = [row.height for row in rows]
    assert heights == sorted(heights, reverse=True)


_INTERIOR_PARTS = [
    '  stile: {width: "1 1/2"}',
    '  top_rail: {width: "1 3/4"}',
    '  bottom_rail: {width: "2"}',
]


def _write_interior(path: Path, extra_windows: list[str], parts_lines: list[str] | None = None) -> None:
    parts = parts_lines or _INTERIOR_PARTS
    windows = [
        '  - {id: narrow, height: "20", width: "16"}',
        *extra_windows,
    ]
    path.write_text(
        "\n".join(
            [
                "type: interior-storm",
                'kerf: "1/8"',
                'expansion: "1/4"',
                "parts:",
                *parts,
                "stock:",
                '  - {id: board-1, width: "6", length: "96"}',
                "windows:",
                *windows,
            ]
        ),
        encoding="utf-8",
    )


def test_interior_storm_uses_one_width_and_shortens_rails(tmp_path: Path) -> None:
    path = tmp_path / "interior.yaml"
    _write_interior(
        path,
        ['  - {id: wider, height: "20", width: "16 1/8"}'],
    )
    problem = load_problem(path)
    assert all(window.meeting_rail is False and window.meeting is None for window in problem.windows)
    pieces = expand_cuts(problem.cuts)
    assert len(pieces) == 8
    assert not any("Meeting" in piece.name for piece in pieces)

    narrow = [piece for piece in pieces if piece.window_id == "narrow"]
    wider = [piece for piece in pieces if piece.window_id == "wider"]
    narrow_stiles = [piece for piece in narrow if piece.name.endswith("Stiles")]
    wider_stiles = [piece for piece in wider if piece.name.endswith("Stiles")]
    narrow_top = next(piece for piece in narrow if piece.name.endswith("Top Rail"))
    narrow_bottom = next(piece for piece in narrow if piece.name.endswith("Bottom rail"))
    wider_rails = [
        piece
        for piece in wider
        if piece.name.endswith("Top Rail") or piece.name.endswith("Bottom rail")
    ]
    assert len(narrow_stiles) == 2
    assert len(wider_rails) == 2
    assert narrow_stiles[0].width == parse_inches("1 1/2")
    assert narrow_stiles[0].length == parse_inches("19 3/4")
    assert narrow_top.width == parse_inches("1 3/4")
    assert narrow_bottom.width == parse_inches("2")
    assert narrow_top.length == parse_inches("12 3/4")
    assert narrow_bottom.length == parse_inches("12 3/4")
    assert wider_stiles[0].width == parse_inches("1 1/2")
    assert wider_stiles[0].length == parse_inches("19 3/4")
    assert {piece.length for piece in wider_rails} == {parse_inches("12 7/8")}
    assert next(piece for piece in wider if piece.name.endswith("Top Rail")).width == parse_inches("1 3/4")

    plan = optimize(problem)
    frame = next(item for item in frame_assemblies(plan) if item.window_id == "narrow")
    assert frame.meeting_rail is None
    assert frame.glass == ()
    assert frame.outer_height == parse_inches("19 3/4")
    assert frame.outer_width == parse_inches("15 3/4")


def test_interior_meeting_rail_comes_from_yaml(tmp_path: Path) -> None:
    path = tmp_path / "with-meeting.yaml"
    _write_interior(
        path,
        ['  - {id: glazed, height: "20", width: "16", meeting: "10"}'],
        [
            *_INTERIOR_PARTS,
            '  meeting_rail: {width: "1 1/4"}',
        ],
    )
    problem = load_problem(path)
    glazed = next(window for window in problem.windows if window.id == "glazed")
    assert glazed.meeting_rail is True
    assert glazed.meeting == parse_inches("10")
    meeting = next(piece for piece in problem.cuts if piece.name.endswith("Meeting rail"))
    assert meeting.width == parse_inches("1 1/4")
    assert meeting.length == parse_inches("12 3/4")
    plan = optimize(problem)
    frame = next(item for item in frame_assemblies(plan) if item.window_id == "glazed")
    assert frame.meeting_rail == parse_inches("1 1/4")
    assert frame.meeting == parse_inches("10")
    assert frame.glass == ()

    missing = tmp_path / "missing-meeting.yaml"
    _write_interior(
        missing,
        ['  - {id: glazed, height: "20", width: "16", meeting_rail: true}'],
    )
    with pytest.raises(ValueError, match="meeting_rail"):
        load_problem(missing)

    unknown = tmp_path / "unknown.yaml"
    unknown.write_text(
        missing.read_text(encoding="utf-8").replace("interior-storm", "casement"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="type"):
        load_problem(unknown)


def test_interior_example_cut_list_and_pdf(tmp_path: Path) -> None:
    problem = load_problem(INTERIOR)
    pieces = expand_cuts(problem.cuts)
    assert len(pieces) == 24
    assert {piece.width for piece in pieces} == {parse_inches("1 1/2")}
    rails = [
        piece
        for piece in pieces
        if piece.name.endswith("Top Rail") or piece.name.endswith("Bottom rail")
    ]
    stiles = [piece for piece in pieces if piece.name.endswith("Stiles")]
    assert len(rails) == 12
    assert {piece.length for piece in rails} == {parse_inches("31 7/8")}
    assert Counter(piece.length for piece in stiles) == {
        parse_inches("52"): 6,
        parse_inches("52 3/8"): 2,
        parse_inches("52 1/8"): 4,
    }

    plan = optimize(problem)
    assert plan.unplaced == []
    assert {piece.stock_id for piece in plan.placements} == {"PA", "PB", "PC"}
    frames = frame_assemblies(plan)
    assert len(frames) == 6
    assert all(frame.glass == () for frame in frames)
    by_id = {frame.window_id: frame for frame in frames}
    assert by_id["mbr-west"].outer_width == parse_inches("34 7/8")
    assert by_id["mbr-west"].outer_height == parse_inches("52")
    assert by_id["mbr-side"].outer_height == parse_inches("52 3/8")
    assert by_id["ebr-west"].outer_height == parse_inches("52 1/8")

    out = tmp_path / "interior_storm.pdf"
    write_pdf(plan, out)
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    assert b"mbr-west" in data
    assert b"No rabbet and no glass." in data
    assert b"3 mil plastic film" in data
    assert b"double-sided tape" in data
    assert b"Foam weatherstripping" in data
    assert b"Glass to order" not in data
    assert b"Rabbet" not in data
    assert b"Meeting rail" not in data

    live = load_problem(LIVE)
    live_pieces = expand_cuts(live.cuts)
    assert len(live_pieces) == 35
    living = next(piece for piece in live_pieces if piece.name == "living-west Stiles")
    assert living.width == parse_inches("2 3/16")
