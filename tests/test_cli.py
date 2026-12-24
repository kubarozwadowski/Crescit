import json
from dataclasses import asdict

import pytest

from crescit import cli
from crescit.config import Thresholds
from crescit.engine import summarize
from crescit.report import finalize


def trial(base, candidate, reads=(0, 0), writes=(0, 0)):
    samples = []
    for i, side in enumerate(("base", "candidate")):
        node = {
            "Node Type": "Index Scan" if i == 0 else "Seq Scan",
            "Relation Name": "orders",
            "Shared Hit Blocks": 15,
            "Shared Read Blocks": reads[i],
            "Temp Written Blocks": writes[i],
        }
        samples.append(
            {"side": side, "explain": {"Execution Time": (base, candidate)[i], "Plan": node}}
        )
    return summarize(samples)


def result(*trials, incomplete=False, control=None):
    scales = [{"rows": 10**i, "changed": value} for i, value in enumerate(trials, start=1)]
    data = {
        "scales": scales,
        "requested_scales": [s["rows"] for s in scales],
        "complete": not incomplete,
        "thresholds": asdict(Thresholds()),
        "control": control is not None,
        "queries": {"base": "base.sql", "candidate": "changed.sql"},
        "repetitions": 1,
        "elapsed_seconds": 1,
    }
    if control:
        scales[0]["control"] = control
    if incomplete:
        data["requested_scales"].append(1000)
        data["error"] = {"kind": "timeout", "stage": "setup", "message": "budget exhausted"}
    return finalize(data)


def test_plan_change_alone_is_not_a_regression():
    report = result(trial(1, 2), trial(2, 4))
    assert report["status"] == "pass"
    assert report["scales"][0]["changed"]["plan_changed"]
    assert report["growth"][1]["suppressed"] == "below min_growth_blocks"


def test_growth_and_io_warnings():
    report = result(trial(2, 2, (10, 10)), trial(3, 6, (20, 40)), trial(4, 10, (30, 200), (0, 100)))
    assert report["status"] == "warning"
    assert {f["rule"] for f in report["findings"]} == {
        "shared_reads",
        "temp_writes",
        "latency_ms_growth",
        "shared_reads_growth",
    }
    assert len(report["growth"]) == 6
    assert report["growth"][0]["ratio"] == 2


@pytest.mark.parametrize("option", ["latency_ms = nan", "growth_factor = 1", "unknown = 42"])
def test_bad_thresholds(manifest, option):
    manifest.write_text(manifest.read_text() + "\n[thresholds]\n" + option)
    with pytest.raises(SystemExit) as err:
        cli.main(["compare", "-c", str(manifest)])
    assert err.value.code == 2


def test_paths_and_thresholds(manifest, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    manifest.write_text(manifest.read_text() + "\n[thresholds]\nlatency_ms = 20\n")
    (tmp_path / "old.sql").write_text("SELECT 5")
    (tmp_path / "new.sql").write_text("SELECT 6")

    def run(fixture, *, control):
        assert (fixture.base, fixture.candidate) == ("SELECT 5", "SELECT 6")
        assert control
        assert not summarize(trial(20, 30)["samples"], fixture.thresholds)["regression"]
        return result(trial(1, 1), control=trial(1, 1))

    monkeypatch.setattr(cli, "benchmark", run)
    assert (
        cli.main(["compare", "old.sql", "new.sql", "-c", str(manifest), "--control", "--json", "-"])
        == 0
    )
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert data["coverage"] == {"completed": [10], "missing": []}


@pytest.mark.parametrize(
    "extra", [["base.sql"], ["--json", "base.sql"], ["--json", "crescit.toml"]]
)
def test_bad_inputs_do_not_overwrite_fixture(manifest, monkeypatch, extra):
    monkeypatch.chdir(manifest.parent)
    with pytest.raises(SystemExit) as err:
        cli.main(["compare", *extra])
    assert err.value.code == 2


@pytest.mark.parametrize("incomplete,code", [(False, 1), (True, 3)])
def test_saved_report_preserves_regression(
    manifest, monkeypatch, tmp_path, capsys, incomplete, code
):
    report = result(trial(1, 1), trial(2, 14), incomplete=incomplete)
    monkeypatch.setattr(cli, "benchmark", lambda *a, **kw: report)
    output = tmp_path / "new/report.json"
    assert cli.main(["compare", "-c", str(manifest), "--json", str(output)]) == code
    data = json.loads(output.read_text())
    assert data["findings"][0]["rows"] == 100
    assert data["coverage"]["missing"] == ([1000] if incomplete else [])
    shown = capsys.readouterr()
    assert "REGRESSION" in shown.out
    if incomplete:
        assert "INCOMPLETE" in shown.out
        assert "timeout" in shown.err


def test_noisy_control_is_inconclusive():
    report = result(trial(10, 11), control=trial(10, 25))
    assert report["status"] == "inconclusive"
    assert cli.EXIT_CODES[report["status"]] == 3
