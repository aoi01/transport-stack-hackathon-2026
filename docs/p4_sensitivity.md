# Problem 4 — What if our assumptions are wrong? (sensitivity analysis)

> **Note (2026-12-06):** the plan now chooses routes in two stages (most people newly served, then the most estimated riders within 0.25% of that; technical note, section 5). All 16 runs were rerun on that plan (baseline 729,321 people newly served, 22,757 riders a day); current numbers: technical note, section 9.4.

> **Note (2026-12-05, night):** the plan now shares its buses by estimated riders (technical note, sections 6 and 9.6). All 16 runs were rerun on that plan and collected (`results/p4/sensitivity/sensitivity.csv`, which now also has the rider-weighted and newly-served-weighted waits and the riders per day). Current numbers: technical note, section 9.4. Feeder share α no longer changes anything. The tables below are from an older plan.

> **Status: computed on the previous plan** (the plan in `docs/p4_technical_note.md` as of commit `47e827f`:
> 52 stations, 81 routes, 990,284 people newly served). The plan is being rebuilt with stricter road rules, one-way
> streets, ILP route selection and a Delhi-boundary fix, so the absolute numbers below will change; rerun the sweep
> (see the end) before quoting them. The *direction and size* of the effects are what we expect to carry over.

We reran the whole planner (`build` + `metrics`) with **one assumption changed at a time**, everything else as in
the plan. Runner: `tsh.p4_sensitivity`; results: `results/p4/sensitivity/sensitivity.csv` / `.json`
(one JSON per run, including every route's geometry signature and bus count, in `results/p4/sensitivity/runs/`).

| Assumption (baseline) | Value | Stations | Routes | Newly served | vs base | Mean wait (min) | Lowest charge (km) | Chargers | All constraints met | Same routes as base |
|---|---|---|---|---|---|---|---|---|---|---|
| **Baseline** | — | 52 | 81 | **990,284** | — | **4.54** | 90.0 | 128 | yes | — |
| Feeder share α (15%) | 10% | 52 | 81 | 990,284 | 0% | 4.54 | 90.0 | 128 | yes | identical (routes and buses) |
| | 25% | 52 | 81 | 990,284 | 0% | 4.54 | 90.0 | 128 | yes | identical (routes and buses) |
| E-bus usable range (160 km) | 120 km | 52 | 81 | 990,284 | 0% | 4.54 | 50.0 | 128 | yes | identical |
| | 200 km | 52 | 81 | 990,284 | 0% | 4.54 | 130.0 | 128 | yes | identical |
| Charger power (120 kW) | 60 kW | 52 | 81 | 990,284 | 0% | 4.54 | **15.0** | **168** | yes | identical |
| | 150 kW | 52 | 81 | 990,284 | 0% | 4.54 | 125.8 | 109 | yes | identical |
| Walk to a stop (400 m)* | 300 m | 57 | 80 | 1,244,467 | +26% | 4.87 | 90.3 | 126 | yes | 27% of routes kept |
| | 500 m | 53 | 85 | 805,121 | −19% | 4.29 | 88.5 | 128 | yes | 24% of routes kept |
| Max share copied from one existing route (70%) | 50% | 58 | 82 | 943,391 | −4.7% | 4.52 | 90.0 | 125 | yes | 65% of routes kept |
| | 90% | 51 | 81 | 990,300 | 0.0% | 4.50 | 87.3 | 129 | yes | 79% of routes kept |
| Fleet (500 buses) | 400 | 46 | 67 | 927,847 | −6.3% | 4.62 | 90.1 | 105 | yes | 83% kept |
| | 600 | 58 | 96 | 1,022,021 | +3.2% | 4.36 | 90.0 | 154 | yes | all kept + 15 added |
| Fleet share for the 20-min minimum service (60%) | 100% | 66 | 129 | 1,045,617 | +5.6% | **7.12 (+57%)** | 86.5 | 193 | **no — 514 buses** | all kept + 48 added |

\* Changing the walking distance also changes who counts as "already served" (within that distance of an existing
bus stop): 14.2 M people lack a bus within 300 m, 10.8 M within 400 m, 8.5 M within 500 m. The plan reaches
**8.8% / 9.2% / 9.4%** of them respectively — the share is stable even though the head count moves.

People newly served **inside the Delhi NCT boundary** (the population grid extends into NCR, where there are no
GTFS stops, so ~26,000 people just outside look "unserved"): baseline **963,947**; α 10% / 25%: 963,947;
copy 50%: 917,230; copy 90%: 963,963; fleet 400: 903,787; fleet 600: 995,683; minimum-service share 100%: 1,017,823.
(Range, charger and walk runs were computed before this column was added; range and charger runs have exactly the
baseline routes, so their in-Delhi figure is the baseline's.) Note also that only **5.86 M** of the 10.8 M people
"without a bus within 400 m" live inside the Delhi boundary; the rest are in the NCR part of the grid. Inside Delhi,
the plan newly serves 16% of those without a bus.

## Takeaways

- **The feeder share α does not change the plan — verified, not just argued.** With α = 10% and 25%, every route has
  the same path and the same number of buses as at 15%, and coverage, mean wait, battery and chargers are identical.
  The reason: α multiplies every route's demand by the same factor, and route choice uses coverage, while the
  square-root rule (buses ∝ √(d C)), the period-by-period scaling and the demand-weighted mean wait all depend only
  on *ratios* of demand. α changes rider numbers (and bus loads), not the plan.
- **Battery assumptions have a wide margin.** Usable range from 120 to 200 km changes nothing but the lowest charge
  (always range − 70 km): the hardest-working bus never goes below 70 km used net of layover charging. Halving charger
  power to 60 kW still keeps every bus in range (lowest charge 15 km) but needs **40 more chargers (168 vs 128)** —
  charger power is the assumption that drives infrastructure cost, not feasibility.
- **Walking distance is the assumption that moves the headline number most** (−19% to +26% newly served), mostly
  because it redefines who is "unserved". The share of unserved people reached stays at ~9%. Routes are re-aimed
  (only about a quarter keep the same path), so the network is genuinely tuned to the walking assumption.
- **The anti-copy rule costs little.** Tightening it from 70% to 50% loses 4.7% of coverage; loosening to 90% gains
  nothing — the planner does not need to copy existing routes to reach people.
- **The fleet has diminishing returns, and coverage vs wait is a real trade-off.** 400 buses keep 94% of the
  coverage; 600 add only 3%. Spending the *whole* fleet on a 20-minute minimum service instead of extra frequency
  adds 5.6% coverage (48 more routes, 14 more stations) but raises the mean wait by 57% (4.5 → 7.1 min) — and it
  breaks the fleet limit (see below). Given low feeder loads, an intermediate share (e.g. 80%) is the natural next test.
- **Fragile point found:** at a 100% minimum-service share the bus allocator (`p4_fleet.allocate_buses`) returns
  **514 buses for a 500-bus fleet**. When most routes are pinned at their minimum, routes fixed at the upper headway
  bound earlier are not released, and the total can exceed the fleet (reproduced with synthetic data: up to +23
  buses). The baseline is unaffected (exactly 500), but the allocator should be fixed before using higher shares.

## Not run (stopped early to make way for the plan rebuild)

- Range 80 km (to find where the battery starts to bind) and a minimum-service share of 80%.
- In-Delhi figures for the range, charger and walk runs (see above).

## Rerun

One process per variant, each under the shared heavy lock (≈ 1.7 min per variant when the lock is free, so the full
16-variant sweep takes about 30 min), then collect:

```bash
PY=.venv/Scripts/python.exe; export PYTHONPATH=src
rm -f results/p4/sensitivity/runs/*.json
for v in $($PY -m tsh.p4_sensitivity list | tr -d '\r'); do
  $PY C:/Users/shoko/dev/tsh-wt/heavy.py $PY -m tsh.p4_sensitivity run "$v"
done
$PY -m tsh.p4_sensitivity collect
```
