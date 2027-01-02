"""Command line interface."""

import json
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from vibe_embroidery.cli import main
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.project_io import load_project
from vibe_embroidery.core.stitchplan import PlanStep, StitchPlan, StitchRun
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.formats import WriteOptions, read_design, write_design
from vibe_embroidery.lettering.monogram import spec_from_recipe


@pytest.fixture
def picture(tmp_path):
    image = Image.new("RGB", (400, 400), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((50, 50, 350, 350), fill=(200, 20, 30))
    image.save(tmp_path / "square.png")
    return tmp_path / "square.png"


def test_monogram_in_all_formats(tmp_path, capsys):
    names = ("m.jef", "m.dst", "m.vemb", "m.png", "m.pdf")
    arguments = ["monogram", "ABC", *(str(tmp_path / n) for n in names)]
    arguments += ["--layout", "classic", "--font", "montserrat bold", "--size", "40"]
    arguments += ["--thread", "225", "--thread", "#112233", "--frame", "double-circle"]
    assert main(arguments) == 0
    assert "checked by reading back" in capsys.readouterr().out
    assert read_design(tmp_path / "m.jef").plan.stats.colour_changes >= 1
    project = load_project(tmp_path / "m.vemb")
    (group,) = project.groups.values()
    spec = spec_from_recipe(group.recipe)
    assert (spec.text, spec.font) == ("ABC", "Montserrat|Bold")
    assert spec.threads[1].hex == "#112233"
    with Image.open(tmp_path / "m.png") as image:
        assert image.width > 500
    assert (tmp_path / "m.pdf").read_bytes().startswith(b"%PDF")


def test_picture_as_applique(tmp_path, picture, capsys):
    outputs = [tmp_path / "p.jef", tmp_path / "p.svg"]
    command = ["picture", str(picture), *map(str, outputs), "--width", "80", "--applique"]
    assert main(command) == 0
    plan = read_design(outputs[0]).plan
    assert len(plan.colour_blocks) == 3
    assert plan.bounds.width == pytest.approx(83.5, abs=1.5)  # including the border
    drawing = outputs[1].read_text(encoding="utf-8")
    width = float(re.search(r"\((\d+) x \d+ mm\)", drawing).group(1))
    assert width == pytest.approx(80, abs=1.1)
    assert "single colour" in capsys.readouterr().err


def test_reopening_applique_project_keeps_the_stitch_plan(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples" / "segelboot.svg"
    project = str(tmp_path / "boat.vemb")
    first, second = tmp_path / "first.jef", tmp_path / "second.jef"
    assert main(["picture", str(source), project, str(first), "--applique", "--width", "80"]) == 0
    assert main(["convert", project, str(second)]) == 0
    before, after = read_design(first).plan, read_design(second).plan
    np.testing.assert_array_equal(before.flat.xy, after.flat.xy)
    np.testing.assert_array_equal(before.flat.block, after.flat.block)


def test_line_drawing(tmp_path, capsys):
    image = Image.new("L", (400, 400), 255)
    ImageDraw.Draw(image).ellipse((40, 40, 360, 360), outline=0, width=4)
    image.save(tmp_path / "ring.png")
    command = ["picture", str(tmp_path / "ring.png"), str(tmp_path / "ring.dst"), "--lines"]
    assert main(command) == 0
    assert read_design(tmp_path / "ring.dst").plan.stats.bounds.width == pytest.approx(100, abs=2)


def test_min_area_filters_lines_in_exported_files(tmp_path):
    image = Image.new("L", (480, 360), 255)
    image.paste(0, (24, 24, 456, 42))  # 36 x 1.5 mm
    image.paste(0, (216, 288, 264, 306))  # 4 x 1.5 mm
    source = tmp_path / "lines.png"
    image.save(source)
    for minimum, expected_height in (("0.2", 22), ("20", 0)):
        paths = [tmp_path / f"lines-{minimum}.{suffix}" for suffix in ("jef", "dst")]
        command = ["picture", str(source), *map(str, paths), "--lines", "--keep-margins"]
        assert main([*command, "--width", "40", "--min-area", minimum]) == 0
        for path in paths:
            bounds = read_design(path).plan.bounds
            assert bounds.height == pytest.approx(expected_height, abs=0.5)
            assert bounds.width == pytest.approx(36, abs=0.5)


def test_default_min_area_depends_on_picture_mode(tmp_path):
    image = Image.new("L", (480, 360), 255)
    image.paste(0, (24, 24, 456, 42))
    image.paste(0, (210, 288, 234, 294))  # 1 mm2, between the two defaults
    source = tmp_path / "detail.png"
    image.save(source)
    for mode, expected_height in ((["--lines"], 22), ([], 1.5)):
        path = tmp_path / "detail.dst"
        assert (
            main(["picture", str(source), str(path), "--width", "40", "--keep-margins", *mode]) == 0
        )
        assert read_design(path).plan.bounds.height == pytest.approx(expected_height, abs=0.5)


def test_empty_result_does_not_replace_a_design(tmp_path, capsys):
    image = Image.new("RGB", (120, 120), "red")
    image.paste("blue", (60, 0, 120, 120))
    path = tmp_path / "halves.png"
    image.save(path)
    target = tmp_path / "previous.jef"
    target.write_bytes(b"keep")
    command = ["picture", str(path), str(target), "--width", "10", "--min-area", "60"]
    assert main(command) == 1
    assert "nothing to sew" in capsys.readouterr().err
    assert target.read_bytes() == b"keep"


def test_info(tmp_path, capsys):
    path = tmp_path / "x.jef"
    main(["monogram", "Hi", str(path)])
    capsys.readouterr()
    assert main(["info", str(path)]) == 0
    text = capsys.readouterr().out
    assert "stitches" in text
    assert "hoop code" in text
    assert main(["info", "--json", str(path)]) == 0
    (data,) = json.loads(capsys.readouterr().out)
    assert data["format"] == "JEF"
    assert sum(c["stitches"] for c in data["colours"]) == data["stitches"]


def test_check_reports_errors_by_exit_status(tmp_path, capsys):
    path = tmp_path / "x.vemb"
    main(["monogram", "Wi", str(path), "--size", "40"])
    assert main(["check", str(path)]) == 0
    capsys.readouterr()
    assert main(["check", str(path), "--hoop", "RE10b"]) == 1
    assert "does not fit" in capsys.readouterr().out


def test_editable_jef_info_and_damaged_input(editable_jef, tmp_path, capsys):
    assert main(["info", "--json", str(editable_jef)]) == 0
    (data,) = json.loads(capsys.readouterr().out)
    assert data["format"] == "JEF+"
    target = tmp_path / "output.jef"
    target.write_bytes(b"keep")
    editable_jef.write_bytes(editable_jef.read_bytes()[:-4])
    assert main(["convert", str(editable_jef), str(target)]) == 1
    assert "damaged JEF" in capsys.readouterr().err
    assert target.read_bytes() == b"keep"


def test_off_centre_machine_file_is_checked_at_its_actual_position(sample_plan, tmp_path, capsys):
    source, target = tmp_path / "off.dst", tmp_path / "off.jef"
    write_design(sample_plan.moved(60, 0), source, WriteOptions(centre=False))
    # A larger hoop takes the design wherever the machine puts it.
    assert main(["check", str(source)]) == 0
    assert "does not start in the middle" not in capsys.readouterr().out
    # DST does not know the middle of the hoop, so this is only a hint.
    assert main(["check", str(source), "--hoop", "RE20b"]) == 0
    assert "warning: The file does not start in the middle" in capsys.readouterr().out
    assert main(["convert", str(source), str(target), "--no-centre"]) == 0
    assert read_design(target).info.hoop_code == 4
    capsys.readouterr()
    assert main(["check", str(target), "--hoop", "RE20b"]) == 1
    assert "current position" in capsys.readouterr().out
    assert main(["convert", str(source), str(target), "--hoop", "RE20b"]) == 0
    assert main(["check", str(target), "--hoop", "RE20b"]) == 0


def test_dst_that_fits_no_hoop_at_its_position_gives_a_hint(sample_plan, tmp_path, capsys):
    write_design(sample_plan.moved(200, 0), tmp_path / "far.dst", WriteOptions(centre=False))
    assert main(["check", str(tmp_path / "far.dst")]) == 0
    assert "warning: The file does not start in the middle" in capsys.readouterr().out


def test_wide_design_with_the_ambiguous_hoop_code_is_no_error(tmp_path, capsys):
    # Code 4 stands for 200 x 200 or 230 x 200 mm, depending on the source.
    points = np.array([[-112, -95], [112, 95]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    write_design(plan, tmp_path / "wide.jef")
    assert read_design(tmp_path / "wide.jef").info.hoop_code == 4
    assert main(["check", str(tmp_path / "wide.jef")]) == 0
    output = capsys.readouterr().out
    assert "does not fit" not in output
    # The SQ20b of the MC 550E has the same number, but is too small.
    assert "warning: Depending on the source, hoop number 4 stands for SQ20b (200 x 200" in output
    assert "or for 230 x 200 mm. At its position the design is too wide for the SQ20b." in output
    assert main(["check", str(tmp_path / "wide.jef"), "--hoop", "SQ20b"]) == 1
    assert "Depending on the source" not in capsys.readouterr().out


def test_no_remark_about_the_larger_size_if_the_design_fits(sample_plan, tmp_path, capsys):
    write_design(sample_plan, tmp_path / "small.jef", WriteOptions(hoop_code=4))
    assert main(["check", str(tmp_path / "small.jef")]) == 0
    assert "Depending on the source" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("learned", "width", "height", "status"),
    [
        ("RE36b", 220, 0, 0),
        ("RE36b", 232, 0, 1),
        ("RE36b", 100, 300, 0),
        ("MB_M1", 232, 0, 0),
        ("MB_M1", 100, 300, 1),
    ],
)
def test_learned_code_four_only_extends_the_check_for_a_fitting_hoop(
    tmp_path, capsys, learned, width, height, status
):
    Config(hoop_codes={learned: 4}).save()
    points = np.linspace([0, 0], [width, height], 101)
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    path = tmp_path / "learned.jef"
    write_design(plan, path, WriteOptions(hoop_code=4))
    assert main(["check", str(path)]) == status
    assert ("too wide for the SQ20b" in capsys.readouterr().out) == (width > 200)
    assert main(["check", str(path), "--hoop", "SQ20b"]) == 1
    assert "Depending on the source" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("left", "right", "status"),
    [(-70, 110, 0), (-115, 115, 0), (-114, 116, 1), (-116, 116, 1)],
)
def test_code_four_checks_the_field_at_the_saved_position(tmp_path, capsys, left, right, status):
    points = np.array([[left, 0], [right, 0]])
    plan = StitchPlan.from_steps([PlanStep(janome_chart()[0], StitchRun(points))])
    path = tmp_path / "field.jef"
    write_design(plan, path, WriteOptions(centre=False, hoop_code=4))
    assert main(["check", str(path)]) == status
    remarks = [line.split(":")[0].strip() for line in capsys.readouterr().out.splitlines()[1:]]
    assert remarks == sorted(remarks, key=["error", "warning", "info"].index)
    assert main(["check", str(path), "--hoop", "SQ20b"]) == 1
    assert main(["check", str(path), "--hoop", "MB_M1"]) == 0


@pytest.mark.parametrize("code", [2, 4, 15, 41])
def test_check_uses_the_hoop_in_the_file_unless_overridden(sample_plan, tmp_path, capsys, code):
    source = tmp_path / "off.jef"
    # The design fits when centred. Its saved position requires a larger hoop.
    offset = (0, -110) if code in (4, 41) else (60, 0)
    write_design(sample_plan.moved(*offset), source, WriteOptions(hoop_code=code, centre=False))
    assert main(["check", str(source)]) == 1
    assert "current position" in capsys.readouterr().out
    assert main(["check", str(source), "--hoop", "RE36b"]) == 0


def test_check_uses_learned_jef_plus_hoop_when_unambiguous(editable_jef, capsys):
    Config(hoop_codes={"C": 42}).save()
    assert main(["check", str(editable_jef)]) == 1
    assert "does not fit into the hoop C" in capsys.readouterr().out
    Config(hoop_codes={"C": 42, "SQ14b": 42}).save()
    assert main(["check", str(editable_jef)]) == 0


def test_check_warns_about_a_missing_hoop_number(sample_plan, tmp_path, capsys):
    source = tmp_path / "unconfirmed.jef"
    write_design(sample_plan, source, WriteOptions(hoop_code=65535))
    assert main(["check", str(source)]) == 0
    output = capsys.readouterr().out
    assert "placeholder 65535" in output and "no problems found" not in output


def test_convert_keeps_the_design(tmp_path, capsys):
    main(["monogram", "Hi", str(tmp_path / "a.jef")])
    copies = [str(tmp_path / "b.dst"), str(tmp_path / "c.jef")]
    assert main(["convert", str(tmp_path / "a.jef"), *copies, "--no-trims"]) == 0
    plans = [read_design(tmp_path / n).plan for n in ("a.jef", "b.dst", "c.jef")]
    assert len({len(plan.flat) for plan in plans}) == 1
    # Readers and machines treat long jumps as cuts, so only the bytes show the difference.
    cut = b"\x80\x02\x00\x00" * 3
    assert cut in (tmp_path / "a.jef").read_bytes()
    assert cut not in (tmp_path / "c.jef").read_bytes()


def test_undocumented_hoop_gives_a_warning(tmp_path, capsys):
    command = ["monogram", "I", str(tmp_path / "i.jef"), "--size", "300", "--hoop", "RE36b"]
    assert main(command) == 0
    assert "no JEF code is known" in capsys.readouterr().err
    config = Config(hoop_codes={"RE36b": 77})
    config.save()
    assert main(command) == 0
    assert "no JEF code" not in capsys.readouterr().err
    assert read_design(tmp_path / "i.jef").info.hoop_code == 77


@pytest.mark.parametrize("what", ["hoops", "fabrics", "threads", "fonts"])
def test_lists(what, capsys):
    assert main(["list", what]) == 0
    assert len(capsys.readouterr().out.splitlines()) >= 7


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["info", "missing.jef"], "missing.jef"),
        (["monogram", "AB", "x.jef", "--layout", "round"], "three letters"),
        (["monogram", "AB", "x.xyz"], "unsupported output type"),
        (["monogram", "AB", "x.svg"], "no appliques"),
        (["monogram", "AB", "missing/sheet.pdf"], "sheet.pdf"),
        (["monogram", "AB", "x.jef", "--font", "nonsense"], "unknown font"),
    ],
)
def test_errors_are_readable(arguments, message, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(arguments) == 1
    assert message in capsys.readouterr().err


def test_wrong_arguments(capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["monogram", "AB", "x.jef", "--thread", "purple"])
    assert stopped.value.code == 2
    assert "Janome thread number" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--width", "0"),
        ("--width", "-1"),
        ("--scale", "nan"),
        ("--colours", "-1"),
        ("--min-area", "-1"),
    ],
)
def test_invalid_picture_options_are_rejected_before_loading(flag, value, capsys):
    with pytest.raises(SystemExit) as stopped:
        main(["picture", "missing.png", "out.jef", flag, value])
    assert stopped.value.code == 2
    assert flag in capsys.readouterr().err
