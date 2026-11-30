# cake-autorate-tools

Companion tools for [cake-autorate](https://github.com/lynxthecat/cake-autorate) on a Linux CAKE shaper: a state
bridge (cake-autorate log → per-WAN state JSON, SQLite metrics, `/health`), a read-only Prometheus exporter and
Grafana dashboard, RRUL and capacity measurement tools, and Silicom bypass-NIC tools. `README.md` is the user guide;
`docs/PROVENANCE.md` records where each file came from.

## Safety

- This repository is public. No internal addresses, host names, private paths or credentials in tracked files; use
  documentation addresses (RFC 5737) and placeholders, as the tests do.
- The installed tools act on real systems: the bridge and Silicom tools run as root on the shaper, `rrul-slot` and the
  capacity sweep generate load from a measurement host, and `rrul-slot`'s sweep mode changes the shaper's download cap
  through a separately installed helper. Installing files changes nothing; `systemctl enable --now` does. Never
  install, enable or run them as part of a code or docs change. WAN and shaper changes are production-critical: they
  need explicit approval and a rollback plan first.
- Only one measurement tool may generate load at a time. `capacity-sweep.sh` and `rrul-slot.sh` look for
  `flent`/`netperf`, a client-mode `iperf3` (`-c`) and `irtt client` with `pgrep -a -f` (`competing_load()` in each
  script) and refuse to start, exit 75, when any is running. A failed `pgrep` check is its own failure outcome, never
  "no competing load". `fping` is deliberately not in the pattern. `rrul-slot.sh` skips `irtt client` matches
  that run in a unit listed in `RRUL_SLOT_IGNORE_UNITS` (judged by `/proc/PID/cgroup`; an unreadable cgroup fails
  closed; other tools in that unit still count), so an always-on irtt exporter does not block every slot.
- Installed command and unit names keep their `wanctl-` prefixes; renaming them is a separate decision.

## Commands

- `make lint`: `ruff check` and `shellcheck --severity=error` on the scripts.
- `make test`: `python3 -m pytest tests/ -q`, in parallel with `-n auto --dist=loadfile` when pytest-xdist is
  installed.
- `make ci`: lint, then test. GitHub Actions (`.github/workflows/ci.yml`) runs it on Python 3.11 and 3.12.

The tests are synthetic. `iperf3`, `fping`, `ssh`, `flent` and the Prometheus query command are fakes on a private
`PATH`; no network traffic is generated and no service is touched. The competing-load checks run the real `pgrep`
through a fake that reports only processes the test itself started, so other load tools on the machine do not affect
the result. `rrul-slot` tests pin `--mode single`; sweep mode has its own tests.

## Layout

- `deploy/scripts/`: state bridge and metrics exporter, plus env examples. `deploy/systemd/`: units.
  `deploy/monitoring/grafana/`: dashboard. `deploy/rrul-slot/`, `deploy/capacity-sweep/`: example `--user` units and
  env files.
- `scripts/`: `rrul-slot.sh`, `rrul_shadow_analyzer.py`, `capacity-sweep.sh`, `cake-autorate-bb-count.py` and the
  Silicom bypass scripts.
- `advise/`: `autorate-advise`, one POSIX `sh` + `awk` script (BusyBox-compatible, no Python, no network) and its
  README. Its tests run each case under dash + gawk, dash + mawk and busybox sh + awk where available.
- `docs/`: per-tool docs and `PROVENANCE.md`. `tests/`: pytest.
- Python 3.11+, standard library only for the tools; ruff line length 120.
