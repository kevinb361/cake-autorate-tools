"""Per-tick SUMMARY fold in the cake-autorate state bridge and its exporter series.

All logs here are synthetic (no addresses, no captured data). The bridge is loaded
with runpy exactly as tests/test_cake_autorate_bridge_resources.py does.
"""

from __future__ import annotations

import json
import os
import random
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BRIDGE = REPO_ROOT / "deploy" / "scripts" / "cake-autorate-state-bridge"
# The fold does not depend on the WAN; one generic bridge, run under two WAN names.
WANS = ("wan1", "wan2")
EXPORTER = REPO_ROOT / "deploy" / "scripts" / "cake-metrics-exporter"

# Byte-for-byte the header cake-autorate writes at the top of each log.
SUMMARY_HEADER = (
    "SUMMARY_HEADER; LOG_DATETIME; LOG_TIMESTAMP; DL_ACHIEVED_RATE_KBPS; UL_ACHIEVED_RATE_KBPS; "
    "DL_SUM_DELAYS; UL_SUM_DELAYS; DL_AVG_OWD_DELTA_US; UL_AVG_OWD_DELTA_US; DL_LOAD_CONDITION; "
    "UL_LOAD_CONDITION; CAKE_DL_RATE_KBPS; CAKE_UL_RATE_KBPS\n"
)
LOAD_HEADER = (
    "LOAD_HEADER; LOG_DATETIME; LOG_TIMESTAMP; PROC_TIME_US; DL_ACHIEVED_RATE_KBPS; "
    "UL_ACHIEVED_RATE_KBPS; CAKE_DL_RATE_KBPS; CAKE_UL_RATE_KBPS\n"
)


def summary(
    seq: int, dl_owd: float, ul_owd: float, dl_cond: str = "dl_idle", ul_cond: str = "ul_idle"
) -> str:
    fields = [
        "SUMMARY",
        "2026-01-01-00:00:00",
        f"{1_000_000 + seq * 0.05:.6f}",
        "400",
        "500",
        "0",
        "0",
        f"{dl_owd:g}",
        f"{ul_owd:g}",
        dl_cond,
        ul_cond,
        "450000",
        "30000",
    ]
    return "; ".join(fields) + "\n"


def other_lines(seq: int) -> str:
    return (
        f"LOAD; 2026-01-01-00:00:00; {seq}.0; {seq}.0; 400; 500; 450000; 30000\n"
        f"SHAPER; 2026-01-01-00:00:00; {seq}.0; tc qdisc change root dev test0 cake bandwidth 29000Kbit\n"
    )


def load_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str) -> dict[str, Any]:
    monkeypatch.setenv("WANCTL_EXTERNAL_WAN_NAME", wan)
    monkeypatch.setenv("WANCTL_EXTERNAL_METRICS_DB", str(tmp_path / f"metrics-{wan}.db"))
    monkeypatch.setenv("WANCTL_EXTERNAL_STATE_PATH", str(tmp_path / "state" / f"{wan}.json"))
    monkeypatch.setenv("WANCTL_EXTERNAL_METRICS_ENABLED", "0")
    monkeypatch.setenv("WANCTL_STATE_CHOWN", "0")
    monkeypatch.setenv("CAKE_AUTORATE_BRIDGE_LOG", str(tmp_path / "log" / f"cake-autorate.{wan}.log"))
    (tmp_path / "log").mkdir(exist_ok=True)
    return runpy.run_path(str(BRIDGE))


def append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)


class Reference:
    """Independent count, written from the documented field order and event rule."""

    def __init__(self) -> None:
        self.rows = 0
        self.events = {"download": 0, "upload": 0}
        self.ticks: dict[tuple[str, str], int] = {}
        self.last: dict[str, str | None] = {"download": None, "upload": None}

    def feed(self, text: str) -> None:
        for line in text.splitlines():
            parts = line.split("; ")
            if parts[0] != "SUMMARY":
                continue
            self.rows += 1
            for direction, index, prefix in (("download", 9, "dl_"), ("upload", 10, "ul_")):
                condition = parts[index].removeprefix(prefix)
                key = (direction, condition)
                self.ticks[key] = self.ticks.get(key, 0) + 1
                if condition.endswith("_bb") and not (self.last[direction] or "").endswith("_bb"):
                    self.events[direction] += 1
                self.last[direction] = condition


def fold_totals(fold: dict[str, Any]) -> tuple[int, dict[str, int], dict[tuple[str, str], int]]:
    events = {d: fold["directions"][d]["bufferbloat_events"] for d in ("download", "upload")}
    ticks = {
        (d, c): n
        for d in ("download", "upload")
        for c, n in fold["directions"][d]["condition_ticks"].items()
        if n
    }
    return fold["rows"], events, ticks


# ── field contract ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("wan", WANS)
def test_fold_indexes_match_the_cake_autorate_summary_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    header = [field.strip() for field in SUMMARY_HEADER.split(";")]
    for _name, prefix, owd_index, condition_index in ns["FOLD_DIRECTIONS"]:
        side = prefix[:2].upper()
        assert header[owd_index] == f"{side}_AVG_OWD_DELTA_US"
        assert header[condition_index] == f"{side}_LOAD_CONDITION"
    # The rate fields the existing parser uses stay where the header says.
    assert header[11:13] == ["CAKE_DL_RATE_KBPS", "CAKE_UL_RATE_KBPS"]


@pytest.mark.parametrize("wan", WANS)
def test_fold_counts_buckets_conditions_and_bufferbloat_transitions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    fold = ns["new_fold"]()
    lines = [
        SUMMARY_HEADER,
        LOAD_HEADER,
        summary(1, 900, 900),  # <= 1 ms bucket
        summary(2, 1000, 1000),  # boundary is inclusive
        summary(3, 3114, 3114, "dl_low", "ul_idle"),  # 5 ms bucket
        summary(4, 14_303, 14_303, "dl_idle_bb", "ul_idle_bb"),  # event both
        summary(5, 20_000, 20_000, "dl_high_bb", "ul_idle"),  # still bb: no new dl event
        summary(6, 68_940, 68_940, "dl_high", "ul_high"),
        summary(7, 300_000, 300_000, "dl_low_bb", "ul_low_bb"),  # +Inf; new events both
        summary(8, -50, -50, "dl_weird", "ul_idle"),  # negative and unknown condition
        other_lines(9),
        "SUMMARY; too; short\n",
        summary(10, 1, 1).replace("; 1; 1;", "; nan; 1;"),
        summary(11, 1, 1).replace("; 1; 1;", "; x; 1;"),
    ]
    for line in "".join(lines).splitlines():
        ns["fold_summary_line"](fold, line)

    assert fold["rows"] == 8
    assert fold["malformed_rows"] == 3
    down = fold["directions"]["download"]
    up = fold["directions"]["upload"]
    assert down["bufferbloat_events"] == 2
    assert up["bufferbloat_events"] == 2
    bounds = ns["FOLD_OWD_BUCKETS_US"]
    expected = [0] * (len(bounds) + 1)
    for value in (900, 1000, 3114, 14_303, 20_000, 68_940, 300_000, -50):
        index = next((i for i, upper in enumerate(bounds) if value <= upper), len(bounds))
        expected[index] += 1
    assert down["owd_delta_bucket_counts"] == expected
    assert down["owd_delta_count"] == 8 == sum(down["owd_delta_bucket_counts"])
    assert down["owd_delta_sum_us"] == pytest.approx(
        900 + 1000 + 3114 + 14_303 + 20_000 + 68_940 + 300_000
    )
    assert down["condition_ticks"] == {
        "idle": 2, "low": 1, "high": 1, "idle_bb": 1, "low_bb": 1, "high_bb": 1, "other": 1,
    }
    assert up["condition_ticks"] == {
        "idle": 5, "low": 0, "high": 1, "idle_bb": 1, "low_bb": 1, "high_bb": 0, "other": 0,
    }
    assert down["last_condition"] == "other" and up["last_condition"] == "idle"
    assert ns["valid_fold"](fold)


# ── incremental reading ──────────────────────────────────────────────────────


@pytest.mark.parametrize("wan", WANS)
def test_first_poll_baselines_without_folding_history_then_counts_each_row_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    log.write_text(SUMMARY_HEADER + summary(1, 1, 1, "dl_idle_bb", "ul_idle_bb") + "SUMMARY; part", "utf-8")

    first = ns["update_summary_fold"]()
    assert first["rows"] == 0 and first["log"]["offset"] < log.stat().st_size
    # The partial line at baseline is completed and then counted exactly once.
    append(log, "ial\n" + summary(2, 2000, 2000))
    second = ns["update_summary_fold"]()
    assert second["rows"] == 1 and second["malformed_rows"] == 1
    assert ns["update_summary_fold"]()["rows"] == 1  # idle poll

    half = summary(3, 3000, 3000, "dl_high_bb", "ul_idle")
    append(log, half[:20])
    assert ns["update_summary_fold"]()["rows"] == 1
    append(log, half[20:])
    third = ns["update_summary_fold"]()
    assert third["rows"] == 2
    assert third["directions"]["download"]["bufferbloat_events"] == 1
    assert sum(third["gaps"].values()) == 0


@pytest.mark.parametrize("wan", WANS)
def test_first_row_still_being_written_at_baseline_is_counted_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    """No line end anywhere yet: the baseline starts at that row, so it is folded when it completes."""
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    row = summary(1, 2000, 2000, "dl_idle_bb", "ul_idle")
    log.write_text(row[:20], "utf-8")

    first = ns["update_summary_fold"]()
    assert first["rows"] == 0 and first["log"]["offset"] == 0

    append(log, row[20:])
    second = ns["update_summary_fold"]()
    assert second["rows"] == 1 and second["malformed_rows"] == 0
    assert second["directions"]["download"]["bufferbloat_events"] == 1
    assert sum(second["gaps"].values()) == 0


@pytest.mark.parametrize("wan", WANS)
def test_overlong_tail_without_line_end_baselines_at_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    """More than the baseline scan with no line end cannot be a log row: start at the end of the file."""
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    log.write_text("x" * (ns["FOLD_BASELINE_SCAN_BYTES"] + 10), "utf-8")

    first = ns["update_summary_fold"]()
    assert first["rows"] == 0 and first["log"]["offset"] == log.stat().st_size


@pytest.mark.parametrize("wan", WANS)
def test_rotation_drains_the_old_file_before_the_new_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    log.write_text(SUMMARY_HEADER, "utf-8")
    ns["update_summary_fold"]()
    append(log, summary(1, 1, 1, "dl_idle_bb", "ul_idle"))
    ns["update_summary_fold"]()
    # Rows written after the last poll, then cake-autorate rotates the log.
    append(log, summary(2, 1, 1, "dl_idle", "ul_idle") + summary(3, 1, 1, "dl_low_bb", "ul_idle"))
    log.rename(Path(f"{log}.old"))
    log.write_text(SUMMARY_HEADER + summary(4, 1, 1, "dl_low_bb", "ul_low_bb"), "utf-8")

    fold = ns["update_summary_fold"]()
    assert fold["rows"] == 4
    # Row 3 opened an event in the old file; row 4 continues it (no double count).
    assert fold["directions"]["download"]["bufferbloat_events"] == 2
    assert fold["directions"]["upload"]["bufferbloat_events"] == 1
    assert sum(fold["gaps"].values()) == 0


@pytest.mark.parametrize("wan", WANS)
@pytest.mark.parametrize("case", ["rotated-missing", "truncated", "oversize"])
def test_unreadable_windows_are_counted_as_gaps_not_guessed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str, case: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    log.write_text(SUMMARY_HEADER, "utf-8")
    ns["update_summary_fold"]()
    append(log, summary(1, 1, 1))
    assert ns["update_summary_fold"]()["rows"] == 1

    if case == "rotated-missing":
        # New file created before the old one goes, so the inode cannot be reused;
        # no ".old" copy exists to drain.
        replacement = log.with_name("replacement.log")
        replacement.write_text(summary(2, 1, 1), "utf-8")
        replacement.replace(log)
        reason, rows = "rotated_unrecoverable", 2
    elif case == "truncated":
        log.write_text(summary(2, 1, 1), "utf-8")  # same inode, rewritten shorter
        reason, rows = "truncated", 2
    else:
        ns["update_summary_fold"].__globals__["FOLD_MAX_READ_BYTES"] = 200
        append(log, summary(2, 1, 1) * 5)
        reason, rows = "oversize", 1

    fold = ns["update_summary_fold"]()
    assert fold["gaps"][reason] == 1
    assert sum(fold["gaps"].values()) == 1
    assert fold["last_gap"]["reason"] == reason
    assert fold["rows"] == rows
    # After a gap the fold continues normally from its new position.
    append(log, summary(9, 1, 1))
    assert ns["update_summary_fold"]()["rows"] == rows + 1


@pytest.mark.parametrize("wan", WANS)
def test_restart_resumes_from_the_persisted_fold(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    log.write_text(SUMMARY_HEADER, "utf-8")
    ns["update_summary_fold"]()
    append(log, summary(1, 1, 1, "dl_idle_bb", "ul_idle"))
    persisted = ns["update_summary_fold"]()
    ns["write_state"]({"summary_fold": persisted})

    # Rows arrive while the bridge is down; a fresh process must count them once.
    append(log, summary(2, 1, 1, "dl_low_bb", "ul_idle") + summary(3, 1, 1, "dl_idle", "ul_idle"))
    restarted = load_bridge(monkeypatch, tmp_path, wan)
    fold = restarted["update_summary_fold"]()
    assert fold["rows"] == 3
    assert fold["directions"]["download"]["bufferbloat_events"] == 1  # bb continued
    assert sum(fold["gaps"].values()) == 0


@pytest.mark.parametrize("wan", WANS)
def test_invalid_persisted_fold_restarts_with_a_recorded_gap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    bad = ns["new_fold"]()
    bad["directions"]["upload"]["bufferbloat_events"] = -1
    ns["write_state"]({"summary_fold": bad})
    restarted = load_bridge(monkeypatch, tmp_path, wan)
    restarted["LOG"].write_text(SUMMARY_HEADER, "utf-8")
    fold = restarted["update_summary_fold"]()
    assert fold["gaps"]["invalid_state"] == 1
    assert fold["rows"] == 0 and restarted["valid_fold"](fold)


@pytest.mark.parametrize("wan", WANS)
def test_fold_failure_is_isolated_from_the_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    ns = load_bridge(monkeypatch, tmp_path, wan)
    ns["LOG"].write_text(SUMMARY_HEADER, "utf-8")
    ns["update_summary_fold"]()

    def boom(_fold: dict[str, Any]) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setitem(ns["update_summary_fold"].__globals__, "_advance_fold", boom)
    fold = ns["update_summary_fold"]()
    assert fold["gaps"]["error"] == 1 and fold["log"] is None


@pytest.mark.parametrize("wan", WANS)
def test_fold_can_be_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    monkeypatch.setenv("CAKE_AUTORATE_BRIDGE_FOLD", "0")
    ns = load_bridge(monkeypatch, tmp_path, wan)
    assert ns["update_summary_fold"]() is None


@pytest.mark.parametrize("wan", WANS)
def test_replayed_hour_matches_an_independent_count_in_any_poll_chunking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    """Synthetic ~hour at 20 Hz with bufferbloat bursts, one rotation and random
    write boundaries: the fold must equal the reference count exactly."""
    ns = load_bridge(monkeypatch, tmp_path, wan)
    log = ns["LOG"]
    rng = random.Random(20261107)
    states = ["idle", "low", "high"]
    text_parts = []
    for seq in range(72_000):
        dl = rng.choice(states)
        ul = rng.choice(states[:2])
        if rng.random() < 0.002:
            dl += "_bb"
        if rng.random() < 0.001:
            ul += "_bb"
        text_parts.append(summary(seq, rng.uniform(800, 70_000), rng.uniform(800, 70_000), f"dl_{dl}", f"ul_{ul}"))
        if seq % 4 == 0:
            text_parts.append(other_lines(seq))
    text = SUMMARY_HEADER + LOAD_HEADER + "".join(text_parts)

    log.write_text("", "utf-8")
    ns["update_summary_fold"]()  # baseline at the empty start
    reference = Reference()
    reference.feed(text)
    # cake-autorate rotates between whole lines, never inside one.
    rotate_at = text.index("\n", len(text) // 2) + 1
    position = 0
    rotated = False
    while position < len(text):
        step = rng.randint(1, 9_000)
        end = position + step
        if not rotated and position < rotate_at < end:
            end = rotate_at
        chunk = text[position:end]
        append(log, chunk)
        position += len(chunk)
        if not rotated and position >= rotate_at:
            log.rename(Path(f"{log}.old"))
            log.write_text("", "utf-8")
            rotated = True
        if rng.random() < 0.7:
            ns["update_summary_fold"]()
    fold = ns["update_summary_fold"]()

    assert sum(fold["gaps"].values()) == 0
    rows, events, ticks = fold_totals(fold)
    assert rows == reference.rows == 72_000
    assert events == reference.events
    assert ticks == reference.ticks
    assert events["download"] > 50 and events["upload"] > 20


@pytest.mark.parametrize("wan", WANS)
def test_oneshot_state_carries_the_fold(tmp_path: Path, wan: str) -> None:
    log_path = tmp_path / "cake.log"
    state_path = tmp_path / "state.json"
    log_path.write_text(SUMMARY_HEADER + summary(1, 1, 1), encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "WANCTL_EXTERNAL_WAN_NAME": wan,
            "WANCTL_EXTERNAL_DL_IF": "test-dl0",
            "WANCTL_EXTERNAL_UL_IF": "test-ul0",
            "CAKE_AUTORATE_BRIDGE_LOG": str(log_path),
            "WANCTL_EXTERNAL_STATE_PATH": str(state_path),
            "CAKE_AUTORATE_BRIDGE_ONESHOT": "1",
            "WANCTL_STATE_CHOWN": "0",
            "WANCTL_EXTERNAL_METRICS_ENABLED": "0",
            "WANCTL_EXTERNAL_RTT_ENABLED": "0",
        }
    )
    result = subprocess.run(
        [sys.executable, str(BRIDGE)], cwd=str(tmp_path), env=env, text=True,
        capture_output=True, check=False, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fold = state["summary_fold"]
    assert fold["schema"] == 1 and fold["rows"] == 0
    assert fold["log"]["offset"] == log_path.stat().st_size


# ── exporter ─────────────────────────────────────────────────────────────────


def load_exporter(monkeypatch: pytest.MonkeyPatch, state_dir: Path) -> dict[str, Any]:
    monkeypatch.setenv("CAKE_EXPORTER_STATE_DIR", str(state_dir))
    monkeypatch.setenv("CAKE_EXPORTER_WANS", ",".join(WANS))
    return runpy.run_path(str(EXPORTER))


def folded_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    bridge_dir = tmp_path / "bridge"
    bridge_dir.mkdir()
    ns = load_bridge(monkeypatch, bridge_dir, WANS[0])
    fold = ns["new_fold"]()
    for line in (
        summary(1, 900, 900),
        summary(2, 4000, 4000, "dl_low_bb", "ul_idle"),
        summary(3, 400_000, 400_000, "dl_high", "ul_high_bb"),
    ):
        ns["fold_summary_line"](fold, line.rstrip("\n"))
    return {"timestamp": "2026-01-01T00:00:00", "summary_fold": fold}


def test_exporter_renders_fold_histogram_events_and_ticks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state = folded_state(monkeypatch, tmp_path)
    (tmp_path / "wan1_state.json").write_text(json.dumps(state), encoding="utf-8")
    exposition = load_exporter(monkeypatch, tmp_path)["render"]()

    assert "# TYPE cake_owd_delta_seconds histogram" in exposition
    assert exposition.count("# TYPE cake_owd_delta_seconds histogram") == 1
    assert "not a one-way delay" in exposition
    base = 'wan="wan1",direction="download"'
    assert f'cake_owd_delta_seconds_bucket{{{base},le="0.001"}} 1' in exposition
    assert f'cake_owd_delta_seconds_bucket{{{base},le="0.005"}} 2' in exposition
    assert f'cake_owd_delta_seconds_bucket{{{base},le="0.25"}} 2' in exposition
    assert f'cake_owd_delta_seconds_bucket{{{base},le="+Inf"}} 3' in exposition
    assert f"cake_owd_delta_seconds_count{{{base}}} 3" in exposition
    assert f"cake_owd_delta_seconds_sum{{{base}}} 0.4049" in exposition
    assert f"cake_bufferbloat_events_total{{{base}}} 1" in exposition
    assert 'cake_bufferbloat_events_total{wan="wan1",direction="upload"} 1' in exposition
    assert f'cake_load_ticks_total{{{base},condition="low_bb"}} 1' in exposition
    assert f'cake_load_ticks_total{{{base},condition="other"}} 0' in exposition
    assert 'cake_summary_rows_total{wan="wan1"} 3' in exposition
    assert 'cake_summary_fold_gaps_total{wan="wan1",reason="oversize"} 0' in exposition
    assert 'cake_summary_fold_up{wan="wan1"} 1' in exposition
    # wan2 has no state file: no fold series at all for it.
    assert 'cake_summary_fold_up{wan="wan2"}' not in exposition
    buckets = [
        int(line.rsplit(" ", 1)[1])
        for line in exposition.splitlines()
        if line.startswith(f"cake_owd_delta_seconds_bucket{{{base}")
    ]
    assert buckets == sorted(buckets) and len(buckets) == 13


@pytest.mark.parametrize(
    "mutate",
    [
        lambda f: f.update(schema=2),
        lambda f: f["directions"]["download"]["owd_delta_bucket_counts"].append(1),
        lambda f: f["directions"]["download"].update(owd_delta_count=99),
        lambda f: f["directions"]["upload"]["condition_ticks"].update(attacker=1),
        lambda f: f.update(owd_bucket_upper_us=[5, 1]),
        lambda f: f["gaps"].update(error=-1),
    ],
    ids=["schema", "bucket-length", "count-mismatch", "unknown-condition", "bounds-order", "negative-gap"],
)
def test_exporter_fails_the_fold_closed_on_any_shape_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mutate: Any
) -> None:
    state = folded_state(monkeypatch, tmp_path)
    mutate(state["summary_fold"])
    (tmp_path / "wan1_state.json").write_text(json.dumps(state), encoding="utf-8")
    exposition = load_exporter(monkeypatch, tmp_path)["render"]()

    assert 'cake_summary_fold_up{wan="wan1"} 0' in exposition
    for name in ("cake_owd_delta_seconds", "cake_bufferbloat_events_total", "cake_load_ticks_total",
                 "cake_summary_rows_total", "attacker"):
        assert name not in exposition
    assert 'cake_state_up{wan="wan1"} 1' in exposition
