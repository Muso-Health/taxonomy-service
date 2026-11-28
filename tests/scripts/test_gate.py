import sys

from scripts.gate import PY, STEPS, run_all


def test_the_gate_runs_lint_format_types_and_tests() -> None:
    joined = [" ".join(step) for step in STEPS]
    assert any("ruff check" in s for s in joined)
    assert any("ruff format --check" in s for s in joined)
    assert any("mypy" in s and "--strict" in s for s in joined)
    assert any("pytest" in s for s in joined)
    assert all(step[0] == PY for step in STEPS)


def test_the_gate_stops_at_the_first_failure_with_its_code(tmp_path: object) -> None:
    ok = [sys.executable, "-c", "pass"]
    fails = [sys.executable, "-c", "raise SystemExit(3)"]
    never = [sys.executable, "-c", "raise SystemExit(9)"]
    assert run_all([ok, fails, never]) == 3
    assert run_all([ok, ok]) == 0
