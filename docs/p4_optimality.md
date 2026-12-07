# Problem 4: how close is our greedy route choice to the true optimum?

> **Numbers updated on 2026-12-08 to the plan after the integration, in the version where one-way streets are usable
> with a 6 m carriageway** (this branch; not yet confirmed by the mentors — if it is not confirmed, the production plan
> is feat/p4-final, which keeps 12 m for one-way streets). Candidates a80 + b + c + d, route-level trip times,
> two-stage integer programme, one-way 6 m road network. `results/p4/optimality/` was rerun on these candidates:
> **5,109 candidates** at 96 stations (75 with at least one usable candidate), 224 in the per-station shortlist. At the
> production budget of 300 buses the proven optimum covers **790,980** people (= *C\**, the first stage of the plan);
> the two-stage greedy reaches 718,314 (**90.8%**), the network-stage greedy on its shortlist 99.1% of the shortlist
> optimum (718,314 vs 724,595), one-stage ratio-greedy over all candidates 97.4% (770,468). Every ILP here was solved
> to proven optimality (gap 0). The plan keeps coverage ≥ 99.75% of *C\** and maximises riders: 789,037 people newly
> served, 9.8% more than the two-stage greedy in the full plan (718,314, `greedy_two_stage` in
> `results/p4/compare.csv`); pure maximum coverage (`max_coverage_only`) 790,980. (One-way 12 m, feat/p4-final:
> 4,857 candidates, *C\** = 742,839, plan 741,016.)
> The notes below and the tables in sections 1–3 are earlier versions, kept as a record; the current figures for every
> budget are in `results/p4/optimality/optimality.csv` and in the table below.

Current figures (2026-12-08, one-way 6 m version, `results/p4/optimality/optimality.csv`; people newly served at the
base-service budget):

| Budget (buses) | Two-stage greedy | Shortlist optimum (224) | One-stage ratio-greedy | Optimum, all 5,109 | Two-stage / opt. | One-stage / opt. | Network greedy / shortlist opt. |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 465,450 | 469,129 | 477,870 | 485,444 | 95.88% | 98.44% | 99.22% |
| 200 | 641,547 | 644,782 | 662,619 | 674,637 | 95.10% | 98.22% | 99.50% |
| **300 (production)** | **718,314** | **724,595** | **770,468** | **790,980** | **90.81%** | **97.41%** | **99.13%** |
| 400 | 747,612 | 751,296 | 833,533 | 854,453 | 87.50% | 97.55% | 99.51% |
| 500 | 757,562 | 759,157 | 870,807 | 895,436 | 84.60% | 97.25% | 99.79% |

> **Note (2026-12-05):** following this analysis the production plan now solves the integer programme over all candidates (technical note, section 5). Rerun on the current plan's candidates (copy rule on whole bus lines, 5 Dec; 1,817 candidates at 96 stations, `results/p4/optimality/`): at the production budget of 300 buses the proven optimum covers 716,899 people; the two-stage greedy reaches **91.9%** of it, the network-stage greedy on its shortlist 99.0%, one-stage ratio-greedy 97.6%. In the full plan the integer programme reaches 9.9% more people than the two-stage greedy (724,832 vs 659,557, `results/p4/compare.csv`, with the route-level trip times of 2026-12-06). The optimality figures above were computed with the earlier station-average trip times (bus costs) and were not rerun; they are about the solution method. The tables below are from an earlier plan with more candidates (2,948).

> **Note (2026-12-06):** the production plan now adds a second stage (technical note, section 5; `docs/p4_tradeoff.md`): after this coverage optimum *C\** is found, it keeps coverage ≥ 99.75% of *C\** and maximises estimated riders. The comparisons on this page are about the coverage stage and are unchanged (same candidates, same weights and costs; `results/p4/optimality/` was not rerun because its inputs did not change). The production plan now newly serves 729,321 people (0.25% below the 731,121 of pure maximum coverage, `max_coverage_only` in `results/p4/compare.csv`), still 9.5% more than the two-stage greedy.

The technical note (section 5) quotes the classical guarantee that greedy maximum coverage reaches at least
(1 − 1/e) ≈ 63% of the optimum. That is a worst-case bound. Here we instead **solve the same selection problem
exactly** as an integer programme (ILP) and measure the actual gap on our Delhi data.

Code: `src/tsh/p4_optimality.py`. Results: `results/p4/optimality/optimality.json` and `optimality.csv`.

## 1. The selection problem

Notation (identical to the production pipeline, `tsh.p4_plan` / `tsh.p4_fleet.select_routes_cover`):

- R: candidate routes (out-and-back and loops, built per station exactly as in production); R_s ⊆ R are the
  candidates of station s.
- i: 100 m WorldPop cells. w_i = people in cell i who are **not** already within 400 m of an existing bus stop
  (cells already served weigh 0).
- S_r: cells within 400 m of a stop of route r.
- c_r = ⌈cycle time at 18:00 / 20 min⌉: buses route r needs for a 20-minute service.
- B = 60% × 500 = 300 buses (the base-service budget used in production).

Budgeted maximum coverage with a per-station limit:

```
maximise    Σ_i w_i · y_i
subject to  y_i ≤ Σ_{r : i ∈ S_r} x_r        for every cell i      (a cell counts only if some chosen route reaches it)
            Σ_r c_r · x_r ≤ B                                        (base service fits in the budget)
            Σ_{r ∈ R_s} x_r ≤ 3               for every station s   (at most 3 routes per station)
            x_r ∈ {0, 1},   0 ≤ y_i ≤ 1
```

y can be continuous: for integer x the best y_i is min(1, Σ x_r), which is 0 or 1 anyway. Cells covered by
exactly the same set of routes are merged into one row with summed weight, and zero-weight cells are dropped. This
is an exact reformulation that shrinks the model a lot (e.g. 11,652 → 2,616 rows for the full problem). Solver:
`scipy.optimize.milp` (HiGHS), relative MIP gap 10⁻⁶, time limit 600 s. **Every instance below was solved to proven
optimality** (gap 0), so "optimum" means the true optimum, not a bound.

### What production does (two stages)

1. **Per station:** from all of the station's candidates, keep up to 3 routes, greedily by newly reached people
   (`tsh.p4_routes.greedy`).
2. **Network:** over the shortlisted routes of all stations, add routes greedily by *newly reached people per bus*
   (people counted once across stations) while the base service fits in 300 buses
   (`tsh.p4_fleet.select_routes_cover`).

### Fairness of the comparison

Candidates, weights, costs and budget are taken from the production code itself. `python -m tsh.p4_optimality dump`
runs the production `plan_station` (with a new optional `keep_candidates=True` flag that also returns the candidates
it did not keep) and the production cost formula, and writes them to `data/processed_v2/p4/optimality/` (not
committed). Re-running the production greedy on this dump reproduces the published plan exactly: **81 routes,
300 buses, 990,284 people newly served**, the same as `results/p4/feeder_summary.json`.

Size: 96 candidate stations, 84 of them with at least one usable candidate, **2,948 candidate routes**, of which
**252** are in the per-station shortlist.

## 2. Results

### (a) Network stage: greedy vs optimum on the same shortlist

| Budget (buses) | Greedy (people) | Optimum (people) | Greedy / optimum | ILP solve time |
|---:|---:|---:|---:|---:|
| 100 (20%) | 616,738 | 626,720 | 98.41% | 0.3 s |
| 200 (40%) | 869,429 | 883,107 | 98.45% | 1.9 s |
| **300 (60%, production)** | **990,284** | **1,003,138** | **98.72%** | **0.1 s** |
| 400 (80%) | 1,030,753 | 1,037,201 | 99.38% | 0.4 s |
| 500 (100%) | 1,045,617 | 1,048,957 | 99.68% | 0.2 s |

Model: 252 binary route variables, 617 merged cell rows, about 5,300 non-zeros.

**Within the network stage, the ratio-greedy reaches 98.7% of the proven optimum at the production budget, and at
least 98.4% at every budget tested.** The optimum would add about 12,900 people (+1.3%).

### (b) The cost of the two-stage shortcut: all 2,948 candidates, ≤ 3 per station

| Budget (buses) | Production two-stage greedy | One-stage ratio-greedy (≤ 3/station) | Optimum | Two-stage / opt. | One-stage / opt. | ILP time | One-stage greedy time |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 616,738 | 654,898 | 665,858 | 92.6% | 98.4% | 0.8 s | 2.7 s |
| 200 | 869,429 | 963,722 | 978,502 | 88.9% | 98.5% | 3.8 s | 4.5 s |
| **300** | **990,284** | **1,166,528** | **1,187,827** | **83.4%** | **98.2%** | **5.4 s** | **7.9 s** |
| 400 | 1,030,753 | 1,310,325 | 1,335,578 | 77.2% | 98.1% | 6.1 s | 10.5 s |
| 500 | 1,045,617 | 1,405,756 | 1,447,211 | 72.3% | 97.1% | 2.3 s | 10.9 s |

Model: 2,948 binary route variables, 2,616 merged cell rows, about 49,000 non-zeros. The "one-stage ratio-greedy" is
the production network greedy run directly on all candidates, with the 3-per-station limit added
(`greedy_grouped`).

Why the shortcut costs so much (production budget, 300 buses):

| Selection | Routes | Stations | Mean length | Mean buses / route | People per bus | Picked outside shortlist |
|---|---:|---:|---:|---:|---:|---:|
| Production (two-stage greedy) | 81 | 52 | 5.52 km | 3.70 | 3,301 | – |
| Optimum on shortlist | 79 | 53 | 5.57 km | 3.80 | 3,344 | – |
| One-stage ratio-greedy, all candidates | 107 | 55 | 4.24 km | 2.80 | 3,888 | 75 |
| Optimum, all candidates | 103 | 54 | 4.33 km | 2.91 | 3,959 | 62 |

The per-station step ranks routes by **people reached**, which favours long routes. The budget, however, is in
**buses**, and a long route needs more buses. So the shortlist throws away shorter routes that reach almost as many
people for fewer buses. Once those routes are gone, no network-level method can recover them. The optimum uses 62
routes the shortlist had discarded.

## 3. Interpretation for judges

1. **The greedy rule itself is near-optimal.** For the problem it is given, the network greedy reaches
   **98.7% of the proven optimum** (≥ 98.4% at every budget from 100 to 500 buses). Run on the full candidate set, the
   same rule reaches 97–98.5%. This is far better than the worst-case guarantees:
   - (1 − 1/e) ≈ 63% holds for a cardinality limit (our per-station "pick 3" step) (Nemhauser, Wolsey & Fisher 1978).
   - With a budget in buses, pure ratio-greedy has **no constant worst-case guarantee**. The standard fix (take the
     better of greedy and the best single route) guarantees (1 − 1/√e) ≈ 39%, and partial enumeration recovers
     1 − 1/e (Khuller, Moss & Naor 1999). Our unit test `test_ilp_beats_ratio_greedy_on_known_instance` shows a
     3-route example where ratio-greedy gets 62% of the optimum.

   Worst-case bounds say little about real instances. The exact ILP gives a certificate on our data.
2. **The two-stage shortcut is the real loss.** The production plan reaches 990,284 newly served people, but
   1,187,827 (+197,543, +19.9%) are reachable with the same 300 buses, the same candidates and the same
   3-per-station limit. Most of that gain (+176,244, +17.8%) needs no solver: just apply the existing ratio-greedy to
   all candidates instead of a per-station shortlist chosen by people reached.
3. **The optimum is cheap.** The full ILP solves to proven optimality in about 5 s. The one-stage greedy takes about
   8 s in pure Python.

### Proposal (not applied)

Following the "report only" brief, the production pipeline is unchanged. The ILP is clearly better and cheap, so we
propose this for a future version:

- In `build()`, keep all candidates from `plan_station` (`keep_candidates=True`), apply the network selection to all
  of them with the 3-per-station limit, and solve it either with `solve_ilp` (optimal, about 5 s) or with
  `greedy_grouped` (98% of optimal).
- Then rerun the downstream steps unchanged (square-root fleet allocation, timetables, charging, constraint checks).

The new selection has more and shorter routes (about 105 instead of 81, about 4.3 km instead of 5.5 km). Its effect
on waiting time, chargers and the constraint checks has **not** been evaluated here and must be checked before
switching.

## 4. Caveats

- **"Optimal" is relative to the candidate set.** Candidate generation (40 high-population targets per station,
  ≤ 60 loop pairs, the 70% copy rule, roads usable by e-buses) is still a heuristic. Better candidates could raise
  every number above.
- **Only the coverage objective is optimised**, exactly as in the production selection. Waiting time, ridership and
  charging are decided downstream and are not part of this comparison.
- Costs use the 18:00 cycle time with the station-local speed, as in production. Coverage counts people within
  400 m of a stop, from WorldPop 2025 100 m cells.
- Reproduce: `python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_optimality dump` (about 20 min, loads
  the planning context), then `python -m tsh.p4_optimality` (about 1 min, light).
