"""DST and JEF: round trips, header fields and damaged files."""

import contextlib
import io
import struct

import numpy as np
import pystitch
import pytest

from vibe_embroidery.core.document import document_from_plan
from vibe_embroidery.core.elements import rotation
from vibe_embroidery.core.hoops import get_hoop
from vibe_embroidery.core.stitchplan import Lead, PlanStep, StitchPlan, StitchRun
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats import (
    FORMATS,
    FormatError,
    WriteOptions,
    encode_design,
    format_for_path,
    read_design,
    write_design,
)
from vibe_embroidery.formats.base import ascii_name, plan_to_pattern, verify_written

JEF, DST = FORMATS


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
@pytest.mark.parametrize("trims", [True, False])
@pytest.mark.parametrize("centre", [True, False])
def test_round_trip_keeps_every_stitch(sample_plan, file_format, trims, centre):
    options = WriteOptions(name="Test", trims=trims, centre=centre)
    data, report = encode_design(sample_plan, file_format, options)
    again = file_format.decode(data, "Test").plan
    assert report.stitches == len(sample_plan.flat) == len(again.flat)
    offset = np.array(sample_plan.bounds.centre) if centre else np.zeros(2)
    assert np.abs(again.flat.xy - (sample_plan.flat.xy - offset)).max() <= 0.11
    assert len(again.colour_blocks) == 3


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
@pytest.mark.parametrize("centre", [True, False])
@pytest.mark.parametrize("quarters", [1, 2, 3])
def test_quarter_turns_keep_the_distances_of_all_stitches(rng, file_format, centre, quarters):
    # The middle of this design is at (17.5, 10) units. After one or three quarter turns,
    # every single stitch lies exactly between two units.
    points = np.vstack([[[0, 0], [35, 20]], rng.integers((0, 0), (36, 21), (300, 2))]) / 10
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    document = document_from_plan(plan, "")
    ids = [e.id for e in document.elements]
    turn = rotation(90 * quarters, document.bounds_of(ids).centre)
    turned = Planner().plan(document.transform(ids, turn))
    data, _ = encode_design(turned, file_format, WriteOptions(centre=centre))
    found = np.diff(file_format.decode(data, "").plan.flat.xy, axis=0)
    np.testing.assert_allclose(found, np.diff(points, axis=0) @ turn[:, :2].T, atol=1e-9)


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
@pytest.mark.parametrize("shift", [-0.05, 0.05, 2.45])
def test_centring_on_half_units_keeps_the_whole_design_in_the_hoop(file_format, shift):
    points = np.array([[-100, -25], [0, 0], [100, 25]]) + np.array([shift, -shift])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, _ = encode_design(plan, file_format, WriteOptions(hoop=get_hoop("SQ20b")))
    result = file_format.decode(data, "").plan
    np.testing.assert_array_equal(result.flat.xy, [[-100, -25], [0, 0], [100, 25]])
    if file_format == JEF:
        assert struct.unpack_from("<4i", data, 36) == (1000, 250, 1000, 250)


@pytest.mark.parametrize("centre", [True, False])
def test_jef_hoop_and_extents_follow_the_rounded_stitches(centre):
    points = np.array([[-25.05, -25.05], [25.01, 25.01]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, report = encode_design(plan, JEF, WriteOptions(centre=centre))
    np.testing.assert_array_equal(JEF.decode(data).plan.flat.xy, [[-25, -25], [25, 25]])
    assert report.hoop.code == 1
    assert struct.unpack_from("<4i", data, 36) == (250,) * 4
    assert struct.unpack_from("<4i", data, 68) == (0,) * 4


def test_centred_header_uses_the_span_of_the_rounded_stitches():
    points = np.array([[-2.06, -2.26], [2.06, 2.26]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, _ = encode_design(plan, JEF, WriteOptions())
    assert struct.unpack_from("<4i", data, 36) == (21, 23, 21, 23)


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
def test_centring_an_odd_span_is_stable_across_exports(file_format):
    points = np.array([[-15.1, 0], [0, 0], [14.8, 0.1]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, _ = encode_design(plan, file_format, WriteOptions())
    first = file_format.decode(data, "").plan
    data, _ = encode_design(first, file_format, WriteOptions())
    second = file_format.decode(data, "").plan
    np.testing.assert_array_equal(second.flat.xy, first.flat.xy)
    assert first.bounds.required_field(centre=False) == plan.bounds.required_field(centre=True)


def test_jef_keeps_thread_colours(sample_plan):
    data, _ = encode_design(sample_plan, JEF, WriteOptions())
    threads = [b.thread for b in JEF.decode(data, "").plan.colour_blocks]
    assert threads == [b.thread for b in sample_plan.colour_blocks]


def test_files_of_older_janome_software_are_read(sample_plan):
    # Janome marked its own JEF files with the flags 1 until about 2014.
    data = bytearray(JEF.encode(sample_plan, WriteOptions())[0])
    wanted = JEF.decode(bytes(data)).plan
    struct.pack_into("<I", data, 4, 1)
    design = JEF.decode(bytes(data))
    assert design.info.format == "JEF"
    again = design.plan
    assert np.array_equal(again.flat.xy, wanted.flat.xy)
    assert [b.thread for b in again.colour_blocks] == [b.thread for b in wanted.colour_blocks]


def test_editable_jef_can_be_read_but_not_written(sample_plan, editable_jef):
    design = read_design(editable_jef)
    assert design.info.format == "JEF+"
    assert len(design.plan.flat) == len(sample_plan.flat)
    assert [b.thread for b in design.plan.colour_blocks] == [
        b.thread for b in sample_plan.colour_blocks
    ]
    assert design.info.hoop_code == 42
    with pytest.raises(FormatError, match="unsupported file type"):
        write_design(sample_plan, editable_jef.with_name("new.jef+"))


@pytest.mark.parametrize("cut", [1, 2, 4, 17])
def test_incomplete_jef_stitch_list_is_rejected(editable_jef, cut):
    with pytest.raises(FormatError, match="damaged JEF"):
        JEF.decode(editable_jef.read_bytes()[:-cut])


@pytest.mark.parametrize("share", [0.2, 0.6, 0.999])
def test_incomplete_dst_stitch_list_is_rejected(sample_plan, share):
    data, _ = DST.encode(sample_plan, WriteOptions())
    with pytest.raises(FormatError, match="incomplete stitch list"):
        DST.decode(data[: 512 + int(share * (len(data) - 512))])
    # Other programs append something to the end mark.
    assert len(DST.decode(data + b"\x1a\x00\x00").plan.flat) == len(sample_plan.flat)


def test_jef_stitch_commands_are_checked_up_to_the_end_marker(editable_jef):
    data = editable_jef.read_bytes()
    before = JEF.decode(data).plan
    # Extra JEF+ details after the end must not be interpreted as stitches.
    again = JEF.decode(data + b"\x80\x01\x80\x7f").plan
    np.testing.assert_array_equal(before.flat.xy, again.flat.xy)
    with pytest.raises(FormatError, match="damaged JEF"):
        JEF.decode(data[:-2] + b"\x80\x7f\x00\x00\x80\x10")
    # A displacement containing the same bytes as END is still part of the jump.
    with pytest.raises(FormatError, match="damaged JEF"):
        JEF.decode(data[:-2] + b"\x80\x02\x80\x10")


def stopped_plan():
    """Two pauses on the same thread, then a different thread."""
    line = np.array([[0, 0], [1, 0]])
    return StitchPlan.from_steps(
        PlanStep(janome_chart()[colour], StitchRun(line + i * 2, stop=i in (1, 2)))
        for i, colour in enumerate((0, 0, 0, 1))
    )


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
def test_stops_survive_conversion(file_format):
    data, _ = encode_design(stopped_plan(), file_format, WriteOptions())
    again = file_format.decode(data, "").plan
    assert [b.stitches for b in again.colour_blocks] == [2, 2, 2, 2]
    if file_format is JEF:
        # Neighbouring entries differ, as in all files of Janome.
        assert struct.unpack_from("<4I", data, 0x74) == (1, 0, 1, 2)
        assert [s.run.stop for s in again] == [False, True, True, False]
        assert [s.thread for s in again] == [s.thread for s in stopped_plan()]


def test_repeated_jef_colour_still_means_a_pause():
    data = bytearray(JEF.encode(stopped_plan(), WriteOptions())[0])
    struct.pack_into("<4I", data, 0x74, 1, 1, 1, 2)
    again = JEF.decode(bytes(data)).plan
    assert [s.run.stop for s in again] == [False, True, True, False]


@pytest.mark.parametrize("file_format", FORMATS, ids=lambda f: f.id)
@pytest.mark.parametrize("trims", [True, False])
@pytest.mark.parametrize("edit", ["recolour", "remove_first"])
def test_edited_stops_do_not_create_empty_colour_blocks(file_format, trims, edit):
    steps = list(stopped_plan())
    if edit == "recolour":
        steps[1] = PlanStep(janome_chart()[2], steps[1].run)
    else:
        del steps[0]
    plan = StitchPlan.from_steps(steps)
    data, _ = encode_design(plan, file_format, WriteOptions(trims=trims))
    # Empty blocks disappear on readback. Check the actual number of machine commands.
    if file_format is JEF:
        assert struct.unpack_from("<I", data, 24)[0] == len(plan.colour_blocks)
        again = JEF.decode(data).plan
        assert [s.thread for s in again] == [s.thread for s in plan]
        assert not again.steps[0].run.stop
    else:
        assert int(DST.decode(data).info.fields["CO"]) == len(plan.colour_blocks) - 1


def test_verification_checks_where_colour_changes_happen():
    points = np.array([[0, 0], [1, 0], [2, 0], [3, 0]])

    def split_at(index):
        return StitchPlan.from_steps(
            [
                PlanStep(janome_chart()[i], StitchRun(p))
                for i, p in enumerate(np.split(points, [index]))
            ]
        )

    with pytest.raises(FormatError, match="colour"):
        verify_written(split_at(1), split_at(2), WriteOptions(centre=False))


def test_every_janome_colour_survives_jef():
    chart = janome_chart()
    line = np.array([[0.0, 0.0], [2.0, 0.0], [4.0, 0.0]])
    plan = StitchPlan.from_steps([PlanStep(t, StitchRun(line)) for t in chart])
    data, _ = encode_design(plan, JEF, WriteOptions())
    assert tuple(b.thread for b in JEF.decode(data, "").plan.colour_blocks) == chart


def test_dst_reports_missing_colours(sample_plan):
    data, _ = encode_design(sample_plan, DST, WriteOptions(name="Probe"))
    design = DST.decode(data, "")
    assert not design.info.has_colours
    assert design.info.name == "Probe"


def test_dst_header_has_the_documented_layout(sample_plan):
    data, _ = encode_design(sample_plan, DST, WriteOptions(name="A name that is far too long"))
    header = data[:512]
    fields = header.split(b"\x1a")[0].split(b"\r")
    assert fields[0] == b"LA:A name that is f"[:19]
    assert len(fields[0]) == 3 + 16
    assert [f[:3] for f in fields[1:3]] == [b"ST:", b"CO:"]
    assert int(fields[2][3:]) == 2
    assert header[-1:] == b" "
    assert data[-3:] == b"\x00\x00\xf3"
    assert (len(data) - 512) % 3 == 0


def test_jef_equals_the_reference_library(sample_plan):
    """Centred designs up to 200 x 200 mm must stay byte-identical to pystitch."""
    options = WriteOptions(trims=True, centre=True)
    ours, _ = encode_design(sample_plan, JEF, options)
    stream = io.BytesIO()
    pystitch.write_jef(plan_to_pattern(sample_plan, options), stream, {"trims": True})
    theirs = stream.getvalue()
    # Bytes 8 to 21 hold the current date and time.
    assert ours[:8] + ours[22:] == theirs[:8] + theirs[22:]


def test_jef_header_fields(sample_plan):
    data, report = encode_design(sample_plan, JEF, WriteOptions(hoop=get_hoop("RE20b")))
    offset, _ = struct.unpack_from("<II", data, 0)
    colours, records, hoop = struct.unpack_from("<III", data, 24)
    assert colours == 3
    assert offset == 0x74 + 8 * colours
    assert hoop == 2 == report.hoop.code
    # Stitches count once, jumps and colour changes twice, plus the end marker.
    body, count, position = data[offset:], 0, 0
    while body[position : position + 2] != b"\x80\x10":
        long_record = body[position] == 0x80
        count += 2 if long_record else 1
        position += 4 if long_record else 2
    assert records == count + 1


def test_jef_extents_of_an_off_centre_design(sample_plan):
    data, _ = encode_design(sample_plan, JEF, WriteOptions(centre=False))
    left, top, right, bottom = struct.unpack_from("<4i", data, 36)
    b = sample_plan.bounds
    expected = [round(v * 10) for v in (-b.min_x, -b.min_y, b.max_x, b.max_y)]
    assert [left, top, right, bottom] == expected


def test_jef_extents_belong_to_the_stitches_between_two_units():
    points = np.array([[-1.35, -0.75], [2.25, 1.65]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, _ = encode_design(plan, JEF, WriteOptions(centre=False))
    left, top, right, bottom = struct.unpack_from("<4i", data, 36)
    stitches = JEF.decode(data).plan.flat.xy * 10
    np.testing.assert_allclose(stitches, [[-left, -top], [right, bottom]], atol=1e-9)


def test_off_centre_hoop_accounts_for_position():
    points = np.array([[60, -125], [61, -124]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    hoop = get_hoop("RE20b")
    _, centred = encode_design(plan, JEF, WriteOptions(hoop=hoop))
    assert centred.hoop.code == 2
    data, offset = encode_design(plan, JEF, WriteOptions(hoop=hoop, centre=False))
    assert offset.hoop.code == 41  # 122 x 250 mm around the middle of the hoop
    assert struct.unpack_from("<4i", data, 36) == (-600, 1250, 610, -1240)
    assert np.array_equal(JEF.decode(data).plan.flat.xy, points)


def test_learned_hoop_code_is_written():
    points = np.array([[-90.0, -170.0], [90.0, 170.0]])
    steps = [PlanStep(janome_chart()[0], StitchRun(p, Lead.TRIM)) for p in (points[:1], points[1:])]
    plan = StitchPlan.from_steps(steps)
    hoop = get_hoop("RE36b")
    _, unknown = encode_design(plan, JEF, WriteOptions(hoop=hoop))
    assert not unknown.hoop.documented
    data, known = encode_design(
        plan, JEF, WriteOptions(hoop=hoop, learned_hoop_codes={"RE36b": 29})
    )
    assert known.hoop.documented
    assert struct.unpack_from("<I", data, 32)[0] == 29
    assert JEF.decode(data, "").info.hoop_code == 29
    # Real files contain no distances to the edges of larger hoops.
    assert struct.unpack_from("<16i", data, 52) == (-1,) * 16


def test_distances_to_the_hoop_edges_equal_those_of_real_files():
    points = np.array([[-45.0, -70.0], [45.0, 70.0]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    data, _ = encode_design(plan, JEF, WriteOptions(hoop=get_hoop("RE28b")))
    assert struct.unpack_from("<I", data, 32)[0] == 41
    assert struct.unpack_from("<4i", data, 36) == (450, 700, 450, 700)
    assert struct.unpack_from("<8i", data, 52) == (-1,) * 8
    assert struct.unpack_from("<8i", data, 84) == (250, 300, 250, 300) * 2


@pytest.mark.parametrize("code", [-1, 2**32])
def test_invalid_hoop_code_is_reported(sample_plan, code):
    with pytest.raises(FormatError, match="hoop code"):
        encode_design(sample_plan, JEF, WriteOptions(hoop_code=code))


def test_forced_placeholder_is_still_undocumented(sample_plan):
    data, report = encode_design(sample_plan, JEF, WriteOptions(hoop_code=65535))
    assert JEF.decode(data).info.hoop_code == 65535
    assert not report.hoop.documented


def test_long_moves_are_split_into_legal_records():
    points = np.array([[-95.0, -95.0], [95.0, 95.0], [95.0, 60.0]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    for file_format in FORMATS:
        data, _ = encode_design(plan, file_format, WriteOptions())
        assert len(file_format.decode(data, "").plan.flat) == 3


def test_library_reads_our_files(sample_plan, tmp_path):
    for file_format in FORMATS:
        path = tmp_path / f"design{file_format.extension}"
        write_design(sample_plan, path)
        pattern = pystitch.read(str(path))
        assert pattern.count_stitch_commands(pystitch.STITCH) == len(sample_plan.flat)


def test_file_functions(sample_plan, tmp_path):
    path = tmp_path / "design.JEF"
    report = write_design(sample_plan, path)
    assert path.stat().st_size == report.size
    assert read_design(path).info.format == "JEF"
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["design.JEF"]


def test_failed_write_keeps_the_old_file(tmp_path):
    path = tmp_path / "old.jef"
    path.write_bytes(b"precious")
    with pytest.raises(FormatError):
        write_design(StitchPlan(), path)
    assert path.read_bytes() == b"precious"


@pytest.mark.parametrize("name", ["a.pes", "a", "a.jef.txt"])
def test_unknown_extension(name):
    with pytest.raises(FormatError):
        format_for_path(name)


def test_damaged_files_raise_a_clear_error(sample_plan, rng):
    for file_format in FORMATS:
        data, _ = encode_design(sample_plan, file_format, WriteOptions())
        for broken in (b"", b"x" * 40, bytes(600), data[:100]):
            with pytest.raises(FormatError):
                file_format.decode(broken, "")
        for _ in range(200):  # random damage must never crash with another error
            mutated = bytearray(data[: int(rng.integers(120, len(data)))])
            for position in rng.integers(0, len(mutated), 5):
                mutated[position] = int(rng.integers(0, 256))
            with contextlib.suppress(FormatError):
                file_format.decode(bytes(mutated), "")


def test_jef_with_too_few_colours_still_opens(sample_plan):
    data = bytearray(encode_design(sample_plan, JEF, WriteOptions())[0])
    struct.pack_into("<I", data, 24, 1)
    plan = JEF.decode(bytes(data), "").plan
    assert len(plan.colour_blocks) >= 2
    assert len(plan.flat) == len(sample_plan.flat)


def test_ascii_name():
    assert ascii_name("T\u00fcr & Gr\u00f6\u00dfe", 16) == "Tuer _ Groesse"
    assert ascii_name("0123456789abcdefXYZ", 16) == "0123456789abcdef"
