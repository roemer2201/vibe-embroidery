"""Find problems before the machine does.

Issues carry a code and values instead of a finished text, so that the user interface can
translate them and the command line can print them.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from vibe_embroidery.core.document import Document
from vibe_embroidery.core.elements import ShapeElement
from vibe_embroidery.core.hoops import smallest_hoop
from vibe_embroidery.core.stitchplan import KIND_STITCH, Role, StitchPlan

# Largest design the Memory Craft 550E accepts.
MAX_STITCHES = 200_000
# One DST record can move the hoop by 12.1 mm; longer stitches need intermediate jumps.
MAX_STITCH = 12.1
SNAG_STITCH = 9.0  # stitches beyond this catch on things easily
SHORT_STITCH = 0.3
# Thread per square millimetre: an ordinary fill with underlay has about 5 to 6 mm, so
# this is reached when four dense layers lie on top of each other. Of 383 ready-made
# designs by Janome, Gunold and Sew4Home, 4 % contain such a place.
DENSE = 22.0
DENSE_AREA = 4  # square millimetres that have to be dense before it matters


class Severity(enum.Enum):
    ERROR = "error"  # the machine will refuse the design or damage may result
    WARNING = "warning"  # the result may disappoint
    INFO = "info"


MESSAGES: dict[str, str] = {
    "empty": "The design contains no stitches.",
    "empty_shape": "The outline of element {number} is empty. This element will be skipped.",
    "hoop": "The design ({width} x {height} mm) does not fit into the hoop {hoop}.",
    "position": "At its current position the design extends outside the hoop {hoop}.",
    "placeholder": "The JEF file uses the placeholder {code} for the hoop. "
    "The machine may not show the file.",
    "two_hoops": "Depending on the source, hoop number {code} stands for {hoop} or for {other}. "
    "At its position the design is too wide for the {name}.",
    "start": "The file does not start in the middle of the design. If the machine puts the "
    "start into the middle of the hoop, the design extends outside the hoop {hoop}.",
    "hoop_other": "It would fit into the hoop {other}.",
    "stitches": "{count} stitches are more than the machine accepts ({limit}).",
    "very_long": "{count} stitches are longer than {limit} mm and will be interrupted by jumps.",
    "long": "{count} stitches are longer than {limit} mm and may catch on things.",
    "short": "{share} % of the stitches are shorter than {limit} mm. The thread may break.",
    "dense": "Very dense places ({area} square millimetres). Needle or thread may break.",
    "applique_small": "The fabric piece {name} is narrow. Cutting it out will be difficult.",
    "applique_stops": "Switch off single colour sewing, so that the machine stops for the fabric.",
}


@dataclass(frozen=True)
class Issue:
    severity: Severity
    code: str
    values: Mapping[str, object] = field(default_factory=dict)
    position: tuple[float, float] | None = None  # a place in the design worth showing

    @property
    def message(self) -> str:
        # The window writes numbers as usual in its language, see ui/info.py.
        values = {k: f"{v:.1f}" if isinstance(v, float) else v for k, v in self.values.items()}
        return MESSAGES[self.code].format(**values)


def check_plan(plan: StitchPlan, document: Document, *, centre: bool | None = True) -> list[Issue]:
    """All issues of a design, most severe first.

    ``centre`` tells whether the design is sewn in the middle of the hoop or at its
    position. None stands for files that do not say where the middle of the hoop is.
    """
    if len(plan) == 0:
        return [Issue(Severity.ERROR, "empty")]
    issues = _check_size(plan, document, centre)
    issues += _check_lengths(plan)
    issues += _check_density(plan)
    issues += _check_shapes(plan, document)
    return most_severe_first(issues)


def most_severe_first(issues: Iterable[Issue]) -> list[Issue]:
    order = list(Severity)
    return sorted(issues, key=lambda issue: order.index(issue.severity))


def _check_size(plan: StitchPlan, document: Document, centre: bool | None) -> list[Issue]:
    issues = []
    bounds, hoop = plan.bounds, document.hoop
    width, height = bounds.required_field(centre is not False)
    if not hoop.fits(width, height):
        # Rounding can widen a design from 200.04 to 200.1 mm. The message has to show this.
        size = bounds.size_in_file()
        values = {"width": size[0], "height": size[1], "hoop": hoop.label.strip()}
        code = "position" if hoop.fits(*bounds.required_field(centre=True)) else "hoop"
        issues.append(Issue(Severity.ERROR, code, values))
        other = smallest_hoop(width, height)
        if other is not None:
            issues.append(Issue(Severity.INFO, "hoop_other", {"other": other.label}))
    elif centre is None and not hoop.fits(*bounds.required_field(centre=False)):
        issues.append(Issue(Severity.WARNING, "start", {"hoop": hoop.label.strip()}))
    count = len(plan.flat)
    if count > MAX_STITCHES:
        values = {"count": count, "limit": MAX_STITCHES}
        issues.append(Issue(Severity.ERROR, "stitches", values))
    return issues


def _check_lengths(plan: StitchPlan) -> list[Issue]:
    flat = plan.flat
    lengths = flat.lengths
    issues = []
    very_long = lengths > MAX_STITCH
    long = (lengths > SNAG_STITCH) & ~very_long
    for mask, code, limit in ((very_long, "very_long", MAX_STITCH), (long, "long", SNAG_STITCH)):
        if mask.any():
            x, y = flat.xy[int(np.argmax(mask))].tolist()
            values = {"count": int(mask.sum()), "limit": f"{limit:g}"}
            issues.append(Issue(Severity.WARNING, code, values, (x, y)))
    sewn = flat.kind == KIND_STITCH
    short = sewn & (lengths > 0.0) & (lengths < SHORT_STITCH)
    share = 100.0 * short.sum() / max(1, sewn.sum())
    if share > 3.0:
        x, y = flat.xy[int(np.argmax(short))].tolist()
        values = {"share": round(share), "limit": f"{SHORT_STITCH:g}"}
        issues.append(Issue(Severity.WARNING, "short", values, (x, y)))
    return issues


def density_map(plan: StitchPlan) -> tuple[np.ndarray, tuple[float, float]]:
    """Millimetres of thread per square millimetre, and the origin of the map."""
    flat = plan.flat
    bounds = plan.bounds
    origin = (float(np.floor(bounds.min_x)), float(np.floor(bounds.min_y)))
    shape = (int(np.ceil(bounds.max_y - origin[1])) + 1, int(np.ceil(bounds.max_x - origin[0])) + 1)
    lengths = flat.lengths
    index = np.flatnonzero(lengths > 0.0)
    if len(index) == 0:
        return np.zeros(shape), origin
    # Distribute every stitch over points that are at most a quarter millimetre apart.
    steps = np.maximum(1, np.ceil(lengths[index] / 0.25)).astype(int)
    which = np.repeat(np.arange(len(index)), steps)
    part = np.arange(steps.sum()) - np.repeat(np.cumsum(steps) - steps, steps)
    t = ((part + 0.5) / steps[which])[:, None]
    start, end = flat.xy[index - 1], flat.xy[index]
    points = start[which] + t * (end - start)[which]
    columns = (points[:, 0] - origin[0]).astype(int)
    rows = (points[:, 1] - origin[1]).astype(int)
    weights = (lengths[index] / steps)[which]
    cells = np.bincount(rows * shape[1] + columns, weights, shape[0] * shape[1])
    return cells.reshape(shape), origin


def _check_density(plan: StitchPlan) -> list[Issue]:
    density, origin = density_map(plan)
    # Neighbours count as well: single points where seams meet are harmless.
    density = ndimage.uniform_filter(density, size=3, mode="constant")
    dense = density > DENSE
    area = int(dense.sum())
    if area < DENSE_AREA:
        return []
    row, column = np.unravel_index(int(np.argmax(density)), density.shape)
    position = (origin[0] + float(column) + 0.5, origin[1] + float(row) + 0.5)
    return [Issue(Severity.WARNING, "dense", {"area": area}, position)]


def _check_shapes(plan: StitchPlan, document: Document) -> list[Issue]:
    issues = []
    if any(block.role is Role.PLACEMENT for block in plan.colour_blocks):
        issues.append(Issue(Severity.INFO, "applique_stops"))
    for number, element in enumerate(document.elements, start=1):
        if not isinstance(element, ShapeElement) or not element.visible:
            continue
        if element.geometry.is_empty:
            issues.append(Issue(Severity.WARNING, "empty_shape", {"number": number}))
            continue
        if element.is_applique:
            narrow = element.settings.cover_width + 3.0
            if element.geometry.buffer(-narrow / 2.0).is_empty:
                x, y = element.bounds.centre
                values = {"name": element.name}
                issues.append(Issue(Severity.WARNING, "applique_small", values, (x, y)))
    return issues
