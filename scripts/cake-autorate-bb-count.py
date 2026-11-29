#!/usr/bin/env python3
"""Count cake-autorate SUMMARY ticks and bufferbloat events in a time window.

This is the reference side of the bufferbloat parity check. It shares no code with
the state bridge's per-tick fold: it re-reads the logs from the documented field
order, so a fold bug cannot also hide in the count. Compare its output with
``increase(cake_bufferbloat_events_total[1h])`` (and the matching
``cake_summary_rows_total``) for the same hour, while
``cake_summary_fold_gaps_total`` is unchanged over that hour.

Event rule (the same as the fold's documented rule): a SUMMARY row whose load
condition for a direction ends in ``_bb`` while the previous SUMMARY row's
condition for that direction did not. Rows before ``--start`` are read only to seed
the previous condition, so an episode already in progress at the window start is
not counted again.

Condition names are reported as written (minus the dl_/ul_ prefix). The fold maps
any name outside idle/low/high(+_bb) to "other" and never counts it as an event, so
confirm ``cake_load_ticks_total{condition="other"}`` did not move before comparing.

Inputs are cake-autorate log files (``.gz`` allowed), given in time order. The
window uses LOG_TIMESTAMP (field 2, Unix seconds): ``start <= t < end``. Output
is one JSON object on stdout. Read-only; nothing is written.

    cake-autorate-bb-count.py --start 1794010800 --end 1794014400 old.log.gz new.log
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

SIDES = (("download", 9, "dl_"), ("upload", 10, "ul_"))


def read_lines(paths: Iterable[Path]) -> Iterator[str]:
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
            yield from handle


def count(lines: Iterable[str], start: float, end: float) -> dict:
    result: dict = {
        "start": start,
        "end": end,
        "rows": 0,
        "malformed_rows": 0,
        "events": {"download": 0, "upload": 0},
        "ticks": {"download": {}, "upload": {}},
        "first_timestamp": None,
        "last_timestamp": None,
    }
    previous: dict[str, str | None] = {"download": None, "upload": None}
    for line in lines:
        fields = [field.strip() for field in line.split(";")]
        if fields[0] != "SUMMARY":
            continue
        if len(fields) < 13:
            if start <= _timestamp(fields) < end:
                result["malformed_rows"] += 1
            continue
        timestamp = _timestamp(fields)
        if timestamp != timestamp:  # NaN: unparseable timestamp
            result["malformed_rows"] += 1
            continue
        inside = start <= timestamp < end
        for side, index, prefix in SIDES:
            condition = fields[index]
            condition = condition[len(prefix):] if condition.startswith(prefix) else "other"
            is_bb = condition.endswith("_bb")
            if inside:
                ticks = result["ticks"][side]
                ticks[condition] = ticks.get(condition, 0) + 1
                if is_bb and not (previous[side] or "").endswith("_bb"):
                    result["events"][side] += 1
            previous[side] = condition
        if inside:
            result["rows"] += 1
            if result["first_timestamp"] is None:
                result["first_timestamp"] = timestamp
            result["last_timestamp"] = timestamp
    return result


def _timestamp(fields: list[str]) -> float:
    try:
        return float(fields[2])
    except (IndexError, ValueError):
        return float("nan")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=float, required=True, help="window start, Unix seconds")
    parser.add_argument("--end", type=float, required=True, help="window end (exclusive)")
    parser.add_argument("logs", nargs="+", type=Path, help="cake-autorate logs in time order")
    args = parser.parse_args(argv)
    if not args.start < args.end:
        parser.error("--start must be before --end")
    json.dump(count(read_lines(args.logs), args.start, args.end), sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
