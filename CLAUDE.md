# cake-autorate-tools

Small helpers and measurement tools that run around [cake-autorate](https://github.com/lynxthecat/cake-autorate) on a Linux CAKE shaper: a state bridge (log tail → per-WAN state JSON, SQLite metrics, `/health`), a read-only Prometheus exporter, Silicom bypass-NIC tools, an RRUL measurement slot runner with a shadow analyzer, and a capacity sweep. Extracted from the retired wanctl controller. None of them shapes traffic. See `README.md` and `PROVENANCE.md`.

## Safety

- The remote is on GitHub: treat the repo as publishable. No internal IPs, hostnames, private paths or credentials in tracked files. Use documentation addresses and placeholders, as the tests do.
- The deployed tools run real load or control live interfaces (bridge and Silicom tools as root on the shaper; `rrul-slot` and `capacity-sweep` generate traffic from a measurement host). Installing files changes nothing, but `systemctl enable --now` does. Do not install, enable or run these tools as part of a code or docs change; WAN and shaper changes are production-critical and need explicit approval and a rollback.
- Only one measurement tool may generate load at a time. `capacity-sweep` and `rrul-slot` refuse to start (exit 75) while another load tool such as `irtt`, `flent`, `iperf3` or `fping` is running, and also refuse if `pgrep` fails. This is deliberate.
- Installed command and unit names keep their `wanctl-` prefixes; renaming them is a separate decision.
- `rrul-slot` sweep mode needs a shaper-side helper (`wanctl-sweep-cap`) that this repo does not ship.

## Commands

From `Makefile`:

- `make lint` — `ruff check` plus `shellcheck --severity=error` on the shell scripts. Run on 2026-11-25 in a task worktree: ruff "All checks passed"; shellcheck produced no output.
- `make test` — `python3 -m pytest tests/ -q` (with xdist: `-n auto --dist=loadfile`). Every external tool is a fake. **On this host it currently fails** because the tests call the real `pgrep` and the host often has live `irtt` measurement processes running: the capacity-sweep tests then skip with exit 75 ("competing-load"). See the Test status line below.
- `make ci` — lint then test.

Test status (2026-11-25, task worktree on the dev host): full `make test` gave 26 failed, 241 passed; `tests/test_capacity_sweep.py` alone gave the same 26 failed (24 passed), so every failure is in that module. For the one failure inspected, the cause was the `irtt` processes already running on the host (rc 75, "competing-load"); that cause was not checked for the other 25. Re-run on a host with no other load tools before treating them as real defects.

## Layout

- `deploy/scripts/` (state bridge, metrics exporter), `deploy/systemd/`, `deploy/monitoring/grafana/` (dashboard), `deploy/rrul-slot/` and `deploy/capacity-sweep/` (user units and env examples, "proposals").
- `scripts/` — `rrul-slot.sh`, `rrul_shadow_analyzer.py`, `capacity-sweep.sh`, Silicom bypass scripts. `docs/` — per-tool docs. `tests/` — pytest.
- Python 3.11+, stdlib only for the tools; ruff line length 120.
