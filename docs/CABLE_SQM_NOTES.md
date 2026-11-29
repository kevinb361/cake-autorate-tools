# Notes on CAKE and cake-autorate over cable (DOCSIS)

These notes come from about ten months of running and measuring adaptive CAKE shaping on a home cable link, first
with a custom controller and then with [cake-autorate](https://github.com/lynxthecat/cake-autorate). The first part is
general and should carry over to other cable links. The second part is one site's measurements, with how they were
taken; treat them as an example, not a recommendation.

## General lessons

**1. Cable has idle jitter; don't call it congestion.** A DOCSIS upstream is scheduled by the cable head-end, so RTT
moves by several milliseconds even on an idle link. A controller that treats every short RTT rise as congestion cuts
the rate on noise, recovers, and cuts again. Prefer detection that needs a rise to persist for a few samples before
it acts, and a gentle first response. In cake-autorate terms, look at the delay thresholds and how many delayed
samples it needs before it reacts, and tune them against measurements, not by feel.

**2. Leave the upstream real headroom.** When the shaped upload rate is close to the plan rate, the modem and the
head-end buffer the excess, and that queue is outside your shaper's control. No CAKE setting fixes latency that sits
in the ISP's equipment. Start the upload maximum well under the measured upload rate (the site below landed near 80%
of plan) and raise it only while loaded latency stays acceptable.

**3. Evening latency may not be yours to fix.** On a shared cable node, evening loaded latency can be dominated by
congestion upstream of you. A lower static download cap trades a lot of evening throughput for little latency when
the queue is not in your shaper. Measure where the delay is (CAKE's own queue delay versus the RTT rise to an outside
reflector) before you trade bandwidth for it.

**4. Set CAKE's `rtt` from your path, then retest the thresholds.** CAKE's `rtt` sets how quickly its AQM reacts. A
value near twice the baseline RTT to the hosts you care about worked better than both much lower and much higher
values here. The thresholds of an adaptive controller interact with it: after changing `rtt`, re-run the threshold
tests.

**5. Re-test winners together.** Parameters chosen one at a time can stop winning when combined. After single-parameter
A/B runs, run a confirmation pass with all winners active. At this site one earlier "winner" flipped back in that pass.

**6. On an inline Linux bridge, check offloads and direction first.** With GRO, GSO, TSO and hw-tc-offload left on,
CAKE saw segmentation-sized packets; turning those four off on both bridge ports eliminated a severe ping-loss mode
under shaped upload. Confirm which interface shapes which direction from traffic counters (`ip -s link`,
`tc -s qdisc`), not from interface names, especially after recabling. Test any extra CAKE keyword in isolation: here,
`ingress` on the download side collapsed upload tests, apparently by disturbing the returning ACK path.

**7. Your probes are traffic too.** Latency probes go through the shaper and the upstream. In one inline-bridge setup
the controller's upload collapsed during tests while it probed outside reflectors; turning off an extra probe stream
helped but did not fix it, and the cause was never proven. When a result looks wrong, try fewer or slower probes as
one experiment, and keep at least one reflector beyond the ISP so the controller still sees WAN-path delay.

**8. Judge by latency under load.** The useful numbers are the added delay under download and upload load (median and
tails), and throughput at the same time. Time spent in a controller state, or a single speed test grade, is not the
goal.

**9. Measure like the result matters.** Cable plants change by the hour. Run A/B configurations back to back, repeat
them, alternate the order, and record the time of day. Bracket a suspicious public `iperf3` result with an unshaped
control run; public test servers fail in ways that look like shaping problems. Use your own measurement endpoint for
anything you will act on.

## One site's measurements

The site: a residential DOCSIS link (download plan later raised; upload about 40 Mbit/s), shaped on a Linux inline
bridge in front of a router, latency measured to a self-hosted server about 22-25 ms away. A second, VDSL2 link was
also shaped. Unless noted, tests were flent runs (mostly RRUL, some tcp_12down) from a LAN host, mostly 60 s to
5 min each.

| Finding | Date | Method | Result |
|---|---|---|---|
| Upload maximum vs plan | 2026-04-03 | RRUL, custom controller, 40 Mbit/s plan | median RTT under RRUL: 38 Mbit/s max 173 ms; 35 Mbit/s 89 ms; 32 Mbit/s 47-95 ms; 30 Mbit/s 70 ms with oscillation |
| CAKE `rtt` | 2026-04-02 | RRUL A/B at 25/35/40/50/100 ms, one evening window | 40 ms best on median (46.6 ms), p99 (113 ms) and throughput; 25 ms lost throughput; 100 ms worst tails |
| Offloads on the bridge ports | 2026-04-28 | static CAKE, upload tests | GRO, GSO, TSO and hw-tc-offload off eliminated the severe ping-loss mode under upload |
| Controller comparison | 2026-06-05 | VDSL2 link, download test with ping from a LAN host | cake-autorate matched the custom controller within noise (about 84 Mbit/s, p99 about 60 ms); both links then moved to cake-autorate |
| Added delay | 14 days, 2026-10-16 to 10-30 | cake-autorate's RTT rise over its baseline, passive 15 s Prometheus samples, RRUL test windows excluded; mostly light load, not loaded-test latency | evening (19-23 US Central) p50 0.25 ms, p95 10.6 ms, p99 24.9 ms; off-peak p50 0.17 ms, p95 8.7 ms, p99 18.7 ms |
| Lower evening download cap | last 4 days of that window | uncontrolled trial | judged by the operator to barely change evening latency while costing about a quarter of evening throughput; not a controlled comparison |

Caveats: these are single-site numbers, several are from one session, and the April results were taken with a custom
controller whose parameters do not map one-to-one onto cake-autorate's. The added-delay figures are an RTT rise over
a moving baseline, not absolute RTT and not one-way delay. The April tuning data and method are in
[`docs/CABLE_TUNING.md`](https://github.com/kevinb361/wanctl/blob/main/docs/CABLE_TUNING.md) of the archived
[wanctl](https://github.com/kevinb361/wanctl) repository.

## Tools here that help

- The [exporter and dashboard](../README.md#quick-start-exporter-and-dashboard) show shaped rate, RTT rise and CAKE's
  own per-tin delay side by side, which is how to tell your queue from the ISP's (lesson 3).
- [rrul-slot](RRUL_SLOT.md) runs repeated RRUL tests on a schedule (lesson 9); its sweep mode compares download caps.
- The [capacity sweep](CAPACITY_SWEEP.md) finds where loaded latency starts to rise (lesson 2).
