"""Command line interface: inspect, convert and create embroidery files."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from enum import Enum
from pathlib import Path
from typing import Any

from vibe_embroidery import APP_NAME, __version__
from vibe_embroidery.core.checks import Issue, Severity, check_plan, most_severe_first
from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document, Group, document_from_plan
from vibe_embroidery.core.elements import CoverStitch, Element, ShapeElement, new_id
from vibe_embroidery.core.errors import AppError
from vibe_embroidery.core.fabrics import FABRICS
from vibe_embroidery.core.hoops import (
    DEFAULT_HOOP_ID,
    HOOPS,
    JEF_PLACEHOLDER,
    SQ20B,
    WIDE_CODE_4,
    get_hoop,
    hoop_for_jef_code,
    smallest_hoop,
)
from vibe_embroidery.core.project_io import EXTENSION, load_project, save_project
from vibe_embroidery.core.stitchplan import StitchPlan
from vibe_embroidery.core.threads import Thread, janome_chart
from vibe_embroidery.digitize.planner import Planner
from vibe_embroidery.formats import FORMATS, FileInfo, WriteOptions, read_design, write_design
from vibe_embroidery.formats.cutting import write_cutting_template
from vibe_embroidery.imaging.graphics import Choice, GraphicOptions, build_elements, trace_graphic
from vibe_embroidery.imaging.lineart import (
    LineOptions,
    LineStyle,
    build_line_elements,
    trace_lines,
)
from vibe_embroidery.imaging.loader import crop_margins, load_picture
from vibe_embroidery.imaging.segment import MAX_COLOURS
from vibe_embroidery.lettering.fonts import bundled_fonts, system_fonts
from vibe_embroidery.lettering.frames import FrameShape
from vibe_embroidery.lettering.monogram import (
    FrameStyle,
    Layout,
    LetterStyle,
    MonogramSpec,
    build_monogram,
    spec_to_recipe,
)

_MACHINE = {f.extension for f in FORMATS}
_OUTPUTS = """\
The extension of an output file decides what is written:
  .jef .dst   file for the embroidery machine
  .vemb       project that can be changed later
  .png        picture of the design
  .pdf        worksheet with the colour sequence
  .svg        cutting template for applique fabric in original size"""


class CommandError(AppError):
    """A command cannot be carried out."""


# Reading and writing -----------------------------------------------------------


def _load(path: Path, *, centre: bool = False) -> tuple[Document, StitchPlan, FileInfo | None]:
    if path.suffix.lower() == EXTENSION:
        document = load_project(path)
        return document, Planner().plan(document), None
    design = read_design(path)
    plan = design.plan
    document = document_from_plan(plan, path.stem)
    fields = plan.bounds.required_field(centre), plan.bounds.required_field(centre=True)
    hoop = smallest_hoop(*fields[0]) or smallest_hoop(*fields[1])
    return replace(document, hoop_id=hoop.id if hoop else DEFAULT_HOOP_ID), plan, design.info


def _write(document: Document, plan: StitchPlan, path: Path, options: argparse.Namespace) -> None:
    extension = path.suffix.lower()
    if extension in _MACHINE:
        report = write_design(
            plan,
            path,
            WriteOptions(
                name=path.stem,
                trims=not options.no_trims,
                centre=not options.no_centre,
                hoop=document.hoop,
                learned_hoop_codes=Config.load().hoop_codes,
                hoop_code=options.hoop_code,
            ),
        )
        if report.hoop is not None and not report.hoop.documented:
            print(
                f"warning: no JEF code is known for the hoop {document.hoop.label}. "
                "The machine may not show the file. See --hoop-code.",
                file=sys.stderr,
            )
        print(f"{path}: {report.stitches} stitches, checked by reading back")
    elif extension == EXTENSION:
        save_project(document, path)
        print(f"{path}: project")
    elif extension == ".png":
        _write_picture(document, plan, path, options)
    elif extension == ".pdf":
        _write_worksheet(document, plan, path)
    elif extension == ".svg":
        _write_template(document, path)
    else:
        raise CommandError("unsupported output type: {extension}", extension=extension or "-")


def _qt() -> Any:
    """Qt is only started for pictures and documents, and does not need a screen."""
    from PySide6.QtGui import QGuiApplication  # noqa: PLC0415

    from vibe_embroidery.ui import i18n  # noqa: PLC0415

    if sys.platform != "win32" and not {"DISPLAY", "WAYLAND_DISPLAY"} & set(os.environ):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QGuiApplication.instance() or QGuiApplication(["vibe-embroidery"])
    i18n.install(application, Config.load().language)
    return application


def _write_picture(
    document: Document, plan: StitchPlan, path: Path, options: argparse.Namespace
) -> None:
    from vibe_embroidery.ui.renderer import render_image  # noqa: PLC0415

    _qt()
    background = None if options.transparent else document.background
    image = render_image(plan, document, options.scale, background=background)
    if not image.save(str(path)):
        raise CommandError("cannot write {path}", path=path)
    print(f"{path}: {image.width()} x {image.height()} pixels")


def _write_worksheet(document: Document, plan: StitchPlan, path: Path) -> None:
    from vibe_embroidery.ui.worksheet import save_pdf, worksheet  # noqa: PLC0415

    _qt()
    save_pdf(worksheet(document, plan), str(path))
    print(f"{path}: worksheet")


def _write_template(document: Document, path: Path) -> None:
    pieces = [
        e for e in document.elements
        if isinstance(e, ShapeElement) and e.is_applique and e.visible
    ]  # fmt: skip
    if not pieces:
        raise CommandError("the design contains no appliques")
    write_cutting_template(pieces, path)
    print(f"{path}: cutting template, {len(pieces)} pieces")


def _finish(
    elements: Sequence[Element],
    name: str,
    options: argparse.Namespace,
    recipe: dict[str, object] | None = None,
) -> int:
    """Put new elements into a hoop, compute the stitches and write all outputs."""
    if not elements:
        raise CommandError("nothing to sew with these settings")
    document = Document(name=name, fabric_id=options.fabric)
    document = document.add(elements, Group(new_id(), name, recipe))
    plan = Planner().plan(document)
    hoop = get_hoop(options.hoop) if options.hoop else None
    if hoop is None:
        hoop = smallest_hoop(*plan.bounds.required_field(not options.no_centre))
        hoop = hoop or get_hoop(DEFAULT_HOOP_ID)
    document = replace(document, hoop_id=hoop.id)
    _print_issues(plan, document, centre=not options.no_centre)
    for path in options.output:
        _write(document, plan, path, options)
    return 0


def _print_issues(plan: StitchPlan, document: Document, *, centre: bool) -> None:
    for issue in check_plan(plan, document, centre=centre):
        print(f"{issue.severity.value}: {issue.message}", file=sys.stderr)


# Commands ----------------------------------------------------------------------


def _describe(path: Path) -> dict[str, Any]:
    document, plan, info = _load(path)
    stats = plan.stats
    result: dict[str, Any] = {
        "file": str(path),
        "name": document.name,
        "width_mm": round(stats.bounds.width, 1),
        "height_mm": round(stats.bounds.height, 1),
        "stitches": stats.stitches,
        "colour_changes": stats.colour_changes,
        "trims": stats.trims,
        "jumps": stats.jumps,
        "thread_m": round(stats.thread_length_m, 1),
        "minutes": round(stats.minutes),
        "colours": [
            {
                "rgb": b.thread.hex,
                "name": b.thread.name,
                "code": b.thread.code,
                "stitches": b.stitches,
            }
            for b in plan.colour_blocks
        ],
    }
    if info is None:
        result["hoop"] = document.hoop.label
    else:
        result["format"] = info.format
        result["hoop_code"] = info.hoop_code
        result["header"] = dict(info.fields)
    return result


def _info(options: argparse.Namespace) -> int:
    described = [_describe(path) for path in options.file]
    if options.json:
        print(json.dumps(described, indent=2))
        return 0
    for item in described:
        print(item["file"])
        print(f"  size      {item['width_mm']} x {item['height_mm']} mm")
        print(f"  stitches  {item['stitches']}")
        print(f"  cuts      {item['trims']} trims, {item['colour_changes']} colour changes")
        print(f"  thread    {item['thread_m']} m, about {item['minutes']} minutes")
        if item.get("hoop_code") is not None:
            print(f"  hoop code {item['hoop_code']}")
        for number, colour in enumerate(item["colours"], start=1):
            label = " ".join(p for p in (colour["rgb"], colour["code"], colour["name"]) if p)
            print(f"  {number:3}. {label}: {colour['stitches']} stitches")
    return 0


def _check(options: argparse.Namespace) -> int:
    failed = False
    learned = Config.load().hoop_codes
    for path in options.file:
        # JEF files count from the middle of the hoop, DST files from an arbitrary start.
        centre = {EXTENSION: True, ".dst": None}.get(path.suffix.lower(), False)
        document, plan, info = _load(path)
        code = info.hoop_code if info else None
        remarks = []
        if options.hoop:
            document = replace(document, hoop_id=options.hoop)
        elif code is not None:
            width, height = plan.bounds.required_field(centre=False)
            hoop = hoop_for_jef_code(code, learned, width, height)
            document = replace(document, hoop_id=hoop.id) if hoop else document
            if code == SQ20B.jef_code and width > SQ20B.width:
                other = f"{WIDE_CODE_4.width:g} x {WIDE_CODE_4.height:g} mm"
                values = {"code": code, "hoop": SQ20B.label, "other": other, "name": SQ20B.name}
                remarks.append(Issue(Severity.WARNING, "two_hoops", values))
        if code == JEF_PLACEHOLDER:
            remarks.append(Issue(Severity.WARNING, "placeholder", {"code": code}))
        issues = most_severe_first(check_plan(plan, document, centre=centre) + remarks)
        print(f"{path}: {'no problems found' if not issues else f'{len(issues)} remarks'}")
        for issue in issues:
            print(f"  {issue.severity.value}: {issue.message}")
        failed |= any(i.severity is Severity.ERROR for i in issues)
    return 1 if failed else 0


def _convert(options: argparse.Namespace) -> int:
    document, plan, _ = _load(options.input, centre=not options.no_centre)
    if options.hoop:
        document = replace(document, hoop_id=options.hoop)
    if any(path.suffix.lower() in _MACHINE for path in options.output):
        _print_issues(plan, document, centre=not options.no_centre)
    for path in options.output:
        _write(document, plan, path, options)
    return 0


def _picture(options: argparse.Namespace) -> int:
    picture = load_picture(options.input)
    if not options.keep_margins:
        picture = crop_margins(picture)
    # Leave each mode's own minimum in place unless the user supplied one.
    minimum = {} if options.min_area is None else {"min_area": options.min_area}
    if options.lines:
        line_options = LineOptions(style=options.line_style, passes=options.passes, **minimum)
        lines = trace_lines(picture, options.width, line_options)
        elements = build_line_elements(lines, lines.thread, line_options)
    else:
        tracing = trace_graphic(
            picture, options.width, options.colours, applique=options.applique, **minimum
        )
        choices = [Choice(area.use, area.thread) for area in tracing.areas]
        elements = build_elements(tracing, choices, GraphicOptions(cover=options.cover))
    return _finish(elements, options.input.stem, options)


def _monogram(options: argparse.Namespace) -> int:
    threads = tuple(options.thread or [_thread("207")])
    spec = MonogramSpec(
        text=options.text,
        layout=options.layout,
        font=_font(options.font),
        size=options.size,
        letter_spacing=options.spacing / 100.0,
        style=options.style,
        threads=threads,
        frame=options.frame,
        frame_style=options.frame_style,
        frame_thread=options.frame_thread or threads[0],
    )
    return _finish(build_monogram(spec), options.text, options, spec_to_recipe(spec))


def _list(options: argparse.Namespace) -> int:
    if options.what == "hoops":
        for hoop in HOOPS:
            code = "unknown" if hoop.jef_code is None else str(hoop.jef_code)
            print(f"{hoop.id:8} {hoop.width:g} x {hoop.height:g} mm, JEF code {code}")
    elif options.what == "fabrics":
        for fabric in FABRICS:
            print(f"{fabric.id:8} {fabric.name}")
    elif options.what == "threads":
        for thread in janome_chart():
            print(f"{thread.code:4} {thread.hex} {thread.name}")
    else:
        for font in (*bundled_fonts(), *(system_fonts() if options.all else ())):
            print(font.label)
    return 0


# Arguments ---------------------------------------------------------------------


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError("expected a finite number")
    return value


def _positive(text: str) -> float:
    value = _finite(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("expected a positive number")
    return value


def _non_negative(text: str) -> float:
    value = _finite(text)
    if value < 0:
        raise argparse.ArgumentTypeError("expected a non-negative number")
    return value


def _thread(text: str) -> Thread:
    """A thread from its number in the Janome chart or from a colour like #aa3300."""
    for thread in janome_chart():
        if thread.code == text.zfill(3):
            return thread
    try:
        return Thread.from_hex(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is neither a Janome thread number nor a colour like #aa3300"
        ) from None


def _font(name: str) -> str:
    """The key of a font from its label, ignoring upper and lower case."""
    if not name:
        return ""
    wanted = name.lower()
    for fonts in (bundled_fonts, system_fonts):
        for font in fonts():
            if wanted in (font.label.lower(), font.key.lower()):
                return font.key
        for font in fonts():
            if font.family.lower() == wanted:
                return font.key
    raise CommandError("unknown font: {name}. See: list fonts --all", name=name)


def _choice(kind: type[Enum]) -> Callable[[str], Enum]:
    """Accept the values of an enumeration on the command line."""

    def convert(text: str) -> Enum:
        try:
            return kind(text.replace("-", "_"))
        except ValueError:
            allowed = ", ".join(str(m.value).replace("_", "-") for m in kind)
            raise argparse.ArgumentTypeError(f"{text!r}, choose from: {allowed}") from None

    return convert


def _add_choice(
    parser: argparse._ActionsContainer, flag: str, kind: type[Enum], default: Enum, text: str
) -> None:
    allowed = ", ".join(str(m.value).replace("_", "-") for m in kind)
    shown = str(default.value).replace("_", "-")
    parser.add_argument(
        flag, type=_choice(kind), default=default, metavar="NAME",
        help=f"{text}: {allowed} (default: {shown})",
    )  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vibe-embroidery-cli",
        description="Inspect, convert and create machine embroidery files.",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    # Options shared by all commands that write files
    output = argparse.ArgumentParser(add_help=False)
    group = output.add_argument_group("options for machine files")
    group.add_argument(
        "--hoop", choices=[h.id for h in HOOPS], metavar="ID",
        help="hoop, see: list hoops (default: the smallest that fits)",
    )  # fmt: skip
    group.add_argument(
        "--hoop-code", type=int, metavar="N", help="write this hoop code into JEF files"
    )
    group.add_argument("--no-trims", action="store_true", help="do not write thread cuts")
    group.add_argument(
        "--no-centre", action="store_true", help="keep the position instead of centring"
    )
    group = output.add_argument_group("options for pictures")
    group.add_argument(
        "--scale", type=_positive, default=12.0, metavar="N",
        help="pixels per millimetre (default: 12)",
    )  # fmt: skip
    group.add_argument("--transparent", action="store_true", help="without fabric background")

    new = argparse.ArgumentParser(add_help=False)
    new.add_argument(
        "--fabric", choices=[f.id for f in FABRICS], default="cotton", metavar="ID",
        help="fabric preset, see: list fabrics (default: cotton)",
    )  # fmt: skip

    def command(
        name: str, run: Callable[[argparse.Namespace], int], text: str, *parents: Any
    ) -> argparse.ArgumentParser:
        result = commands.add_parser(
            name, help=text, description=text, parents=list(parents),
            epilog=_OUTPUTS if output in parents else None,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )  # fmt: skip
        result.set_defaults(run=run)
        return result

    info = command("info", _info, "Show size, stitches and colours of files.")
    info.add_argument("file", nargs="+", type=Path)
    info.add_argument("--json", action="store_true", help="machine readable output")

    check = command("check", _check, "Look for problems. The exit status is 1 if there are errors.")
    check.add_argument("file", nargs="+", type=Path)
    check.add_argument("--hoop", choices=[h.id for h in HOOPS], metavar="ID", help="hoop to use")

    convert = command("convert", _convert, "Convert embroidery files and projects.", output)
    convert.add_argument("input", type=Path)
    convert.add_argument("output", nargs="+", type=Path)

    picture = command(
        "picture", _picture, "Turn a picture into embroidery or appliques.", new, output
    )
    picture.add_argument("input", type=Path)
    picture.add_argument("output", nargs="+", type=Path)
    picture.add_argument(
        "--width", type=_positive, default=100.0, metavar="MM", help="width in mm (default: 100)"
    )
    picture.add_argument(
        "--colours",
        type=int,
        default=0,
        choices=range(MAX_COLOURS + 1),
        metavar="N",
        help=f"number of colours, up to {MAX_COLOURS} (default: automatic)",
    )
    picture.add_argument(
        "--min-area", type=_non_negative, metavar="MM2",
        help="ignore smaller areas (default: 1.5 for graphics, 0.6 with --lines)",
    )  # fmt: skip
    picture.add_argument("--applique", action="store_true", help="large areas from fabric")
    _add_choice(picture, "--cover", CoverStitch, CoverStitch.SATIN, "edge of appliques")
    picture.add_argument("--lines", action="store_true", help="the picture is a line drawing")
    _add_choice(picture, "--line-style", LineStyle, LineStyle.RUN, "stitches for lines")
    picture.add_argument(
        "--passes", type=int, choices=(1, 2, 3), default=2, help="passes of running stitch"
    )
    picture.add_argument("--keep-margins", action="store_true", help="do not cut empty margins")

    monogram = command("monogram", _monogram, "Create a monogram or lettering.", new, output)
    monogram.add_argument("text")
    monogram.add_argument("output", nargs="+", type=Path)
    _add_choice(monogram, "--layout", Layout, Layout.LINE, "arrangement")
    monogram.add_argument("--font", default="", metavar="NAME", help="see: list fonts")
    monogram.add_argument(
        "--size", type=_positive, default=50.0, metavar="MM", help="height in mm (default: 50)"
    )
    monogram.add_argument(
        "--spacing", type=_finite, default=0.0, metavar="PERCENT", help="additional letter spacing"
    )
    _add_choice(monogram, "--style", LetterStyle, LetterStyle.AUTO, "stitches of the letters")
    monogram.add_argument(
        "--thread", type=_thread, action="append", metavar="THREAD",
        help="number from the Janome chart or #rrggbb; repeat for different colours",
    )  # fmt: skip
    _add_choice(monogram, "--frame", FrameShape, FrameShape.NONE, "frame")
    _add_choice(monogram, "--frame-style", FrameStyle, FrameStyle.SATIN, "stitches of the frame")
    monogram.add_argument("--frame-thread", type=_thread, metavar="THREAD")

    listing = command("list", _list, "List hoops, fabrics, threads or fonts.")
    listing.add_argument("what", choices=("hoops", "fabrics", "threads", "fonts"))
    listing.add_argument("--all", action="store_true", help="also the fonts of this computer")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    try:
        return int(options.run(options))
    except (AppError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
