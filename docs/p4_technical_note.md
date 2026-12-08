# Problem 4 — Feeder bus routes for metro stations: technical note

Team **Promon** (Doshisha University) · Transport Stack Hackathon 2026, Phase 2

> Numbers updated on 2026-12-08 (evening) to the **maximum-coverage production plan with one-way roads**
> (`results/p4/feeder_summary.json`): all 183 Delhi stations with metro demand, a 30-minute service floor on every
> route all day, all 500 buses on that floor, no cap on routes per station, one-way roads usable when their
> carriageway is wider than 6 m (confirmed by the mentors on 8 Dec). Sections 1–8 and 10 describe this plan. The checks in section 9 were made on the
> **previous plan** (96 stations, 20-minute floor, 89 routes, 741,016 people) and say so; the methods are the same.
> The plans are compared in `docs/p4_max_coverage.md` and `docs/p4_maxcov_oneway.md`.

## 1. What we built

For a list of metro stations, the pipeline proposes feeder routes on roads wide enough for a bus, respecting one-way
streets, shares a fleet of **500 electric buses** across them, sets how often each route runs at different times of
day, plans when and where every bus charges so that it stays within its range for the whole day (depot runs
included), and reports how many people each route and the network reach. Every step is a script, and the station
list is an input, so the plan can be rerun for any set of stations.

| Step | Module | Output |
|---|---|---|
| Which roads a bus may use (wider than 6 m per side) | `tsh.p4_roads` (+ `tsh.p4_pwd`) | `data/processed_v2/p4/roads.parquet`, `results/p4/roads_summary.json` |
| Station demand and existing bus supply | `tsh.p4_stations` | `data/processed_v2/p4/station_table.parquet` |
| Traffic-aware trip times: bus GPS speed by hour and direction on the roads each route uses, with a slow-day buffer | `tsh.p4_route_speed`, `tsh.p4_link_days` (`tsh.p4_speed` for the station-area fallback) | used by the planner; comparison in `results/p4/route_speed/` |
| Candidate routes (out-and-back with a legal return leg, loops), coverage | `tsh.p4_routes`, `tsh.p4_data` | used by the planner |
| Route choice (integer programme) and buses by period | `tsh.p4_plan`, `tsh.p4_optimality`, `tsh.p4_fleet` | used by the report |
| Estimated riders per route (switching + new trips), used to share the buses | `tsh.p4_riders` (`tsh.p4_ridership`, `tsh.p4_induced`) | used by the planner; reports in `results/p4/{ridership,induced}/` |
| Timetable, charging and battery, bus by bus | `tsh.p4_schedule` | used by the report |
| Deliverables | `tsh.p4_report` | `results/p4/feeder_routes.geojson`, `feeder_timetable.csv`, `feeder_departures.csv`, `feeder_charging.csv`, `feeder_charging_events.csv`, `feeder_bus_day.csv`, `feeder_station_chargers.csv`, `feeder_constraint_check.csv`, `feeder_stations.csv`, `feeder_summary.json` |
| Comparison with simpler methods | `tsh.p4_compare` | `results/p4/compare.csv` |
| Checks: optimality, satellite road widths, ridership, sensitivity | `tsh.p4_optimality`, `tsh.p4_width_check`, `tsh.p4_ridership`, `tsh.p4_sensitivity` | `results/p4/{optimality,width_check,ridership,sensitivity}/` |
| Map | `tsh.p4_demo` | `docs/p4/index.html` + `data.json` |

Run (with `PYTHONPATH=src`): `python -m tsh.p4_pwd` (downloads the public PWD register), `python -m tsh.p4_roads`,
`python -m tsh.p4_stations`, `python -m tsh.p4_link_days`, `python -m tsh.p4_report`, `python -m tsh.p4_compare`, `python -m tsh.p4_demo`. To plan
for a different set of stations, pass their names: `python -m tsh.p4_report "Mayur Vihar-I" "Dwarka Sector - 14"`
(any Delhi NCT station with metro demand). `python -m tsh.p4_report stations` rewrites only the per-station table.

## 2. Roads wider than 6 m per side

There is no public road-width layer for Delhi. In OpenStreetMap, `width` is tagged on 0.5% of road length and `lanes`
on about 10%. We therefore decide each road segment from the strongest evidence available, in this order:

1. **Measured** — Papli AI road widths (Delhi Transport Stack, "Delhi Road: Static Data"; ~77,000 usable points).
   A segment with at least 3 points within 15 m is eligible if the median width is at least 19.7 ft (6 m).
2. **Existing bus route** — a segment that today's DTC / cluster buses use (GTFS `shapes`).
3. **Bus GPS** — a segment where at least 3 different buses were seen running (October 2026 GPS, points within
   12 m), **except on residential, unclassified, service and similar minor roads**.
4. **Delhi PWD road register** — PWD manages roads with a right of way of 60 ft or more. A matched PWD road (within
   20 m, direction within 30°) with 4+ lanes, or a 24 m+ right of way, is eligible — **on tertiary and unclassified
   roads only with a 30 m+ right of way and 6+ lanes**. PWD is used only to say "wide": on satellite images, 6 of 10
   arterials PWD lists as narrow were in fact wide (`docs/p4_road_width_check_ja.md`).
5. **OpenStreetMap class** — otherwise, trunk / primary roads (and their links), **secondary roads that at least one
   bus was seen on**, or roads tagged with 4+ lanes are eligible; everything else is not.

The rules in bold come from a satellite check of the roads our routes actually used (section 9.2): residential roads
admitted by bus GPS, tertiary roads admitted by PWD and secondary roads with no buses were mostly narrower than 12 m.
Bus GPS on minor roads also "bleeds" from a parallel bus road 15–25 m away.

Data issue we found and fixed: in the Papli file the `lat` / `long` columns are misaligned with the rows. Coordinates
embedded in `image_url` are the right ones — neighbouring points have width correlation 0.98 with them versus 0.42
with `lat` / `long`. Widths saturate near 25 ft (7.6 m), so we read them as the width of the carriageway driven.

**One-way roads.** "Wider than 6 m on each side" means more than 12 m on a two-way road. A one-way road carries one
direction, so it is eligible when its carriageway is wider than 6 m: on one-way segments the lane and right-of-way
thresholds above are halved (OSM 2+ lanes, i.e. about 7 m; PWD 2+ lanes or a 12 m+ right of way); the Papli threshold
(the width of the side driven) and the rules for minor roads stay as they are. The mentors confirmed this reading
on 8 Dec ("sure, if that's part of the feeder route"). Buses always follow the permitted direction (section 5). It adds
**41.4 km** of usable road, mostly tertiary one-way pairs (`tsh.p4_oneway`, `docs/p4_oneway_experiment.md`).

Result before the one-way rule (Delhi NCT, 33,302 directed km): **4,483 km eligible** — 2,875 km existing bus routes, 1,204 km bus GPS,
303 km measured wide, 23 km PWD, 81 km OSM class (6,639 km before the satellite-based rules). Checked against the
measurements (hiding each measured segment's own measurement, 404 km), the rules find 87% of the wide road at 78%
precision. In central Delhi, where the measurements are, 75% of road is wide anyway, so this is only a little above
the base rate there; the value of the rules is in the rest of the city, where no measurement exists. With the
one-way rule: **4,524 km**. **Road width
remains the largest uncertainty in the plan** (section 10).

## 3. Which stations, and why

The brief asks teams to pick their own stations and explain why. Our rule: serve stations where **many metro riders
have little bus service today**, and let the network decide the final list.

For each DMRC station *s* inside Delhi NCT:

- demand *D_s* = weekday entries + exits per day (DMRC hourly footfall, Sep 2024 – Feb 2025, holidays removed);
- existing supply *B_s* = scheduled bus departures per weekday at bus stops within 500 m (bus GTFS);
- gap *g_s* = *D_s* / (1 + *B_s*) — metro riders per existing bus departure.

Every station with *D_s* > 0 is a candidate (**183 stations**; the quietest has about 1,100 entries + exits a day).
The brief sets no lower limit on demand, the judging criterion is coverage, and quiet stations also have people
without a bus around them; a quiet station gets only the 30-minute floor, never a high-frequency service. (The previous
plan kept only stations with *D_s* ≥ 20,000, 96 stations.) Stations outside
Delhi NCT are excluded because the bus GTFS and road network cover only Delhi; there they would look like
"0 departures" for lack of data. Which candidates finally get feeders is decided at the network level (section 5):
a station without a wide road nearby, or whose routes would reach few new people per bus, drops out on its own, and
the reason is reported for each (`feeder_summary.json`, and on the map).

## 4. Traffic-aware trip times

From October 2026 bus GPS (Phase 1), we have the median running time of every stop-to-stop link by hour (dwell time
included). Around each station (3.5 km) the average speed by hour is *v_s(h)* = Σ link length / Σ link time (weekday,
hour *h*): median over the busiest stations **17.2 km/h at 8:00, 14.1 at 12:00, 11.1 at 18:00** — the evening trip
takes about 50% longer than the morning one, as the brief anticipates.

A station average treats an arterial and an old-city lane alike, so each route gets the speed of **the roads it
actually uses** (`tsh.p4_route_speed`, `docs/p4_route_speed.md`):

- every directed road edge is matched to the GPS links running along it in **the same direction** (edge midpoint
  ≤ 30 m from the stop-to-stop segment, heading within 30°; curved links whose length exceeds 1.3 × the straight line
  are not used), so the outbound leg (away from the station) and the return leg get their own speeds;
- edge speed by hour = Σ link length / Σ link time over the matched links, clipped to 5–60 km/h, and blended with the
  station average by observation count (pace-weighted, prior of 20 observations); unmatched edges (roads without a bus
  today) use the station average;
- running time(*h*) = Σ edge length / edge speed(*h*). GPS covers 66.7% of the previous plan's routes' length at 18:00
  (in the trip-time comparison on the earlier 1,817 candidates: 78.7% of all candidates' length, matching both
  directions; 73.4% with directions kept apart);
- **slow days**: from the same GPS passages we built link × day × hour medians (21 weekdays). For each route we sum the
  day's link times along the route and take the 85th percentile over days relative to the median (summing per-link
  85th percentiles would overstate it, since links are not perfectly correlated: median 1.204 vs **1.114** for the
  routes chosen in the trip-time comparison at 18:00). The difference (85% − median) is added to the layover as recovery time, so the timetable
  holds on 85% of weekdays while riders see the typical speed.

Cycle time = running time + recovery time + 5 min layover at each end (one layover for loops). Compared with the
station average, the same 89 routes take a median 6.7% longer at 18:00 (10–90%: −9.6% to +17.9%); e.g. Govind Puri #3
on fast arterials 79.0 → 64.0 min, Lal Quila #1 on congested old-city roads 51.2 → 65.8 min
(`results/p4/route_speed/chosen_routes_by_method.csv`).

## 5. Candidate routes and route choice

From the eligible road node nearest the station (≤ 300 m) we build two kinds of route on a **directed** graph of
eligible roads, so that every route is legal on one-way streets (40% of eligible road edges are one-way, mostly the
two carriageways of divided arterials):

- **out-and-back**, 1.5–7 km each way, to targets where many people live far from existing bus stops; the return leg
  is searched separately and may use the opposite carriageway or a parallel road, with its own stops;
- **loops** station → *a* → *b* → station, 3–7 km in total, in a legal direction.

Since 7 Dec the candidate pool is larger (`tsh.p4_candidates`, `docs/p4_candidates.md`, configuration "a80 + b + c + d"):
(a) 80 targets per station at least 500 m apart (was 40, 700 m); (b) out-and-back routes through one **via point** in a
populated unserved area — outbound station → via → target at most 1.6 × the shortest path to the target and ≤ 7 km,
no node visited twice, up to 60 via × target pairs per station; (c) outbound legs on the shortest path with edge cost
length × (1 − α × unserved people near the edge), α = 0.5 and 0.8, kept only if the true length is ≤ 7 km; (d) loops
from 24 targets and 180 pairs (was 12 and 60). Every candidate passes the same checks (eligible roads, one-way streets,
7 km, the 70% copy rule). Over the 183 stations the pool has **8,951 candidates** (4,727 shortest out-and-back and base loops, 3,395 via-point,
386 population-weighted, 443 extra loops). Of the 205 chosen routes, 145 come from the base generator, 47 are via-point
routes, 9 population-weighted routes and 4 extra loops (`feeder_summary.json`).

Stops every 400 m; a person is reached if they live within 400 m of a stop (WorldPop 2025, 100 m cells). People
already within 400 m of an existing bus stop do not count as newly reached, nor do people outside Delhi NCT (no bus
GTFS there, so they would wrongly look unserved). A candidate that shares more than 70% of its length with any single
existing bus line is dropped ("avoid routes that only copy an existing bus service"); the UP and DOWN route_ids of a
GTFS line (route_short_name without the trailing UP/DOWN) count as one line, so an out-and-back feeder that runs out
on a line's DOWN direction and back on its UP direction is caught. Sharing a wide arterial with many routes is fine,
since most eligible road length already carries some bus (section 9.5).

**Route choice is a budgeted maximum-coverage integer programme** over all candidates of all stations
(`scipy.optimize.milp`, HiGHS):

  maximise Σ_i *w_i* *y_i*  subject to  *y_i* ≤ Σ_{r covers i} *x_r*,  Σ_r *c_r* *x_r* ≤ 500,
  *x_r* ∈ {0, 1},  0 ≤ *y_i* ≤ 1,

where *w_i* is the number of people in cell *i* not yet within 400 m of a bus stop and *c_r* = ⌈longest cycle time of
the day / 30 min⌉ is the number of buses route *r* needs so that it runs **every 30 minutes or better in every period**.
Each person counts once across all stations. The whole fleet is available for this floor and there is no limit on
routes per station (the previous plan used 60% of the fleet, a 20-minute floor and at most 3 routes per station).
Cells covered by the same set of routes are merged (exact), and the problem solves to proven optimality (gap 0) in
85 s: **C\* = 1,065,426 people**.

**Second stage: riders within 0.25% of the best coverage** (`Strategy.coverage_slack = 0.0025`,
`tsh.p4_tradeoff.two_stage`). Many route sets reach almost the same coverage but very different numbers of riders
(section 9.7). So, with *C\** the optimum above, the planner solves the same integer programme again, now maximising
the estimated riders of the chosen routes (existing transfers + induced, middle, `tsh.p4_riders`) subject to coverage
≥ (1 − 0.0025) *C\**, after removing candidates that cannot reach that coverage (reduced-cost fixing on the LP
relaxation). With 8,951 candidates the second stage stops at its 900 s limit with a solution within **0.72%** of its
optimum: **1,062,764 people** (99.75% of *C\**, 2,662 fewer) and **17,292 riders a day**. (Without the one-way rule,
with 8,495 candidates, the second stage found no solution in 900 s and the planner fell back to the coverage optimum,
1,014,171 people and 10,804 riders; `docs/p4_max_coverage.md`. In the previous 20-minute plan the second stage solved
to proven optimality and gave up 0.25% of coverage for 23% more riders.)

Why not greedy (measured on the previous plan's candidates): our first version kept the 3 best routes per station by people reached, then added routes greedily
by people per bus. Against the proven optimum on the same candidates, the network-stage greedy reaches 98.9%, but the
per-station shortlist kept long, bus-hungry routes and the two-stage plan reached only **91.0%** of the optimum
on the current 4,857 candidates (91.9% on the earlier 1,817; 83.4% on the candidate set of an earlier plan)
(`docs/p4_optimality.md`). With a budget in buses, ratio-greedy also has no constant worst-case guarantee (the
(1 − 1/e) bound of Nemhauser, Wolsey & Fisher 1978 holds for a cardinality limit; Khuller, Moss & Naor 1999 give the
budgeted versions), so we solve the integer programme directly.

## 6. Sharing 500 buses: the square-root rule

**In the production plan this rule moves no bus:** all 500 buses are needed for the 30-minute floor of the 205 chosen
routes (0 buses above the floor). It is the rule the code uses whenever buses remain above the floor, as in the
previous plan (310 floor buses, 190 shared by riders).

Let route *r* have *d_r* riders per hour and cycle time *C_r*. With *f_r* buses per hour, the average wait is half
the headway, so total waiting time per hour is

  *W* = Σ_r *d_r* / (2 *f_r*), subject to Σ_r *f_r* *C_r* = *N* (buses in service).

Setting the Lagrangian derivative to zero gives *d_r* / (2 *f_r*²) = λ *C_r*, so

  *f_r* = √(*d_r* / (2λ *C_r*)),  buses *N_r* = *f_r* *C_r* ∝ √(*d_r* *C_r*).

A route with four times the riders gets twice the frequency, not four times — no high-frequency service at quiet
stations. Headways are kept between 5 and 30 minutes: *N_r* = clip(*t* √(*d_r C_r*), ⌈*C_r*/30⌉, ⌊*C_r*/5⌋), with *t*
found by bisection so that Σ *N_r* = 500 (the KKT conditions of the bounded problem). The floor ⌈*C_r*/30⌉ uses the longest cycle of the day, so every period keeps a headway ≤ 30 min.

**Through the day** we use the same λ, so in period *b* a route runs *N_rb* = *N_r* √(*d_rb C_rb* / (*d_r C_r*)) buses
(at least enough for a 30-minute headway, at most *N_r*). Quiet periods get fewer buses, and the buses left over charge.

**Route demand *d_r* = estimated riders.** The buses are shared by each route's estimated daily riders *R_r* —
today's metro users who would switch the home-to-station leg to the feeder plus the new metro trips the feeder
creates, middle estimate (sections 9.3 and 9.6; `tsh.p4_riders`, computed inside the plan from the routes' stops and
headways): *d_r(h)* = *R_r* × *s_r(h)*. The shape over the day *s_r(h)* is that of the station's entries + exits,
(entries + exits at *s*, hour *h*) / Σ_h (entries + exits). New trips depend on the headway (a shorter wait brings
the station closer), so the plan iterates buses → riders → buses, at most three times, until no route's bus count
changes (previous plan: 168, 12, then 0 buses moved; production plan: 0, since every bus is on the floor). The route choice (section 5) uses each candidate's riders at its floor
base service only and is not part of this iteration.

The previous version used a population-based demand, *d_r(h)* = α × (entries + exits at *s*, hour *h*) × (people
newly reached by *r* / people within 3.5 km of *s*) with feeder share α = 15%. That plan is kept for comparison
(`fleet_by_population` in `tsh.p4_compare`; section 9.6). α scales all routes alike, so it never changed how buses
were shared.

## 7. Timetable and charging, bus by bus

Assumptions (the brief asks us to assume; the mentors confirmed them as fair on 5 Dec): **100 km usable range per
charge** (the low end of the 100–120 km the mentors suggested), 1 kWh/km, 120 kW chargers at the station end, overnight depot charging to full; service 6:00–22:00.

- **Depot runs.** Each bus drives from the nearest bus depot (96 depots from GTFS stop names) to its station before
  6:00 and back after its last trip: 2 × 1.3 × straight-line distance, median 4.3 km, at most 24.9 km per bus per day.
  The bus starts the day with that much less charge and must keep enough to get back.
- **Simulation.** For every route we simulate each bus through the day. At the start of each period the buses with
  the most charge run, evenly spaced (headway = cycle / buses); the others rest at the station end and charge if they
  are at least 10 km below full. A running bus charges during its 5-minute layover at the station end each cycle
  (≈10 km at 120 kW; the recovery time of section 4 is not counted as charging, since a slow day uses it up). If any bus would run out, one bus is taken out of service in the period with the least demand
  per bus (headway still ≤ 30 min) so it can charge, and the day is simulated again.
- **Chargers.** Every charge is given a charger and a time. A station end may have at most **4 chargers** (four
  120 kW chargers fit one 500 kVA transformer and about 60 m of bus bay); a station over the cap shares its chargers
  among its routes and is re-simulated (`docs/p4_operations.md`). With no cap on routes per station, some stations have
  5–8 routes. There the routes **take turns**: routes are scheduled one by one, a route charges only on chargers that
  the routes before it leave free at that minute, and its departures are offset by 0 to one headway, choosing the
  offset that leaves the most charge. At every minute at most 4 buses charge at any station end (checked on
  `feeder_charging_events.csv`). The first departure of a period is never later than the previous departure plus the
  longer of the two periods' headways, so offsets do not widen gaps at period boundaries; the check
  `departure_gaps_le_30min` reads the gaps from the timetable itself (longest: 30 min).

Outputs: every departure of every bus (`feeder_departures.csv`), **when and where each bus charges**
(`feeder_charging_events.csv`), each bus's day with its lowest charge (`feeder_bus_day.csv`), chargers per station
end and period (`feeder_station_chargers.csv`).

## 8. Results

From 183 candidate stations, the plan serves **106 stations with 205 routes** (198 out-and-back, 7 loops; median length
5.72 km, every leg ≤ 7 km) using **500 buses** and **8,876 departures** per weekday.

| | |
|---|---|
| People newly within 400 m of a stop (today > 400 m from any bus stop, inside Delhi NCT) | **1,062,764** — 18.12% of the 5.86 million such people in Delhi (maximum possible under the rules, *C\**: 1,065,426) |
| People within 400 m of a feeder stop (incl. already served) | 11.64 million |
| Average wait (half the headway) | **11.8 min** weighted by estimated riders; 11.9 min weighted by the population-based demand; 11.7 min weighted by newly served people |
| Estimated riders per weekday (existing + new trips, middle) | 17,292 (13,114 switching + 4,178 new trips), 34.6 per bus; the fullest bus at the peak carries 81% of its places |
| Median headway: 6–8 / 8–11 / 11–16 / 16–20 / 20–22 | 21.9 / 20.7 / 23.0 / 25.4 / 23.3 min; longest gap between departures on any route 30 min |
| Every route ≤ 7 km, only eligible roads, legal on one-way streets, not a copy of an existing bus line (≤ 70%, both directions together), ≤ 30-min headway all day and ≤ 30-min gaps in the timetable, traffic-aware | **yes** (`feeder_constraint_check.csv`, 10 checks) |
| Every bus within its 100 km range all day, depot runs included | **yes** (500 of 500); the lowest charge any bus reaches is 24.0 km |
| Chargers at station ends | 206, at most 4 at any station end |

Stations without a feeder (77), with the reason given for each (`feeder_stations.csv`): 38 did not fit in the fleet
(few new people per bus), 32 have eligible roads that do not allow a legal 1.5 km out-and-back, and 7 have no eligible
road within 300 m.

### Coverage against frequency

The brief asks teams to balance reach against frequency. We built both ends with the same 500 buses and the same hard
constraints (one-way roads at 6 m), and chose coverage because it is the judging criterion:

| | 20-minute plan | **Production plan** |
|---|---:|---:|
| Stations considered / served / routes | 96 / 54 / 91 | 183 / 106 / 205 |
| Service floor; buses on the floor / shared by riders | 20 min; 310 / 190 | 30 min; 500 / 0 |
| **People newly served** | 789,037 (13.45%) | **1,062,764 (18.12%)** |
| Average wait (population-based demand / riders) | 5.7 / 3.8 min | 11.9 / 11.8 min |
| Riders per weekday (middle) | 27,622 | 17,292 |
| Routes with < 50 riders a day | 44 | 140 |

+273,727 people (+34.7%) cost about twice the wait and fewer riders: long headways bring fewer new metro trips, and
the extra routes reach quieter stations. Without the one-way rule the two plans reach 741,016 and 1,014,171 people.

### Why this method — comparison with simpler methods

Same 183 stations, 500 buses and constraints, including one-way roads at 6 m (`python -m tsh.p4_compare`, main 8
variants, `results/p4/compare.csv`):

| Method | Stations / routes | Newly served | vs ours | Riders per weekday | Every bus in range |
|---|---|---|---|---|---|
| **Ours** (integer programme; candidates a80 + b + c + d; route-level trip times) | 106 / 205 | **1,062,764** | — | 17,292 | yes |
| Maximum coverage only (slack 0) | 107 / 205 | 1,065,441 | +0.3% | 12,729 | yes |
| Previous candidates and station-average trip times, maximum coverage only | 106 / 223 | 1,051,252 | −1.1% | 11,355 | yes |
| Ours, but one-way roads need 12 m like two-way roads | 100 / 206 | 1,011,729 | −4.8% | 15,381 | yes |
| Stations fixed in advance: top 62 by demand | 44 / 193 | 875,645 | −17.6% | 17,866 | **no** (−13.1 km) |
| Stations fixed in advance: top 62 by gap | 40 / 190 | 768,778 | −27.7% | 10,721 | **no** (−18.1 km) |
| Radial routes (6 directions, farthest node, population ignored) | 100 / 172 | 624,002 | **−41.3%** | 5,748 | yes |
| Same routes, buses shared equally or by population-based demand | 106 / 205 | 1,062,764 | 0% | 17,292 | yes |

- **Route choice** matters most: aiming routes at people without a bus reaches 1.7 times as many people as radial
  routes.
- **Letting the network pick stations** beats a fixed list: choosing among all 183 stations reaches 21% more people
  than the top 62 by demand, and a fixed list crowds many routes onto few stations, where the 4 chargers per station
  end can no longer keep every bus in range.
- **One-way roads at 6 m** add 51,035 people (+5.0%) in this run.
- **The second stage** gives up 0.3% of the maximum coverage for 36% more riders.
- **Sharing rules** make no difference here, because every bus is on the 30-minute floor.
- The previous plan's comparison (20-minute floor; ratio-greedy 8.8% below the integer programme, the square-root rule
  cutting the riders' wait by 42% against equal sharing, one-way streets and the copy rule as costed rules) is in
  this note's version before PR #9 (git history); the side-by-side summary is in `docs/p4_max_coverage.md`.

## 9. How we checked the plan

> The checks in this section were made on the **previous plan** (96 stations, 20-minute floor, 89 routes, 741,016
> people). The methods apply unchanged; the numbers have not yet been redone for the production plan, except where a
> paragraph says so.

### 9.1 Is the route choice optimal?
See section 5 and `docs/p4_optimality.md`: both stages are solved to proven optimality (coverage *C\** = 742,839;
then the most riders with coverage ≥ 99.75% of *C\**, gap 0). The earlier two-stage greedy reaches 91.0% of the
coverage optimum on the current candidates (4,857 candidates at 96 stations, 74 of them with a usable candidate,
300 buses for the base service; 91.9% on the earlier 1,817 candidates, 83.4% on the candidate set of an earlier
plan), the network-stage greedy alone 98.9% on its shortlist, and one-stage ratio-greedy over all candidates 97.5%
(`results/p4/optimality/`). In the full plan, pure maximum coverage reaches 9.9% more people than the two-stage
greedy with the same buses (742,839 vs 675,811), and our two-stage plan 9.6% more (741,016; `results/p4/compare.csv`).

### 9.2 Do the routes really run on roads ≥ 12 m wide?
We sampled 102 points on the roads used by the previous plan's routes, stratified by evidence, and judged each on
Esri World Imagery (30 cm) against a 12 m scale bar (`docs/p4_route_width_check.md`). Residential roads admitted by
bus GPS, tertiary roads admitted by PWD and secondary roads with no buses were mostly narrow; we removed those rules
(section 2) and rebuilt the plan. Even roads with GTFS bus routes were narrow at 5 of 18 visible points: a bus
running there shows that a bus fits, not that the road is 12 m wide. We keep existing bus roads as eligible and name
this as the main remaining risk. The sample and the satellite judgements were made on the routes of an earlier plan
and have not been redone for the current plan (`results/p4/width_check/` holds the earlier values); the road rules
they led to are the ones the current plan uses. **The satellite check was made on routes from before the
2026-12-08 integration; it has to be redone on the final 89 routes**.

**Mapped onto the production plan (205 routes, `python -m tsh.p4_width_recheck`):** 38 of the judged points lie within
12 m of a production route (14 wide, 7 borderline, 8 narrow, 9 not visible). 19 routes pass a point judged narrow;
they newly serve 151,864 people (14.3%) with 54 buses. If they could not run and nothing were re-planned, coverage
would fall to about 910,900. The points were not sampled on the production routes (161 routes have none), so this
flags routes to site-check; it does not measure the share of narrow road (`docs/p4_route_width_check.md`, section 0).

### 9.3 How many people would ride?
Coverage is the brief's criterion, but we also estimated riders (`docs/p4_ridership.md`). A rider is an existing
metro user who switches the home-to-station leg to the feeder. Metro use per resident comes from each station's
footfall and catchment population; people within about 1.2 km of the station walk (fitted to the 43.9% walk share
of Delhi metro access surveys); of the rest, about 20% take a bus (survey mode shares).

- **Conservative estimate: about 12,500 riders per weekday** (12,497; 7,010–21,756 depending on the bus share), 25.0 per bus.
  Only the home end of metro trips by people who have no bus stop today is counted — not the work/college end, not
  people already near a bus stop (94,839 per day if they also used the feeders), and not trips the new service
  creates (those are estimated in section 9.6).
- **Share of station demand near a feeder stop:** for the 55 stations with feeders, 58% of their home-end metro demand
  lives within 400 m of a feeder stop (50% over all 96 candidates); weighted by the share who do not walk to the
  metro, 21%.
- Loads are low: counting these riders only, the fullest bus carries 18% of a 63-person 12 m bus (31% with the new
  trips of section 9.6). Buses above the 20-minute floor are therefore shared by estimated riders (sections 6 and
  9.6): low-ridership routes run at the floor and the rest goes where riders are. Reallocating buses to more routes
  is a policy choice we quantify in section 9.4.

### 9.4 What if our assumptions are wrong?
The mentors asked that assumptions be reasonable and treated as variables. Every assumption is a parameter; we
reran the whole plan with one changed at a time (`python -m tsh.p4_sensitivity`, `results/p4/sensitivity/`):

Waits: ② weighted by estimated riders, ① weighted by population-based demand (section 9.6).

| Change (baseline) | Newly served | Avg wait ② / ① | Riders per day (mid) | Lowest charge left | Chargers | All constraints met |
|---|---|---|---|---|---|---|
| Baseline | 741,016 | 3.83 / 5.69 min | 24,868 | 27.5 km | 115 | yes |
| Feeder share α 10% / 25% (15%) | same, same routes and buses | 3.83 / 5.69 | 24,868 | 27.5 | 115 | yes |
| Bus range 80 / 120 / 160 km (100) | same, same routes and buses | 3.83 / 5.69 | 24,868 | 7.5 / 47.5 / 87.5 km | 115 | yes |
| Charger 60 / 150 kW (120) | same / same | 4.00 / 5.78; 3.83 / 5.69 | 24,419 / 24,868 | **−42.6** / 68.5 km | 145 / 99 | **no** / yes |
| Walking distance 300 / 500 m (400) | 1,045,709 / 527,103 | 3.59 / 6.10; 4.02 / 5.23 | 14,379 / 35,421* | 27.5 / 23.1 | 116 / 114 | yes |
| Max copy of one bus line, both directions, 50% / 90% (70%) | −12.6% / +3.3% | 3.57 / 5.27; 3.80 / 5.75 | 19,891 / 26,590 | 32.4 / 27.5 | 115 / 114 | yes |
| Fleet 400 / 600 (500) | −7.8% / +5.4% | 3.92 / 5.59; 3.77 / 5.67 | 23,014 / 25,315 | 27.5 / 27.5 | 92 / 138 | yes |
| Fleet share for the 20-min minimum service 80% / 100% (60%) | +8.3% / +13.5% | 5.35 / 7.00; 8.60 / 8.66 | 22,984 / 17,902 | 27.5 / 24.0 | 142 / 159 | yes |

\* Riders change with the walking radius around stops, but who counts as "already served" stays at 400 m in the
rider model, so this row's rider numbers are indicative only.

- **α does not change the plan** — same routes, same buses: buses are shared by estimated riders, and α no longer
  enters (it only set the population-based demand of the previous version).
- **Range is not binding:** the same timetable works from 80 to 160 km of range; only the margin changes. **Charger
  power is:** with 100 km of range, 60 kW chargers cannot put back enough during 5-minute layovers and some buses
  would run out even after service is cut, so the plan needs 120 kW (or more) chargers at the station ends.
- **Walking distance moves the headline most**, because it also changes who counts as "already served" (inside Delhi,
  9.0 million people have no bus stop within 300 m, 3.9 million within 500 m); the share reached is 11.5% / 12.6% /
  13.4% at 300 / 400 / 500 m.
- **Coverage against frequency:** spending the whole fleet on the 20-minute minimum service (more routes) reaches
  13.5% more people but more than doubles the riders' average wait (3.83 → 8.60 min) and carries fewer riders
  (17,902 vs 24,868 a day); at 80%, +8.3% people and a 40% longer riders' wait. We keep 60% as the balance; the slider
  is a single parameter.
- **The copy limit is the strongest of the route rules:** at 50% of one bus line (both directions) the plan reaches
  12.6% fewer people; at 90%, 3.3% more.

### 9.5 Do the routes just copy existing bus routes?
The brief asks us to avoid routes that merely trace existing ones. We measured all 89 routes on the plan's road
network, with existing bus roads = road edges within 20 m of a GTFS shape (`python -m tsh.p4_overlap`,
`results/p4/overlap/`, `docs/p4_overlap.md`). The plan's rule counts a GTFS line's UP and DOWN route_ids as one line
and allows at most 70% of a route's length on that line: every route meets it (mean 49%, max 69.8%). Against a single
route_id the maximum is 55.9%. **28.4% of the 822.1 feeder route-km run on roads with no bus today.** Overlap with
*any* bus is high (median 72.4%) because roads wide enough for a 12 m bus usually carry a bus already, so it cannot be
a constraint: capping it at 50% and rebuilding the plan leaves 41 routes on 474 buses and 208,288 people newly served
(−72%); at 30%, 2 routes and 18,127. Only 6.3% of feeder stops are more than 400 m from an existing stop — the new
coverage comes from 400 m circles reaching past today's ones, not from new corridors.

| Share of each route's length (89 routes) | Mean | Median | IQR | Max | Cap 50%: routes removed / newly served lost (no rebuild) |
|---|---|---|---|---|---|
| On roads with any existing bus | 71.4% | 72.4% | 63.5–81.9% | 93.1% | 83 / −85.5% |
| Shared with the most similar bus line, UP and DOWN together (plan rule ≤ 70%) | 49.3% | 49.7% | 39.2–61.4% | 69.8% | 43 / −41.8% |
| Shared with the most similar single GTFS route_id | 34.5% | 35.0% | 29.5–39.1% | 55.9% | 4 / −4.3% |

The rule was tightened on 5 Dec: counting UP and DOWN separately, as before, 17 of 95 routes of that day's plan traced
one line for more than 70% of their length (max 93.1%). The comparison on the current plan
(`python -m tsh.p4_overlap copy_merged`, `results/p4/overlap/variant_copy_merged.json`, also `copy_per_direction` in
`results/p4/compare.csv`):

| | Current rule (UP + DOWN as one line) | Previous rule (UP, DOWN separate) |
|---|---|---|
| Newly served | 741,016 | 765,946 (+3.4%) |
| Routes / stations / peak buses | 89 / 55 / 500 | 90 / 52 / 500 |
| Avg wait (riders / population-based demand) | 3.83 / 5.69 min | 3.79 / 5.75 min |
| Mean share on roads with any bus | 71.4% | 72.3% |
| Max share on one line, UP + DOWN (routes > 70%) | 69.8% (0) | 90.6% (13) |

<!-- p4-induced:tech -->
### 9.6 Riders the feeders create (induced demand), and buses shared by riders
The estimate above counts only today's metro users. Feeders also shorten the trip to the station for the 741,016
newly served people, and people who live closer to a station use the metro more. We estimate that distance decay
from our own data — per-resident station use (DMRC footfall / WorldPop catchment) regressed on how far each
station's residents live, controlling for distance from Rajiv Chowk: g(d) = exp(−d/λ), **λ = 696 m**
(bootstrap 10–90%: 431–1,238 m, 182 stations). The feeder's generalised access time
(walk to stop + wait at half the headway + ride + boarding penalty, weights from UK DfT TAG M3.2 Table 1;
Wardman 2004) is converted to the walking distance that feels the same, and each newly served cell gets the use
rate of that distance instead of its own (`python -m tsh.p4_induced`, `docs/p4_induced_demand.md`,
`results/p4/induced/`).

**The plan now shares the buses by these estimated riders** (existing + induced, mid; `tsh.p4_riders`) instead of
the population-based demand (α = 15%); the square-root rule, the 20-minute floor and the route choice are unchanged.
Induced riders depend on the headway, so we iterate buses → riders → buses (at most 3 times): round 1: 168 buses changed; round 2: 12 buses changed; round 3: 0 buses changed.
Of the 500 buses, **310 are the floor** needed to run every route every 20 minutes all day and
190 follow demand; 42 of the 42 routes with fewer than 50 riders a day run at
the floor.

| | Low | Mid | High |
|---|---|---|---|
| Induced riders per weekday | 3,632 | **12,373** | 26,916 |
| Total with the conservative 12,497 | 16,129 | **24,870** | 39,413 |
| Riders per bus / per bus-km | 32.3 / 0.212 | **49.7 / 0.326** | 78.8 / 0.517 |
| Weights walk / wait / bus ride, boarding penalty, λ | 1.5 / 2.5 / 1.4, 10 min, 1,238 m | 1.75 / 2.0 / 1.2, 5 min, 696 m | 2.0 / 1.5 / 1.0, 2 min, 431 m |

| Buses shared by (same routes) | Population, α = 15% (previous) | **Estimated riders (plan)** |
|---|---|---|
| Floor / demand-led buses | 313 / 187 | 310 / 190 |
| Routes with < 50 riders/day: routes, buses, at the floor | 42, 202, 14 | **42, 129, 42** |
| Average wait ① weighted by population-based demand (previous definition) | 4.88 min | 5.69 min |
| Average wait ② weighted by estimated riders | 5.03 min | **3.83 min** |
| Average wait ③ weighted by newly served people, all day | 5.85 min | 6.35 min |
| Riders per weekday (existing + induced, mid) / per bus | 22,202 / 44.4 | **24,868 / 49.7** |
| Fullest bus at the peak (share of 63 places) | 0.383 | 0.311 |
| Lowest charge left (incl. depot runs) / chargers | 27.5 km / 121 | 27.5 km / 115 |

(Both columns from `results/p4/compare.csv`: `fleet_by_population` and `ours`. The riders in this table are counted
inside the plan and differ by a few from the 24,870 above, which is counted route by route in
`results/p4/induced/`.)

Waits ① and ③ weight by people and so favour the population-based sharing; ② weights by riders and favours the
rider-based sharing (the square-root rule minimises the wait weighted by the demand it is given), so we show all
three. The decay is fitted across stations, so central stations (residents close by, many non-resident users) may
still make it look steeper than it is; the range shows this.
<!-- /p4-induced:tech -->

### 9.7 Coverage vs ridership (Jarrett Walker's trade-off)
We added one constraint to the coverage-stage integer programme — "estimated riders of the chosen routes ≥ ε" — and
maximised people newly served for 10 values of ε between the two ends (ε-constraint method; the production 4,857
candidates, 300-bus base budget, ≤ 3 routes per station; every point solved to ≤ 0.1% gap, one point stopped at the
300 s time limit with a 0.007% gap). A candidate's riders are fixed before
selection: riders per day if it alone ran the minimum service (existing transfers + induced, mid; same formulas as
`tsh.p4_riders`). Where routes overlap, the plan splits a cell's people equally (`cover_weights`); the ILP instead
assigns each group of identically covered cells to one chosen route, which counts coverage exactly as the coverage
ILP but overstates riders by 1.6–6.2% on these points, so the curve's vertical axis is recounted with the plan's
splitting (`python -m tsh.p4_tradeoff`, `results/p4/tradeoff/`, `docs/p4_tradeoff.md`, figure
`docs/img/p4_tradeoff.png`). Four points were then planned in full (500 buses, rider-based sharing, battery, chargers).

![Coverage vs ridership](img/p4_tradeoff.png)

| | **Plan (production)** | Previous plan (max coverage only) | Max coverage | Middle (ε4) | Knee (ε7) | Max ridership |
|---|---|---|---|---|---|---|
| People newly served | **741,016** | 731,121 | 742,839 | 739,880 | 718,075 | 545,723 |
| Riders/day at the base service, before sharing buses | 18,481 | — | 15,711 | 19,159 | 21,346 | 22,483 |
| Riders/day in the full plan (existing + induced, mid) | **24,868** | 18,433 | 20,730 | 26,265 | 28,016 | 28,154 |
| Riders per bus | 49.7 | 36.9 | 41.5 | 52.5 | 56.0 | 56.3 |
| Wait ① / ② / ③ (min) | 5.69 / 3.83 / 6.35 | 5.82 / 3.69 / 6.21 | 5.79 / 3.83 / 6.30 | 5.69 / 3.82 / 6.37 | 5.70 / 4.16 / 6.35 | 5.08 / 4.44 / 5.80 |
| Routes / stations | 89 / 55 | 91 / 53 | 87 / 55 | 89 / 55 | 89 / 54 | 85 / 49 |
| Floor / rider-led buses | 310 / 190 | 305 / 195 | 308 / 192 | 309 / 191 | 309 / 191 | 313 / 187 |
| Lowest charge / chargers | 27.5 km / 115 | 26.6 km / 118 | 27.5 km / 118 | 27.5 km / 116 | 27.5 km / 113 | 27.5 km / 105 |

The previous plan (main before the integration: earlier 1,817 candidates, station-average trip times) is not a point
of this curve, so its base-service riders are not given. The maximum-coverage column is the full plan built from the
curve's end point (`tradeoff/plans/cover_max.json`); `max_coverage_only` in `compare.csv` reaches the same 742,839
people with a different set of routes (87 routes, 54 stations, 20,281 riders).

**Where our plan sits:** the production rule is the two-stage programme of section 5 with a 0.25% slack,
which lands in the steep middle of the curve (position 0.36 between maximum coverage = 0 and maximum ridership = 1).
In Walker's terms it spends 62% of the fleet (310 buses, the 20-minute floor on every route) on coverage and 38%
(190 buses shared by riders) on ridership. Against the full maximum-coverage plan it gives up 0.25% of coverage
(1,823 people) for 20% more riders a day (20,730 → 24,868); against the previous production plan it serves 1.4% more
people and 35% more riders (731,121 → 741,016; 18,433 → 24,868). Going on to the knee would give up another 3.1% of
coverage for 13% more riders; maximum ridership adds only 0.5% beyond the knee and loses another 172,352 people.
Rider-weighted waits barely move along the curve (3.8–4.4 min) because buses are re-shared by riders at every point.

### 9.8 E-bus stress test (timetable fixed, conditions worse)
Same routes, buses per band, depot runs and 4-charger cap; only energy use, trip times and charger power change, and
every bus is re-simulated (`python -m tsh.p4_stress`, `results/p4/stress/`). Energy use e kWh/km keeps the 100 kWh
battery, so range becomes 100/e km; a slow day multiplies the driving part of each trip by 1.2.

| kWh/km | Trip time | Charger | Range | All buses in range | Buses (routes) short | Lowest charge left | Chargers | Longest headway |
|---|---|---|---|---|---|---|---|---|
| 1.0 (plan) | ×1.0 | 120 kW | 100 km | yes | 0 | 27.6 kWh | 115 | 20.0 min |
| 1.0 | ×1.2 | 120 kW | 100 km | yes | 0 | 40.5 kWh | 116 | 23.4 min |
| 1.1 | ×1.0 | 120 kW | 90.9 km | yes | 0 | 3.3 kWh | 122 | 20.0 min |
| 1.1 | ×1.2 | 120 kW | 90.9 km | yes | 0 | 21.0 kWh | 122 | 23.4 min |
| 1.2 | ×1.0 | 120 kW | 83.3 km | **no** | **15 (6)** | −20.9 kWh | 131 | 20.0 min |
| 1.2 | ×1.2 | 120 kW | 83.3 km | **no** | **2 (1)** | −1.7 kWh | 129 | 23.4 min |
| 1.3 | ×1.0 | 120 kW | 76.9 km | **no** | **49 (17)** | −45.1 kWh | 132 | 20.0 min |
| 1.3 | ×1.2 | 120 kW | 76.9 km | **no** | **24 (8)** | −24.3 kWh | 130 | 23.4 min |
| 1.2 | ×1.0 | **150 kW** | 83.3 km | **yes** | 0 | 21.6 kWh | 113 | 20.0 min |
| 1.3 | ×1.0 | **150 kW** | 76.9 km | no | 4 (1) | −2.6 kWh | 122 | 20.0 min |

The fixed timetable keeps every bus in range up to **1.11 kWh/km** with 120 kW chargers (1.19 on a slow day, which
drives fewer km but stretches headways to 23.4 min) and up to **1.28 kWh/km with 150 kW chargers**. Resting buses in
quiet bands, as the planner does, does not rescue 1.2 kWh/km at 120 kW on a normal day (still −11.2 kWh): the routes
that fall short already run at the 20-minute floor. It does rescue the slow day at 1.2 kWh/km (3.4 kWh left, 0.05% of
bus-hours cut) and 1.3 kWh/km with 150 kW chargers (2.3 kWh left, 0.17% cut).
References: ICCT measured **0.85 kWh/km** for 49 e-buses in Indore (median 148 km/day; checked on
the ICCT page, Oct 2026). NREL's Surat report (NREL/TP-5400-73600, 2019) gives 0.56–0.93 kWh/km for 25→40 °C
depending on mass — we could not open the PDF from our environment and took these values from a search excerpt,
which also quotes about 1.08 for a 14 t bus at 35 °C. Our 1.0 kWh/km is therefore above the measured Indian averages,
but not a worst case for a full, air-conditioned 12 m bus in a Delhi summer; for that case, 150 kW station chargers
are the answer we computed.

## 10. Assumptions and limitations

- **Road width** is the largest uncertainty: measured only in central Delhi; elsewhere we rely on existing buses
  (GTFS and GPS on major roads), PWD and OSM class. A road that buses use today is taken as wide enough, which a
  satellite check shows is not always true. That satellite check was made on routes from before the 2026-12-08
  integration. Mapped onto the production routes, 19 of 205 routes (151,864 newly served people, 14.3%) pass a point
  judged narrower than 10 m; a new sample on the production routes is still to be done (section 9.2).
- People living along a road that buses use today (GPS) but with no GTFS stop count as "unserved" — some may in fact
  be served by buses missing from GTFS.
- Buses are shared by estimated riders (sections 6, 9.3, 9.6). Those estimates rest on survey mode shares (bus share
  of metro access), a distance decay fitted across stations, and UK values for walk and wait weights; their ranges are
  given in section 9.6. The new trips are a long-run figure (no ramp-up). The previous population-based demand
  (α = 15%) is kept as a comparison variant.
- Electric bus figures (100 km usable range, 1 kWh/km, 120 kW chargers, 4 chargers per station end) and depot
  distances (straight line × 1.3, depot capacity not checked) are assumptions; the brief asks us to assume, and the
  mentors called them fair (5 Dec). Actual DTC e-bus charging is at depots (e.g. Rohini Sec-37, Mundela Kalan,
  Rajghat, Nand Nagri); no official list of charger locations is published in the hackathon data.
- Data periods differ: metro footfall 2024-09 to 2025-02, bus GPS 2026-10, population 2025.
- **Frequency:** every route runs only every 20–30 minutes (riders wait 11.8 min on average), and 140 of the 205
  routes carry fewer than 50 riders a day. This is the price of maximum coverage; the previous plan (section 8) shows
  the other end of the trade-off.
- **Route choice:** the riders stage of the integer programme stopped at 900 s within 0.72% of its optimum (section 5);
  coverage itself is proven optimal.
- Stations outside Delhi NCT are not considered (no bus GTFS or road network there in our data).
