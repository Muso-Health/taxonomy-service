"""The dependency rule: apps -> application -> domain; infrastructure implements ports and
only the composition root (config/container.py) imports it."""

import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
STDLIB = sys.stdlib_module_names


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def _modules(package: str) -> list[Path]:
    return sorted((SRC / package).rglob("*.py"))


def test_the_domain_imports_only_the_standard_library_and_itself() -> None:
    for path in _modules("taxonomy/domain"):
        for name in _imports(path):
            top = name.split(".")[0]
            assert top in STDLIB or name.startswith("taxonomy.domain"), (path, name)


def test_the_application_imports_no_infrastructure_or_edge() -> None:
    for path in _modules("taxonomy/application"):
        for name in _imports(path):
            top = name.split(".")[0]
            assert top in STDLIB or name.startswith(("taxonomy.domain", "taxonomy.application")), (
                path,
                name,
            )


def test_only_the_container_imports_infrastructure() -> None:
    allowed = {SRC / "config" / "container.py"}
    for path in SRC.rglob("*.py"):
        if path in allowed or "infrastructure" in path.parts:
            continue
        for name in _imports(path):
            assert not name.startswith("taxonomy.infrastructure"), (path, name)
