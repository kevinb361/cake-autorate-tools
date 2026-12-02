# Provenance

Every file here comes from wanctl (GPL-2.0) unless it is listed as new. "Source sha256" is the first 12 hex digits of
the SHA-256 of the source file at the named wanctl commit:

- `7677720f` is wanctl main, `7677720f1b123512b6a59ec6f271338c851064cf`.
- `13b1cf44` and `e4a6115d` are earlier wanctl commits. The shadow analyzer (13b1cf44) and the rrul-slot timer
  (e4a6115d) were the versions actually installed when this repository was cut on 2026-10-25; the installed copies
  were hash-checked against these blobs before extraction. The analyzer, its test and `docs/RRUL_SLOT.md` were later
  updated to `21c84d58` (edit D); the timer stays at e4a6115d. The test and doc are not installed files and were not
  observed running.
- `21c84d58` is a later wanctl commit, `21c84d581a569ac58b87184bc3e0a851f335a695` ("phase 3 ceiling apply, shipped
  disabled"). Only its analyzer status record is used here (edit D).
- `40c12f4c` is a later wanctl commit, `40c12f4c37fd4d0a08f144fcc2bf1d87c94ddcb9` ("fold every SUMMARY tick into
  durable bridge counters"). The bridge, the exporter and their tests were updated to it after the first extraction,
  and the bufferbloat parity counter came with it (edit I).
- `70b48eed` is the last wanctl bridge commit (`40c12f4c` → `da136595` → `70b48eed`), the source of edit J.

"verbatim" means byte-identical to the source. "edited" means changed after extraction; the change is described below.

| File | wanctl source | Commit | Source sha256 | Status |
|---|---|---|---|---|
| `LICENSE` | `LICENSE` | 7677720f | c23aa671e740 | verbatim |
| `deploy/scripts/cake-metrics-exporter` | same | **40c12f4c** | 066d3a60bc47 | edited (I) |
| `deploy/scripts/cake-autorate-state-bridge` | `deploy/scripts/cake-autorate-spectrum-state-bridge` | **70b48eed** | c3fe6a32a3e0 | edited (A, I, J, L) |
| `tests/test_cake_autorate_bridge_condition.py` | same | **70b48eed** | a43ea57b30fa | edited (G, J) |
| `docs/STATE_BRIDGE.md` | condition and freshness paragraphs of `docs/DEPLOYMENT.md` | **70b48eed** | — | new (J) |
| `scripts/cake-autorate-bb-count.py` | same | **40c12f4c** | acb80b6c2573 | verbatim (I) |
| `docs/SUMMARY_FOLD.md` | "Per-tick SUMMARY fold" section of `docs/DEPLOYMENT.md` | **40c12f4c** | — | new (I) |
| `docs/CABLE_SQM_NOTES.md` | lessons drawn from `docs/CABLE_TUNING.md` and later measurements (cited inside) | — | — | new |
| `scripts/wanctl-bpctl-watchdog-petter` | same | 7677720f | f0423eb77b93 | verbatim |
| `scripts/wanctl-bpctl-watchdog-bypass` | same | 7677720f | cd9001ce2c6c | verbatim |
| `deploy/systemd/wanctl-bpctl-init` | same (not `scripts/wanctl-bpctl-init`) | 7677720f | c832651bd471 | verbatim |
| `scripts/silicom-bypass` | same | 7677720f | c44668aec688 | verbatim |
| `deploy/scripts/silicom-bypass.conf.example` | same | 7677720f | 7975b3cbb6ac | edited (K) |
| `deploy/scripts/bpctl-watchdog-spectrum.env.example` | same | 7677720f | 59a9f18b57e8 | verbatim |
| `deploy/scripts/bpctl-watchdog-att.env.example` | same | 7677720f | e5a27d06cdee | verbatim |
| `deploy/systemd/cake-metrics-exporter.service` | same | 7677720f | e64368e0ab0e | edited (B) |
| `deploy/systemd/cake-autorate-state-bridge@.service` | `deploy/systemd/cake-autorate-spectrum-state-bridge.service` | 7677720f | 4f23cd56f98e | new, templated from source (C) |
| `deploy/scripts/bridge.env.example` | the two per-WAN bridge units | 7677720f | — | new (C) |
| `tests/test_install_contract.py` | — | — | — | new (H) |
| `deploy/systemd/bpctl-silicom.service` | same | 7677720f | b95150ebd349 | verbatim |
| `deploy/systemd/silicom-bypass-init.service` | same | 7677720f | a6a19d5d4b88 | verbatim |
| `deploy/systemd/silicom-bypass-watchdog@.service` | same | 7677720f | 9a94d62e2d28 | verbatim |
| `scripts/rrul-slot.sh` | same | 7677720f | 9d4d71d88596 | edited (K, M) |
| `scripts/rrul_shadow_analyzer.py` | same | **21c84d58** | 3ee67e3213d7 | edited (D, K, M) |
| `deploy/rrul-slot/env.example` | same | 7677720f | c38f71a81c8c | edited (M) |
| `deploy/rrul-slot/wanctl-rrul-slot.service` | same | 7677720f | e1d340ec8ef8 | verbatim |
| `deploy/rrul-slot/wanctl-rrul-slot.timer` | same | **e4a6115d** | 47bc133d06b9 | verbatim (E) |
| `deploy/rrul-slot/wanctl-rrul-slot.timer.d/evening-sweeps.conf.example` | evening `OnCalendar=` lines of `deploy/rrul-slot/wanctl-rrul-slot.timer` | 7677720f | — | new (E) |
| `deploy/rrul-slot/wanctl-rrul-analyze.service` | same | 7677720f | f40f9143ef31 | edited (M) |
| `deploy/rrul-slot/wanctl-rrul-analyze.timer` | same | 7677720f | 47df5359010c | verbatim |
| `scripts/capacity-sweep.sh` | same | 7677720f | 649b11fd7106 | edited (K, M) |
| `deploy/capacity-sweep/env.example` | same | 7677720f | 89e0a6b0da95 | edited (M) |
| `deploy/capacity-sweep/wanctl-capacity-sweep.service` | same | 7677720f | 2e4b7b167d54 | verbatim |
| `deploy/capacity-sweep/wanctl-capacity-sweep.timer` | same | 7677720f | 9a36b85137b1 | verbatim |
| `deploy/monitoring/grafana/network-cake.json` | same | 7677720f | 271ae93cad0b | verbatim |
| `docs/RRUL_SLOT.md` | same | **21c84d58** | 39f616a2934d | edited (D, K, M) |
| `docs/CAPACITY_SWEEP.md` | same | 7677720f | 1bb690f27998 | edited (M) |
| `docs/SILICOM-BYPASS.md` | same | 7677720f | 6a2b68268213 | rewritten (F) |
| `docs/cake-on-mikrotik.md` | wanctl docs (cited inside) | 7677720f | — | new |
| `tests/test_cake_metrics_exporter.py` | same | **40c12f4c** | 5f556f2ebd81 | edited (G) |
| `tests/test_cake_autorate_summary_fold.py` | same | **40c12f4c** | d065b090b4d4 | edited (G, I) |
| `tests/test_cake_autorate_bb_count.py` | same | **40c12f4c** | 7fe11ab7da9c | edited (G, I) |
| `tests/test_cake_autorate_bridge_cake_stats.py` | same | 7677720f | 2a564754ee56 | edited (G) |
| `tests/test_cake_autorate_bridge_resources.py` | same | 7677720f | 274bf34e34bd | edited (G) |
| `tests/test_capacity_sweep.py` | same | 7677720f | f8f594528ee9 | edited (K, M) |
| `tests/test_rrul_slot.py` | same | 7677720f | 68ad1a29707e | edited (K, M) |
| `tests/test_rrul_slot_sweep.py` | same | 7677720f | b0b865103b35 | edited (K) |
| `tests/test_rrul_shadow_analyzer.py` | same | **21c84d58** | 5e3e215d3eaf | edited (D, M) |
| `tests/test_silicom_bypass_cli.py` | same | 7677720f | 71f5510030ae | edited (G) |
| `tests/__init__.py`, `tests/fixtures/cake-tc/{att,spectrum}.json` | same | 7677720f | 84a3178c97cd, 0ae0c7d31cdb, 75d286691943 | verbatim |
| `advise/autorate-advise`, `advise/README.md`, `tests/test_autorate_advise.py` | — | — | — | new |
| `README.md`, `docs/PROVENANCE.md`, `Makefile`, `pyproject.toml`, `.gitignore` | — | — | — | new |
| `CLAUDE.md`, `AGENTS.md` (symlink to `CLAUDE.md`) | — | — | — | new (contributor guidance) |

## Edits

- **A.** wanctl shipped two bridge scripts, one per WAN, that differed only in one comment line. All per-WAN behavior
  already came from the environment. The Spectrum copy became the single generic bridge, with that comment line made
  WAN-neutral. Code is unchanged, including the built-in defaults.
- **B.** `CAKE_EXPORTER_BIND` now defaults to loopback, not a site address. `After=` no longer names the two per-WAN
  bridge units. A commented `CAKE_EXPORTER_WANS` hint was added.
- **C.** The two per-WAN bridge units, which differed only in `Environment=` values, became the template
  `cake-autorate-state-bridge@.service` plus an `EnvironmentFile` example with placeholders.
- **D.** The installed shadow analyzer was the 13b1cf44 version. wanctl main later added a status record
  (`21c84d58`, which also added a ceiling applier that is not part of this repository). That status record is now
  folded in: the analyzer, its test and `docs/RRUL_SLOT.md` are the 21c84d58 versions with every reference to
  the applier removed, and the record is described as a monitoring health record. The analyzer therefore no longer
  matches the 13b1cf44 file that was installed; the analysis itself is unchanged. One addition beyond 21c84d58: the
  "rows but no recorded WAN" refusal (edit M, exit 2) also writes a failed status record.
- **E.** The installed timer was the e4a6115d version, which has day slots only. The installed host also had a local
  timer drop-in, not reproduced here. wanctl main later added three evening `OnCalendar=` lines to the file. Add
  `OnCalendar=` lines, or a drop-in, for any sweep slots you use, and keep them equal to `RRUL_SLOT_SWEEP_SLOTS`.
- **F.** Rewritten as a short public reference. Site runbooks, host and pair identities, MAC addresses and
  deployment-specific procedures were left out. The measured conclusions are kept.
- **G.** Tests were ported to this layout. Assertions about wanctl's `deploy.sh`, rollback script, soak monitor,
  failure-injection harness and wanctl-only docs were removed. The bridge tests run the single generic bridge under
  both WAN configurations. The exporter-unit assertion follows edit B. The bridge durable-storage contract is checked
  against `README.md` and the env example.

- **H.** A new offline test checks two things. First, the bridge writes its state file mode 0600 and chowns it to the
  configured `WANCTL_STATE_UID`/`GID` before the atomic replace (with `os.chown` mocked). Second, the README prepares
  the exporter account before the first unit starts.
- **I.** The per-tick SUMMARY fold (wanctl 40c12f4c). The bridge's fold code and main-loop change are byte-identical
  to the source; only edit A's comment line differs. The exporter is the source except one line: the source's
  `stats_ok =isinstance(...)` keeps its space (`stats_ok = isinstance(...)`), as in 7677720f; no behavior differs. The
  fold tests run the single generic bridge under the WAN names `wan1` and `wan2` instead of the two site bridges, and
  the one-shot test sets test-only interface names. The parity-counter test points at the generic bridge. The docs
  section became `docs/SUMMARY_FOLD.md`, with example queries and the parity-check command added.
- **J.** Two later wanctl bridge fixes, `da136595` (any `*_bb` condition is YELLOW, never GREEN; the raw condition is
  kept as `dl_condition`/`ul_condition`) and `70b48eed` (`/health` reports the load row's own age and whether this
  poll's RTT probe succeeded). The bridge is byte-identical to the 70b48eed source except edit A's comment line. Their
  test file runs the single generic bridge under the WAN names `wan1` and `wan2` and points the exporter check at
  `wan1`. The wanctl-only artifact-test updates had no counterpart here. The `docs/DEPLOYMENT.md` paragraphs became
  `docs/STATE_BRIDGE.md`, which also states that a non-GREEN direction holds the upward baseline update (bridge
  `update_rtt`).
- **K.** Changes made in this repository, not in wanctl. `tests/test_capacity_sweep.py`: the competing-load check runs
  the real `pgrep` through a fake that reports only the test's own processes, so load tools elsewhere on the machine
  cannot decide the result; the expected CSV header constant is named `CSV_HEADER`. `tests/test_rrul_slot.py`: the
  same competing-load isolation note, and every launch pins `--mode single` so results do not depend on the time of
  day. `tests/test_rrul_slot_sweep.py`, `scripts/rrul-slot.sh`, `scripts/capacity-sweep.sh` and
  `scripts/rrul_shadow_analyzer.py`: comments that pointed at private scripts or internal planning steps now state the
  rule itself. `docs/RRUL_SLOT.md` and `deploy/scripts/silicom-bypass.conf.example`: the same for their text (the
  "Shadow analyzer" heading lost its planning suffix; the example's timing comment now says which key is read). No
  script behavior changed.
- **L.** A fix made here, not in wanctl: when the bridge's summary fold first starts on a log that has no line end at
  all (cake-autorate still writing its first row), it now starts at that row instead of at the end of the file, so
  the row is folded once complete. A tail longer than the baseline scan with no line end still starts at the end.
  Regression tests: `test_first_row_still_being_written_at_baseline_is_counted_once` and
  `test_overlong_tail_without_line_end_baselines_at_end` in `tests/test_cake_autorate_summary_fold.py`.
- **M.** A change made here, not in wanctl: `scripts/capacity-sweep.sh`, `scripts/rrul-slot.sh` and
  `scripts/rrul_shadow_analyzer.py` had the deployment's two WAN labels and its shaper config path built in. The
  tested WAN's label is now `CAPACITY_SWEEP_WAN` / `RRUL_SLOT_WAN` (analyzer: `--wan`, default `RRUL_SLOT_WAN`),
  default `wan1`; the path check's other WANs are `*_OTHER_WANS` (default empty, which skips that half of the check);
  the shaper config path is `*_SHAPER_CONFIG`, default `/etc/cake-autorate/config.<WAN>.sh`. Labels and the path are
  validated before use. The path-check reasons became `wan-delta-below-goodput` / `other-wan-rise` (and
  `telemetry-missing:wan-bytes` / `other-wan-bytes`). The CSVs have no WAN column, so each data dir now belongs to one
  WAN, recorded in `<data dir>/wan` by the first run; the scripts refuse another WAN, or rows without a record, before
  any query or load, and the analyzer queries the recorded WAN, refuses a different `--wan`/`RRUL_SLOT_WAN` or
  unrecorded rows, and names the WAN in its report. An install that used the old built-in labels must set them in its
  env file and record the WAN of its existing data dirs. Docs, env examples, the analyzer unit's comment and the tests
  follow.

## Limitations of the extraction

- **Watchdog coverage is template-only.** The `silicom-bypass-watchdog@.service` template matches the installed
  template. One running watchdog instance used its own instance-specific unit file instead, and that file was not
  read or reproduced, so this repository does not represent its exact behavior.
- **The effective live rrul-slot schedule is not reproduced.** The installed timer had a local drop-in whose contents
  were not read. The evening drop-in example here is built from wanctl main, not from that file.
- **The capacity sweep is repository-only.** The expected script and unit paths were absent on the checked development
  host; installation elsewhere was not checked. Its script and units are the wanctl main versions, not observed
  installed bytes.
- **The Grafana dashboard's deployed identity is unverified.** The JSON is the wanctl main version; no deployed copy
  was compared.
- **Unit and env examples are templates.** The installed per-site units and env files contain site addresses and were
  not copied. Matching hashes cover the installed scripts and the generic unit files listed above, not the site
  configuration.

## Not included

- `wanctl-sweep-cap`, the shaper-side cap helper that rrul-slot's sweep mode calls. It was authored and installed
  separately, not part of wanctl.
- The retired single-purpose `silicom-bypass-watchdog-cake-autorate-att.service`, which is superseded by the
  `silicom-bypass-watchdog@` template.
- `scripts/wanctl-bpctl-dkms-install`, the wanctl `deploy.sh` wiring, the `silicom-test` harness and wanctl's
  controller code.
