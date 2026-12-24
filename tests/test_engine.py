from pathlib import Path

import pytest

from crescit import benchmark
from crescit.config import load_fixture
from crescit.database import remaining_ms
from crescit.engine import summarize

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/tickets/crescit.toml"


@pytest.mark.parametrize(
    "key, invalid",
    [
        ("scales", "[]"),
        ("scales", "[10, 10]"),
        ("scales", "[100, 10]"),
        ("scales", "[0]"),
        ("scales", "[true]"),
        ("repetitions", "0"),
        ("statement_timeout_ms", "-1"),
        ("total_timeout_s", "1.5"),
        ("expected_rows", "-1"),
        ("table", '""'),
    ],
)
def test_invalid_manifest_fails_before_startup(manifest, key, invalid):
    manifest.write_text(
        "\n".join(
            f"{key} = {invalid}" if line.startswith(key + " =") else line
            for line in manifest.read_text().splitlines()
        )
    )
    with pytest.raises(ValueError, match=key):
        benchmark(manifest)


def test_manifest_paths_are_relative_to_manifest(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    fixture = load_fixture(EXAMPLE)
    assert fixture.params == {"team": "O'Reilly", "priority": 2}
    assert fixture.scales == (500, 5000)
    assert "JOIN teams" in fixture.base


def test_total_budget():
    with pytest.raises(TimeoutError):
        remaining_ms(0)


@pytest.mark.parametrize(
    "base, candidate, regression",
    [
        (40, 50, True),
        (1, 10, False),
        (100, 120, False),
        (50, 30, False),
    ],
)
def test_summary_uses_medians_and_both_thresholds(base, candidate, regression):
    plan = {"Shared Hit Blocks": 10, "Shared Read Blocks": 2, "Temp Written Blocks": 0}
    samples = [
        {"side": side, "explain": {"Execution Time": elapsed, "Plan": plan}}
        for side, value in (("base", base), ("candidate", candidate))
        for elapsed in (value, value, 900)
    ]
    trial = summarize(samples)
    assert trial["median_ms"] == {"base": base, "candidate": candidate}
    assert trial["regression"] is regression
    assert trial["median_blocks"]["base"] == plan


def test_reserved_seed_parameter(manifest):
    manifest.write_text(manifest.read_text() + "rows = 10\n")
    with pytest.raises(ValueError, match="reserved"):
        benchmark(manifest)


def test_unknown_key(manifest):
    manifest.write_text("repetitons = 1\n" + manifest.read_text())
    with pytest.raises(ValueError, match="repetitons"):
        benchmark(manifest)
