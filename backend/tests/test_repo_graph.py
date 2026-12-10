"""The repository map's import edges: which file a Python import points at."""
from __future__ import annotations

from backend.engines.github_visualize import _extract_imports, _resolve_python_import

FILES = [
    "backend/__init__.py",
    "backend/main.py",
    "backend/config.py",
    "backend/schemas.py",
    "backend/engines/__init__.py",
    "backend/engines/risk_engine.py",
    "backend/engines/arbiter.py",
    "backend/engines/clock.py",
    "backend/tests/test_engines.py",
]
INDEX = {path: path for path in FILES}


def _targets(importer: str, code: str) -> set[str]:
    out = set()
    for spec in _extract_imports(importer, "python", code):
        hit = _resolve_python_import(importer, spec, INDEX)
        if hit and hit != importer:
            out.add(hit)
    return out


def test_names_imported_from_a_package_point_at_the_modules_not_the_package():
    code = (
        "from . import config\n"
        "from .engines import (\n    risk_engine,\n    arbiter,\n)\n"
        "from .schemas import AnalyzeRequest, Action\n"
        "from .engines.clock import utcnow\n"
    )
    assert _targets("backend/main.py", code) == {
        "backend/config.py",
        "backend/engines/risk_engine.py",
        "backend/engines/arbiter.py",
        "backend/schemas.py",
        "backend/engines/clock.py",
    }


def test_absolute_and_parent_relative_imports_resolve():
    code = (
        "from backend.engines import risk_engine\n"
        "from backend.main import app\n"
        "from .. import config\n"
        "import backend.schemas\n"
    )
    assert _targets("backend/tests/test_engines.py", code) == {
        "backend/engines/risk_engine.py",
        "backend/main.py",
        "backend/config.py",
        "backend/schemas.py",
    }


def test_library_imports_resolve_to_nothing():
    code = "import os\nimport json\nfrom typing import Any\nfrom datetime import datetime\nfrom fastapi import FastAPI\n"
    assert _targets("backend/main.py", code) == set()


def test_a_file_that_does_not_parse_still_gets_its_one_line_imports():
    code = "from .engines import risk_engine\nimport backend.config\nprint 'python 2'\n"
    assert _extract_imports("backend/main.py", "python", code) == [".engines", "backend.config"]
