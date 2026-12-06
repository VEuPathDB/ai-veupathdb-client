from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.wire.bench._wire import (
    BOOLEAN,
    PLASMO,
    SIGNALP,
    SIGNALP_VALUES,
    USER,
    WHOLE,
    Recorder,
    report,
    transcripts,
)

from veupathdb.testing import QA_SITES_FILE
from veupathdb.testing.wire import Cassette, CassetteHeader, WireStore
from veupathdb.testing.wire.__main__ import main


def test_merge_copies_a_recorded_cassette(tmp_path: Path) -> None:
    source = WireStore(tmp_path / "source")
    source.write_cassette(
        Cassette(
            header=CassetteHeader(
                cassette="f/a.spec.ts/one-1", recorded_at=datetime.now(UTC)
            )
        )
    )

    main(["merge", str(source.root), str(tmp_path / "target")])

    assert WireStore(tmp_path / "target").cassette_ids() == ["f/a.spec.ts/one-1"]


def test_refresh_needs_the_account_in_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WDK_TEST_EMAIL", raising=False)
    monkeypatch.delenv("WDK_TEST_PASSWORD", raising=False)
    sites = tmp_path / "sites.yaml"
    sites.write_text("sites: {}\n")
    with pytest.raises(SystemExit, match="WDK_TEST_EMAIL"):
        main(
            [
                "refresh",
                str(tmp_path),
                f"--sites={sites}",
                f"--report={tmp_path / 'r.md'}",
            ]
        )


def test_serve_hands_the_upstream_to_the_proxy(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="takes no upstream"):
        main(
            [
                "serve",
                "--mode=replay",
                f"--wire={tmp_path / 'wire'}",
                f"--sites={QA_SITES_FILE}",
                "--host=127.0.0.1",
                f"--confdir={tmp_path / 'ca'}",
                "--upstream=http://127.0.0.1:1",
            ]
        )


def test_a_recording_proxy_needs_the_account_in_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WDK_TEST_EMAIL", raising=False)
    monkeypatch.delenv("WDK_TEST_PASSWORD", raising=False)
    with pytest.raises(SystemExit, match="WDK_TEST_EMAIL"):
        main(
            [
                "serve",
                "--mode=record",
                f"--wire={tmp_path}",
                f"--sites={QA_SITES_FILE}",
                "--host=127.0.0.1",
                f"--confdir={tmp_path / 'ca'}",
            ]
        )


def test_the_command_exits_non_zero_on_a_difference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(transcripts(2, 0), 2, 2),
    )
    wire.step(8, BOOLEAN, {"bq_operator": "UNION"})
    wire.add(
        "PUT",
        f"{USER}/strategies/50/step-tree",
        {
            "stepTree": {
                "stepId": 8,
                "primaryInput": {"stepId": 7},
                "secondaryInput": {"stepId": 7},
            }
        },
        status=204,
    )
    wire.add(
        "POST",
        f"{USER}/steps/8/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        report([], 3, 2),
    )
    wire.cassette()

    with pytest.raises(SystemExit) as stopped:
        main(["bench-reproduce", f"--wire={store.root}", f"--site={PLASMO}"])

    assert stopped.value.code == 1
    printed = capsys.readouterr().out
    assert "leaf_count equal 1" in printed
    assert "step_count differs 1" in printed
    assert (
        "differs t/one 5 step_count recorded transcripts 3, genes 2;"
        " evaluated transcripts 2, genes 2"
    ) in printed
