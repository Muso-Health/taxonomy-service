"""The commit gate: ruff, ruff format --check, mypy strict and the whole pytest suite (the
integration tier included). Exits with the first failing step's code, 0 when all pass.

    .venv/bin/python scripts/gate.py
"""

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

PY = sys.executable
ROOT = Path(__file__).resolve().parents[1]
STEPS: list[list[str]] = [
    [PY, "-m", "ruff", "check", "."],
    [PY, "-m", "ruff", "format", "--check", "."],
    [PY, "-m", "mypy", "--strict", "src", "tests", "scripts"],
    [PY, "-m", "pytest"],
]


def run_all(steps: Sequence[Sequence[str]], cwd: Path = ROOT) -> int:
    for step in steps:
        print("$", " ".join(step[1:] if step[0] == PY else step), flush=True)
        code = subprocess.run(step, cwd=cwd).returncode
        if code != 0:
            return code
    return 0


def main() -> int:
    code = run_all(STEPS)
    print("GATE PASSED" if code == 0 else f"GATE FAILED ({code})", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
