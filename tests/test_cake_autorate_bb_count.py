"""scripts/cake-autorate-bb-count.py: the reference count for bufferbloat parity.

Synthetic logs only. The last test checks the count against the bridge fold over
the same rows, which is the comparison a parity check on real logs makes.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import random
import runpy
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "cake-autorate-bb-count.py"
BRIDGE = REPO_ROOT / "deploy" / "scripts" / "cake-autorate-state-bridge"

spec = importlib.util.spec_from_file_location("cake_autorate_bb_count", SCRIPT)
assert spec and spec.loader
bb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bb)


def row(t: float, dl: str, ul: str) -> str:
    return f"SUMMARY; 2026-01-01-00:00:00; {t:.6f}; 1; 1; 0; 0; 2000; 2000; dl_{dl}; ul_{ul}; 1; 1\n"


def test_window_counts_rows_ticks_and_only_new_episodes() -> None:
    lines = [
        "SUMMARY_HEADER; LOG_DATETIME; LOG_TIMESTAMP; ...\n",
        row(99.0, "idle_bb", "idle"),  # before the window: seeds the previous condition
        row(100.0, "high_bb", "idle"),  # episode already running: not a new event
        row(100.5, "idle", "low_bb"),  # new upload event
        "LOAD; x; 100.6; 1; 1; 1; 1; 1\n",
        row(101.0, "low_bb", "low_bb"),  # new download event, upload continues
        "SUMMARY; short\n",
        row(102.0, "idle_bb", "idle"),  # at end: excluded
    ]
    result = bb.count(lines, 100.0, 102.0)
    assert result["rows"] == 3
    assert result["events"] == {"download": 1, "upload": 1}
    assert result["ticks"]["download"] == {"high_bb": 1, "idle": 1, "low_bb": 1}
    assert result["ticks"]["upload"] == {"idle": 1, "low_bb": 2}
    assert (result["first_timestamp"], result["last_timestamp"]) == (100.0, 101.0)
    assert result["malformed_rows"] == 0  # the short row has no readable timestamp


def test_cli_reads_gzip_and_plain_files_in_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = tmp_path / "old.log.gz"
    with gzip.open(old, "wt", encoding="utf-8") as handle:
        handle.write(row(10.0, "idle", "idle") + row(11.0, "idle_bb", "idle"))
    new = tmp_path / "new.log"
    new.write_text(row(12.0, "idle_bb", "idle") + row(13.0, "idle", "idle"), encoding="utf-8")

    assert bb.main(["--start", "12", "--end", "20", str(old), str(new)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["rows"] == 2 and result["events"]["download"] == 0  # continued from old file


def test_cli_rejects_an_empty_window() -> None:
    with pytest.raises(SystemExit):
        bb.main(["--start", "5", "--end", "5", "x.log"])


def test_reference_count_equals_the_bridge_fold_over_the_same_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rng = random.Random(7)
    lines = []
    for seq in range(20_000):
        dl = rng.choice(["idle", "low", "high"]) + ("_bb" if rng.random() < 0.01 else "")
        ul = rng.choice(["idle", "low"]) + ("_bb" if rng.random() < 0.005 else "")
        lines.append(row(1000 + seq * 0.05, dl, ul))

    monkeypatch.setenv("WANCTL_EXTERNAL_STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("WANCTL_EXTERNAL_METRICS_ENABLED", "0")
    ns = runpy.run_path(str(BRIDGE))
    fold = ns["new_fold"]()
    for line in lines:
        ns["fold_summary_line"](fold, line.rstrip("\n"))
    reference = bb.count(lines, 0, 10**12)

    assert reference["rows"] == fold["rows"] == 20_000
    assert reference["events"] == {
        side: fold["directions"][side]["bufferbloat_events"] for side in ("download", "upload")
    }
    for side in ("download", "upload"):
        folded = {k: v for k, v in fold["directions"][side]["condition_ticks"].items() if v}
        assert reference["ticks"][side] == folded
