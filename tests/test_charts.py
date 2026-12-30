"""
tests/test_charts.py
Charts inside the app window are built with matplotlib's Figure, not pyplot.

Regression: plt.subplots() also creates a window of its own for every chart.
On macOS that could be a native window, and destroying it crashed Python
(segmentation fault) a moment later, in unrelated code. The crash is random,
so this test checks its cause instead: nothing in ui/ may import pyplot.
"""

import ast
from pathlib import Path

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def _imported_modules(path: Path) -> set[str]:
    """Full names of everything the file imports: 'matplotlib.pyplot', 'datetime.date', …"""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_ui_does_not_use_pyplot():
    files = list(UI_DIR.rglob("*.py"))
    assert files                                     # the folder was found
    offenders = [str(f.relative_to(UI_DIR)) for f in files
                 if "matplotlib.pyplot" in _imported_modules(f)]
    assert offenders == []
