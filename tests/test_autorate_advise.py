"""advise/autorate-advise, build slice 1: offline report and check (DESIGN-r6).

Synthetic logs only. The script reads files and prints; it never touches the network or a router.
Every expectation below was written before the first run. Each test runs under each available
shell/awk pair (dash + gawk, dash + mawk, busybox sh + busybox awk) for portability.
"""

from __future__ import annotations

import gzip
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "advise" / "autorate-advise"

T0 = 1793757600  # an hour boundary: 2026-11-03 20:00:00 at UTC-6
SH = (
    "SUMMARY_HEADER; LOG_DATETIME; LOG_TIMESTAMP; DL_ACHIEVED_RATE_KBPS; UL_ACHIEVED_RATE_KBPS; DL_SUM_DELAYS; "
    "UL_SUM_DELAYS; DL_AVG_OWD_DELTA_US; UL_AVG_OWD_DELTA_US; DL_LOAD_CONDITION; UL_LOAD_CONDITION; "
    "CAKE_DL_RATE_KBPS; CAKE_UL_RATE_KBPS"
)
LH = (
    "LOAD_HEADER; LOG_DATETIME; LOG_TIMESTAMP; PROC_TIME_US; DL_ACHIEVED_RATE_KBPS; UL_ACHIEVED_RATE_KBPS; "
    "CAKE_DL_RATE_KBPS; CAKE_UL_RATE_KBPS"
)
FORBIDDEN = [
    r"recommend",
    r"should set",
    r"\bsafe\b",
    r"confidence",
    r"caused by",
    r"because of your traffic",
    r"outside the shaper",
    r"\bcable\b",
    r"docsis",
    r"cellular",
    r"\blte\b",
    r"\b5g\b",
    r"starlink",
    r"vdsl",
    r"fixed-rate",
]


def dt(t: float) -> str:
    return time.strftime("%Y-%m-%d-%H:%M:%S", time.gmtime(int(t) - 6 * 3600))


class Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, typ: str, t: float, msg: str, label: str | None = None) -> None:
        self.lines.append(f"{typ}; {label or dt(t)}; {t:.6f}; {msg}")

    def headers(self) -> Log:
        self.lines += [SH, LH]
        return self

    def group(
        self, t, pinger="fping-ts", dl=(20000, 300000, 520000), ul=(5000, 15000, 22000), monitor=(), binary=False
    ):
        self.add("DEBUG", t, "CAKE-autorate version: 3.3.0-PRERELEASE")
        self.add("DEBUG", t + 0.01, ("pinger_binary:" if binary else "pinger_method:") + pinger)
        if dl:
            self.add("DEBUG", t + 0.02, f"download interface: ifb-wan ({dl[0]} / {dl[1]} / {dl[2]})")
        if ul:
            self.add("DEBUG", t + 0.03, f"upload interface: wan ({ul[0]} / {ul[1]} / {ul[2]})")
        for d in monitor:
            self.add("DEBUG", t + 0.04, f"adjust_{d}_shaper_rate=0 -- {d} is monitor-only; load_percent[{d}] is ...")
        return self

    def started(self, t: float) -> Log:
        self.add("INFO", t, "Started cake-autorate with PID: 1234 and config: /root/cake-autorate/config.primary.sh")
        return self

    def state(self, t: float, frm: str, to: str) -> Log:
        self.add("DEBUG", t, f"Changing main state from: {frm} to: {to}")
        return self

    def summary(self, t, dlA=1000, ulA=500, dlc="dl_idle", ulc="ul_idle", dlR=300000, ulR=15000, label=None):
        self.lines.append(
            f"SUMMARY; {label or dt(t)}; {t:.6f}; {dlA}; {ulA}; 0; 0; 1000; 1000; {dlc}; {ulc}; {dlR}; {ulR}"
        )

    def load(self, t, dlA=1000, ulA=500, dlR=300000, ulR=15000, label=None):
        self.lines.append(f"LOAD; {label or dt(t)}; {t:.6f}; {t:.6f}; {dlA}; {ulA}; {dlR}; {ulR}")

    def observed(self, sec, dlA=1000, ulA=500, dlc="dl_idle", ulc="ul_idle", dlR=300000, ulR=15000, label=None):
        for i in range(4):
            self.summary(sec + 0.1 + 0.2 * i, dlA, ulA, dlc, ulc, dlR, ulR, label)
        for i in range(5):
            self.load(sec + 0.05 + 0.2 * i, dlA, ulA, dlR, ulR, label)
        return self

    def loadonly(self, sec, dlA=1000, ulA=500, label=None):
        for i in range(5):
            self.load(sec + 0.05 + 0.2 * i, dlA, ulA, label=label)
        return self

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def combos() -> list[tuple[str, list[str], list[str]]]:
    found = []
    if shutil.which("dash") and shutil.which("gawk"):
        found.append(("dash-gawk", ["dash"], ["gawk"]))
    if shutil.which("dash") and shutil.which("mawk"):
        found.append(("dash-mawk", ["dash"], ["mawk"]))
    if shutil.which("busybox"):
        found.append(("busybox", ["busybox", "sh"], ["busybox", "awk"]))
    if not found:
        found.append(("sh-awk", ["sh"], ["awk"]))
    return found


@pytest.fixture(params=combos(), ids=lambda c: c[0])
def run(request, tmp_path):
    name, shell, awk = request.param
    wrapper = tmp_path / "awk-wrapper"
    wrapper.write_text("#!/bin/sh\nexec " + " ".join(awk) + ' "$@"\n')
    wrapper.chmod(0o700)
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()

    def _run(
        *args: str,
        stdin: str | None = None,
        ok: bool = True,
        extra_env: dict[str, str] | None = None,
        path_prefix: str | None = None,
        timeout: int = 120,
    ) -> subprocess.CompletedProcess[str]:
        path = os.environ["PATH"] if path_prefix is None else path_prefix + os.pathsep + os.environ["PATH"]
        env = {"PATH": path, "LC_ALL": "C", "AUTORATE_ADVISE_AWK": str(wrapper), "TMPDIR": str(tmpdir)}
        env.update(extra_env or {})
        proc = subprocess.run(
            [*shell, str(SCRIPT), *args], input=stdin, capture_output=True, text=True, env=env, timeout=timeout
        )
        if ok:
            assert proc.returncode == 0, proc.stderr
        return proc

    _run.combo = name  # type: ignore[attr-defined]
    return _run


def write(tmp_path: Path, name: str, log: Log | str) -> str:
    p = tmp_path / name
    p.write_text(log.text() if isinstance(log, Log) else log)
    return str(p)


def rows(out: str) -> list[list[str]]:
    """Data rows inside blocks; also checks every block's framing and row count."""
    result: list[list[str]] = []
    block: list[list[str]] | None = None
    eh = None
    for line in out.splitlines():
        f = line.split()
        if not f:
            continue
        if f[0] == "[":
            assert block is None
            block, eh = [], f[1]
        elif f[0] == "]":
            assert block is not None and f[1] == eh and int(f[4]) == len(block)
            assert int(f[2]) == (int(eh) + 1) * 3600 == int(f[3])
            result += block
            block = None
        elif block is not None:
            block.append(f)
    assert block is None
    return result


def classes(rs: list[list[str]], epoch: str | None = None) -> dict[str, int]:
    names = ["observed", "asleep", "stalled", "loadonly", "unknown", "lost"]
    total = dict.fromkeys(names, 0)
    for r in rs:
        if r[0] == "H" and r[2] == "dl" and (epoch is None or r[1] == epoch):
            for i, n in enumerate(names):
                total[n] += int(r[3 + i])
    return total


def prow(rs, epoch: str) -> list[str]:
    found = [r for r in rs if r[0] == "P" and r[1] == epoch]
    assert len(found) == 1
    return found[0]


def xrows(rs, d: str) -> list[tuple[int, int, str, str]]:
    return [(int(r[3]) - T0, int(r[4]), r[5], r[6]) for r in rs if r[0] == "X" and r[2] == d]


def tracked_start() -> Log:
    return Log().headers().group(T0 - 1).started(T0 + 0.5)


# --- second classes (DESIGN-r6 3.1, App. B.6, B.10) ------------------------------------------


def test_b6a_no_replies_without_transition_is_load_only(run, tmp_path):
    log = tracked_start()
    for s in range(1, 11):
        log.observed(T0 + s)
    for s in range(11, 31):
        log.loadonly(T0 + s)
    for s in range(31, 41):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "a.log", log)).stdout)
    assert classes(rs) == {"observed": 20, "asleep": 0, "stalled": 0, "loadonly": 20, "unknown": 0, "lost": 0}


def test_b6b_stall_transition_second_is_load_only_then_stalled(run, tmp_path):
    log = tracked_start()
    for s in range(1, 11):
        log.observed(T0 + s)
    log.lines.append("")  # blank lines are ignored
    for s in range(11, 31):
        if s == 21:
            log.state(T0 + 21.4, "RUNNING", "STALL")  # logged in time order, inside second 21
        log.loadonly(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "b.log", log)).stdout)
    assert classes(rs) == {"observed": 10, "asleep": 0, "stalled": 9, "loadonly": 11, "unknown": 0, "lost": 0}


def test_asleep_needs_whole_idle_second_with_load_and_precedence(run, tmp_path):
    log = tracked_start()
    for s in range(1, 11):
        log.observed(T0 + s)
    log.state(T0 + 11.2, "RUNNING", "IDLE")
    for s in range(11, 31):
        if s == 20:
            continue  # no lines at all: unknown
        if s == 25:
            log.observed(T0 + s)  # SUMMARY wins over asleep
        else:
            log.loadonly(T0 + s)
    log.state(T0 + 31.1, "IDLE", "RUNNING")
    for s in range(31, 36):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "c.log", log)).stdout)
    assert classes(rs) == {"observed": 16, "asleep": 17, "stalled": 0, "loadonly": 1, "unknown": 1, "lost": 0}


def test_b10_started_without_group_is_untracked(run, tmp_path):
    log = Log().headers().started(T0 + 0.5)
    log.state(T0 + 10.5, "RUNNING", "IDLE")  # state lines without a seen group are not used
    for s in range(1, 301):
        log.loadonly(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "d.log", log)).stdout)
    assert classes(rs) == {"observed": 0, "asleep": 0, "stalled": 0, "loadonly": 300, "unknown": 0, "lost": 0}
    p = prow(rs, "1")
    assert p[3:6] == ["started", "0", "0"]  # kind, state tracked, bounds known
    assert p[6:12] == ["-"] * 6 and p[12:15] == ["?", "?", "?"]


# --- epochs and settings (DESIGN-r6 4.1, 4.2, App. B.9) ---------------------------------------


def two_part_fixture() -> tuple[Log, Log]:
    first = tracked_start()
    for s in range(1, 11):
        first.observed(T0 + s)
    second = Log().headers()
    for s in range(11, 21):
        second.observed(T0 + s)  # 0.7 s after the last line of the first part: still a break
    return first, second


def test_b9_file_boundary_always_starts_unknown_epoch(run, tmp_path):
    first, second = two_part_fixture()
    rs = rows(run("report", "--emit-rows", write(tmp_path, "1.log", first), write(tmp_path, "2.log", second)).stdout)
    assert prow(rs, "1")[3:6] == ["started", "1", "1"]
    p2 = prow(rs, "2")
    assert p2[2:6] == ["?", "break", "0", "0"]
    assert classes(rs, "1")["observed"] == 10 and classes(rs, "2")["observed"] == 10
    assert [r[3] for r in rs if r[0] == "G"] == ["file"]


def test_b9_mid_file_header_block_breaks_the_same_way(run, tmp_path):
    first, second = two_part_fixture()
    joined = Log()
    joined.lines = first.lines + second.lines
    rs = rows(run("report", "--emit-rows", write(tmp_path, "x.log", joined)).stdout)
    assert prow(rs, "2")[2:6] == ["?", "break", "0", "0"]
    assert [r[3] for r in rs if r[0] == "G"] == ["header"]


def test_b9_second_file_gzip_is_read(run, tmp_path):
    first, second = two_part_fixture()
    gz = tmp_path / "2.log.gz"
    with gzip.open(gz, "wt") as handle:
        handle.write(second.text())
    rs = rows(run("report", "--emit-rows", write(tmp_path, "1.log", first), str(gz)).stdout)
    assert classes(rs, "2")["observed"] == 10


def test_group_cut_by_file_boundary_is_discarded(run, tmp_path):
    a = Log().headers().group(T0)
    b = Log().headers().started(T0 + 1.5)
    for s in range(2, 7):
        b.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "a.log", a), write(tmp_path, "b.log", b)).stdout)
    p = prow(rs, "1")
    assert p[3:6] == ["started", "0", "0"]


def test_group_cut_by_mid_file_header_block_is_discarded(run, tmp_path):
    # build review r1 B1: one file; a second header block sits between the group and Started
    log = Log().headers().group(T0)
    log.headers()
    log.started(T0 + 1.5)
    log.state(T0 + 3.5, "RUNNING", "IDLE")
    for s in range(2, 3):
        log.observed(T0 + s)
    for s in range(3, 10):
        log.loadonly(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "g.log", log)).stdout)
    p = prow(rs, "1")
    assert p[3:6] == ["started", "0", "0"]
    assert p[6:15] == ["-"] * 6 + ["?", "?", "?"]
    assert classes(rs) == {"observed": 1, "asleep": 0, "stalled": 0, "loadonly": 7, "unknown": 0, "lost": 0}


def test_failed_start_group_is_replaced_by_the_next_one(run, tmp_path):
    log = Log().headers().group(T0 - 5, dl=(1, 2, 3)).group(T0 - 1, dl=(40000, 50000, 60000)).started(T0 + 0.5)
    for s in range(1, 6):
        log.observed(T0 + s)
    p = prow(rows(run("report", "--emit-rows", write(tmp_path, "f.log", log)).stdout), "1")
    assert p[6:12] == ["40000", "50000", "60000", "5000", "15000", "22000"]


def test_monitor_only_lines_are_positive_and_absence_is_unknown(run, tmp_path):
    log = Log().headers().group(T0 - 1, monitor=("ul",)).started(T0 + 0.5)
    for s in range(1, 4):
        log.observed(T0 + s)
    log.add("DEBUG", T0 + 4.0, "adjust_dl_shaper_rate set to 0 in config, so skipping the corresponding tc call.")
    for s in range(4, 8):
        log.observed(T0 + s)
    p = prow(rows(run("report", "--emit-rows", write(tmp_path, "m.log", log)).stdout), "1")
    assert p[13:15] == ["0", "0"]
    plain = tracked_start()
    plain.observed(T0 + 1)
    p = prow(rows(run("report", "--emit-rows", write(tmp_path, "n.log", plain)).stdout), "1")
    assert p[12:15] == ["owd", "?", "?"]


# --- delay episodes (DESIGN-r6 3.4) -----------------------------------------------------------


def test_episode_merging_gaps_and_cuts(run, tmp_path):
    log = tracked_start()
    cond = {
        1: "dl_high_bb",
        2: "dl_high_bb",
        3: "dl_high_bb",
        4: "dl_high",
        5: "dl_high_bb",
        6: "dl_high_bb",
        7: "dl_low",
        8: "dl_low",
        9: "dl_low_bb",
        10: "dl_idle",
        11: "dl_idle",
        12: "dl_idle_bb",
    }
    for s in range(1, 13):
        log.observed(T0 + s, dlA=1000 * s, dlc=cond[s])
    log.loadonly(T0 + 13)
    log.observed(T0 + 14)
    log.observed(T0 + 15)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "e.log", log)).stdout)
    assert xrows(rs, "dl") == [(1, 6, "high", "1000"), (9, 1, "low", "9000"), (12, 1, "idle", "12000")]
    assert xrows(rs, "ul") == []
    assert sum(int(r[14]) for r in rs if r[0] == "H" and r[2] == "dl") == 1  # runs_cut


@pytest.mark.parametrize("binary", [False, True])
def test_round_trip_pinger_reports_either_direction(run, tmp_path, binary):
    log = Log().headers().group(T0 - 1, pinger="fping", binary=binary).started(T0 + 0.5)
    log.observed(T0 + 1, ulc="ul_low_bb")
    log.observed(T0 + 2, ulc="ul_low_bb")
    for s in range(3, 6):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "r.log", log)).stdout)
    assert prow(rs, "1")[12] == "rtt"
    assert xrows(rs, "either") == [(1, 2, "low", "-")]
    assert xrows(rs, "ul") == []


# --- histograms and tables (DESIGN-r6 3.3, App. B.7, B.8) ---------------------------------------


def test_b8_zero_bin_same_bin_and_exact_largest(run, tmp_path):
    log = Log().headers()
    for s in range(1, 301):
        log.loadonly(T0 + s, dlA=0)
    for s in range(301, 451):
        log.loadonly(T0 + s, dlA=1000)
    for s in range(451, 601):
        log.loadonly(T0 + s, dlA=1015)
    path = write(tmp_path, "h.log", log)
    rs = rows(run("report", "--emit-rows", path).stdout)
    arow = [r for r in rs if r[0] == "A" and r[2] == "dl" and r[3] == "all"]
    assert len(arow) == 1 and arow[0][4] == "1015"
    assert dict(x.split(":") for x in arow[0][5:]) == {"z": "300", "141": "300"}
    out = run("report", path).stdout
    whole = [line for line in out.splitlines() if line.strip().startswith("whole")][0]
    assert whole.split() == ["whole", "600", "<1", "~996", "~996", "1015"]


def test_b7_busy_table_is_per_epoch_and_labelled(run, tmp_path):
    a = Log().headers()
    b = Log().headers()
    for s in range(1, 601):
        a.observed(T0 + s, dlA=300000, dlc="dl_high", dlR=360000)
        b.observed(T0 + 3600 + s, dlA=300000, dlc="dl_low", dlR=420000)
    pa, pb = write(tmp_path, "a.log", a), write(tmp_path, "b.log", b)
    rs = rows(run("report", "--emit-rows", pa, pb).stdout)
    busy = {r[1] for r in rs if r[0] == "A" and r[3] == "busy" and r[2] == "dl"}
    assert busy == {"1"}
    out = run("report", pa, pb).stdout
    assert "ACHIEVED RATES, BUSY SECONDS (period 1; download" in out
    assert "Busy is cake-autorate's own classification" in out


def test_table1_display_threshold_at_599_and_600(run, tmp_path):
    for n, shown in ((599, False), (600, True)):
        log = Log().headers()
        for s in range(1, n + 1):
            log.loadonly(T0 + s)
        out = run("report", write(tmp_path, f"t{n}.log", log)).stdout
        hour = [line for line in out.splitlines() if line.startswith("  20 ")][0]
        assert ("cannot determine (n=599 s, need 600)" in hour) is not shown


def test_delay_quantiles_need_ten_episodes(run, tmp_path):
    for n, shown in ((9, False), (10, True)):
        log = tracked_start()
        bb = {5 + 20 * i for i in range(n)}
        for s in range(1, 701):
            log.observed(T0 + s, dlc="dl_high_bb" if s in bb else "dl_high")
        out = run("report", write(tmp_path, f"q{n}.log", log)).stdout
        section = out.split("DELAY EPISODES (period 1; download)")[1]
        high = [line for line in section.splitlines() if line.strip().startswith("high")][0]
        assert ("cannot determine (n=9 episodes, need 10)" in high) is not shown
        if shown:
            assert "1 / 1 / 1" in high


def test_dst_repeated_label_hours_both_count(run, tmp_path):
    log = Log().headers()
    for s in range(1, 401):
        log.loadonly(T0 + s, label="2026-11-01-01:30:00")
    for s in range(1, 401):
        log.loadonly(T0 + 3600 + s, label="2026-11-01-01:30:00")
    path = write(tmp_path, "dst.log", log)
    rs = rows(run("report", "--emit-rows", path).stdout)
    assert len([r for r in rs if r[0] == "H" and r[2] == "dl"]) == 2
    out = run("report", path).stdout
    hour = [line for line in out.splitlines() if line.startswith("  01 ")][0]
    assert hour.split()[1] == "800" and "cannot determine" not in hour


# --- input handling (DESIGN-r6 6.2) -------------------------------------------------------------


def test_adversarial_lines_are_rejected_and_counted(run, tmp_path):
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    junk = [
        "x" * 5000,
        "SUMMARY; short",
        f"SUMMARY; {dt(T0 + 6)}; {T0 + 6}.1; abc; 1; 0; 0; 1; 1; dl_idle; ul_idle; 1; 1",
        f"SUMMARY; {dt(T0 + 6)}; {T0 + 6}.2; -5; 1; 0; 0; 1; 1; dl_idle; ul_idle; 1; 1",
        f"SUMMARY; {dt(T0 + 6)}; {T0 + 6}.3; 100000001; 1; 0; 0; 1; 1; dl_idle; ul_idle; 1; 1",
        f"SUMMARY; {dt(T0 + 6)}; {T0 + 6}.4; 1; 1; 0; 0; 1; 1; ul_idle; dl_idle; 1; 1",
        f"LOAD; {dt(T0 + 6)}; {T0 + 6}.5; 1; 2",
        f"LOAD; {dt(T0 + 6)}; {T0 + 6}.6; 1; 2\x003; 4; 5; 6",
        "\xff\xfe binary",
        "@CUT",  # not a marker: an unknown line type, rejected
        "\x02EOF 1",  # the marker byte in content becomes \x01, so this is rejected, not a marker
        f"LOAD; {dt(T0 + 6)}; 999999999999.7; 1; 2; 3; 4; 5",  # timestamp outside 2000..2100
    ]
    log.lines += junk
    for s in range(6, 11):
        log.observed(T0 + s)
    text = log.text() + f"SUMMARY; {dt(T0 + 11)}; {T0 + 11}.1; 3000; 500; 0; 0; 1; 1; dl_idle; ul_idle; 300000; 150"
    p = tmp_path / "adv.log"
    p.write_bytes(text.encode("latin-1"))
    proc = run("report", "--emit-rows", str(p))
    assert classes(rows(proc.stdout))["observed"] == 10
    out = run("report", str(p)).stdout
    assert "note: 12 malformed line(s) were skipped." in out
    assert "note: 1 incomplete last line(s) were skipped." in out


def test_bad_files_do_not_stop_the_report(run, tmp_path):
    empty = write(tmp_path, "empty.log", "")
    headers_only = write(tmp_path, "h.log", Log().headers())
    unknown = Log()
    unknown.lines = [SH.replace("CAKE_UL_RATE_KBPS", "NEW_FIELD"), LH]
    unknown.observed(T0 + 1)
    unknown_path = write(tmp_path, "u.log", unknown)
    good = Log().headers()
    for s in range(1, 5):
        good.observed(T0 + s)
    raw = gzip.compress(good.text().encode())
    broken = tmp_path / "broken.log.gz"
    broken.write_bytes(raw[: len(raw) // 2])
    out = run("report", empty, headers_only, unknown_path, str(broken)).stdout
    assert "note: unknown log format in 1 place(s)" in out
    assert "note: 1 gzip file(s) are damaged" in out


def test_no_usable_lines(run, tmp_path):
    out = run("report", write(tmp_path, "h.log", Log().headers())).stdout
    assert "No usable SUMMARY or LOAD lines were found" in out


def test_max_bytes_stops_at_a_line_boundary(run, tmp_path):
    log = Log().headers()
    for s in range(1, 201):
        log.loadonly(T0 + s)
    path = write(tmp_path, "big.log", log)
    out = run("report", "--max-bytes", "20000", path).stdout
    assert "note: input was cut at the --max-bytes limit" in out
    rs = rows(run("report", "--emit-rows", "--max-bytes", "20000", path).stdout)
    assert 0 < classes(rs)["loadonly"] < 200


STAND_IN_BODIES = {
    # newline-terminated rows
    "rows": "  printf 'LOAD; 2026-11-03-20:00:01; %d.050000; 1; 1000; 500; 300000; 15000\\n' $((1793757601 + i))\n",
    # one endless line: no newline at all (build review r2 B3)
    "no-newline": "  printf 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'\n",
}


@pytest.mark.parametrize("body", sorted(STAND_IN_BODIES))
def test_max_bytes_also_stops_the_decompressor(run, tmp_path, body):
    # build review r1/r2 B3: a stand-in gunzip writes a finite stream and marks the file only if it
    # was allowed to finish; with the cut applied before any line-oriented stage it is stopped early.
    if run.combo == "busybox":
        pytest.skip("busybox sh runs its own gunzip applet, never a gunzip on PATH (see the real-gzip test)")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    finished = tmp_path / "gunzip-finished"
    fake = bindir / "gunzip"
    fake.write_text(
        "#!/bin/sh\ni=0\nwhile [ $i -lt 400000 ]; do\n"
        + STAND_IN_BODIES[body]
        + '  i=$((i + 1))\ndone\n: > "$FINISHED"\n'
    )
    fake.chmod(0o700)
    dummy = tmp_path / "x.log.gz"
    dummy.write_bytes(b"not read by the stand-in")
    out = run(
        "report",
        "--max-bytes",
        "20000",
        str(dummy),
        path_prefix=str(bindir),
        extra_env={"FINISHED": str(finished)},
        timeout=60,
    ).stdout
    assert "note: input was cut at the --max-bytes limit" in out
    assert not finished.exists()
    if body == "no-newline":
        assert "No usable SUMMARY or LOAD lines were found" in out


def test_max_bytes_cuts_a_real_gzip_stream(run, tmp_path):
    # every shell, with whichever gunzip it runs: about 20 MB of compressible log, cut at 20000 bytes
    line = f"LOAD; {dt(T0 + 1)}; {T0 + 1}.050000; 1; 1000; 500; 300000; 15000\n"
    path = tmp_path / "big.log.gz"
    with gzip.open(path, "wt") as handle:
        for _ in range(4):
            handle.write(line * 60000)
    out = run("report", "--max-bytes", "20000", str(path), timeout=60).stdout
    assert "note: input was cut at the --max-bytes limit" in out
    assert "gzip file(s) are damaged" not in out


def test_plain_file_with_one_long_unterminated_line(run, tmp_path):
    # build review r2 B3, plain-file shape: 3 MB without a newline, capped and uncapped
    path = tmp_path / "long.log"
    path.write_bytes(b"x" * 3_000_000)
    out = run("report", "--max-bytes", "20000", str(path), timeout=60).stdout
    assert "note: input was cut at the --max-bytes limit" in out
    assert "No usable SUMMARY or LOAD lines were found" in out
    rs = rows(run("report", "--emit-rows", str(path), timeout=60).stdout)
    assert not [r for r in rs if r[0] == "H"]
    out = run("report", str(path), timeout=60).stdout
    assert "malformed line(s) were skipped" in out
    assert "note: 1 incomplete last line(s) were skipped." in out


def test_overlong_line_suffix_is_not_a_record(run, tmp_path):
    # build review r3 B4 (advisor ruling: regression fixture): 8192 junk bytes followed by a
    # valid-looking LOAD, start-up DEBUG and Started record on the same physical line; then one
    # separate valid LOAD line. Only the separate line may contribute data; nothing sets provenance.
    load = Log()
    load.load(T0 + 5.05)
    startup = Log().group(T0 + 6).started(T0 + 7)
    junk = ["x" * 8192 + line for line in load.lines + startup.lines]
    good = Log()
    good.load(T0 + 20.05)
    text = "\n".join([SH, LH, *junk, *good.lines]) + "\n"
    path = write(tmp_path, "suffix.log", text)
    rs = rows(run("report", "--emit-rows", path).stdout)
    assert classes(rs) == {"observed": 0, "asleep": 0, "stalled": 0, "loadonly": 1, "unknown": 0, "lost": 0}
    p = prow(rs, "1")
    assert p[3:6] == ["break", "0", "0"]
    assert p[12:15] == ["?", "?", "?"]
    assert [int(r[3]) for r in rs if r[0] == "H" and r[2] == "dl"] == [0]
    out = run("report", path).stdout
    assert f"note: {len(junk)} malformed line(s) were skipped." in out


def test_line_of_exactly_fold_width_also_discards_the_next_line(run, tmp_path):
    # a line of exactly 8192 bytes cannot be told apart from the first piece of a longer line, so
    # the line after it is discarded too: data is lost, never made up
    log = Log()
    log.load(T0 + 5.05)
    log.load(T0 + 6.05)
    text = "\n".join([SH, LH, "y" * 8192, *log.lines]) + "\n"
    path = write(tmp_path, "exact.log", text)
    rs = rows(run("report", "--emit-rows", path).stdout)
    assert classes(rs)["loadonly"] == 1
    assert [r[1] for r in rs if r[0] == "A" and r[3] == "all" and r[2] == "dl"] == ["1"]
    assert "note: 1 malformed line(s) were skipped." in run("report", path).stdout


def test_exact_width_line_before_a_state_change_ends_the_period(run, tmp_path):
    # build review r4 B4: the discarded record is a real IDLE -> RUNNING change. The seconds after
    # it must not count as asleep: the period ends at the ambiguous line and state is untracked.
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    log.state(T0 + 6.2, "RUNNING", "IDLE")
    for s in range(6, 11):
        log.loadonly(T0 + s)
    log.lines.append("y" * 8192)
    log.state(T0 + 11.1, "IDLE", "RUNNING")  # discarded with the ambiguous line
    for s in range(11, 21):
        log.loadonly(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "state.log", log)).stdout)
    assert classes(rs, "1") == {"observed": 5, "asleep": 4, "stalled": 0, "loadonly": 1, "unknown": 0, "lost": 0}
    assert classes(rs, "2") == {"observed": 0, "asleep": 0, "stalled": 0, "loadonly": 10, "unknown": 0, "lost": 0}
    assert prow(rs, "2")[2:6] == ["?", "break", "0", "0"]
    assert [r[3] for r in rs if r[0] == "G"] == ["overlong"]


def test_exact_width_line_before_started_does_not_keep_old_settings(run, tmp_path):
    # build review r4 B4, Started variant: the discarded record is a real Started line; the data
    # after it must not inherit period 1's settings.
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    log.lines.append("y" * 8192)
    log.started(T0 + 6.5)  # discarded with the ambiguous line
    for s in range(7, 12):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "start.log", log)).stdout)
    assert prow(rs, "1")[5] == "1"
    p2 = prow(rs, "2")
    assert p2[2:6] == ["?", "break", "0", "0"]
    assert p2[6:15] == ["-"] * 6 + ["?", "?", "?"]
    assert classes(rs, "2")["observed"] == 5


def padded(line: str, n: int) -> str:
    # the record followed by filler, n bytes in all (ASCII, so bytes == characters)
    out = line + "; " + "z" * (n - len(line) - 2)
    assert len(out.encode()) == n
    return out


@pytest.mark.parametrize("size", [4097, 6000, 8191])
def test_oversized_line_before_a_state_change_ends_the_period(run, tmp_path, size):
    # Codex pre-publish finding: a line over 4096 but under 8192 bytes arrives whole from fold and
    # used to be skipped without ending the period. Here it hides a real IDLE -> RUNNING change; the
    # seconds after it must not count as asleep. Unlike an 8192-byte piece, the line right after it
    # is read normally.
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    log.state(T0 + 6.2, "RUNNING", "IDLE")
    for s in range(6, 11):
        log.loadonly(T0 + s)
    log.state(T0 + 11.01, "IDLE", "RUNNING")
    log.lines[-1] = padded(log.lines[-1], size)
    for s in range(11, 21):
        log.loadonly(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "state.log", log)).stdout)
    assert classes(rs, "1") == {"observed": 5, "asleep": 4, "stalled": 0, "loadonly": 1, "unknown": 0, "lost": 0}
    assert classes(rs, "2") == {"observed": 0, "asleep": 0, "stalled": 0, "loadonly": 10, "unknown": 0, "lost": 0}
    assert prow(rs, "2")[2:6] == ["?", "break", "0", "0"]
    assert [r[3] for r in rs if r[0] == "G"] == ["overlong"]


@pytest.mark.parametrize("size", [4097, 8191])
def test_oversized_line_before_started_does_not_keep_old_settings(run, tmp_path, size):
    # Codex pre-publish finding, restart variant: the oversized line hides a real Started line; the
    # data after it must not inherit period 1's settings or tracked state.
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    log.started(T0 + 6.5)
    log.lines[-1] = padded(log.lines[-1], size)
    for s in range(7, 12):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "start.log", log)).stdout)
    assert prow(rs, "1")[5] == "1"
    p2 = prow(rs, "2")
    assert p2[2:6] == ["?", "break", "0", "0"]
    assert p2[6:15] == ["-"] * 6 + ["?", "?", "?"]
    assert classes(rs, "2")["observed"] == 5
    out = run("report", write(tmp_path, "start2.log", log)).stdout
    assert "note: 1 malformed line(s) were skipped." in out
    assert "data breaks (overlong): 1" in out


def test_line_of_exactly_the_read_cap_does_not_end_the_period(run, tmp_path):
    # the boundary: a 4096-byte line is within the cap. It is malformed here and skipped, but it
    # is read whole, so it does not end the period.
    log = tracked_start()
    for s in range(1, 6):
        log.observed(T0 + s)
    log.lines.append(padded("DEBUG; filler", 4096))
    for s in range(6, 11):
        log.observed(T0 + s)
    rs = rows(run("report", "--emit-rows", write(tmp_path, "cap.log", log)).stdout)
    assert not [r for r in rs if r[0] == "G"]
    assert prow(rs, "1")[5] == "1"
    assert classes(rs, "1")["observed"] == 10


def test_long_gap_is_counted_without_hour_by_hour_work(run, tmp_path):
    # build review r1 B2: two lines decades apart (inside 2000..2100) finish promptly
    log = Log().headers()
    log.load(T0 + 1.5)
    log.load(4000000000.5)
    path = write(tmp_path, "gap.log", log)
    rs = rows(run("report", "--emit-rows", path, timeout=30).stdout)
    u = [r for r in rs if r[0] == "U"]
    assert len(u) == 1
    assert len([r for r in rs if r[0] == "H" and r[2] == "dl"]) == 2  # only the two end hours
    c = classes(rs)
    assert c["loadonly"] == 2
    assert c["unknown"] + int(u[0][4]) == 4000000000 - (T0 + 1) - 1
    assert "COVERAGE within the periods below" in run("report", path, timeout=30).stdout


def test_time_between_files_is_stated(run, tmp_path):
    # build review r1 N1
    a = Log().headers()
    for s in range(1, 11):
        a.observed(T0 + s)
    b = Log().headers()
    for s in range(1, 11):
        b.observed(T0 + 86400 + s)
    out = run("report", write(tmp_path, "a.log", a), write(tmp_path, "b.log", b)).stdout
    assert "time between periods is not counted above: 86390 seconds" in out


def test_late_and_clock_step_lines_are_dropped(run, tmp_path):
    log = Log().headers()
    for s in range(1, 11):
        log.observed(T0 + s)
    log.summary(T0 + 3.5)
    log.summary(T0 - 100.5)
    for s in range(11, 14):
        log.observed(T0 + s)
    path = write(tmp_path, "late.log", log)
    assert classes(rows(run("report", "--emit-rows", path).stdout))["observed"] == 13
    out = run("report", path).stdout
    assert "note: 2 line(s) arrived out of order and were skipped." in out
    assert "note: timestamps went backwards 1 time(s)" in out


def test_report_needs_a_readable_file(run, tmp_path):
    proc = run("report", str(tmp_path / "missing.log"), ok=False)
    assert proc.returncode == 2 and "cannot read a log file" in proc.stderr


def test_awk_code_needs_no_maths_library():
    # BusyBox awk can be built without libm ("Math support is not compiled in"); found by the first
    # run of this suite. The script must not call awk's maths functions anywhere.
    text = SCRIPT.read_text()
    assert not re.search(r"\b(log|exp|sqrt|sin|cos|atan2)\s*\(", text)


# --- wording, privacy and the guard (DESIGN-r6 3.7, 9) ----------------------------------------


def test_report_wording(run, tmp_path):
    first, second = two_part_fixture()
    log = tracked_start()
    for s in range(1, 3700):
        log.observed(T0 + s, dlc="dl_high_bb" if s % 50 == 0 else "dl_high", dlR=520000 if s % 3 else 300000)
    out = run("report", write(tmp_path, "w.log", log), write(tmp_path, "2.log", second)).stdout
    lines = out.splitlines()
    assert lines[0] == "This report describes your connection and when you use it; review it before sharing."
    assert "LIMITS" in lines and "They do not tell you what to set." in out
    assert "cake-autorate flagged delay. This report does not say what caused it." in out
    assert "SHAPER AT ITS LIMITS (period 1)" in out and "busy seconds at max" in out
    for pattern in FORBIDDEN:
        assert not re.search(pattern, out, re.IGNORECASE), pattern


@pytest.mark.parametrize(
    ("text", "blocked"),
    [("plain text 20 ~996\n", False), ("x 192.0.2.1 y\n", True), ("fe80::1\n", True), ("2001:db8::1\n", True)],
)
def test_output_guard(run, text, blocked):
    proc = run("_guard", stdin=text, ok=False)
    assert (proc.returncode == 3) is blocked
    assert (proc.stdout == "") is blocked


# --- check (DESIGN-r6 1.2, 3.3 of r3/r6 config reading) -----------------------------------------


def test_check_reads_only_literal_values(run, tmp_path):
    defaults = write(
        tmp_path,
        "defaults.sh",
        "output_summary_stats=0\noutput_load_stats=0\nlog_to_file=1\ndebug=1\n"
        "log_file_max_time_mins=10\nlog_file_max_size_KB=2000\n",
    )
    config = write(
        tmp_path,
        "config.primary.sh",
        'output_summary_stats=0\noutput_summary_stats=1 # on\noutput_load_stats="1"\ndebug=$(echo 1)\n'
        "if true; then\n  log_to_file=0\nfi\nlog_file_max_size_KB='4000'\n",
    )
    log = Log().headers()
    for s in range(1, 11):
        log.observed(T0 + s)
    logfile = write(tmp_path, "cake-autorate.primary.log", log)
    out = run("check", "--defaults", defaults, "--config", config, "--log", logfile).stdout
    assert re.search(r"output_summary_stats\s+1\s+ok", out)
    assert re.search(r"output_load_stats\s+1\s+ok", out)
    assert re.search(r"debug\s+cannot be read as a plain value", out)
    assert re.search(r"log_to_file\s+cannot be read as a plain value", out)
    assert "every 10 minutes or 4000 KB" in out
    assert "$(echo" not in out
    assert "current log:" in out and "KB/s" in out
