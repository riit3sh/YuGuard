"""Calibration: reliability bins, ECE and Brier score."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from yuguard.eval.calibration import calibration


def test_perfectly_calibrated_bins_have_zero_ece() -> None:
    # bin 0.2-0.3: p = 0.25, one in four positive; bin 0.7-0.8: p = 0.75, three in four positive
    probs = [0.25] * 4 + [0.75] * 4
    labels = [True, False, False, False, True, True, True, False]
    cal = calibration(probs, labels, [1] * 8)
    assert cal.ece == 0.0
    assert cal.count == 8
    assert cal.positives == 4
    assert cal.brier == pytest.approx(0.1875)
    assert [b.count for b in cal.bins if b.count] == [4, 4]


def test_confidently_wrong_has_ece_one() -> None:
    cal = calibration([1.0, 0.0], [False, True], [3, 2])
    assert cal.ece == 1.0
    assert cal.brier == 1.0
    assert cal.bins[-1].count == 3  # p = 1.0 falls in the last bin


def test_weights_count_as_repeats() -> None:
    a = calibration([0.9, 0.1], [True, False], [5, 2])
    b = calibration([0.9] * 5 + [0.1] * 2, [True] * 5 + [False] * 2, [1] * 7)
    assert a == b


def test_empty_and_invalid_input() -> None:
    empty = calibration([], [], [])
    assert (empty.count, empty.ece, empty.brier) == (0, None, None)
    with pytest.raises(ValueError, match="same length"):
        calibration([0.5], [True, False], [1])
    with pytest.raises(ValueError, match="out of"):
        calibration([1.5], [True], [1])
    with pytest.raises(ValueError, match="n_bins"):
        calibration([0.5], [True], [1], n_bins=0)


@given(st.lists(st.tuples(st.floats(0, 1), st.booleans(), st.integers(1, 5)), max_size=60))
def test_ece_and_brier_are_in_range(rows: list[tuple[float, bool, int]]) -> None:
    cal = calibration([r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows])
    if rows:
        assert cal.ece is not None
        assert cal.brier is not None
        assert 0.0 <= cal.ece <= 1.0
        assert 0.0 <= cal.brier <= 1.0
    assert sum(b.count for b in cal.bins) == cal.count
