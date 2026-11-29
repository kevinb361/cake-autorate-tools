# Per-tick SUMMARY fold

cake-autorate writes one `SUMMARY` row per controller tick (about 20 a second). The state bridge's state JSON keeps
only the latest row, so a delay spike or a bufferbloat episode shorter than a Prometheus scrape interval would never
show up. The bridge therefore also reads every complete `SUMMARY` row once, in log order, with its own byte offset,
and keeps cumulative counters under `summary_fold` in the state JSON. `cake-metrics-exporter` serves them per `wan`
and `direction`:

| Series | Meaning |
| --- | --- |
| `cake_owd_delta_seconds` (histogram) | Per-tick `*_AVG_OWD_DELTA_US`. With an RTT pinger both directions carry the same round-trip-derived value; it is **not** a one-way delay. |
| `cake_bufferbloat_events_total` | Transitions into a `*_bb` load condition (the previous row in that direction was not `*_bb`). |
| `cake_load_ticks_total{condition}` | Ticks per condition: `idle`, `low`, `high`, the three `*_bb`, and `other` for anything unrecognised. |
| `cake_summary_rows_total`, `cake_summary_malformed_rows_total` | Rows folded and rows that could not be parsed. |
| `cake_summary_fold_gaps_total{reason}` | Times the fold had to restart without reading every row: `rotated_unrecoverable`, `truncated`, `oversize`, `error`, `invalid_state`. |
| `cake_summary_fold_up` | 1 when the state carries a valid fold; 0 for an older bridge or a malformed fold. |

Histogram buckets (upper bounds) are 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 50, 100 and 250 ms, plus `+Inf`. A negative
delta counts in the lowest bucket and adds nothing to the sum.

Example queries:

```promql
# Bufferbloat episodes per hour, per WAN and direction
increase(cake_bufferbloat_events_total[1h])

# p95 per-tick delay delta over the last hour (download)
histogram_quantile(0.95, sum by (wan, le) (rate(cake_owd_delta_seconds_bucket{direction="download"}[1h])))

# Share of ticks spent in any bufferbloat condition
sum by (wan, direction) (rate(cake_load_ticks_total{condition=~".*_bb"}[1h]))
  / sum by (wan, direction) (rate(cake_load_ticks_total[1h]))
```

## Behaviour worth knowing before reading the numbers

- The first start (no `summary_fold` in the state) begins at the end of the log and folds no history. A restart
  resumes from the persisted offset, so rows written while the bridge was down are counted once.
- When cake-autorate rotates its log to `<log>.old`, the remainder of the old file is folded before the new one. If
  that is impossible (no `.old`, a second rotation, a backlog over `CAKE_AUTORATE_BRIDGE_FOLD_MAX_READ_BYTES`, default
  16 MiB) the fold restarts at a known point and counts a gap. It never guesses.
- A fold failure never stops the bridge: it is counted as an `error` gap. `CAKE_AUTORATE_BRIDGE_FOLD=0` turns the
  fold off.
- The fold needs `output_summary_stats=1` in the cake-autorate config, the same setting the bridge already reads.

## Parity check

`scripts/cake-autorate-bb-count.py` is an independent reference count over captured cake-autorate logs for a time
window. It shares no code with the fold. It reads `.gz` files too, takes the logs in time order, writes one JSON
object to stdout, and changes nothing:

```sh
python3 scripts/cake-autorate-bb-count.py --start <unix-start> --end <unix-end> \
    /var/log/cake-autorate/cake-autorate.<wan>.log.old /var/log/cake-autorate/cake-autorate.<wan>.log
```

Comparing it with Prometheus is a sanity check, not an exact proof. Pick an hour in which
`cake_summary_fold_gaps_total` did not change and `cake_load_ticks_total{condition="other"}` did not move, then compare
its `events` and `rows` with `increase(cake_bufferbloat_events_total[1h])` and `increase(cake_summary_rows_total[1h])`
for the same hour. Expect close agreement, not equality: the script cuts the window on cake-autorate's own
`LOG_TIMESTAMP`, while the fold advances once per bridge poll, Prometheus samples it once per scrape, and `increase()`
extrapolates to the window edges and can return a non-integer. An episode that starts near either edge can fall on
different sides, and the two count malformed rows differently, so compare only clean logs. Exact agreement is shown where both read the same rows:
`tests/test_cake_autorate_bb_count.py` replays one synthetic log through both the script and the fold and requires
equal rows, events and ticks.
