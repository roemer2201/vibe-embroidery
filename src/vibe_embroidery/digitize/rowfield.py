"""Cut an area into parallel rows and find hidden ways through it.

The area is described in rotated coordinates, so that rows are always horizontal.
Rows that continue each other form a *cell*: a stack of rows that can be sewn back and
forth without interruption. Where an area splits or merges (at holes and branches), one
cell ends and others begin. Neighbouring cells touch in *portals*.

Sewing order: cells form a tree. Every cell is sewn after all cells behind it, from its
far side towards its parent. Until then it is empty, so the thread can cross it on the
way to other cells and is covered later. A connected area therefore needs no jumps, and
no travelling stitch ends up on top of finished rows.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import Polygon

ABOVE, BELOW = -1, 1
_EPS = 1e-9


@dataclass
class Cell:
    """Consecutive rows ``first .. first + len(left) - 1`` with one interval each."""

    first: int
    left: list[float] = field(default_factory=list)
    right: list[float] = field(default_factory=list)
    # Neighbours on each side: (cell index, middle of the shared interval)
    portals: dict[int, list[tuple[int, float]]] = field(
        default_factory=lambda: {ABOVE: [], BELOW: []}
    )

    @property
    def last(self) -> int:
        return self.first + len(self.left) - 1

    def interval(self, row: int) -> tuple[float, float]:
        index = min(max(row - self.first, 0), len(self.left) - 1)
        return self.left[index], self.right[index]

    def edge_row(self, side: int) -> int:
        return self.first if side == ABOVE else self.last


class RowField:
    """The rows of one polygon, grouped into cells."""

    def __init__(self, polygon: Polygon, spacing: float) -> None:
        _, low, _, high = polygon.bounds
        height = high - low
        # Distribute the rows evenly, with half a row of distance to both ends.
        self.count = max(1, round(height / spacing))
        self.spacing = height / self.count
        self.origin = low + self.spacing / 2.0
        self.cells: list[Cell] = []
        self._cells_in_row: list[list[int]] = [[] for _ in range(self.count)]
        self._build(self._intervals(polygon))
        self._connect()

    def y(self, row: int) -> float:
        return self.origin + row * self.spacing

    # Construction ------------------------------------------------------------

    def _intervals(self, polygon: Polygon) -> list[list[tuple[float, float]]]:
        """Intersect the polygon with every row."""
        starts, ends = [], []
        for ring in (polygon.exterior, *polygon.interiors):
            points = np.asarray(ring.coords)[:, :2]
            starts.append(points[:-1])
            ends.append(points[1:])
        a, b = np.concatenate(starts), np.concatenate(ends)
        swap = a[:, 1] > b[:, 1]
        a[swap], b[swap] = b[swap].copy(), a[swap].copy()
        # An edge covers the rows with a.y <= y < b.y, so shared vertices count once.
        first = np.ceil((a[:, 1] - self.origin) / self.spacing - _EPS).astype(int)
        after = np.ceil((b[:, 1] - self.origin) / self.spacing - _EPS).astype(int)
        first, after = np.clip(first, 0, self.count), np.clip(after, 0, self.count)
        counts = np.maximum(after - first, 0)
        edge = np.repeat(np.arange(len(a)), counts)
        offset = np.arange(len(edge)) - np.repeat(np.cumsum(counts) - counts, counts)
        row = first[edge] + offset
        y = self.origin + row * self.spacing
        rise = b[edge, 1] - a[edge, 1]
        t = np.clip((y - a[edge, 1]) / np.where(rise > 0, rise, 1.0), 0.0, 1.0)
        x = a[edge, 0] + t * (b[edge, 0] - a[edge, 0])
        order = np.lexsort((x, row))
        row, x = row[order], x[order]
        result: list[list[tuple[float, float]]] = [[] for _ in range(self.count)]
        bounds = np.searchsorted(row, np.arange(self.count + 1))
        for index in range(self.count):
            crossings = x[bounds[index] : bounds[index + 1]].tolist()
            for left, right in zip(crossings[0::2], crossings[1::2], strict=False):
                if right - left > 1e-4:
                    result[index].append((left, right))
        return result

    def _build(self, rows: list[list[tuple[float, float]]]) -> None:
        active: list[tuple[int, float, float]] = []
        for row, intervals in enumerate(rows):
            up: list[list[int]] = [[] for _ in intervals]
            down: list[list[int]] = [[] for _ in active]
            for i, (_, prev_left, prev_right) in enumerate(active):
                for j, (left, right) in enumerate(intervals):
                    if min(prev_right, right) - max(prev_left, left) > 1e-3:
                        up[j].append(i)
                        down[i].append(j)
            following: list[tuple[int, float, float]] = []
            for j, (left, right) in enumerate(intervals):
                if len(up[j]) == 1 and len(down[up[j][0]]) == 1:
                    number = active[up[j][0]][0]
                else:
                    number = len(self.cells)
                    self.cells.append(Cell(row))
                    for i in up[j]:
                        other, prev_left, prev_right = active[i]
                        middle = (max(prev_left, left) + min(prev_right, right)) / 2.0
                        self.cells[number].portals[ABOVE].append((other, middle))
                        self.cells[other].portals[BELOW].append((number, middle))
                self.cells[number].left.append(left)
                self.cells[number].right.append(right)
                self._cells_in_row[row].append(number)
                following.append((number, left, right))
            active = following

    def _connect(self) -> None:
        """Join parts that only hang together by a narrow neck.

        Where such a neck runs diagonally, the intervals of two rows may not overlap,
        although the area is connected. Without a portal, a part would be left out.
        """
        parent = list(range(len(self.cells)))

        def find(n: int) -> int:
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n

        for number, cell in enumerate(self.cells):
            for other, _ in cell.portals[BELOW]:
                parent[find(number)] = find(other)
        if len({find(n) for n in range(len(self.cells))}) < 2:
            return
        candidates = []
        for upper, a in enumerate(self.cells):
            for lower, b in enumerate(self.cells):
                if upper == lower or b.first <= a.last:
                    continue
                left1, right1 = a.interval(a.last)
                left2, right2 = b.interval(b.first)
                gap = max(left1 - right2, left2 - right1, 0.0)
                distance = math.hypot(gap, (b.first - a.last) * self.spacing)
                middle = (max(left1, left2) + min(right1, right2)) / 2.0
                candidates.append((distance, upper, lower, middle))
        for _, upper, lower, middle in sorted(candidates):
            if find(upper) != find(lower):
                parent[find(upper)] = find(lower)
                self.cells[upper].portals[BELOW].append((lower, middle))
                self.cells[lower].portals[ABOVE].append((upper, middle))

    # Queries -----------------------------------------------------------------

    def locate(self, x: float, y: float) -> tuple[int, int]:
        """The cell and row closest to a point."""
        wanted = min(max(round((y - self.origin) / self.spacing), 0), self.count - 1)
        best = (math.inf, 0, 0)
        for distance in range(self.count):
            if distance * self.spacing > best[0]:
                break
            for row in {wanted - distance, wanted + distance}:
                if not 0 <= row < self.count:
                    continue
                for number in self._cells_in_row[row]:
                    left, right = self.cells[number].interval(row)
                    gap = max(left - x, x - right, 0.0)
                    score = math.hypot(gap, distance * self.spacing)
                    if score < best[0]:
                        best = (score, number, row)
        return best[1], best[2]

    def sewing_order(self, root: int, exit_side: int) -> list[tuple[int, int, float | None]]:
        """Cells in sewing order: (cell, side on which it finishes, exit position)."""
        order: list[tuple[int, int, float | None]] = []
        visited = {root}
        Frame = tuple[int, int, float | None, list[tuple[int, float, int]]]
        stack: list[Frame] = [(root, exit_side, None, self._neighbours(root, exit_side))]
        while stack:
            number, side, exit_x, neighbours = stack[-1]
            while neighbours:
                other, middle, other_side = neighbours.pop(0)
                if other not in visited:
                    visited.add(other)
                    stack.append((other, other_side, middle, self._neighbours(other, other_side)))
                    break
            else:
                order.append((number, side, exit_x))
                stack.pop()
        return order

    def _neighbours(self, number: int, near: int) -> list[tuple[int, float, int]]:
        portals = self.cells[number].portals
        return [(c, x, -side) for side in (near, -near) for c, x in portals[side]]

    def path(
        self,
        start: tuple[float, float],
        target: tuple[float, float],
        source: tuple[int, int],
        destination: tuple[int, int],
        closed: set[int],
        inset: float,
    ) -> np.ndarray:
        """The shortest way through the area that avoids the cells in ``closed``.

        ``source`` and ``destination`` name cell and row of the end points, which may
        lie slightly outside the area (pull compensation).
        """
        chain = self._cell_chain(source[0], destination[0], closed)
        points = [start]
        rows: list[tuple[int, int]] = []  # (cell, row)
        row = source[1]
        for position, number in enumerate(chain):
            cell = self.cells[number]
            if position + 1 < len(chain):
                side = self._side_towards(number, chain[position + 1])
                goal = cell.edge_row(side)
                if position > 0 and goal == row and len(cell.left) > 2:
                    # Enter and leave on the same side: dip into the cell.
                    depth = min(len(cell.left) - 1, math.ceil(1.2 / self.spacing))
                    turn = row - side * depth
                    rows.extend((number, r) for r in _steps(row, turn))
                    row = turn
            else:
                goal = destination[1]
            rows.extend((number, r) for r in _steps(row, goal))
            if position + 1 < len(chain):
                following = self.cells[chain[position + 1]]
                row = following.edge_row(-self._side_towards(number, chain[position + 1]))
        points.extend(self._pull_tight(start, target, rows, inset))
        points.append(target)
        return np.array(points)

    def _side_towards(self, number: int, other: int) -> int:
        return ABOVE if any(c == other for c, _ in self.cells[number].portals[ABOVE]) else BELOW

    def _cell_chain(self, start: int, goal: int, closed: set[int]) -> list[int]:
        """Breadth first search for the fewest cells between start and goal."""
        for blocked in (closed, set[int]()):
            previous = {start: start}
            queue = deque([start])
            while queue:
                number = queue.popleft()
                if number == goal:
                    chain = [goal]
                    while chain[-1] != start:
                        chain.append(previous[chain[-1]])
                    return chain[::-1]
                for side in (ABOVE, BELOW):
                    for other, _ in self.cells[number].portals[side]:
                        if other not in previous and (other == goal or other not in blocked):
                            previous[other] = number
                            queue.append(other)
        return [start, goal] if start != goal else [start]

    def _pull_tight(
        self,
        start: tuple[float, float],
        target: tuple[float, float],
        rows: list[tuple[int, int]],
        inset: float,
    ) -> list[tuple[float, float]]:
        """Bend points of a taut string through the given row intervals."""
        gates = []
        for number, row in rows:
            left, right = self.cells[number].interval(row)
            margin = min(inset, 0.4 * (right - left))
            gates.append((self.y(row), left + margin, right - margin))
        gates.append((target[1], target[0], target[0]))
        # The string is only defined where rows follow in one direction. Pin it where
        # the direction reverses.
        result: list[tuple[float, float]] = []
        apex = start
        begin = 0
        while begin < len(gates):
            end = begin
            direction = 0.0
            while end + 1 < len(gates):
                step = gates[end + 1][0] - gates[end][0]
                if abs(step) > _EPS and direction * step < 0:
                    break
                direction = step if abs(step) > _EPS else direction
                end += 1
            piece = gates[begin : end + 1]
            if end + 1 < len(gates):
                y, left, right = piece[-1]
                x = min(max((apex[0] + target[0]) / 2.0, left), right)
                piece[-1] = (y, x, x)
            bends = _taut_string(apex, piece)
            result.extend(bends)
            y, x, _ = piece[-1]
            apex = (x, y)
            if end + 1 < len(gates):
                result.append(apex)
            begin = end + 1
        return result


def _steps(start: int, stop: int) -> range:
    return range(start, stop + 1) if stop >= start else range(start, stop - 1, -1)


def _taut_string(
    start: tuple[float, float], gates: list[tuple[float, float, float]]
) -> list[tuple[float, float]]:
    """Inner bend points of the shortest line through ``gates`` (y, left, right).

    The last gate is the end point. Works like the funnel algorithm: keep the range of
    slopes that pass all gates so far, and bend at the limiting gate once it is empty.
    """
    bends: list[tuple[float, float]] = []
    x0, y0 = start
    index = 0
    while index < len(gates):
        low, high = -math.inf, math.inf
        low_at = high_at = index
        restart = -1
        for j in range(index, len(gates)):
            y, left, right = gates[j]
            distance = abs(y - y0)
            if distance < _EPS:
                continue
            slope_left, slope_right = (left - x0) / distance, (right - x0) / distance
            if slope_left > high + _EPS:
                restart = high_at
                x0, y0 = gates[high_at][2], gates[high_at][0]
                break
            if slope_right < low - _EPS:
                restart = low_at
                x0, y0 = gates[low_at][1], gates[low_at][0]
                break
            if slope_left > low:
                low, low_at = slope_left, j
            if slope_right < high:
                high, high_at = slope_right, j
        if restart < 0:
            break
        bends.append((x0, y0))
        index = restart + 1
    return bends
