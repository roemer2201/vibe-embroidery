"""The document: everything the user edits, as an immutable value."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from vibe_embroidery.core.elements import (
    IDENTITY,
    Element,
    ShapeElement,
    StitchElement,
    compose,
    new_id,
)
from vibe_embroidery.core.fabrics import DEFAULT_FABRIC_ID, Fabric, get_fabric
from vibe_embroidery.core.hoops import DEFAULT_HOOP_ID, Hoop, get_hoop
from vibe_embroidery.core.stitchplan import Bounds, StitchPlan
from vibe_embroidery.core.threads import Thread

DEFAULT_BACKGROUND = "#f4f1ea"


@dataclass(frozen=True, eq=False)
class Group:
    """Elements that belong together, e.g. all letters of a monogram.

    ``recipe`` holds the input the group was made from as plain JSON data, so that a
    monogram can be edited later. ``matrix`` collects all moves since then.
    """

    id: str
    name: str
    recipe: Mapping[str, Any] | None = None
    matrix: np.ndarray = field(default_factory=IDENTITY.copy)


@dataclass(frozen=True, eq=False)
class Document:
    """A design with its elements in sewing order."""

    name: str = ""
    elements: tuple[Element, ...] = ()
    groups: Mapping[str, Group] = field(default_factory=dict)
    hoop_id: str = DEFAULT_HOOP_ID
    fabric_id: str = DEFAULT_FABRIC_ID
    background: str = DEFAULT_BACKGROUND

    @property
    def hoop(self) -> Hoop:
        return get_hoop(self.hoop_id)

    @property
    def fabric(self) -> Fabric:
        return get_fabric(self.fabric_id)

    # Queries ---------------------------------------------------------------

    def element(self, element_id: str) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def group_members(self, group_id: str) -> tuple[Element, ...]:
        return tuple(e for e in self.elements if e.group == group_id)

    def bounds_of(self, ids: Iterable[str] | None = None) -> Bounds | None:
        """Common bounds of the given elements (default: all visible ones)."""
        wanted = None if ids is None else set(ids)
        boxes = [
            e.bounds for e in self.elements
            if (e.visible if wanted is None else e.id in wanted)
        ]  # fmt: skip
        if not boxes:
            return None
        return Bounds(
            min(b.min_x for b in boxes),
            min(b.min_y for b in boxes),
            max(b.max_x for b in boxes),
            max(b.max_y for b in boxes),
        )

    # Changes, each returning a new document ---------------------------------

    def with_elements(self, elements: Iterable[Element]) -> Document:
        items = tuple(elements)
        used = {e.group for e in items if e.group}
        groups = {k: g for k, g in self.groups.items() if k in used}
        return replace(self, elements=items, groups=groups)

    def add(self, elements: Sequence[Element], group: Group | None = None) -> Document:
        groups = dict(self.groups)
        if group is not None:
            groups[group.id] = group
            elements = [replace(e, group=group.id) for e in elements]
        return replace(self, elements=self.elements + tuple(elements), groups=groups)

    def remove(self, ids: Iterable[str]) -> Document:
        gone = set(ids)
        return self.with_elements(e for e in self.elements if e.id not in gone)

    def update(self, ids: Iterable[str], change: Callable[[Element], Element]) -> Document:
        wanted = set(ids)
        return replace(
            self, elements=tuple(change(e) if e.id in wanted else e for e in self.elements)
        )

    def transform(self, ids: Iterable[str], matrix: np.ndarray) -> Document:
        """Move, scale or rotate elements."""
        wanted = set(ids)
        result = self.update(wanted, lambda e: e.transformed(matrix))
        groups = dict(self.groups)
        for group in self.groups.values():
            members = self.group_members(group.id)
            if members and all(m.id in wanted for m in members):
                groups[group.id] = replace(group, matrix=compose(matrix, group.matrix))
        return replace(result, groups=groups)

    def reorder(self, ids: Sequence[str]) -> Document:
        """Put the elements into the given order; elements not named stay at the end."""
        position = {element_id: i for i, element_id in enumerate(ids)}
        ordered = sorted(self.elements, key=lambda e: position.get(e.id, len(position)))
        return replace(self, elements=tuple(ordered))

    def move_in_order(self, ids: Iterable[str], delta: int) -> Document:
        """Move elements towards the start (-1) or the end (+1) of the sewing order."""
        wanted = set(ids)
        items = list(self.elements)
        indexes = [i for i, e in enumerate(items) if e.id in wanted]
        if delta > 0:
            indexes.reverse()
        for index in indexes:
            target = index + delta
            if 0 <= target < len(items) and items[target].id not in wanted:
                items[index], items[target] = items[target], items[index]
        return replace(self, elements=tuple(items))

    def duplicate(self, ids: Iterable[str], matrix: np.ndarray) -> tuple[Document, list[str]]:
        """Copy elements; returns the new document and the ids of the copies."""
        wanted = set(ids)
        copies: list[Element] = []
        groups = dict(self.groups)
        group_ids: dict[str, str] = {}
        for element in self.elements:
            if element.id not in wanted:
                continue
            group = ""
            if element.group and element.group in self.groups:
                if element.group not in group_ids:
                    group_ids[element.group] = new_id()
                    original = self.groups[element.group]
                    groups[group_ids[element.group]] = replace(
                        original,
                        id=group_ids[element.group],
                        matrix=compose(matrix, original.matrix),
                    )
                group = group_ids[element.group]
            copies.append(replace(element.transformed(matrix), id=new_id(), group=group))
        document = replace(self, elements=self.elements + tuple(copies), groups=groups)
        return document, [c.id for c in copies]

    def merged(self, other: Document) -> tuple[Document, list[str]]:
        """Add everything from another document, including its groups and recipes.

        Returns the new document and the ids of the added elements.
        """
        # Copies get new ids, so the same design can be added several times.
        copied, ids = other.duplicate([e.id for e in other.elements], IDENTITY)
        added = copied.elements[len(other.elements) :]
        used = {e.group for e in added}
        groups = {k: g for k, g in copied.groups.items() if k in used}
        return (
            replace(self, elements=(*self.elements, *added), groups={**self.groups, **groups}),
            ids,
        )

    def replace_group(self, group: Group, elements: Sequence[Element]) -> Document:
        """Exchange all members of a group; the new ones take the place of the first."""
        index = next((i for i, e in enumerate(self.elements) if e.group == group.id), 0)
        before = [e for e in self.elements[:index] if e.group != group.id]
        after = [e for e in self.elements[index:] if e.group != group.id]
        members = [replace(e, group=group.id) for e in elements]
        groups = {**self.groups, group.id: group}
        return replace(self, elements=(*before, *members, *after), groups=groups)

    def recolour(self, ids: Iterable[str], thread: Thread) -> Document:
        return self.update(ids, lambda e: replace(e, thread=thread))


def document_from_plan(plan: StitchPlan, name: str) -> Document:
    """Wrap the content of an embroidery file, one element per colour block."""
    elements: list[Element] = []
    for number, block in enumerate(plan.colour_blocks, start=1):
        steps = plan.steps[block.first_step : block.last_step + 1]
        elements.append(
            StitchElement(
                runs=tuple(s.run for s in steps),
                thread=block.thread,
                name=str(number),
            )
        )
    group = Group(new_id(), name)
    return Document(name=name).add(elements, group)


def is_shape(element: Element) -> bool:
    return isinstance(element, ShapeElement)
