"""Pytest outcome policy for submission checks."""
import pytest

_unexpected_outcomes = []


def pytest_sessionstart(session):
    _unexpected_outcomes.clear()


def pytest_runtest_logreport(report):
    # JUnit serializes non-strict XPASS as an ordinary pass. Inspect pytest's
    # semantic report instead; per-test strict=False cannot override this gate.
    if hasattr(report, "wasxfail"):
        _unexpected_outcomes.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    if _unexpected_outcomes and exitstatus == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    if _unexpected_outcomes:
        terminalreporter.write_line("QUALITY BLOCKED: xfail/xpass outcomes are not a full test pass")
