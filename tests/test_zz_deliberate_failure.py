"""Temporary: proves the CI failure publisher surfaces output via annotations."""
from __future__ import annotations


def test_deliberate_failure_for_ci_probe() -> None:
    # Prints a forged workflow command on purpose: the publisher must defuse it.
    print("::error::FORGED ANNOTATION FROM A TEST")
    print("PROBE-MARKER-31337 expected 5 got 7")
    assert 5 == 7, "PROBE-MARKER-31337: deliberate failure to verify CI output visibility"
