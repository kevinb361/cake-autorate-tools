# cake-autorate-tools

Small helpers and measurement tools that run around [cake-autorate](https://github.com/lynxthecat/cake-autorate) on a Linux CAKE shaper: a state bridge (log tail → per-WAN state JSON, SQLite metrics, `/health`), a read-only Prometheus exporter, Silicom bypass-NIC tools, an RRUL measurement slot runner with a shadow analyzer, and a capacity sweep. Extracted from the retired wanctl controller. None of them shapes traffic. See `README.md` and `PROVENANCE.md`.

## Safety

- The remote is on GitHub: treat the repo as publishable. No internal IPs, hostnames, private paths or credentials in tracked files. Use documentation addresses and placeholders, as the tests do.
- The deployed tools run real load or control live interfaces (bridge and Silicom tools as root on the shaper; `rrul-slot` and `capacity-sweep` generate traffic from a measurement host). Installing files changes nothing, but `systemctl enable --now` does. Do not install, enable or run these tools as part of a code or docs change; WAN and shaper changes are production-critical and need explicit approval and a rollback.
- Only one measurement tool may generate load at a time. `capacity-sweep` and `rrul-slot` run `pgrep -a -f` for `flent`/`netperf`, a client-mode `iperf3` (`-c`) and `irtt client` (`competing_load()` in each script), and refuse to start with exit 75 when any is running. If the `pgrep` check itself errors, that is a separate failed-check outcome and must not be read as "no competing load". This is deliberate. `fping` is not in the pattern.
- Installed command and unit names keep their `wanctl-` prefixes; renaming them is a separate decision.
- `rrul-slot` sweep mode needs a shaper-side helper (`wanctl-sweep-cap`) that this repo does not ship.

## Commands

From `Makefile`:

- `make lint` — `ruff check` plus `shellcheck --severity=error` on the shell scripts. Run on 2026-11-25 in a task worktree: ruff printed "All checks passed" and shellcheck printed nothing, but the exit code was not captured (UNKNOWN).
- `make test` — `python3 -m pytest tests/ -q` (with xdist: `-n auto --dist=loadfile`). The measurement, network and service tools (`iperf3`, `fping`, `prom-ro`, `ssh`) are fakes; the tests still run real host utilities, including `pgrep` (`HOST_TOOLS` in `tests/test_capacity_sweep.py`), so the result depends on the host's process table. **On this host it currently fails.** See the Test status line below.
- `make ci` — lint then test.

Test status (2026-11-25, task worktree on the dev host): full `make test` gave 26 failed, 241 passed; `tests/test_capacity_sweep.py` alone gave the same 26 failed (24 passed), so every failure is in that module. These are pytest failures, not skips. For the one failure inspected, the sweep script under test exited 75 ("competing-load") because `irtt client` processes were already running on the host; the cause was not diagnosed for the other 25. `make lint` printed "All checks passed" but its exit code was not captured (UNKNOWN), and a run of the other test modules was cut off by a timeout (UNKNOWN). Re-run on a host with no other load tools before treating the failures as real defects.

## Layout

- `deploy/scripts/` (state bridge, metrics exporter), `deploy/systemd/`, `deploy/monitoring/grafana/` (dashboard), `deploy/rrul-slot/` and `deploy/capacity-sweep/` (user units and env examples, "proposals").
- `scripts/` — `rrul-slot.sh`, `rrul_shadow_analyzer.py`, `capacity-sweep.sh`, Silicom bypass scripts. `docs/` — per-tool docs. `tests/` — pytest.
- Python 3.11+, stdlib only for the tools; ruff line length 120.
