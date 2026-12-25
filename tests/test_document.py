"""Documents, transformations, project files and settings."""

import json

import numpy as np
import pytest
from shapely.geometry import LineString, Polygon, box

from vibe_embroidery.core.config import Config
from vibe_embroidery.core.document import Document, Group, document_from_plan
from vibe_embroidery.core.elements import (
    ShapeElement,
    StitchElement,
    StitchSettings,
    StitchType,
    new_id,
    rotation,
    scaling,
    translation,
)
from vibe_embroidery.core.project_io import (
    ProjectError,
    document_from_dict,
    document_to_dict,
    load_project,
    save_project,
)
from vibe_embroidery.core.threads import janome_chart
from vibe_embroidery.digitize.planner import Planner

CHART = janome_chart()


@pytest.fixture
def document(sample_plan):
    shapes = [
        ShapeElement(box(0, 0, 10, 20), CHART[3], StitchSettings(fill_angle=0.0), "box"),
        ShapeElement(
            LineString([(0, 0), (5, 5)]), CHART[4], StitchSettings(StitchType.RUN), "line"
        ),
    ]
    group = Group(new_id(), "Monogram", {"text": "ABC"})
    base = Document("Demo", hoop_id="RE28b", fabric_id="fleece").add(shapes, group)
    return base.add(document_from_plan(sample_plan, "x").elements)


def ids(document):
    return [e.id for e in document.elements]


def test_bounds(document):
    box_id = ids(document)[0]
    assert document.bounds_of([box_id]).width == 10
    assert Document().bounds_of() is None


@pytest.mark.parametrize(("degrees", "expected"), [(90, 90.0), (30, 150.0), (-30, 30.0)])
def test_fill_angle_follows_rotation(document, degrees, expected):
    # Positive rotation is clockwise on screen, the fill angle counts the other way.
    turned = document.transform(ids(document)[:1], rotation(degrees))
    assert turned.elements[0].settings.fill_angle == pytest.approx(expected)


def test_fill_angle_follows_mirroring(document):
    element = document.elements[0]
    tilted = document.transform([element.id], rotation(-30))
    mirrored = tilted.transform([element.id], scaling(-1, 1))
    assert mirrored.elements[0].settings.fill_angle == pytest.approx(150.0)


def test_quarter_turns_keep_exact_machine_axes():
    np.testing.assert_array_equal(rotation(90), [[0, -1, 0], [1, 0, 0]])
    np.testing.assert_array_equal(rotation(-90), [[0, 1, 0], [-1, 0, 0]])


def touching_outline(gap=0.0):
    """An area whose hole touches the edge in one point, as it is common in pictures."""
    shell = [(0, 0), (30, 0), (30, 20), (0, 20)]
    return Polygon(shell, [[(11.1, gap), (14, 9), (8, 9)]])


def test_turned_and_resized_pictures_can_still_be_sewn():
    element = ShapeElement(touching_outline(), CHART[0])
    for change in [rotation(a) for a in range(5, 90, 7)] + [scaling(1.1, 0.9)]:
        changed = element.transformed(change)
        assert changed.geometry.is_valid
        assert changed.is_area
        growth = abs(np.linalg.det(change[:, :2]))
        assert changed.geometry.area == pytest.approx(element.geometry.area * growth)
        assert len(Planner().plan(Document().add([changed])).flat) > 300


def test_group_remembers_its_transformation(document):
    members = ids(document)[:2]
    moved = document.transform(members, translation(5, 7)).transform(members, scaling(2, 2))
    group = next(iter(moved.groups.values()))
    assert np.allclose(group.matrix, [[2, 0, 10], [0, 2, 14]])
    partial = document.transform(members[:1], translation(5, 7))
    assert np.allclose(next(iter(partial.groups.values())).matrix, [[1, 0, 0], [0, 1, 0]])


def test_removing_the_last_member_drops_the_group(document):
    assert len(document.remove(ids(document)[:1]).groups) == 1
    assert len(document.remove(ids(document)[:2]).groups) == 0


def test_duplicate_creates_an_independent_group(document):
    copy, new_ids = document.duplicate(ids(document)[:2], translation(3, 0))
    assert len(copy.groups) == 2
    assert len(new_ids) == 2
    assert set(new_ids).isdisjoint(ids(document))


def test_merge_keeps_stitches_even_if_group_metadata_is_missing(document):
    combined, added = Document().merged(document)
    assert ids(combined) == added
    assert len(added) == len(document.elements)
    assert all(not e.group or e.group in combined.groups for e in combined.elements)


def test_move_in_order(document):
    a, b, c = ids(document)[:3]
    assert ids(document.move_in_order([a], 1))[:3] == [b, a, c]
    assert ids(document.move_in_order([a], -1))[:3] == [a, b, c]
    assert ids(document.move_in_order([a, b], 1))[:3] == [c, a, b]


def test_document_is_not_changed_by_editing(document):
    before = ids(document)
    document.remove(before[:2])
    document.transform(before, rotation(45))
    assert ids(document) == before
    assert document.elements[0].bounds.width == 10


def test_project_round_trip(document, tmp_path):
    document = document.transform(ids(document), rotation(23.4567))
    path = tmp_path / "demo.vemb"
    save_project(document, path)
    again = load_project(path)
    assert (again.name, again.hoop_id, again.fabric_id) == ("Demo", "RE28b", "fleece")
    assert ids(again) == ids(document)
    assert dict(next(iter(again.groups.values())).recipe) == {"text": "ABC"}
    for key, group in document.groups.items():
        np.testing.assert_array_equal(group.matrix, again.groups[key].matrix)
    for old, new in zip(document.elements, again.elements, strict=True):
        assert old.thread == new.thread
        if isinstance(old, ShapeElement):
            assert old.settings == new.settings
            assert old.geometry.equals_exact(new.geometry, 0)
        else:
            assert isinstance(new, StitchElement)
            for r1, r2 in zip(old.runs, new.runs, strict=True):
                assert r1.lead is r2.lead
                np.testing.assert_array_equal(r1.points, r2.points)


@pytest.mark.parametrize(
    "content",
    [b"", b"garbage", b"[]", b"{}", b"\x1f\x8bbroken",
     json.dumps({"format": "vibe-embroidery", "version": 99}).encode(),
     json.dumps({"format": "vibe-embroidery", "version": 1, "elements": [{}]}).encode()],
)  # fmt: skip
def test_damaged_projects_raise_a_clear_error(tmp_path, content):
    path = tmp_path / "broken.vemb"
    path.write_bytes(content)
    with pytest.raises(ProjectError):
        load_project(path)


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d.update(version=None),
        lambda d: d.update(version="abc"),
        lambda d: d["groups"][0].update(matrix=[[1, 0, 0]]),
        lambda d: d["groups"][0].update(recipe="wrong"),
        lambda d: d["elements"].append(d["elements"][0]),
        lambda d: d["elements"][0]["settings"].update(row_spacing=0),
        lambda d: d["elements"][0].update(patch="wrong"),
        lambda d: d["elements"][1]["geometry"].update(coordinates=[[1, 1]]),
        lambda d: d["elements"][2]["runs"][0].update(points=[1, float("nan")]),
    ],
)
def test_invalid_project_data_is_rejected_before_editing(document, damage):
    data = document_to_dict(document)
    damage(data)
    with pytest.raises(ProjectError, match="damaged project file"):
        document_from_dict(data)


@pytest.mark.parametrize("gap", [-1e-5, 0.0, 1e-5])
def test_rounded_outlines_of_early_projects_are_repaired(gap):
    data = document_to_dict(Document().add([ShapeElement(touching_outline(gap), CHART[0])]))
    document = document_from_dict(json.loads(json.dumps(data)))
    assert document.elements[0].is_area
    assert document.elements[0].geometry.is_valid
    assert document.elements[0].geometry.area == pytest.approx(573, abs=0.01)
    assert len(Planner().plan(document).flat) > 300


def test_config_round_trip(tmp_path):
    config = Config.load()
    config.hoop_codes["RE28b"] = 29
    config.add_recent(tmp_path / "a.jef")
    config.add_recent(tmp_path / "b.jef")
    config.add_recent(tmp_path / "a.jef")
    config.save()
    again = Config.load()
    assert again.hoop_codes == {"RE28b": 29}
    assert [p.split("/")[-1].split("\\")[-1] for p in again.recent_files] == ["a.jef", "b.jef"]


@pytest.mark.parametrize("content", ["", "[]", '{"hoop_codes": "wrong type"}'])
def test_damaged_config_yields_defaults(content):
    Config.path().parent.mkdir(parents=True)
    Config.path().write_text(content)
    assert Config.load() == Config()


def test_invalid_settings_do_not_break_startup_or_export():
    Config.path().parent.mkdir(parents=True)
    Config.path().write_text(
        '{"hoop_codes":{"RE28b":29,"RE36b":-2,"B":true},"window":{"geometry":1,"state":null}}'
    )
    assert Config.load() == Config(hoop_codes={"RE28b": 29})


def test_settings_ignore_a_placeholder_learned_from_an_export():
    Config(hoop_codes={"RE36b": 65535, "RE28b": 29, "A": 0}).save()
    assert Config.load().hoop_codes == {"RE28b": 29, "A": 0}
