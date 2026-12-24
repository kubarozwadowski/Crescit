import shutil
from pathlib import Path

import pytest


@pytest.fixture
def manifest(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples/tickets"
    shutil.copytree(source, tmp_path / "tickets")
    return tmp_path / "tickets" / "crescit.toml"
