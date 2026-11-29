"""Bridge load-condition contract: busy versus bufferbloat.

cake-autorate reports a load condition per direction (idle/low/high plus a "_bb"
suffix while bufferbloat is detected). The bridge maps it to a wanctl zone and now
also carries the raw condition so /health consumers can tell a busy line (high,
no bufferbloat) from a bufferbloated one. Synthetic state only; no network.
"""

from __future__ import annotations

import json
import os
import runpy
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BRIDGE = REPO_ROOT / "deploy" / "scripts" / "cake-autorate-state-bridge"
# The condition contract does not depend on the WAN; one generic bridge, run under two WAN names.
WANS = ("wan1", "wan2")
EXPORTER = REPO_ROOT / "deploy" / "scripts" / "cake-metrics-exporter"


def _load_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str) -> dict[str, Any]:
    monkeypatch.setenv("WANCTL_EXTERNAL_WAN_NAME", wan)
    monkeypatch.setenv("WANCTL_EXTERNAL_STATE_PATH", str(tmp_path / "state" / f"{wan}.json"))
    monkeypatch.setenv("WANCTL_EXTERNAL_METRICS_ENABLED", "0")
    monkeypatch.setenv("WANCTL_EXTERNAL_RTT_ENABLED", "0")
    monkeypatch.setenv("WANCTL_STATE_CHOWN", "0")
    namespace = runpy.run_path(str(BRIDGE))
    # No qdisc reads from the test host.
    namespace["build_state"].__globals__["qdisc_snapshots"] = lambda devices: {
        device: (None, "test") for device in devices
    }
    return namespace


@pytest.mark.parametrize("wan", WANS)
@pytest.mark.parametrize(
    ("condition", "zone"),
    [
        ("dl_idle", "GREEN"),
        ("dl_low", "GREEN"),
        ("ul_idle", "GREEN"),
        ("ul_low", "GREEN"),
        ("dl_high", "YELLOW"),
        ("ul_high", "YELLOW"),
        ("dl_high_bb", "YELLOW"),
        ("dl_low_bb", "YELLOW"),
        ("dl_idle_bb", "YELLOW"),
        ("ul_low_bb", "YELLOW"),
        ("ul_idle_bb", "YELLOW"),
        ("DL_LOW_BB", "YELLOW"),
        ("dl_bufferbloat", "YELLOW"),
        ("dl_unexpected", "YELLOW"),
    ],
)
def test_bufferbloat_is_never_green(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str, condition: str, zone: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    assert namespace["status_to_state"](condition) == zone


@pytest.mark.parametrize("wan", WANS)
def test_state_and_health_carry_raw_condition(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    state, streak = namespace["build_state"]((600_000_000, 18_000_000, "dl_high", "ul_low_bb"), 3)

    assert streak == 0
    assert state["congestion"] == {
        "dl_state": "YELLOW",
        "ul_state": "YELLOW",
        "dl_condition": "dl_high",
        "ul_condition": "ul_low_bb",
        "condition_at": None,  # no log row read in this test: age unknown
    }

    namespace["write_state"](state)
    health = namespace["health_payload"]()
    entry = health["wans"][0]
    assert entry["download"]["state"] == "YELLOW"
    assert entry["upload"]["state"] == "YELLOW"
    assert entry["congestion"]["dl_condition"] == "dl_high"
    assert entry["congestion"]["ul_condition"] == "ul_low_bb"


@pytest.mark.parametrize("wan", WANS)
def test_condition_is_bounded_and_stripped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    assert namespace["load_condition"]("  dl_high_bb ") == "dl_high_bb"
    assert len(namespace["load_condition"]("dl_" + "x" * 200)) == namespace["CONDITION_MAX_CHARS"]


@pytest.mark.parametrize("wan", WANS)
def test_low_load_bufferbloat_freezes_baseline_upward(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    """Baseline may only absorb an upward sample while both directions are GREEN."""
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    update_rtt = namespace["update_rtt"]
    update_rtt.__globals__["measure_rtt_ms"] = lambda: 21.0
    previous = {"ewma": {"baseline_rtt": 20.0, "load_rtt": 20.0}}

    dl_state = namespace["status_to_state"]("dl_low_bb")
    ul_state = namespace["status_to_state"]("ul_idle")
    baseline, load, backend = update_rtt(dl_state, ul_state, previous)

    assert (baseline, load, backend) == (20.0, 21.0, "fping")


def _summary(timestamp: str, dl: str = "dl_high", ul: str = "ul_idle") -> str:
    return f"SUMMARY; 2026-11-10-00:00:00; {timestamp}; 1; 1; 0; 0; 2000; 2000; {dl}; {ul}; 600000; 18000\n"


def _health_after_poll(
    namespace: dict[str, Any], log: Path, rtt_ms: float | None
) -> dict[str, Any]:
    """One bridge poll through the real log reader, build_state and health_payload."""
    globals_ = namespace["build_state"].__globals__
    globals_["LOG"] = log
    globals_["measure_rtt_ms"] = lambda: rtt_ms
    parsed = namespace["latest_parsed_row"]()
    assert parsed is not None
    state, _ = namespace["build_state"](parsed, 0)
    namespace["write_state"](state)
    return namespace["health_payload"]()["wans"][0]


@pytest.mark.parametrize("wan", WANS)
def test_fresh_row_and_fresh_rtt_are_reported_fresh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    log = tmp_path / "cake.log"
    log.write_text(_summary(f"{time.time():.6f}"), encoding="utf-8")

    entry = _health_after_poll(namespace, log, 21.0)

    assert entry["measurement"]["rtt_ok"] is True
    assert entry["measurement"]["backend"] == "fping"
    assert 0 <= entry["congestion"]["condition_age_sec"] < 5
    assert entry["congestion"]["dl_condition"] == "dl_high"


@pytest.mark.parametrize("wan", WANS)
def test_stalled_log_reports_true_row_age_on_every_poll(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    """The cached row is re-served while the log does not grow; its age must keep showing."""
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    log = tmp_path / "cake.log"
    log.write_text(_summary(f"{time.time() - 3600:.6f}"), encoding="utf-8")
    # A freshly touched file must not make an old row look new.
    os.utime(log, None)

    first = _health_after_poll(namespace, log, 21.0)
    second = _health_after_poll(namespace, log, 21.0)  # log unchanged: cached row

    for entry in (first, second):
        assert entry["measurement"]["available"] is True  # state file is young...
        assert entry["congestion"]["condition_age_sec"] >= 3590  # ...the condition is not


@pytest.mark.parametrize("wan", WANS)
def test_failed_rtt_probe_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    log = tmp_path / "cake.log"
    log.write_text(_summary(f"{time.time():.6f}"), encoding="utf-8")

    entry = _health_after_poll(namespace, log, None)

    assert entry["measurement"]["available"] is True  # carried numeric RTT, young state file
    assert entry["measurement"]["rtt_ok"] is False
    assert entry["measurement"]["backend"] is None


@pytest.mark.parametrize("wan", WANS)
@pytest.mark.parametrize("timestamp", ["0", "-5", "nan", "inf", "not-a-time", "FUTURE"])
def test_unusable_row_timestamp_means_unknown_age(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str, timestamp: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    log = tmp_path / "cake.log"
    if timestamp == "FUTURE":
        timestamp = f"{time.time() + 3600:.6f}"
    log.write_text(_summary(timestamp), encoding="utf-8")

    entry = _health_after_poll(namespace, log, 21.0)

    assert entry["congestion"]["condition_age_sec"] is None


@pytest.mark.parametrize("wan", WANS)
def test_appended_row_refreshes_age_and_partial_line_does_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wan: str
) -> None:
    namespace = _load_bridge(monkeypatch, tmp_path, wan)
    log = tmp_path / "cake.log"
    log.write_text(_summary(f"{time.time() - 600:.6f}"), encoding="utf-8")
    assert _health_after_poll(namespace, log, 21.0)["congestion"]["condition_age_sec"] >= 590

    with log.open("a", encoding="utf-8") as handle:
        handle.write("SHAPER; not a load row\n")
        handle.write(_summary(f"{time.time():.6f}").rstrip("\n"))  # incomplete line
    assert _health_after_poll(namespace, log, 21.0)["congestion"]["condition_age_sec"] >= 590

    with log.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    assert _health_after_poll(namespace, log, 21.0)["congestion"]["condition_age_sec"] < 5


def test_exporter_ignores_condition_fields(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """cake_congestion_state is still derived from dl_state/ul_state only."""
    state = {
        "timestamp": "2026-11-10T12:00:00",
        "download": {"current_rate": 600_000_000},
        "upload": {"current_rate": 18_000_000},
        "congestion": {
            "dl_state": "YELLOW",
            "ul_state": "GREEN",
            "dl_condition": "dl_high",
            "ul_condition": "ul_idle",
        },
        "ewma": {"baseline_rtt": 20.0, "load_rtt": 21.0},
    }
    (tmp_path / "wan1_state.json").write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("CAKE_EXPORTER_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("CAKE_EXPORTER_WANS", "wan1")

    exposition = runpy.run_path(str(EXPORTER))["render"]()

    assert 'cake_congestion_state{wan="wan1",direction="download"} 1' in exposition
    assert 'cake_congestion_state{wan="wan1",direction="upload"} 0' in exposition
    assert "condition" not in exposition
