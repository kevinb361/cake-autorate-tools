# State bridge: load condition and freshness

`deploy/scripts/cake-autorate-state-bridge` turns cake-autorate's log into per-WAN state JSON and a `/health`
endpoint. Two parts of that output are easy to misread.

## Zone versus raw load condition

The bridge maps each direction's latest cake-autorate load condition to a zone:

- any `*_bb` (bufferbloat) condition is `YELLOW`, at every load level;
- `*_idle` and `*_low` are `GREEN`;
- `*_high`, or anything unrecognised, is `YELLOW`.

`YELLOW` therefore means "high load or bufferbloat". The raw condition is kept next to the zone, as
`congestion.dl_condition` and `congestion.ul_condition` in the state JSON and in `/health.wans[].congestion`, so a
consumer can tell a busy line (`*_high`) from bufferbloat (`*_bb`). Neither field feeds `cake_congestion_state`, which
the exporter still derives from the zone (`dl_state` / `ul_state`). While a direction is not `GREEN`, the bridge also
holds its upward baseline-RTT update.

## Freshness

The bridge re-serves its last parsed row while the cake-autorate log does not grow, and it rewrites the state file on
every poll. So neither the state file's age nor `measurement.available` proves that the load condition or the RTT is
current. Two fields do:

- `/health.wans[].congestion.condition_age_sec`: seconds since the row's own cake-autorate `LOG_TIMESTAMP`. It is
  `null` when that timestamp is unusable, missing, or more than 5 s in the future. The timestamp is stored as
  `congestion.condition_at` in the state JSON.
- `measurement.rtt_ok`: `true` only when this poll's RTT probe succeeded. A failed probe carries the previous RTT
  forward, with `rtt_ok` false.

For the per-tick counters and histograms the bridge also keeps, see [SUMMARY_FOLD.md](SUMMARY_FOLD.md).
