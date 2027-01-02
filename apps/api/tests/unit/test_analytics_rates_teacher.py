"""Regression tests for attendance_rate with multi-period or unfiltered records."""

from src.modules.analytics.rates import attendance_rate


def test_attendance_rate_never_exceeds_100_when_marked_exceeds_expected():
    # Multi-period or unfiltered attendance (e.g. 80 days * 4 students = 320 marked, expected = 4)
    rate = attendance_rate(attending=241, marked=320, expected=4)
    assert rate == 75.3
    assert 0.0 <= rate <= 100.0


def test_attendance_rate_uses_expected_when_partially_marked():
    # Partially marked class: 2 present out of 2 marked, 10 expected slots -> 20.0%
    rate = attendance_rate(attending=2, marked=2, expected=10)
    assert rate == 20.0


def test_attendance_rate_returns_none_when_unmarked():
    assert attendance_rate(attending=0, marked=0, expected=20) is None
