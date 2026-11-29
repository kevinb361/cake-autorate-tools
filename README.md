# cake-autorate-tools

Companion tools for [cake-autorate](https://github.com/lynxthecat/cake-autorate): a Prometheus exporter and Grafana
dashboard for your CAKE shaper, plus tools to measure bufferbloat and capacity on your link.

They are for people who already run cake-autorate on a Linux box with CAKE (`sch_cake`); cake-autorate does the
shaping. The bridge, exporter, dashboard and analyzer observe it and never change rates. rrul-slot and the capacity
sweep put test load on your link, and rrul-slot's optional sweep mode also changes CAKE's download cap on the shaper,
through a helper you install separately (see [Requirements](#requirements)).

## Tools

| Tool | What it does | Runs on |
|---|---|---|
| [State bridge](#quick-start-exporter-and-dashboard) (`deploy/scripts/cake-autorate-state-bridge`) | Follows cake-autorate's log and writes per-WAN state JSON, a SQLite metrics database and a `/health` endpoint. See [docs/STATE_BRIDGE.md](docs/STATE_BRIDGE.md) for how it reports load condition and freshness | shaper, as root |
| [Metrics exporter](#quick-start-exporter-and-dashboard) (`deploy/scripts/cake-metrics-exporter`) | Read-only Prometheus exporter over the bridge's state: shaped rate, RTT rise over baseline, per-tin delay, backlog, drops and ECN marks, plus [per-tick delay histograms and bufferbloat event counters](docs/SUMMARY_FOLD.md) | shaper, unprivileged |
| Grafana dashboard (`deploy/monitoring/grafana/network-cake.json`) | Eight panels over the exporter's metrics | Grafana |
| [autorate-advise](advise/README.md) (`advise/autorate-advise`) | Reports what cake-autorate's own logs show: delay episodes, achieved rates by hour, time at the shaper limits, coverage. Observations only; it recommends no settings. POSIX sh + awk, runs on OpenWrt | the router, or anywhere with the logs |
| [Bufferbloat parity counter](docs/SUMMARY_FOLD.md#parity-check) (`scripts/cake-autorate-bb-count.py`) | Counts SUMMARY ticks and bufferbloat events in captured cake-autorate logs for a time window, to check the exporter's counters. Read-only | anywhere with the logs |
| [rrul-slot](docs/RRUL_SLOT.md) (`scripts/rrul-slot.sh`) | One [flent](https://flent.org/) RRUL bufferbloat test per scheduled slot, or an evening sweep over download caps | a LAN measurement host, as a user |
| rrul-slot analyzer (`scripts/rrul_shadow_analyzer.py`) | Reads rrul-slot's sweep results and suggests a download cap per hour of day. It only reports; it applies nothing | measurement host |
| [Capacity sweep](docs/CAPACITY_SWEEP.md) (`scripts/capacity-sweep.sh`) | Paced iperf3 download steps with fping latency checks, stopping at the knee | measurement host |
| [Silicom bypass tools](docs/SILICOM-BYPASS.md) (`scripts/silicom-bypass`, `scripts/wanctl-bpctl-watchdog-*`, `deploy/systemd/wanctl-bpctl-init`) | Init, operator CLI and fail-open watchdog for a Silicom bypass NIC in front of an inline shaper | shaper, as root |

For CAKE on MikroTik RouterOS, and why a Linux shaper may suit you better, see
[docs/cake-on-mikrotik.md](docs/cake-on-mikrotik.md). For lessons from tuning CAKE and cake-autorate on a cable
(DOCSIS) link, see [docs/CABLE_SQM_NOTES.md](docs/CABLE_SQM_NOTES.md).

## Quick start: exporter and dashboard

This is the most common use. The bridge turns cake-autorate's log into state the exporter can serve; Prometheus
scrapes the exporter; Grafana shows it. Installing files changes nothing that is running. The `systemctl enable --now`
lines start the services.

**1. Let cake-autorate log what the bridge reads.** In each instance's cake-autorate config:

```sh
log_to_file=1
output_summary_stats=1
output_load_stats=1
```

Note the log file path; the bridge needs it.

**2. Create the account and state directory.** The bridge runs as root and hands each state file to the account the
exporter runs as (`wanctl` in the shipped unit).

```sh
sudo useradd --system --no-create-home --shell /usr/sbin/nologin wanctl   # or reuse an existing account
sudo install -d -m 0755 /var/lib/wanctl
id -u wanctl; id -g wanctl   # you need both numbers in step 3
```

**3. Install the bridge, one instance per WAN.** Replace `<wan>` with your WAN's name, for example `wan1`.

```sh
sudo install -D -m 0755 deploy/scripts/cake-autorate-state-bridge /usr/local/sbin/cake-autorate-state-bridge
sudo install -D -m 0644 deploy/systemd/cake-autorate-state-bridge@.service /etc/systemd/system/
sudo install -D -m 0600 deploy/scripts/bridge.env.example /etc/cake-autorate-tools/bridge-<wan>.env
sudoedit /etc/cake-autorate-tools/bridge-<wan>.env
```

In the env file, fill in every `<placeholder>`: your download and upload interfaces, the cake-autorate log path from
step 1, your idle RTT, a health port, and the two IDs from step 2 in `WANCTL_STATE_UID` and `WANCTL_STATE_GID`. Set
the interfaces even if a default looks close: the script's built-in defaults belong to the setup it came from.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now cake-autorate-state-bridge@<wan>.service
curl -s http://127.0.0.1:<health-port>/health
```

**4. Install the exporter.** Tell it your WAN names: its built-in list is the original site's.

```sh
sudo install -D -m 0755 deploy/scripts/cake-metrics-exporter /usr/local/sbin/cake-metrics-exporter
sudo install -D -m 0644 deploy/systemd/cake-metrics-exporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl edit cake-metrics-exporter.service
```

In the editor, add these two lines. List your WAN names, comma-separated; for each, the exporter reads
`/var/lib/wanctl/<wan>_state.json`.

```ini
[Service]
Environment=CAKE_EXPORTER_WANS=<wan>
```

Then start it and check it:

```sh
sudo systemctl enable --now cake-metrics-exporter.service
curl -s http://127.0.0.1:9103/metrics | grep -E '^cake_(state_up|rtt_delta_ms)'
```

A line such as `cake_state_up{wan="wan1"} 1` for each WAN means the exporter can read the bridge's state. A value of
`0` usually means the IDs in the bridge env file do not match the exporter's account.

**5. Scrape it and import the dashboard.** The exporter listens on loopback port 9103. For a Prometheus on the same
host:

```yaml
scrape_configs:
  - job_name: cake
    static_configs:
      - targets: ["127.0.0.1:9103"]
```

For a remote Prometheus, set `CAKE_EXPORTER_BIND` in the same drop-in to an address the scraper can reach, behind a
firewall, never `0.0.0.0`. Then import `deploy/monitoring/grafana/network-cake.json` into Grafana. Its panels name a
Prometheus data source with the uid `prometheus-ds`; if yours has another uid, replace that string in the JSON before
importing.

To undo: `systemctl disable --now` both units, then remove the units, the env files and the two scripts.

## Requirements

**State bridge:** Linux with CAKE, `tc` from iproute2 (with JSON output, `tc -j`), Python 3.11+ (standard library
only), cake-autorate logging as in step 1, and `fping` for its own RTT probes. To run without probes, set
`WANCTL_EXTERNAL_RTT_ENABLED=0`. The per-WAN metrics databases must remain regular files under `/var/lib/wanctl`.
Symlinking them into `/run/wanctl` is unsupported.

**Metrics exporter:** Python 3.11+ (standard library only) and read access to the bridge's state files.

**Grafana dashboard:** a Prometheus data source that scrapes the exporter.

**Bufferbloat parity counter:** Python 3.11+ (standard library only) and read access to the cake-autorate logs.

**rrul-slot and its analyzer:** bash, GNU awk, `jq`, `flock` and `setsid` (util-linux), procps `pgrep`, coreutils
`timeout`, `flent` with `netperf`, `fping`, `irtt`, a netperf endpoint you control, and a Prometheus query command
(below). The analyzer needs Python 3.11+ (standard library only) and results from sweep mode.
- **Sweep mode** changes live shaping. It needs a shaper-side helper, `wanctl-sweep-cap`, that this repository does
  **not** ship. For each test the helper freezes cake-autorate and holds a CAKE download cap; after the last test
  rrul-slot asks it to restore the controller. A dead-man timer starts another restore attempt if that does not
  happen, but the attempt can also wait or fail, so recovery is not assured. If rrul-slot logs
  `RESTORE NOT CONFIRMED`, check the shaper at once with the helper's `status` call. The call protocol is in
  [docs/RRUL_SLOT.md](docs/RRUL_SLOT.md#sweep-mode). Without the helper, set `RRUL_SLOT_SWEEP_SLOTS=` (empty) in the
  env file, or the default `auto` mode picks sweep mode near the built-in evening slots and fails before any load.

**Capacity sweep:** the same shell tools as rrul-slot, plus `iperf3` and `fping`, an iperf3 server you control, and a
Prometheus query command.

**Prometheus query command (rrul-slot and capacity sweep; optional for the analyzer):** you supply a small command
that queries your Prometheus read-only. Called as `CMD q EXPR TIME` or `CMD range EXPR START END STEP`, it prints the
API's `.data.result` JSON. Name it in `RRUL_SLOT_PROM_CMD` or `CAPACITY_SWEEP_PROM_CMD`; the built-in default name,
`prom-ro`, is not shipped here.

**Which WAN (rrul-slot, analyzer and capacity sweep):** they query the exporter's metrics for one wan label, default
`wan1`. Set `RRUL_SLOT_WAN` / `CAPACITY_SWEEP_WAN` to your exporter's name for the link under test, and on a
multi-WAN site list the others (e.g. `wan2`) in `RRUL_SLOT_OTHER_WANS` / `CAPACITY_SWEEP_OTHER_WANS` so the path
check also catches a test that left by another WAN. Each data dir belongs to one WAN, recorded in `<data dir>/wan`
on the first run; a run or analysis for another WAN is refused, so measure each link in its own data dir. A data dir
with older rows and no record must be given one first: `printf '%s\n' <label> > <data dir>/wan`.

**Time zone:** rrul-slot's sweep schedule, the analyzer's hours and the capacity sweep's local-time columns use US
Central time (`America/Chicago`), fixed in the scripts.

**Silicom bypass tools:** a Silicom bypass NIC with the `bpctl_mod` kernel module and `bpctl_util`. See
[docs/SILICOM-BYPASS.md](docs/SILICOM-BYPASS.md).

Only one measurement tool may generate load at a time. rrul-slot and the capacity sweep each refuse to start while
another load tool (flent, netperf, an iperf3 client, an irtt client) is running, and also refuse when that check
itself fails.

## Other tools

**Silicom bypass NIC:** install the scripts to `/usr/local/sbin`, the units to `/etc/systemd/system`,
`deploy/scripts/silicom-bypass.conf.example` to `/etc/silicom-bypass.conf`, and one
`/etc/wanctl/bpctl-watchdog/<wan>.env` per watched pair. Then edit the `Before=` lines and the pair-to-instance map
for your interfaces. Details in [docs/SILICOM-BYPASS.md](docs/SILICOM-BYPASS.md).

**rrul-slot, analyzer and capacity sweep** run as a user on a LAN host. Follow the install sections of
[docs/RRUL_SLOT.md](docs/RRUL_SLOT.md) and [docs/CAPACITY_SWEEP.md](docs/CAPACITY_SWEEP.md). In short:

```sh
install -D -m 0755 scripts/rrul-slot.sh ~/.local/bin/wanctl-rrul-slot
install -D -m 0755 scripts/rrul_shadow_analyzer.py ~/.local/bin/wanctl-rrul-analyze
install -D -m 0755 scripts/capacity-sweep.sh ~/.local/bin/wanctl-capacity-sweep
install -D -m 0600 deploy/rrul-slot/env.example ~/.config/wanctl-rrul/env          # edit real values
install -D -m 0600 deploy/capacity-sweep/env.example ~/.config/wanctl-sweep/env    # edit real values
```

The `--user` units under `deploy/rrul-slot/` and `deploy/capacity-sweep/` are starting points: read each doc's
schedule section before you enable a timer, because every run puts real load on your link.
`deploy/rrul-slot/wanctl-rrul-slot.timer` has four daytime slots. The evening sweep slots are an optional drop-in,
`deploy/rrul-slot/wanctl-rrul-slot.timer.d/evening-sweeps.conf.example`; install it only with the sweep helper.

Installed command and unit names keep a `wanctl-` prefix from the project these tools came from (see below), so
existing installs keep working.

## Development

```sh
make test     # pytest; every network, load and service tool is a fake
make lint     # ruff and shellcheck
make ci       # lint + test
```

The tests need Python 3.11+ with pytest and the measurement host's shell tools (bash, GNU awk, jq, flock, setsid,
pgrep, timeout). With pytest-xdist installed, `make test` runs in parallel with `--dist=loadfile`, which keeps each
module's tests on one worker; the capacity-sweep tests must not run concurrently with each other.

## History and provenance

These tools were extracted from [wanctl](https://github.com/kevinb361/wanctl), an adaptive CAKE controller for MikroTik
RouterOS and later Linux, now archived. Once cake-autorate took over live rate control, these were the pieces still
in use or kept for measurement. [docs/PROVENANCE.md](docs/PROVENANCE.md) lists the source commit and checksum of every file,
says which were copied verbatim and which were edited, and lists the limits of the extraction.

## License

GPL-2.0 (see [LICENSE](LICENSE)), as wanctl was.
