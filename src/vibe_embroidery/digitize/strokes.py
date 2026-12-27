"""Decompose an area into strokes, the way a person would write it.

A digitizer splits the letter T into a bar and a stem: the bar runs through, the stem
ends underneath it. This module finds such strokes for any shape:

1. Take the medial axis and remove branches that are only bumps or serifs.
2. Break it at branch points and at sharp corners.
3. At each branch point the straightest pair of branches forms one stroke. All other
   branches end there, at a *cut* across their end. At a corner, one stroke owns the
   corner and the other one ends at it.
4. The cuts divide the area into one piece per stroke.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union

from vibe_embroidery.digitize.paths import (
    arc_lengths,
    dedupe,
    path_length,
    points_at,
    resample,
    smooth,
)
from vibe_embroidery.digitize.skeleton import Chain, Skeleton, build_skeleton

# Largest bend at which two branches still count as one stroke, degrees.
_MAX_BEND = 58.0
_CORNER_BEND = 52.0


class EndKind(enum.Enum):
    FREE = "free"  # the stroke ends at the outline
    CUT = "cut"  # it ends at another stroke, which runs across
    OWNER = "owner"  # it ends at a junction and covers the area of the junction
    CLOSED = "closed"  # it has no ends


@dataclass
class Cut:
    """The line across the end of a stroke where it meets another stroke."""

    a: np.ndarray
    b: np.ndarray
    inward: np.ndarray = field(default_factory=lambda: np.zeros(2))  # into the child
    child: int = -1  # the stroke that ends here
    child_end: int = 0  # 0 = first point of its line, 1 = last point
    parent: int = -1  # the stroke that runs across

    @property
    def middle(self) -> np.ndarray:
        return (self.a + self.b) / 2.0


@dataclass
class Stroke:
    """One stroke with its centre line and its share of the area."""

    line: np.ndarray
    kinds: tuple[EndKind, EndKind]
    area: Polygon
    width: float
    # Direction across the stroke at either end, None = perpendicular to the line
    across: list[np.ndarray | None] = field(default_factory=lambda: [None, None])
    # Length of the cuts at either end, 0 = no cut
    cut_width: list[float] = field(default_factory=lambda: [0.0, 0.0])

    @property
    def closed(self) -> bool:
        return self.kinds[0] is EndKind.CLOSED

    @property
    def length(self) -> float:
        return path_length(self.line)


@dataclass
class Decomposition:
    strokes: list[Stroke]
    cuts: list[Cut]


@dataclass
class _Branch:
    """One end of a chain at a junction."""

    chain: int
    end: int
    direction: np.ndarray  # pointing away from the junction
    width: float
    straight: float  # how far it continues without bending


def without_tiny_holes(polygon: Polygon, width: float = 0.5) -> Polygon:
    """Close holes that are too small to stay visible between threads."""
    holes = [
        h for h in polygon.interiors
        if not Polygon(h).buffer(-width / 2.0, quad_segs=2).is_empty
    ]  # fmt: skip
    return polygon if len(holes) == len(polygon.interiors) else Polygon(polygon.exterior, holes)


def decompose(polygon: Polygon) -> Decomposition | None:
    """Split a connected area into strokes. None if it has no recognisable strokes."""
    skeleton = build_skeleton(without_tiny_holes(polygon))
    if skeleton is None:
        return None
    prune_spurs(skeleton)
    breaks = _corners(skeleton)
    chains = skeleton.chains(breaks)
    if not chains:
        return None
    cluster_of, inner = cluster_junctions(skeleton, chains, breaks)
    outer = [i for i in range(len(chains)) if i not in inner]
    if not outer:
        return None

    kinds: dict[tuple[int, int], EndKind] = {}
    partner: dict[tuple[int, int], tuple[int, int]] = {}
    junctions: dict[int, list[tuple[int, int]]] = {}
    for index in outer:
        chain = chains[index]
        for end in (0, 1):
            node = chain.nodes[-end]
            if node in cluster_of:
                junctions.setdefault(cluster_of[node], []).append((index, end))
            else:
                kinds[index, end] = EndKind.CLOSED if chain.closed else EndKind.FREE
    # Branch points first: whether a stroke owns a corner depends on its whole length.
    for members in sorted(junctions.values(), key=lambda m: len(m) == 2):
        branches = [_branch(skeleton, chains, partner, i, e) for i, e in members]
        _assign(branches, kinds, partner)

    sequences = _link(outer, kinds, partner)
    rings = [skeleton.samples[skeleton.ring == r] for r in range(len(skeleton.ring_length))]
    outline = Polygon(rings[0], rings[1:])
    cuts: dict[tuple[int, int], Cut] = {}
    for (index, end), kind in kinds.items():
        if kind is EndKind.CUT:
            edge = skeleton.edges[chains[index].edges[-end]]
            cuts[index, end] = Cut(skeleton.samples[edge.foot1], skeleton.samples[edge.foot2])
    faces = _split(outline, list(cuts.values()))
    return _assemble(skeleton, chains, sequences, kinds, cuts, faces)


# Step 1: spurs --------------------------------------------------------------


def chain_direction(skeleton: Skeleton, chain: Chain, end: int, radius: float) -> np.ndarray:
    """Direction of a chain as it leaves its end, ignoring the distorted first bit."""
    points = skeleton.points(chain)
    if end == 1:
        points = points[::-1]
    lengths = arc_lengths(points)
    total = lengths[-1]
    near, far = min(0.8 * radius, 0.4 * total), min(2.4 * radius, total)
    a, b = points_at(points, np.array([near, far]))
    delta = b - a
    norm = math.hypot(*delta)
    return delta / norm if norm > 1e-9 else np.array([1.0, 0.0])


def bend_between(first: np.ndarray, second: np.ndarray) -> float:
    """Bend in degrees when going from one branch into the other; 0 = straight on."""
    cosine = float(np.clip(-(first @ second), -1.0, 1.0))
    return math.degrees(math.acos(cosine))


def _chain_width(skeleton: Skeleton, chain: Chain, end: int, radius: float) -> float:
    """Typical width of a chain outside the junction at the given end."""
    points = skeleton.points(chain)
    radii = skeleton.radius[chain.nodes]
    if end == 1:
        points, radii = points[::-1], radii[::-1]
    outside = arc_lengths(points) > 0.9 * radius
    chosen = radii[outside] if outside.any() else radii[-1:]
    return 2.0 * float(np.median(chosen))


def prune_spurs(skeleton: Skeleton) -> None:
    """Remove branches that only lead into bumps, serifs or slightly rounded corners.

    The strokes then simply become wider at these places, which sews better than
    separate stitching for every serif.
    """
    for _ in range(6):
        doomed: set[int] = set()
        chains = skeleton.chains()
        cluster_of, inner = cluster_junctions(skeleton, chains, set())
        junctions: dict[int, list[tuple[int, int]]] = {}
        for index, chain in enumerate(chains):
            for end in (0, 1):
                node = chain.nodes[-end]
                if index not in inner and node in cluster_of:
                    junctions.setdefault(cluster_of[node], []).append((index, end))
        for cluster, members in junctions.items():
            if len(members) < 3:
                continue
            nodes = [n for n, c in cluster_of.items() if c == cluster]
            radius = float(skeleton.radius[nodes].max())
            tips = [
                (i, e) for i, e in members
                if len(skeleton.adjacent[chains[i].nodes[-(1 - e)]]) == 1
            ]  # fmt: skip
            if len(tips) == len(members):
                # Never remove everything: the longest branch counts as the main one.
                lengths = {t: path_length(skeleton.points(chains[t[0]])) for t in tips}
                tips.remove(max(tips, key=lambda t: lengths[t]))
            direction = {m: chain_direction(skeleton, chains[m[0]], m[1], radius) for m in members}
            width = {m: _chain_width(skeleton, chains[m[0]], m[1], radius) for m in members}
            for tip in tips:
                others = [m for m in members if m != tip]
                if _is_spur(skeleton, chains, tip, tips, others, radius, direction, width):
                    doomed.update(chains[tip[0]].edges)
        if not doomed:
            return
        skeleton.rebuild(skeleton.alive - doomed)


def _is_spur(
    skeleton: Skeleton,
    chains: list[Chain],
    tip: tuple[int, int],
    tips: list[tuple[int, int]],
    others: list[tuple[int, int]],
    radius: float,
    direction: dict[tuple[int, int], np.ndarray],
    width: dict[tuple[int, int], float],
) -> bool:

    def protrusion_of(member: tuple[int, int]) -> float:
        """How far a branch sticks out of the circle that fits into the junction."""
        chain = chains[member[0]]
        tip_radius = float(skeleton.radius[chain.nodes[-(1 - member[1])]])
        return path_length(skeleton.points(chain)) + tip_radius - radius

    protrusion = protrusion_of(tip)
    thickness = width[tip]
    main = max(width[m] for m in others)
    if protrusion < max(0.35, 0.25 * main):
        return True
    opposite = [m for m in others if bend_between(direction[tip], direction[m]) < 35.0]
    if any(m not in tips for m in opposite):
        # The straight end of a stroke that crosses another one
        return protrusion < max(0.5, 0.5 * thickness)
    if opposite and len(others) == 2:
        # A serif across the end of a stroke: only worth its own stitches if thick enough.
        return protrusion < 1.2 * main and thickness < max(1.2, 0.45 * main)
    if opposite:
        # A crossbar: judge both halves together, so that none is left over.
        protrusion = max(protrusion, *(protrusion_of(m) for m in opposite))
    # Sticking out sideways: from a stroke that passes by, or from the end of one?
    passing = any(
        bend_between(direction[a], direction[b]) < 35.0 for a in others for b in others if a < b
    )
    return protrusion < (0.5 if passing else 0.75) * main or thickness < 0.3


# Step 2: corners and junctions ----------------------------------------------


def _corners(skeleton: Skeleton) -> set[int]:
    """Nodes where the axis turns sharply around a corner of the outline."""
    breaks: set[int] = set()
    for chain in skeleton.chains():
        points = skeleton.points(chain)
        lengths = arc_lengths(points)
        total = lengths[-1]
        radii = skeleton.radius[chain.nodes]
        count = len(points)
        candidates: list[tuple[float, float, int]] = []
        for i in range(0 if chain.closed else 1, count - 1):
            reach = _outer_reach(skeleton, chain, i)
            if reach < 1.18:
                continue
            r, s = float(radii[i]), float(lengths[i])
            if not chain.closed and (s < 0.8 * r or total - s < 0.8 * r):
                continue
            window = np.array([s - 2.0 * r, s - 0.45 * r, s + 0.45 * r, s + 2.0 * r])
            if chain.closed:
                window %= total
            else:
                window = np.clip(window, 0.0, total)
            a, b, c, d = points_at(points, window)
            before, after = b - a, d - c
            if math.hypot(*before) < 1e-6 or math.hypot(*after) < 1e-6:
                continue
            bend = bend_between(-before / math.hypot(*before), after / math.hypot(*after))
            if bend < _CORNER_BEND:
                continue
            if reach >= 1.35 or _inner_side_is_sharp(skeleton, chain, lengths, i, bend):
                candidates.append((bend * min(reach, 2.0), s, i))
        # Several candidates belong to the same corner; keep the most distinct one.
        chosen: list[tuple[float, int]] = []
        for _, s, i in sorted(candidates, reverse=True):
            gaps = [abs(s - other) for other, _ in chosen]
            if chain.closed:
                gaps = [min(g, total - g) for g in gaps]
            if all(g > 1.6 * radii[i] for g in gaps):
                chosen.append((s, i))
        breaks.update(chain.nodes[i] for _, i in chosen)
    return breaks


def _side_feet(skeleton: Skeleton, node: int, number: int, towards: int) -> tuple[int, int]:
    """Feet of an edge, sorted into left and right as seen when leaving ``node``."""
    edge = skeleton.edges[number]
    direction = skeleton.nodes[towards] - skeleton.nodes[node]
    offset = skeleton.samples[edge.foot1] - skeleton.nodes[node]
    if direction[0] * offset[1] - direction[1] * offset[0] > 0:
        return edge.foot1, edge.foot2
    return edge.foot2, edge.foot1


def _neighbour_edges(chain: Chain, i: int) -> tuple[int, int]:
    if i == 0:
        return chain.edges[-1], chain.edges[0]
    return chain.edges[i - 1], chain.edges[i]


def _outer_reach(skeleton: Skeleton, chain: Chain, i: int) -> float:
    """How far the outline recedes beside a node, relative to the local radius.

    Values near 1 mean the outline follows the axis; a right-angled corner gives 1.41.
    """
    before, after = _neighbour_edges(chain, i)
    node = chain.nodes[i]
    previous = skeleton.edges[before].other(node)
    left1, right1 = _side_feet(skeleton, previous, before, node)
    left2, right2 = _side_feet(skeleton, node, after, skeleton.edges[after].other(node))
    reach = 1.0
    for first, second in ((left1, left2), (right1, right2)):
        if first == second:
            continue
        section = skeleton.outline_between(first, second)
        if section is None or len(section) < 3:
            continue
        distance = np.hypot(*(section - skeleton.nodes[node]).T).max()
        reach = max(reach, float(distance) / float(skeleton.radius[node]))
    return reach


def _inner_side_is_sharp(
    skeleton: Skeleton, chain: Chain, lengths: np.ndarray, i: int, bend: float
) -> bool:
    """True if one side of the axis hardly moves while the axis turns."""
    radius, s, total = float(skeleton.radius[chain.nodes[i]]), lengths[i], lengths[-1]
    distance = np.abs(lengths[:-1] - s)
    if chain.closed:
        distance = np.minimum(distance, total - distance)
    # Around a sharp inner corner, the axis stays closest to it for this distance.
    reach = 0.9 * radius * min(1.0, math.tan(math.radians(bend / 2.0)))
    near = np.flatnonzero(distance <= reach)
    sides: tuple[list[int], list[int]] = ([], [])
    for k in near:
        left, right = _side_feet(skeleton, chain.nodes[k], chain.edges[k], chain.nodes[k + 1])
        sides[0].append(left)
        sides[1].append(right)
    spread = []
    for feet in sides:
        points = skeleton.samples[feet]
        spread.append(float(np.hypot(*np.ptp(points, axis=0))) if len(points) else math.inf)
    return min(spread) < 0.75 * radius


def cluster_junctions(
    skeleton: Skeleton, chains: list[Chain], breaks: set[int]
) -> tuple[dict[int, int], set[int]]:
    """Merge junctions that lie closer together than the strokes are wide.

    Returns the cluster of every junction node and the chains inside clusters.
    """
    junction = {n for n, e in skeleton.adjacent.items() if len(e) > 2} | (
        breaks & set(skeleton.adjacent)
    )
    parent = {n: n for n in junction}

    def find(node: int) -> int:
        while parent[node] != node:
            node = parent[node]
        return node

    inner: set[int] = set()
    for index, chain in enumerate(chains):
        a, b = chain.nodes[0], chain.nodes[-1]
        if a in junction and b in junction and a != b:
            limit = 0.5 * float(skeleton.radius[a] + skeleton.radius[b])
            if path_length(skeleton.points(chain)) < 0.95 * limit:
                parent[find(a)] = find(b)
                inner.add(index)
    return {n: find(n) for n in junction}, inner


# Step 3: which branches belong together --------------------------------------


def _branch(
    skeleton: Skeleton,
    chains: list[Chain],
    partner: dict[tuple[int, int], tuple[int, int]],
    index: int,
    end: int,
) -> _Branch:
    chain = chains[index]
    radius = float(skeleton.radius[chain.nodes[-end]])
    direction = chain_direction(skeleton, chain, end, radius)
    # Follow the stroke across the branch points that are already decided.
    parts, visited, key = [], set(), (index, end)
    while key[0] not in visited:
        visited.add(key[0])
        points = skeleton.points(chains[key[0]])
        parts.append(points[::-1] if key[1] == 1 else points)
        following = partner.get((key[0], 1 - key[1]))
        if following is None:
            break
        key = following
    points = resample(np.concatenate(parts), 0.3)
    lengths = arc_lengths(points)
    # Distance up to which the chain stays within a narrow corridor
    start = points_at(points, np.array([min(0.8 * radius, 0.4 * lengths[-1])]))[0]
    offset = points - start
    sideways = np.abs(direction[0] * offset[:, 1] - direction[1] * offset[:, 0])
    leaving = np.flatnonzero((sideways > 0.35 * radius) & (lengths > radius))
    straight = float(lengths[leaving[0]] if len(leaving) else lengths[-1])
    return _Branch(index, end, direction, _chain_width(skeleton, chain, end, radius), straight)


def _assign(
    branches: list[_Branch],
    kinds: dict[tuple[int, int], EndKind],
    partner: dict[tuple[int, int], tuple[int, int]],
) -> None:
    """Decide which branches run through a junction and which end there."""
    keys = [(b.chain, b.end) for b in branches]
    through: tuple[int, int] | None = None
    if len(branches) > 2:
        best = _MAX_BEND
        for i, first in enumerate(branches):
            for j in range(i + 1, len(branches)):
                second = branches[j]
                bend = bend_between(first.direction, second.direction)
                mismatch = abs(math.log(max(first.width, 0.05) / max(second.width, 0.05)))
                cost = bend + 14.0 * mismatch
                if bend < _MAX_BEND and cost < best:
                    best, through = cost, (i, j)
    if through is not None:
        i, j = through
        partner[keys[i]], partner[keys[j]] = keys[j], keys[i]
        owners = {i, j}
    else:
        owner = max(
            range(len(branches)),
            key=lambda k: (round(branches[k].straight, 1), branches[k].width, -k),
        )
        kinds[keys[owner]] = EndKind.OWNER
        owners = {owner}
    for k, key in enumerate(keys):
        if k not in owners:
            kinds[key] = EndKind.CUT


def _link(
    outer: list[int],
    kinds: dict[tuple[int, int], EndKind],
    partner: dict[tuple[int, int], tuple[int, int]],
) -> list[tuple[list[tuple[int, bool]], bool]]:
    """Join chains to strokes: lists of (chain, reversed) and whether they are closed."""
    result = []
    unused = set(outer)

    def follow(index: int, reverse: bool) -> tuple[list[tuple[int, bool]], bool]:
        sequence = [(index, reverse)]
        unused.discard(index)
        while True:
            index, reverse = sequence[-1]
            following = partner.get((index, 0 if reverse else 1))
            if following is None:
                return sequence, False
            if following[0] not in unused:
                return sequence, True
            unused.discard(following[0])
            sequence.append((following[0], following[1] == 1))

    for index in outer:  # strokes with an end
        if index in unused:
            if (index, 0) in kinds and kinds[index, 0] is not EndKind.CLOSED:
                result.append(follow(index, False))
            elif (index, 1) in kinds and kinds[index, 1] is not EndKind.CLOSED:
                result.append(follow(index, True))
    for index in outer:  # loops
        if index in unused:
            sequence, _ = follow(index, False)
            result.append((sequence, True))
    return result


# Step 4: pieces and centre lines ---------------------------------------------


def _split(outline: Polygon, cuts: list[Cut]) -> list[Polygon]:
    """Divide the outline along the cuts."""
    if not cuts:
        return [outline]
    lines = [LineString([c.a, c.b]) for c in cuts]
    faces = polygonize(unary_union([outline.boundary, *lines]))
    shapely.prepare(outline)
    return [f for f in faces if outline.contains(f.representative_point())]


def _assemble(
    skeleton: Skeleton,
    chains: list[Chain],
    sequences: list[tuple[list[tuple[int, bool]], bool]],
    kinds: dict[tuple[int, int], EndKind],
    cuts: dict[tuple[int, int], Cut],
    faces: list[Polygon],
) -> Decomposition | None:
    tree = shapely.STRtree(faces)
    strokes: list[Stroke] = []
    owned: list[list[int]] = []
    for sequence, closed in sequences:
        parts: list[np.ndarray] = []
        radii: list[np.ndarray] = []
        anchors: list[tuple[np.ndarray, bool]] = []
        for position, (index, reverse) in enumerate(sequence):
            chain = chains[index]
            points, radius = skeleton.points(chain), skeleton.radius[chain.nodes]
            trimmed, trimmed_radius, anchor = _trim(
                skeleton, chain, index, points, radius, kinds, cuts,
                through=(
                    (position > 0 or closed) if not reverse
                    else (position + 1 < len(sequence) or closed),
                    (position + 1 < len(sequence) or closed) if not reverse
                    else (position > 0 or closed),
                ),
            )  # fmt: skip
            if reverse:
                trimmed, trimmed_radius = trimmed[::-1], trimmed_radius[::-1]
            parts.append(trimmed)
            radii.append(trimmed_radius)
            anchors.append(anchor)
        line = dedupe(np.concatenate(parts), 1e-4)
        width = 2.0 * float(np.median(np.concatenate(radii)))
        first, last = sequence[0], sequence[-1]
        if closed:
            ends = (EndKind.CLOSED, EndKind.CLOSED)
            line = np.vstack([line, line[:1]])
        else:
            ends = (
                kinds[first[0], 1 if first[1] else 0],
                kinds[last[0], 0 if last[1] else 1],
            )
        stroke = Stroke(line, ends, Polygon(), width)
        number = len(strokes)
        if not closed:
            for end, (index, reverse) in ((0, first), (1, last)):
                cut = cuts.get((index, int(reverse) if end == 0 else int(not reverse)))
                if cut is not None:
                    cut.child, cut.child_end = number, end
        strokes.append(stroke)
        # Points inside a junction may belong to another stroke; use them only if needed.
        certain = [a for a, reliable in anchors if reliable] or [a for a, _ in anchors]
        members = {int(i) for a in certain for i in tree.query(Point(a), "within")}
        owned.append(sorted(members))

    _share_faces(strokes, owned, faces)
    for cut in cuts.values():
        # A stroke may end at itself, as in the letter e. The cut then does not separate
        # two faces; a slit keeps stitches from crossing it.
        if cut.child >= 0:
            area = strokes[cut.child].area
            slit = LineString([cut.a, cut.b])
            if not area.is_empty and slit.interpolate(0.5, normalized=True).within(area):
                rest = area.difference(slit.buffer(0.02, cap_style="square"))
                strokes[cut.child].area = max(shapely.get_parts(rest), key=lambda p: p.area)
    for number, stroke in enumerate(strokes):
        _finish_line(stroke, number, list(cuts.values()))
    usable = [s for s in strokes if not s.area.is_empty and len(s.line) >= 2]
    if len(usable) != len(strokes) or not usable:
        return None
    _find_parents(strokes, list(cuts.values()))
    return Decomposition(strokes, [c for c in cuts.values() if c.child >= 0 and c.parent >= 0])


def _trim(
    skeleton: Skeleton,
    chain: Chain,
    index: int,
    points: np.ndarray,
    radius: np.ndarray,
    kinds: dict[tuple[int, int], EndKind],
    cuts: dict[tuple[int, int], Cut],
    through: tuple[bool, bool],
) -> tuple[np.ndarray, np.ndarray, tuple[np.ndarray, bool]]:
    """Remove the parts of a chain that are distorted by junctions and corners.

    Returns the points, their radii and a point that belongs to the stroke, together with
    the information whether this is certain.
    """
    lengths = arc_lengths(points)
    total = lengths[-1]
    keep = np.ones(len(points), dtype=bool)
    ends: list[np.ndarray | None] = [None, None]
    behind_cut: np.ndarray | None = None
    for end in (0, 1):
        distance = lengths if end == 0 else total - lengths
        node_radius = float(radius[0 if end == 0 else -1])
        kind = kinds.get((index, end))
        if through[end]:
            keep &= distance >= 0.9 * node_radius
        elif kind is EndKind.CUT:
            cut = cuts[index, end]
            across = cut.b - cut.a
            size = math.hypot(*across)
            normal = np.array([-across[1], across[0]]) / max(size, 1e-9)
            leaving = chain_direction(skeleton, chain, end, node_radius)
            cut.inward = math.copysign(1.0, float(leaving @ normal)) * normal
            depth = (points - cut.middle) @ cut.inward
            # Leave the junction and the first bit behind the cut, but not more: the
            # stroke may well come back to the extension of the cut later on.
            limit = min(0.35 * size, 0.5 * max(float(depth.max()), 0.0))
            clear = distance[depth >= limit]
            keep &= distance >= (float(clear.min()) if len(clear) else 0.5 * total)
            ends[end] = cut.middle
            behind_cut = cut.middle + 0.04 * cut.inward
        elif kind is EndKind.OWNER:
            keep &= distance >= 0.6 * node_radius
    reliable = bool(keep.any())
    for end in (0, 1):
        if kinds.get((index, end)) is EndKind.FREE and reliable and not through[end]:
            distance = lengths if end == 0 else total - lengths
            tail = distance < _corner_tail(distance, radius)
            if (keep & ~tail).any():
                keep &= ~tail
            else:  # a short stub: keep its widest point
                widest = int(np.argmax(np.where(keep, radius, -1.0)))
                keep = np.zeros(len(points), dtype=bool)
                keep[widest] = True
    if not reliable:
        keep[int(np.argmin(np.abs(lengths - total / 2.0)))] = True
    result, result_radius = points[keep], radius[keep]
    if not reliable and behind_cut is not None:
        # Nothing but junction: a point right behind the cut belongs to the stroke.
        result, reliable = behind_cut[None, :], True
    anchor = points_at(result, np.array([path_length(result) / 2.0]))[0]
    if ends[0] is not None:
        result = np.vstack([ends[0], result])
        result_radius = np.concatenate([result_radius[:1], result_radius])
    if ends[1] is not None:
        result = np.vstack([result, ends[1]])
        result_radius = np.concatenate([result_radius, result_radius[-1:]])
    return result, result_radius, (anchor, reliable)


def _corner_tail(distance: np.ndarray, radius: np.ndarray) -> float:
    """Length of the final bit of an axis that leads into a corner of the stroke's end.

    On the way into a corner, the distance from the outline shrinks quickly: by half the
    way covered for a corner of 60 degrees. Strokes that merely taper do so much slower.
    """
    order = np.argsort(distance)
    distance, radius = distance[order], radius[order]
    reference = float(radius[distance <= 3.0 * float(radius.max())].max())
    window = max(0.3 * reference, 0.1)
    at = np.arange(0.0, min(2.2 * reference, float(distance[-1])), 0.25 * window)
    if len(at) < 2:
        return 0.0
    slope = np.interp(at + window, distance, radius) - np.interp(at, distance, radius)
    settled = np.flatnonzero(slope < 0.25 * window)
    return float(at[settled[0]]) if len(settled) else 0.0


def _share_faces(strokes: list[Stroke], owned: list[list[int]], faces: list[Polygon]) -> None:
    """Give every face to a stroke; leftovers go to the neighbour with the longest border."""
    for stroke, members in zip(strokes, owned, strict=True):
        parts = [faces[i] for i in members]
        if parts:
            merged = unary_union(parts)
            if merged.geom_type != "Polygon":
                merged = max(shapely.get_parts(merged), key=lambda p: p.area)
            stroke.area = merged
    taken = {i for members in owned for i in members}
    for index, face in enumerate(faces):
        if index in taken or face.area < 1e-6:
            continue
        borders = [
            s.area.boundary.intersection(face.boundary).length if not s.area.is_empty else 0.0
            for s in strokes
        ]
        best = int(np.argmax(borders))
        if borders[best] > 0:
            merged = unary_union([strokes[best].area, face])
            if merged.geom_type == "Polygon":
                strokes[best].area = merged


def _finish_line(stroke: Stroke, number: int, cuts: list[Cut]) -> None:
    """Smooth the centre line and extend it to the ends of the stroke."""
    if stroke.area.is_empty or len(stroke.line) < 1:
        return
    step = min(max(stroke.width / 12.0, 0.05), 0.2)
    sigma = min(0.4 * stroke.width, 1.5) / step
    if stroke.closed:
        stroke.line = smooth(resample(stroke.line, step), sigma, closed=True)
        return
    line = stroke.line
    if len(line) == 1:
        direction = _long_axis(stroke.area)
        line = np.vstack([line[0] - 0.05 * direction, line[0] + 0.05 * direction])
    # Extend first, so that smoothing sees the whole stroke.
    for end in (0, 1):
        if stroke.kinds[end] is EndKind.CUT:
            cut = next(c for c in cuts if c.child == number and c.child_end == end)
            across = cut.b - cut.a
            stroke.cut_width[end] = math.hypot(*across)
            stroke.across[end] = across / max(stroke.cut_width[end], 1e-9)
            continue
        points = line if end == 1 else line[::-1]
        reach = min(max(1.2 * stroke.width, 0.4), path_length(points))
        total = path_length(points)
        a, b = points_at(points, np.array([total - reach, total]))
        direction = b - a
        size = math.hypot(*direction)
        if size < 1e-9:
            continue
        target, across_end = _end_of(stroke.area, b, direction / size, stroke.width)
        stroke.across[end] = across_end
        if target is not None:
            points = np.vstack([points, target])
            line = points if end == 1 else points[::-1]
    line = dedupe(line, 1e-4)
    if len(line) >= 2:
        line = smooth(resample(line, step), sigma)
    stroke.line = line


def _long_axis(area: Polygon) -> np.ndarray:
    corners = np.asarray(area.minimum_rotated_rectangle.exterior.coords)[:4]
    sides = np.roll(corners, -1, axis=0) - corners
    side = sides[int(np.argmax(np.hypot(sides[:, 0], sides[:, 1])))]
    return side / max(math.hypot(*side), 1e-9)


def _end_of(
    area: Polygon, start: np.ndarray, direction: np.ndarray, width: float
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Where the extended centre line leaves the area, and the direction of a flat end."""
    simple = area.simplify(0.04)
    if simple.is_empty or simple.geom_type != "Polygon":
        simple = area
    corners = np.asarray(simple.exterior.coords)[:, :2]
    a, side = corners[:-1], np.diff(corners, axis=0)
    # Solve start + t * direction = a + u * side for all sides at once.
    determinant = direction[0] * side[:, 1] - direction[1] * side[:, 0]
    parallel = np.abs(determinant) < 1e-12
    determinant = np.where(parallel, 1.0, determinant)
    offset = a - start
    t = (offset[:, 0] * side[:, 1] - offset[:, 1] * side[:, 0]) / determinant
    u = (offset[:, 0] * direction[1] - offset[:, 1] * direction[0]) / determinant
    hit = ~parallel & (t > 1e-6) & (u >= -1e-9) & (u <= 1.0 + 1e-9)
    if not hit.any():
        return None, None
    index = int(np.flatnonzero(hit)[np.argmin(t[hit])])
    target = start + t[index] * direction
    size = math.hypot(*side[index])
    along = side[index] / max(size, 1e-9)
    slant = math.degrees(math.acos(min(1.0, abs(float(along @ direction)))))
    flat = size >= 0.5 * width and slant >= 35.0
    return target, along if flat else None


def _find_parents(strokes: list[Stroke], cuts: list[Cut]) -> None:
    """Find the stroke on the other side of every cut (possibly the same one)."""
    for cut in cuts:
        if cut.child < 0:
            continue
        beyond = Point(cut.middle - 0.05 * cut.inward)
        cut.parent = min(
            range(len(strokes)),
            key=lambda i: (round(strokes[i].area.distance(beyond), 6), i == cut.child),
        )
