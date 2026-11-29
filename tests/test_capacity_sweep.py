"""Synthetic tests for scripts/capacity-sweep.sh.

The script runs against fake iperf3, fping, prom-ro and ssh executables, so no network traffic is generated. PATH holds
only the fakes and links to the real local tools in HOST_TOOLS, resolved from the runner's own PATH: the tests do not
depend on where a runner keeps jq or awk, and a real network tool can never be reached. Timing knobs are shortened
through the CAPACITY_SWEEP_*_SEC environment variables.

The script's competing-load check reads the process table. A host that is never quiet (an irtt client stream, another
test's fake iperf3 client) must not decide these tests, so `pgrep` is a fake that runs the real pgrep (linked as
`pgrep.real`) with the script's exact arguments and keeps only the processes this test started through its fakes.
Each fake load tool registers "PID STARTTIME" in $FAKE_DIR/procs; a listed process counts only while its PID still has
that start time, so a reused PID is never this test's process. The product's pattern, real command-line matching and
failed-check handling stay exercised.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts/capacity-sweep.sh"

CSV_HEADER = (
    "label,start_utc,local_time,dow,target_mbit,achieved_mbit,retrans,rtt_median_ms,rtt_p95_ms,rtt_p99_ms,"
    "loss_pct,shaped_dl_min,shaped_dl_max,cake_dl_peak_delay_ms,max_dl_config_kbps"
)

# Registers the calling script's process as one of this test's own: "PID STARTTIME" (field 22 of /proc/PID/stat; the
# fields after the parenthesised command name start at field 3, so it is index 19 there). The fake continues only once
# the line is written: it exits 90 when its start time cannot be read and 91 when the registry cannot be appended.
# FAKE_REGISTER_PROC (default /proc) lets a test make the stat read fail.
REGISTER = r"""register() {
  local s f
  s=$(cat "${FAKE_REGISTER_PROC:-/proc}/$$/stat") || exit 90
  s=${s##*) }
  read -r -a f <<< "$s"
  [[ ${f[19]} =~ ^[0-9]+$ ]] || exit 90
  echo "$$ ${f[19]}" >> "$FAKE_DIR/procs" || exit 91
}
register
"""

FAKE_IPERF3 = r"""#!/usr/bin/env bash
echo $$ >> "$FAKE_DIR/iperf3.pids"
""" + REGISTER + r"""t=0; o=0
while [ $# -gt 0 ]; do
  case $1 in -t) t=$2; shift ;; -O) o=$2; shift ;; esac
  shift
done
case ${FAKE_IPERF_MODE:-ok} in
  hang) while :; do sleep 1; done ;;
  fail) echo '{"error": "unable to connect to server"}'; exit 1 ;;
  badjson) sleep "$((t + o))"; echo 'not json'; exit 0 ;;
esac
sleep "$((t + o))"
echo '{"end": {"sum_received": {"bits_per_second": 600000000.0, "bytes": 1500000000}, "sum_sent": {"retransmits": 12}}}'
"""

FAKE_FPING = r"""#!/usr/bin/env bash
echo $$ >> "$FAKE_DIR/fping.pids"
host=${@: -1}
i=0
while :; do
  ts=$(date +%s.%N)
  case ${FAKE_FPING_MODE:-ok} in
    loss) echo "[${ts:0:16}] $host : [$i], timed out (NaN avg, 100% loss)" ;;
    slow) echo "[${ts:0:16}] $host : [$i], 64 bytes, 200.0 ms (200.0 avg, 0% loss)" ;;
    garbage) echo "fping: something unexpected" ;;
    *) echo "[${ts:0:16}] $host : [$i], 64 bytes, 21.$((i % 10)) ms (21.0 avg, 0% loss)" ;;
  esac
  i=$((i + 1))
  # stall: healthy for 1 s, then alive but silent
  if [ "${FAKE_FPING_MODE:-ok}" = stall ] && [ "$i" -ge 10 ]; then while :; do sleep 1; done; fi
  sleep 0.1
done
"""

FAKE_PROM_RO = r"""#!/usr/bin/env bash
# Answers like the Prometheus API's .data.result: range queries return one point per step over [start, end].
echo "$*" >> "$FAKE_DIR/prom.calls"
mode=${FAKE_PROM_MODE:-ok}
[ "$mode" = error ] && { echo "prom-ro: curl failed" >&2; exit 22; }
now=$(date +%s)
series() { # low high: grid points from $3 to $4 every $5 s, first point low, the rest high
  local s=$3 e=$4 st=$5 t out="" v=$1
  [ "$mode" = sparse ] && e=$((s + st))
  [ "$mode" = stale-window ] && e=$((e - 60))
  for ((t = s; t <= e; t += st)); do
    out="$out${out:+, }[$t, \"$v\"]"
    [ "$mode" = dupe ] && [ "$t" = "$s" ] && out="$out, [$t, \"$v\"]"
    v=$2
  done
  [ "$mode" = nan ] && out="$out${out:+, }[$e, \"NaN\"]"
  echo "[{\"metric\": {}, \"values\": [$out]}]"
}
scalar() { echo "[{\"metric\": {}, \"value\": [$now, \"$1\"]}]"; }
case $1:$2 in
  range:*cake_tin_sent_bytes_total*)
    [ "$mode" = missing ] && { echo '[]'; exit 0; }
    [ "$mode" = busy ] && { series 0.4 55.0 "$3" "$4" "$5"; exit 0; }
    series 0.2 0.9 "$3" "$4" "$5" ;;
  range:*cake_shaped_rate_bps*)
    [ "$mode" = noshaped ] && { echo '[]'; exit 0; }
    [ "$mode" = floor ] && { series 90 450 "$3" "$4" "$5"; exit 0; }
    series 450 780 "$3" "$4" "$5" ;;
  range:*peak_delay*) series 2.5 3.1 "$3" "$4" "$5" ;;
  q:*timestamp*) [ "$mode" = stale-exporter ] && scalar 120 || scalar 3 ;;
  q:*'wan=~'*) scalar "${FAKE_OTHER_BYTES:-1000}" ;;
  q:*cake_tin_sent_bytes_total*) scalar "${FAKE_WAN_BYTES:-1800000000}" ;;
  *) echo "unexpected prom-ro call: $*" >&2; exit 2 ;;
esac
"""

FAKE_SSH = r"""#!/usr/bin/env bash
echo $$ >> "$FAKE_DIR/ssh.pids"
printf '%s\n' "$*" >> "$FAKE_DIR/ssh.args"
case ${FAKE_SSH_MODE:-ok} in
  hang) while :; do sleep 1; done ;;
esac
echo 780000
"""

# Stands in for pgrep. Runs the real pgrep with the script's exact arguments, then keeps only lines whose PID is in
# $FAKE_DIR/procs with the start time that PID has now. Membership is decided first, so a process this test never
# registered (a host's own irtt stream, another test's fake) is skipped without reading anything of it. For a
# registered PID the start time is read from ${FAKE_PGREP_PROC:-/proc}/PID/stat: a PID whose directory is gone has
# exited and is skipped; any other read or parse failure is a filter failure.
# Exit 0 with the kept lines, 1 when none remain, the real pgrep's own status when it is 2 or more (a failed check
# stays failed), 3 when this filter cannot do its job. Nothing here turns a failure into "none".
FAKE_PGREP = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_DIR/pgrep.calls"
out=$(pgrep.real "$@"); rc=$?
[ "$rc" -eq 1 ] && exit 1
[ "$rc" -eq 0 ] || exit "$rc"
reg=$FAKE_DIR/procs
proc=${FAKE_PGREP_PROC:-/proc}
[ -e "$reg" ] || exit 1  # no fake has registered: nothing listed can be this test's
{ [ -f "$reg" ] && [ -r "$reg" ]; } || exit 3
kept=""
while IFS= read -r line; do
  pid=${line%% *}
  case $pid in ''|*[!0-9]*) exit 3 ;; esac
  grep -q -- "^$pid " "$reg"; g=$?
  case $g in
    0) ;;
    1) continue ;;  # not registered by this test
    *) exit 3 ;;
  esac
  if ! s=$(cat "$proc/$pid/stat"); then
    [ -e "$proc/$pid" ] && exit 3  # still there but unreadable
    continue                       # exited since the real pgrep listed it
  fi
  s=${s##*) }
  read -r -a f <<< "$s"
  [[ ${f[19]} =~ ^[0-9]+$ ]] || exit 3
  grep -qxF -- "$pid ${f[19]}" "$reg"; g=$?
  case $g in
    0) kept="$kept$line
" ;;
    1) ;;  # registered PID now has another start time: reused, not this test's
    *) exit 3 ;;
  esac
done <<< "$out"
[ -n "$kept" ] || exit 1
printf '%s' "$kept"
"""

# A registered stand-in for an irtt client or server, started by absolute path (never on the script's PATH). It only
# sleeps: no traffic.
FAKE_IRTT = r"""#!/usr/bin/env bash
""" + REGISTER + r"""while :; do sleep 1; done
"""


# Every external command the script and the fakes run. iperf3, fping, prom-ro, ssh and pgrep are deliberately absent;
# the real pgrep is linked only as REAL_PGREP, which the fake pgrep calls.
REAL_PGREP = "pgrep.real"
HOST_TOOLS = (
    "awk",
    "bash",
    "cat",
    "chmod",
    "date",
    "dirname",
    "flock",
    "grep",
    "head",
    "id",
    "jq",
    "mkdir",
    "mktemp",
    "mv",
    "rm",
    "sed",
    "setsid",
    "sleep",
    "stat",
    "tail",
    "tee",
    "timeout",
    "tr",
)


@pytest.fixture(scope="module")
def host_tools(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tools = tmp_path_factory.mktemp("host-tools")
    missing = []
    for link, name in (*((n, n) for n in HOST_TOOLS), (REAL_PGREP, "pgrep")):
        real = shutil.which(name)
        if real is None:
            missing.append(name)
        else:
            (tools / link).symlink_to(real)
    if missing:
        pytest.fail(f"capacity-sweep tests need these tools on PATH: {' '.join(missing)}")
    # fping_stats and breach_check use asort, a GNU awk extension
    probe = subprocess.run(
        [str(tools / "awk"), 'BEGIN { split("2 1", a); asort(a); print a[1] }'],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if probe.stdout.strip() != "1":
        pytest.fail(
            f"capacity-sweep needs GNU awk; {shutil.which('awk')} failed: {probe.stderr.strip()}"
        )
    return tools


@pytest.fixture
def env(tmp_path: Path, host_tools: Path) -> dict[str, str]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, body in (
        ("iperf3", FAKE_IPERF3),
        ("fping", FAKE_FPING),
        ("prom-ro", FAKE_PROM_RO),
        ("ssh", FAKE_SSH),
        ("pgrep", FAKE_PGREP),
    ):
        path = fake_bin / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    return {
        "PATH": f"{fake_bin}:{host_tools}",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path),
        "LANG": "C",
        "FAKE_DIR": str(fake_dir),
        "CAPACITY_SWEEP_CONFIG": str(tmp_path / "no-config"),
        "CAPACITY_SWEEP_HOST": "192.0.2.10",
        "CAPACITY_SWEEP_WAN": "wan1",
        "CAPACITY_SWEEP_OTHER_WANS": "wan2",
        "CAPACITY_SWEEP_LEAD_SEC": "0",
        "CAPACITY_SWEEP_OMIT_SEC": "0",
        "CAPACITY_SWEEP_POLL_SEC": "1",
        "CAPACITY_SWEEP_PROM_LAG_SEC": "0",
    }


def _args(tmp_path: Path, *extra: str, rates: str = "400 500", step: str = "2") -> list[str]:
    return [
        "bash",
        str(SCRIPT),
        "--data-dir",
        str(tmp_path / "data"),
        "--step-sec",
        step,
        *extra,
        "T1",
        rates,
    ]


def _run(
    tmp_path: Path, env: dict[str, str], *extra: str, timeout: int = 25, **kw: str
) -> subprocess.CompletedProcess:
    return subprocess.run(
        _args(tmp_path, *extra, **kw),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _pids(env: dict[str, str], name: str) -> list[int]:
    path = Path(env["FAKE_DIR"]) / f"{name}.pids"
    return [int(p) for p in path.read_text().split()] if path.exists() else []


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return stat.exists() and stat.read_text().split()[2] != "Z"


def _result(tmp_path: Path) -> str:
    (run,) = (tmp_path / "data" / "runs").iterdir()
    return (run / "result").read_text()


def _diag(tmp_path: Path, proc: subprocess.CompletedProcess) -> str:
    """stderr plus the run's tool error files (prom.err, *.iperf.err), so a failure names the command that failed"""
    parts = [proc.stderr]
    for err in sorted(tmp_path.rglob("*.err")):
        text = err.read_text(errors="replace").strip()
        if text:
            parts.append(f"--- {err.relative_to(tmp_path)}\n{text[-2000:]}")
    return "\n".join(parts)


def _csv_rows(tmp_path: Path) -> list[str]:
    path = tmp_path / "data" / "sweeps.csv"
    return path.read_text().splitlines() if path.exists() else []


def test_path_reaches_only_the_fakes_and_listed_tools(env: dict[str, str]) -> None:
    fake_bin, tools = env["PATH"].split(":")
    for name in ("iperf3", "fping", "prom-ro", "ssh", "pgrep"):
        assert shutil.which(name, path=env["PATH"]) == str(Path(fake_bin) / name)
    for name in ("curl", "wget", "nc", "irtt", "flent", "netperf"):
        assert shutil.which(name, path=env["PATH"]) is None
    assert sorted(p.name for p in Path(tools).iterdir()) == sorted((*HOST_TOOLS, REAL_PGREP))
    assert Path(tools, REAL_PGREP).resolve().name == "pgrep"


PROM_LINE = re.compile(
    r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{[a-zA-Z_]\w*="[^"]*"(,[a-zA-Z_]\w*="[^"]*")*\})? -?[0-9.e+]+$'
)


def test_complete_sweep_appends_rows_and_textfile(tmp_path: Path, env: dict[str, str]) -> None:
    prom = tmp_path / "textfile" / "wanctl_capacity_sweep.prom"
    prom.parent.mkdir()
    # 6 s steps: the 5 s Prometheus grid then has two points per step, so min and max differ
    proc = _run(tmp_path, env, "--textfile", str(prom), step="6")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "status=complete" in _result(tmp_path)

    rows = _csv_rows(tmp_path)
    assert rows[0] == CSV_HEADER
    assert len(rows) == 3
    for row, rate in zip(rows[1:], ("400", "500"), strict=True):
        fields = row.split(",")
        assert len(fields) == 15
        assert fields[0] == "T1" and fields[4] == rate and fields[5] == "600" and fields[6] == "12"
        assert float(fields[7]) >= 21.0 and fields[10] == "0.0"
        assert fields[11:14] == ["450", "780", "3.1"] and fields[14] == ""

    text = prom.read_text()
    for line in text.splitlines():
        assert line.startswith(("# HELP ", "# TYPE ")) or PROM_LINE.match(line), line
    assert 'wanctl_capacity_sweep_run_status{status="complete",pace="fq"} 1' in text
    assert 'wanctl_capacity_sweep_step_achieved_mbps{target_mbit="500"} 600' in text
    assert "wanctl_capacity_sweep_valid_steps 2" in text
    assert not list(prom.parent.glob(".capacity-sweep.*"))

    # a second run appends rows under the same single header
    assert _run(tmp_path, env).returncode == 0
    rows = _csv_rows(tmp_path)
    assert rows.count(CSV_HEADER) == 1 and len(rows) == 5


def test_unwritable_textfile_fails_an_otherwise_good_run(
    tmp_path: Path, env: dict[str, str]
) -> None:
    missing = tmp_path / "no-such-dir" / "wanctl_capacity_sweep.prom"
    proc = _run(tmp_path, env, "--textfile", str(missing), rates="400")
    assert proc.returncode == 1, _diag(tmp_path, proc)
    result = _result(tmp_path)
    assert "status=complete" in result and "textfile-write-failed" in result
    assert len(_csv_rows(tmp_path)) == 2


@pytest.mark.parametrize(
    ("extra", "kw"),
    [
        (("--host", "192.0.2.99"), {}),
        (("--host", ""), {}),
        ((), {"rates": "500 400"}),
        ((), {"rates": "400 abc"}),
        ((), {"rates": " ".join(str(r) for r in range(100, 1400, 100))}),
        ((), {"rates": "100 200 300 400 500 600 700", "step": "60"}),
        (("--pace", "burst"), {}),
        (("--textfile", "relative.prom"), {}),
    ],
)
def test_invalid_inputs_are_rejected_before_any_load(
    tmp_path: Path, env: dict[str, str], extra: tuple[str, ...], kw: dict[str, str]
) -> None:
    proc = _run(
        tmp_path, {**env, "CAPACITY_SWEEP_UNSUITABLE_HOSTS": "192.0.2.98 192.0.2.99"}, *extra, **kw
    )
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert not _pids(env, "iperf3") and not (Path(env["FAKE_DIR"]) / "prom.calls").exists()


def _write_config(tmp_path: Path, text: str, mode: int) -> dict[str, str]:
    config = tmp_path / "sweep.env"
    config.write_text(text, encoding="utf-8")
    config.chmod(mode)
    return {"CAPACITY_SWEEP_CONFIG": str(config)}


def test_config_file_supplies_endpoint_and_data_dir(tmp_path: Path, env: dict[str, str]) -> None:
    data = tmp_path / "configured-data"
    cfg = _write_config(
        tmp_path,
        f'# site config\nCAPACITY_SWEEP_HOST="192.0.2.20"\nCAPACITY_SWEEP_DATA_DIR={data}\n',
        0o600,
    )
    base = {k: v for k, v in env.items() if k != "CAPACITY_SWEEP_HOST"}
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--step-sec", "2", "T1", "400"],
        env={**base, **cfg},
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "host=192.0.2.20" in proc.stderr
    assert (data / "sweeps.csv").exists()


@pytest.mark.parametrize(
    ("text", "mode"),
    [
        ("CAPACITY_SWEEP_HOST=192.0.2.20\n", 0o644),
        ("CAPACITY_SWEEP_SURPRISE=1\n", 0o600),
        ("CAPACITY_SWEEP_HOST=$(id)\n", 0o600),
        ("HOST=192.0.2.20\n", 0o600),
    ],
)
def test_bad_config_is_rejected(tmp_path: Path, env: dict[str, str], text: str, mode: int) -> None:
    proc = _run(tmp_path, {**env, **_write_config(tmp_path, text, mode)})
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert not (Path(env["FAKE_DIR"]) / "prom.calls").exists()


def test_environment_overrides_config(tmp_path: Path, env: dict[str, str]) -> None:
    cfg = _write_config(tmp_path, "CAPACITY_SWEEP_HOST=192.0.2.20\n", 0o600)
    proc = _run(tmp_path, {**env, **cfg}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "host=192.0.2.10" in proc.stderr


@pytest.mark.parametrize(
    ("mode", "rc", "status"),
    [
        ("busy", 75, "skipped"),
        ("missing", 1, "invalid"),
        ("error", 1, "invalid"),
        ("sparse", 1, "invalid"),
        ("stale-window", 1, "invalid"),
        ("dupe", 1, "invalid"),
        ("nan", 1, "invalid"),
    ],
)
def test_idle_gate_blocks_load(
    tmp_path: Path, env: dict[str, str], mode: str, rc: int, status: str
) -> None:
    proc = _run(tmp_path, {**env, "FAKE_PROM_MODE": mode})
    assert proc.returncode == rc, _diag(tmp_path, proc)
    result = _result(tmp_path)
    assert f"status={status}" in result
    # the run reached the idle gate: it queried Prometheus, and a skip is the idle gate's, not the competing-load one
    assert (Path(env["FAKE_DIR"]) / "prom.calls").exists()
    assert "competing-load" not in result
    if mode == "busy":
        assert "reason=not-idle:download=55.0Mbit" in result
    assert not _pids(env, "iperf3") and _csv_rows(tmp_path) == []


def test_lock_held_skips(tmp_path: Path, env: dict[str, str]) -> None:
    (tmp_path / "data").mkdir()
    with open(tmp_path / "data" / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        proc = _run(tmp_path, env)
    assert proc.returncode == 75
    assert not _pids(env, "iperf3")


class _Owned:
    """Processes a test starts. Each is owned from the moment Popen returns, so a later setup failure cannot leak it.
    cleanup() kills each one's own process group (start_new_session: group id = its PID) and reaps it."""

    def __init__(self) -> None:
        self.procs: list[subprocess.Popen] = []

    def popen(self, argv: list[str], env: dict[str, str]) -> subprocess.Popen:
        proc = subprocess.Popen(argv, env=env, start_new_session=True)
        self.procs.append(proc)
        return proc

    def cleanup(self) -> None:
        for proc in self.procs:
            if proc.returncode is None:  # not reaped yet, so its PID and group id cannot have been reused
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait(timeout=10)


@pytest.fixture
def owned() -> Iterator[_Owned]:
    procs = _Owned()
    yield procs
    procs.cleanup()


def test_competing_client_load_skips_without_touching_it(
    tmp_path: Path, env: dict[str, str], owned: _Owned
) -> None:
    other = owned.popen(["iperf3", "-c", "198.51.100.1", "-t", "60"], {**env, "FAKE_IPERF_MODE": "hang"})
    _wait_registered(env, other.pid)
    proc = _run(tmp_path, env)
    assert proc.returncode == 75, _diag(tmp_path, proc)
    assert "reason=competing-load" in _result(tmp_path)
    # the one competing process found is this test's own client, not anything else on the host
    assert _competing_pids(proc) == [other.pid]
    assert other.poll() is None


def _competing_pids(proc: subprocess.CompletedProcess) -> list[int]:
    """PIDs the script logged as competing load (its log line joins `pgrep -a` lines with ';')"""
    (line,) = [ln for ln in proc.stderr.splitlines() if "competing load tools running: " in ln]
    entries = [e.strip() for e in line.split("competing load tools running: ", 1)[1].split(";") if e.strip()]
    return [int(e.split()[0]) for e in entries]


def _wait_registered(env: dict[str, str], pid: int, timeout: float = 5.0) -> None:
    """Wait until a fake has registered PID in $FAKE_DIR/procs (its first action), so a check cannot run before it"""
    procs = Path(env["FAKE_DIR"]) / "procs"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if procs.exists() and any(ln.split()[:1] == [str(pid)] for ln in procs.read_text().splitlines()):
            return
        time.sleep(0.05)
    pytest.fail(f"process {pid} did not register in {procs}")


def _spawn_registered(owned: _Owned, env: dict[str, str], argv: list[str], timeout: float = 5.0) -> subprocess.Popen:
    """Start ARGV (owned before anything else can fail) and wait until it has registered itself"""
    proc = owned.popen(argv, env)
    _wait_registered(env, proc.pid, timeout)
    return proc


def _fake_irtt(tmp_path: Path) -> Path:
    """The fake irtt, in a directory that is not on the script's PATH"""
    irtt = tmp_path / "decoys" / "irtt"
    if not irtt.exists():
        irtt.parent.mkdir(exist_ok=True)
        irtt.write_text(FAKE_IRTT, encoding="utf-8")
        irtt.chmod(0o755)
    return irtt


def _start_fake_irtt(owned: _Owned, tmp_path: Path, env: dict[str, str], *args: str) -> subprocess.Popen:
    """A registered fake irtt, started by absolute path"""
    return _spawn_registered(owned, env, [str(_fake_irtt(tmp_path)), *args])


def _start_unregistered(owned: _Owned, env: dict[str, str], argv0: str) -> subprocess.Popen:
    """A process this test's fakes did not start, whose command line reads `argv0 30` (it only sleeps), like a host's
    own irtt stream"""
    return owned.popen(["bash", "-c", 'exec -a "$0" sleep 30', argv0], env)


def _real_pgrep(host_tools_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(host_tools_dir / REAL_PGREP), *args], capture_output=True, text=True, timeout=5, check=False
    )


def _wait_real_pgrep_sees(host_tools_dir: Path, pid: int, timeout: float = 5.0) -> None:
    """Wait until the real pgrep, with the script's own pattern, lists PID (proves a filtered-out process did match).
    A real pgrep error fails the test instead of reading as "not seen"."""
    (pattern,) = re.findall(r"pgrep -a -f -- '([^']+)'", SCRIPT.read_text(encoding="utf-8"))
    deadline = time.monotonic() + timeout
    while True:
        res = _real_pgrep(host_tools_dir, "-a", "-f", "--", pattern)
        assert res.returncode in (0, 1), (res.returncode, res.stderr)
        if res.returncode == 0 and any(ln.split()[:1] == [str(pid)] for ln in res.stdout.splitlines()):
            return
        if time.monotonic() >= deadline:
            pytest.fail(f"the real pgrep never listed {pid}")
        time.sleep(0.05)


def test_registered_irtt_client_is_competing_load(tmp_path: Path, env: dict[str, str], owned: _Owned) -> None:
    client = _start_fake_irtt(owned, tmp_path, env, "client", "-i", "1s", "-d", "60s", "192.0.2.10")
    proc = _run(tmp_path, env)
    assert proc.returncode == 75, _diag(tmp_path, proc)
    assert "reason=competing-load" in _result(tmp_path)
    assert _competing_pids(proc) == [client.pid]
    assert client.poll() is None
    assert not _pids(env, "iperf3")


def test_servers_are_not_competing_load(tmp_path: Path, env: dict[str, str], owned: _Owned) -> None:
    """Registered irtt and iperf3 servers match no arm of the pattern: the sweep runs."""
    irtt_server = _start_fake_irtt(owned, tmp_path, env, "server", "-b", "192.0.2.10")
    iperf_server = _spawn_registered(owned, {**env, "FAKE_IPERF_MODE": "hang"}, ["iperf3", "-s"])
    proc = _run(tmp_path, env, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "status=complete" in _result(tmp_path)
    assert "competing load tools running" not in proc.stderr
    # one check before the run, one before the single step
    assert (Path(env["FAKE_DIR"]) / "pgrep.calls").read_text().count("\n") == 2
    assert irtt_server.poll() is None and iperf_server.poll() is None


@pytest.mark.parametrize("registration", ["unregistered", "stale"])
def test_matching_process_of_someone_else_is_not_this_tests_load(
    tmp_path: Path, env: dict[str, str], host_tools: Path, owned: _Owned, registration: str
) -> None:
    """A matching process the fakes did not start (unregistered), or whose PID is registered with another start time
    (a reused PID), is filtered out although the real pgrep lists it."""
    other = _start_unregistered(owned, env, "irtt client -i 1s -d 60s 192.0.2.10")
    _wait_real_pgrep_sees(host_tools, other.pid)
    if registration == "stale":
        with open(Path(env["FAKE_DIR"]) / "procs", "a", encoding="utf-8") as reg:
            reg.write(f"{other.pid} 1\n")
    proc = _run(tmp_path, env, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "status=complete" in _result(tmp_path)
    assert "competing load tools running" not in proc.stderr
    assert other.poll() is None


def test_unreadable_registry_fails_the_check_closed(
    tmp_path: Path, env: dict[str, str], host_tools: Path, owned: _Owned
) -> None:
    """When the registry cannot be read while the real pgrep did match, the check fails; it never reads as "none"."""
    other = _start_unregistered(owned, env, "irtt client -i 1s -d 60s 192.0.2.10")
    _wait_real_pgrep_sees(host_tools, other.pid)
    (Path(env["FAKE_DIR"]) / "procs").mkdir()
    proc = _run(tmp_path, env)
    assert proc.returncode == 1, _diag(tmp_path, proc)
    result = _result(tmp_path)
    assert "status=invalid" in result and "competing-load-check-failed:pgrep-rc-3" in result
    assert not _pids(env, "iperf3")


def test_unreadable_start_time_of_registered_match_fails_the_check_closed(
    tmp_path: Path, env: dict[str, str], owned: _Owned
) -> None:
    """A registered, still-running match whose stat cannot be read is a failed check, not an exited process."""
    client = _start_fake_irtt(owned, tmp_path, env, "client", "-i", "1s", "-d", "60s", "192.0.2.10")
    proc_root = tmp_path / "pgrep-proc"
    (proc_root / str(client.pid) / "stat").mkdir(parents=True)  # the PID is there; reading its stat fails
    proc = _run(tmp_path, {**env, "FAKE_PGREP_PROC": str(proc_root)})
    assert proc.returncode == 1, _diag(tmp_path, proc)
    result = _result(tmp_path)
    assert "status=invalid" in result and "competing-load-check-failed:pgrep-rc-3" in result
    assert client.poll() is None
    assert not _pids(env, "iperf3")


def test_registered_match_that_has_exited_is_not_competing_load(
    tmp_path: Path, env: dict[str, str], owned: _Owned
) -> None:
    """A registered PID whose /proc entry is gone by the time the filter reads it is skipped as exited."""
    client = _start_fake_irtt(owned, tmp_path, env, "client", "-i", "1s", "-d", "60s", "192.0.2.10")
    proc_root = tmp_path / "pgrep-proc"
    proc_root.mkdir()  # no entry for the PID: it reads as exited
    proc = _run(tmp_path, {**env, "FAKE_PGREP_PROC": str(proc_root)}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "status=complete" in _result(tmp_path)
    assert "competing load tools running" not in proc.stderr
    assert client.poll() is None  # skipped by the filter's exited branch, not because it really stopped


@pytest.mark.parametrize(("failure", "rc"), [("stat", 90), ("append", 91)])
def test_failed_registration_stops_the_fake(
    tmp_path: Path, env: dict[str, str], owned: _Owned, failure: str, rc: int
) -> None:
    """A fake that cannot register exits at once with its own status; it never keeps running unregistered."""
    run_env = dict(env)
    if failure == "stat":
        run_env["FAKE_REGISTER_PROC"] = str(tmp_path / "no-proc")
    else:
        (Path(env["FAKE_DIR"]) / "procs").mkdir()
    fake = owned.popen([str(_fake_irtt(tmp_path)), "client", "-d", "60s", "192.0.2.10"], run_env)
    assert fake.wait(timeout=10) == rc
    procs = Path(env["FAKE_DIR"]) / "procs"
    assert not procs.is_file() or str(fake.pid) not in procs.read_text().split()


def test_setup_failures_leave_no_fake_running(tmp_path: Path, env: dict[str, str], owned: _Owned) -> None:
    """A process whose registration wait fails, and a later failed start, still leave every started process owned;
    cleanup kills and reaps them."""
    with pytest.raises(pytest.fail.Exception):
        _spawn_registered(owned, env, ["bash", "-c", "exec sleep 30"], timeout=0.5)  # never registers
    (silent,) = owned.procs
    with pytest.raises(FileNotFoundError):
        owned.popen([str(tmp_path / "no-such-tool")], env)
    assert owned.procs == [silent] and silent.poll() is None
    owned.cleanup()
    assert silent.returncode == -signal.SIGKILL


def test_real_pgrep_error_passes_through_the_fake(env: dict[str, str], host_tools: Path) -> None:
    """A real pgrep error is the fake's own exit, unchanged, with no output."""
    args = ("-a", "-f", "--", "(")  # not a valid extended regex
    real = _real_pgrep(host_tools, *args)
    assert real.returncode >= 2, (real.returncode, real.stderr)
    fake = Path(env["PATH"].split(":")[0]) / "pgrep"
    proc = subprocess.run([str(fake), *args], env=env, capture_output=True, text=True, timeout=5, check=False)
    assert proc.returncode == real.returncode, (proc.returncode, real.returncode, proc.stderr)
    assert proc.stdout == ""


@pytest.mark.parametrize(
    ("env_extra", "reason"),
    [
        ({"FAKE_IPERF_MODE": "fail"}, "iperf3-rc-1"),
        ({"FAKE_IPERF_MODE": "badjson"}, "iperf3-json"),
        ({"FAKE_PROM_MODE": "noshaped"}, "telemetry-missing:shaped-rate"),
        ({"FAKE_PROM_MODE": "stale-exporter"}, "telemetry-stale:shaper-exporter"),
        ({"FAKE_WAN_BYTES": "1000"}, "path-check:wan-delta"),
        ({"FAKE_OTHER_BYTES": "900000000"}, "path-check:other-wan-rise"),
    ],
)
def test_step_failures_are_invalid_without_rows(
    tmp_path: Path, env: dict[str, str], env_extra: dict[str, str], reason: str
) -> None:
    proc = _run(tmp_path, {**env, **env_extra})
    assert proc.returncode == 1, _diag(tmp_path, proc)
    result = _result(tmp_path)
    assert "status=invalid" in result and reason in result
    assert _csv_rows(tmp_path) == []
    assert not any(_alive(p) for p in _pids(env, "iperf3") + _pids(env, "fping"))


def test_knee_stops_after_valid_step(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "FAKE_FPING_MODE": "slow"})
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "status=knee" in _result(tmp_path)
    assert len(_csv_rows(tmp_path)) == 2
    assert len(_pids(env, "iperf3")) == 1


def test_floor_is_a_safety_stop(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "FAKE_PROM_MODE": "floor"})
    assert proc.returncode == 3, _diag(tmp_path, proc)
    assert "status=floor-stop" in _result(tmp_path)


def test_sustained_breach_kills_owned_load(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "FAKE_FPING_MODE": "loss", "FAKE_IPERF_MODE": "hang"}, step="8")
    assert proc.returncode == 3, _diag(tmp_path, proc)
    assert "status=breach-stop" in _result(tmp_path)
    assert _csv_rows(tmp_path) == []
    assert not any(_alive(p) for p in _pids(env, "iperf3") + _pids(env, "fping"))


@pytest.mark.parametrize("mode", ["stall", "garbage"])
def test_stalled_or_unparsable_fping_stops_owned_load(
    tmp_path: Path, env: dict[str, str], mode: str
) -> None:
    proc = _run(tmp_path, {**env, "FAKE_FPING_MODE": mode, "FAKE_IPERF_MODE": "hang"}, step="20")
    assert proc.returncode == 1, _diag(tmp_path, proc)
    assert "telemetry-stale:fping-400" in _result(tmp_path)
    assert _csv_rows(tmp_path) == []
    assert not any(_alive(p) for p in _pids(env, "iperf3") + _pids(env, "fping"))


@pytest.mark.parametrize(
    "option",
    [
        "--host",
        "--pace",
        "--step-sec",
        "--idle-ms",
        "--wall-sec",
        "--data-dir",
        "--textfile",
        "--shaper-ssh",
    ],
)
def test_option_without_value_is_a_usage_error(env: dict[str, str], option: str) -> None:
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--step-sec", "2", option],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert proc.returncode == 2, proc.stderr
    assert f"{option} needs a value" in proc.stderr


def test_configured_prometheus_command_is_used(tmp_path: Path, env: dict[str, str]) -> None:
    fake_bin = Path(env["PATH"].split(":")[0])
    (fake_bin / "prom-ro").rename(fake_bin / "site-prom")
    proc = _run(tmp_path, {**env, "CAPACITY_SWEEP_PROM_CMD": "site-prom"}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert (Path(env["FAKE_DIR"]) / "prom.calls").read_text().count("\n") >= 6


def test_shaper_max_is_read_into_the_csv(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, env, "--shaper-ssh", "shaper-alias", rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert _csv_rows(tmp_path)[1].split(",")[14] == "780000"
    # The shaper config path follows the WAN label unless set.
    assert "/etc/cake-autorate/config.wan1.sh" in (Path(env["FAKE_DIR"]) / "ssh.args").read_text()


def test_configured_shaper_config_path_is_read(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(
        tmp_path,
        {**env, "CAPACITY_SWEEP_SHAPER_CONFIG": "/etc/cake-autorate/site.sh"},
        "--shaper-ssh",
        "shaper-alias",
        rates="400",
    )
    assert proc.returncode == 0, _diag(tmp_path, proc)
    args = (Path(env["FAKE_DIR"]) / "ssh.args").read_text()
    assert "/etc/cake-autorate/site.sh" in args and "config.wan1.sh" not in args


def test_queries_use_the_configured_wan_label(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "CAPACITY_SWEEP_WAN": "wan2", "CAPACITY_SWEEP_OTHER_WANS": "wan1 wan3"}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    calls = (Path(env["FAKE_DIR"]) / "prom.calls").read_text()
    assert 'wan="wan2"' in calls and 'wan=~"wan1|wan3"' in calls
    assert 'wan="wan1"' not in calls


def test_empty_other_wans_skips_the_other_wan_check(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "CAPACITY_SWEEP_OTHER_WANS": "", "FAKE_OTHER_BYTES": "900000000"}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert "wan=~" not in (Path(env["FAKE_DIR"]) / "prom.calls").read_text()
    assert "no other WANs configured" in proc.stderr


@pytest.mark.parametrize(
    "extra",
    [
        {"CAPACITY_SWEEP_WAN": 'wan1"}'},
        {"CAPACITY_SWEEP_WAN": "a" * 33},
        {"CAPACITY_SWEEP_OTHER_WANS": "wan2 bad|re"},
        {"CAPACITY_SWEEP_OTHER_WANS": "wan1"},
        {"CAPACITY_SWEEP_OTHER_WANS": " ".join(f"w{i}" for i in range(9))},
        {"CAPACITY_SWEEP_SHAPER_CONFIG": "relative.sh"},
        {"CAPACITY_SWEEP_SHAPER_CONFIG": "/etc/../x.sh"},
        {"CAPACITY_SWEEP_SHAPER_CONFIG": "/etc/x.sh'; id; '"},
    ],
)
def test_bad_wan_settings_are_usage_errors(tmp_path: Path, env: dict[str, str], extra: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, **extra}, rates="400")
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert not (Path(env["FAKE_DIR"]) / "prom.calls").exists()


def test_deadline_during_run_tears_down_owned_children(tmp_path: Path, env: dict[str, str]) -> None:
    started = time.monotonic()
    proc = _run(
        tmp_path,
        {**env, "FAKE_SSH_MODE": "hang"},
        "--shaper-ssh",
        "shaper-alias",
        "--wall-sec",
        "10",
    )
    assert proc.returncode == 124, _diag(tmp_path, proc)
    assert time.monotonic() - started < 20
    assert "status=deadline" in _result(tmp_path)
    assert _pids(env, "ssh") and not any(_alive(p) for p in _pids(env, "ssh"))
    assert not _pids(env, "iperf3")


def test_deadline_refuses_a_step_that_cannot_finish(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, env, "--wall-sec", "60")
    assert proc.returncode == 1, _diag(tmp_path, proc)
    assert "deadline-before-step:400" in _result(tmp_path)
    assert not _pids(env, "iperf3")


def test_sigterm_tears_down_only_owned_processes(tmp_path: Path, env: dict[str, str]) -> None:
    decoy = subprocess.Popen(
        ["iperf3", "-s"], env={**env, "FAKE_IPERF_MODE": "hang"}, start_new_session=True
    )
    try:
        time.sleep(0.3)
        sweep = subprocess.Popen(
            _args(tmp_path, step="20"),
            env={**env, "FAKE_IPERF_MODE": "hang"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10
        while len(_pids(env, "iperf3")) < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
        owned = [p for p in _pids(env, "iperf3") if p != decoy.pid] + _pids(env, "fping")
        assert owned and all(_alive(p) for p in owned)
        sweep.send_signal(signal.SIGTERM)
        assert sweep.wait(timeout=10) == 143
        assert "status=aborted" in _result(tmp_path)
        assert not any(_alive(p) for p in owned)
        assert decoy.poll() is None
    finally:
        decoy.kill()
        decoy.wait()


def test_other_wans_are_not_glob_expanded(tmp_path: Path, env: dict[str, str]) -> None:
    # "wan?" would match the file wan2 in the working directory if the list were glob-expanded.
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "wan2").touch()
    proc = subprocess.run(
        _args(tmp_path, rates="400"),
        env={**env, "CAPACITY_SWEEP_OTHER_WANS": "wan?"},
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert "'wan?'" in proc.stderr
    assert not (Path(env["FAKE_DIR"]) / "prom.calls").exists()


def test_other_wans_split_on_newlines(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, {**env, "CAPACITY_SWEEP_OTHER_WANS": "wan2\nwan3"}, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert 'wan=~"wan2|wan3"' in (Path(env["FAKE_DIR"]) / "prom.calls").read_text()


def test_data_dir_records_its_wan_and_refuses_another(tmp_path: Path, env: dict[str, str]) -> None:
    proc = _run(tmp_path, env, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
    assert (tmp_path / "data" / "wan").read_text() == "wan1\n"
    (Path(env["FAKE_DIR"]) / "prom.calls").unlink()
    proc = _run(tmp_path, {**env, "CAPACITY_SWEEP_WAN": "wan3"}, rates="400")
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert "belongs to WAN 'wan1'" in proc.stderr
    assert not (Path(env["FAKE_DIR"]) / "prom.calls").exists() and len(_pids(env, "iperf3")) == 1
    assert len(_csv_rows(tmp_path)) == 2  # header + the first sweep's row, nothing appended


@pytest.mark.parametrize("record", [None, "wan1|x\n"])
def test_unrecorded_or_bad_wan_record_with_history_is_refused(
    tmp_path: Path, env: dict[str, str], record: str | None
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "sweeps.csv").write_text("old,history\n", encoding="utf-8")
    if record is not None:
        (data / "wan").write_text(record, encoding="utf-8")
    proc = _run(tmp_path, env, rates="400")
    assert proc.returncode == 2, _diag(tmp_path, proc)
    assert not (Path(env["FAKE_DIR"]) / "prom.calls").exists() and not _pids(env, "iperf3")
    assert (data / "sweeps.csv").read_text() == "old,history\n"
    if record is None:
        assert "no recorded WAN" in proc.stderr and not (data / "wan").exists()


def test_recorded_history_is_accepted_after_migration(tmp_path: Path, env: dict[str, str]) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "wan").write_text("wan1\n", encoding="utf-8")
    proc = _run(tmp_path, env, rates="400")
    assert proc.returncode == 0, _diag(tmp_path, proc)
