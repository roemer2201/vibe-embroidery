"""Colours, thread matching and hoop selection."""

import numpy as np
import pytest

from vibe_embroidery.core.hoops import (
    HOOPS,
    choose_jef_code,
    custom_hoop,
    get_hoop,
    smallest_hoop,
)
from vibe_embroidery.core.threads import (
    Thread,
    ciede2000,
    default_threads,
    janome_chart,
    match_threads,
    nearest_thread,
    srgb_to_lab,
)


def test_ciede2000_matches_published_values():
    # Test data from Sharma, Wu, Dalal: "The CIEDE2000 Color-Difference Formula" (2005)
    first = np.array(
        [
            [50, 2.6772, -79.7751],
            [50, 2.5, 0],
            [60.2574, -34.0099, 36.2677],
            [2.0776, 0.0795, -1.135],
        ]
    )
    second = np.array(
        [[50, 0, -82.7485], [50, 0, -2.5], [60.4626, -34.1751, 39.4387], [0.9033, -0.0636, -0.5514]]
    )
    assert np.allclose(ciede2000(first, second), [2.0425, 4.3065, 1.2644, 0.9082], atol=1e-4)


def test_lab_reference_points():
    assert np.allclose(srgb_to_lab(np.array([255, 255, 255])), [100, 0, 0], atol=0.02)
    assert np.allclose(srgb_to_lab(np.array([0, 0, 0])), [0, 0, 0], atol=1e-6)


def test_every_chart_colour_matches_itself():
    chart = janome_chart()
    assert len(chart) == 78
    for thread in chart:
        assert nearest_thread(thread.rgb) == thread


def test_similar_colours_get_different_threads():
    first, second = match_threads([(200, 20, 30), (215, 25, 35)])
    assert first != second


def test_equal_colours_share_a_thread():
    first, second = match_threads([(200, 20, 30), (200, 20, 30)])
    assert first == second


def test_alternative_threads_do_not_stray_too_far_from_the_best_match():
    shades = [(v, 10, 10) for v in range(10, 16)]
    for shade, thread in zip(shades, match_threads(shades), strict=True):
        lab = srgb_to_lab(np.array(shade))
        best = ciede2000(lab, srgb_to_lab(np.array(nearest_thread(shade).rgb)))
        assert ciede2000(lab, srgb_to_lab(np.array(thread.rgb))) <= best + 12.0


def test_colour_parsing():
    assert Thread.from_hex("#ff8000").rgb == (255, 128, 0)
    assert Thread.from_hex("f80").rgb == (255, 136, 0)
    with pytest.raises(ValueError):
        Thread.from_hex("nonsense")


def test_default_threads_are_distinct():
    threads = default_threads(12)
    assert len({t.rgb for t in threads}) == 12
    assert len(default_threads(30)) == 30


def test_hoop_lookup():
    assert get_hoop("RE36b").height == 360
    assert get_hoop("does not exist").id == "SQ20b"
    assert get_hoop(custom_hoop(123, 45).id).width == 123
    assert get_hoop("custom:broken").id == "SQ20b"
    assert get_hoop("custom:nanx100").id == "SQ20b"
    assert get_hoop("custom:100x-2").id == "SQ20b"
    assert len({h.id for h in HOOPS}) == len(HOOPS)


def test_smallest_hoop():
    assert smallest_hoop(45, 45).id == "C"
    assert smallest_hoop(150, 300).id == "RE36b"
    assert smallest_hoop(400, 400) is None


def test_documented_hoop_codes():
    assert choose_jef_code(40, 40).code == 1
    assert choose_jef_code(120, 100).code == 3
    assert choose_jef_code(130, 190).code == 2
    assert choose_jef_code(190, 190).code == 4
    assert choose_jef_code(190, 270).code == 41


def test_selected_hoop_wins_when_the_design_fits():
    assert choose_jef_code(40, 40, get_hoop("RE20b")).code == 2
    assert choose_jef_code(40, 40, get_hoop("SQ14b")).code == 15
    assert choose_jef_code(40, 40, get_hoop("RE28b")).code == 41
    assert choose_jef_code(190, 190, get_hoop("RE20b")).code == 4


def test_large_hoops_are_not_guessed():
    choice = choose_jef_code(190, 350, get_hoop("RE36b"))
    assert not choice.documented
    assert choice.code == 65535
    assert choose_jef_code(190, 350, get_hoop("RE36b"), {"RE36b": 65535}) == choice
    learned = choose_jef_code(190, 350, get_hoop("RE36b"), {"RE36b": 29})
    assert learned.documented
    assert learned.code == 29


def test_a_code_read_from_a_file_replaces_the_known_one():
    assert choose_jef_code(40, 40, get_hoop("RE28b"), {"RE28b": 29}).code == 29


def test_code_four_is_not_suggested_beyond_either_possible_size():
    assert choose_jef_code(230, 200).code == 4
    assert choose_jef_code(234, 200).code == 65535
    assert choose_jef_code(210, 210).code == 65535
