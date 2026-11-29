# autorate-advise

`autorate-advise` reads [cake-autorate](https://github.com/lynxthecat/cake-autorate)'s own logs and reports what they
show:

- when cake-autorate flagged delay, and how busy the line was at the time;
- what rates your traffic achieved, by hour;
- how often the shaper sat at its limits;
- how much of the time the logs cover.

**It does not tell you what to set.** The cake-autorate README defines min, base and max; this tool shows how your
line has actually behaved, so you (or the forum) can judge. It sends no traffic, uses no network, and changes nothing
on the router.

It is one POSIX `sh` script with embedded `awk`. It runs on OpenWrt (BusyBox) and on desktop Linux. It does not need
awk's maths functions, which some BusyBox builds leave out.

## Status

Version 1 has two commands: `check` and the offline `report FILE…`. **There is no background collector.** One was
designed: a cron job reading new log lines every 5 minutes, for weeks of history. It was dropped because a benchmark
on a fast x86 host already went over a CPU budget set beforehand. Performance on a router was not measured.

**The budget:** at most 0.6 s of CPU per 5-minute batch. That is a fifth of a 3 s budget, leaving room for router CPUs,
which are slower by an unknown factor.

**The measurement:** BusyBox `sh` and `awk` on the host, limited to 10 % of one CPU and 64 MiB, used 1.09 s of CPU for
a 5-minute batch of logs at cake-autorate's default rate. That is about 1.3 s per MB of log, or 12 s per hour of
logging. The other two limits were met:

- memory: the largest single process peaked at about 13.2 MiB;
- stored data: about 88 KB a day, estimated from one synthetic hour.

For weeks of history, keep cake-autorate's log exports (`log_file_export`) and run `report` on them when you want. That
way the cost falls only when you choose to run it.

## 1. Turn on the logging it needs

cake-autorate does not write these log lines by default:

| Setting | Default | Needed |
|---|---|---|
| `output_summary_stats` | 0 | **1** (delay flags, load and shaper rate on every reflector reply) |
| `output_load_stats` | 0 | **1** (achieved rate every 200 ms) |
| `log_to_file` | 1 | 1 |
| `debug` | 1 | 1 recommended: cake-autorate then logs its settings and state changes at start-up, which the report uses to confirm settings and to count sleep |

**Cost.** About 7.8 MB an hour of SUMMARY lines while the line is active (20 reflector replies a second by default),
plus about 1.6 MB an hour of LOAD lines. The log is kept in RAM and rotated: roughly 2 × `log_file_max_size_KB` at
most. The default rotation is every 10 minutes or 2000 KB, so only the last 10–20 minutes or so are kept. The
cake-autorate README suggests turning these logs off to save CPU. This tool needs them on, so that trade is yours.

```
autorate-advise check --instance primary
```

`check` shows what your config files say about these settings, the rotation, and the current log rate. It reads only
those settings, as plain values; it never runs the config file. What the file says may differ from what the running
cake-autorate uses until it is restarted.

## 2. Report on log files

```
autorate-advise report /var/log/cake-autorate.primary.log.old /var/log/cake-autorate.primary.log
```

Files can be plain or `.gz`, for example an export from cake-autorate's `log_file_export`. Each file is read once, as
a stream. `--max-bytes N` (default 1 GiB) caps the total bytes read across all files, counted after decompression.
At the cap, reading stops, including decompression, and the cut-off last line is dropped. A gzip file is not checked
for damage past that point. Timestamps must fall between the years 2000 and 2100. A line longer than 4096 bytes is
skipped and ends the current period: the skipped line could have been a restart or a state change, so settings and
state after it are unknown. When a line is exactly 8192 bytes long, or an exact multiple of that, the line right
after it is skipped too: the tool cannot tell where such a line ended.

The report treats **each file as a separate period**, because it cannot prove that nothing happened between files.
cake-autorate may have restarted with other settings. A header block in the middle of a file (as in an export) is
treated the same way. Results that depend on cake-autorate's settings are shown per period and never combined.

## Reading the report

- **COVERAGE.** Coverage counts only the time within the periods. Time between input files, or between header blocks,
  is reported separately and not counted. Within a period, every second falls in exactly one class:
  - **observed**: delay samples present;
  - **asleep** or **stalled**: only when cake-autorate's own logged state says so, and only for a period whose
    start-up lines were seen;
  - **load-only**: achieved rates but no delay samples;
  - **unknown**: no lines;
  - **lost**: a detected data gap.
- **PERIODS.** One per cake-autorate run seen. Limits (min/base/max), the pinger and whether a direction is
  monitor-only are shown only when cake-autorate's start-up lines state them. Otherwise they say *cannot determine*.
- **ACHIEVED RATES.** There are two tables:
  - *all seconds*: pooled, and independent of settings;
  - *busy seconds*: per period. Busy is cake-autorate's own classification: traffic above the configured high-load
    threshold (75 % of the shaper rate by default) under that period's settings.
  - Values marked `~` come from 5 % bins and are within 2.5 %. *largest* is exact. Achieved rate is what your traffic
    used, not what the line can carry.
- **DELAY EPISODES.** Runs of seconds in which cake-autorate flagged delay, split by how busy the line was when each
  began. The report does not say what caused them. With a round-trip pinger, the flag cannot tell which direction was
  delayed, so episodes are shown once.
- **SHAPER AT ITS LIMITS.** How often the shaper rate sat at min, base or max, when the limits are known.
- **cannot determine (n=…, need …).** Too little data for that cell. The thresholds decide what is shown; they claim
  nothing about accuracy.

The report describes your connection and when you use it. Review it before sharing.

## What it will not do

- Recommend min, base or max, or suggest experiments.
- Say what caused a delay, or what kind of line you have.
- Change anything, or send anything anywhere.
