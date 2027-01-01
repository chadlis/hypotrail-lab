from pathlib import Path

import pytest

from tests.support import Trial


@pytest.mark.parametrize("statement", [
    "import math, tests.fake as external",
    "from tests.fake import reply",
    "from . import helper",
    "import importlib.util",
    "from importlib import import_module as load",
    "from builtins import __import__ as load",
    "__import__('tests.fake')",
    "import builtins as b\n    b.__import__('tests.fake')",
])
def test_unfrozen_import_inside_function(tmp_path: Path, statement: str) -> None:
    trial = Trial(tmp_path)
    with (trial.study / "functions.py").open("a") as source:
        source.write(f"\ndef dormant() -> None:\n    {statement}\n")
    trial.cli("check", expect="IMPORT_NOT_FROZEN")


def test_check_reads_imports_before_executing_study(tmp_path: Path) -> None:
    trial = Trial(tmp_path)
    marker = tmp_path / "ran"
    path = trial.study / "functions.py"
    allowed = path.read_text() + f"""
from pathlib import Path
import collections.abc as abc, hypotrail.study
# import importlib
description = "__import__('tests.fake')"
Path({str(marker)!r}).touch()
"""
    path.write_text(allowed + "import tests.fake\n")
    trial.cli("check", expect="IMPORT_NOT_FROZEN")
    assert not marker.exists()
    path.write_text(allowed)
    trial.cli("check")
    assert marker.exists()
