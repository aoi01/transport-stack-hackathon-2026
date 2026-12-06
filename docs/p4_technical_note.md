# Problem 4 — Feeder bus routes for metro stations: technical note

Team **Promon** (Doshisha University) · Transport Stack Hackathon 2026, Phase 2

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
| Deliverables | `tsh.p4_report` | `results/p4/feeder_routes.geojson`, `feeder_timetable.csv`, `feeder_departures.csv`, `feeder_charging.csv`, `feeder_charging_events.csv`, `feeder_bus_day.csv`, `feeder_station_chargers.csv`, `feeder_constraint_check.csv`, `feeder_summary.json` |
| Comparison with simpler methods | `tsh.p4_compare` | `results/p4/compare.csv` |
| Checks: optimality, satellite road widths, ridership, sensitivity | `tsh.p4_optimality`, `tsh.p4_width_check`, `tsh.p4_ridership`, `tsh.p4_sensitivity` | `results/p4/{optimality,width_check,ridership,sensitivity}/` |
| Map | `tsh.p4_demo` | `docs/p4/index.html` + `data.json` |

Run (with `PYTHONPATH=src`): `python -m tsh.p4_pwd` (downloads the public PWD register), `python -m tsh.p4_roads`,
`python -m tsh.p4_stations`, `python -m tsh.p4_link_days`, `python -m tsh.p4_report`, `python -m tsh.p4_compare`, `python -m tsh.p4_demo`. To plan
for a different set of stations, pass their names: `python -m tsh.p4_report "Mayur Vihar-I" "Dwarka Sector - 14"`
(any Delhi NCT station with at least 20,000 weekday entries + exits).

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

Result (Delhi NCT, 33,302 directed km): **4,483 km eligible** — 2,875 km existing bus routes, 1,204 km bus GPS,
303 km measured wide, 23 km PWD, 81 km OSM class (6,639 km before the satellite-based rules). Checked against the
measurements (hiding each measured segment's own measurement, 404 km), the rules find 87% of the wide road at 78%
precision. In central Delhi, where the measurements are, 75% of road is wide anyway, so this is only a little above
the base rate there; the value of the rules is in the rest of the city, where no measurement exists. **Road width
remains the largest uncertainty in the plan** (section 10).

## 3. Which stations, and why

The brief asks teams to pick their own stations and explain why. Our rule: serve stations where **many metro riders
have little bus service today**, and let the network decide the final list.

For each DMRC station *s* inside Delhi NCT:

- demand *D_s* = weekday entries + exits per day (DMRC hourly footfall, Sep 2024 – Feb 2025, holidays removed);
- existing supply *B_s* = scheduled bus departures per weekday at bus stops within 500 m (bus GTFS);
- gap *g_s* = *D_s* / (1 + *B_s*) — metro riders per existing bus departure.

Every station with *D_s* ≥ 20,000 is a candidate (no service to quiet stations; **96 stations**). Stations outside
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
- running time(*h*) = Σ edge length / edge speed(*h*). GPS covers 67.5% of the chosen routes' length at 18:00
  (78.7% of all candidates' length, matching both directions; 73.4% with directions kept apart);
- **slow days**: from the same GPS passages we built link × day × hour medians (21 weekdays). For each route we sum the
  day's link times along the route and take the 85th percentile over days relative to the median (summing per-link
  85th percentiles would overstate it, since links are not perfectly correlated: median 1.204 vs **1.114** for the
  chosen routes at 18:00). The difference (85% − median) is added to the layover as recovery time, so the timetable
  holds on 85% of weekdays while riders see the typical speed.

Cycle time = running time + recovery time + 5 min layover at each end (one layover for loops). Compared with the
station average, the same 90 routes take a median 6.6% longer at 18:00 (10–90%: −11.1% to +19.3%); e.g. Govind Puri #1
on fast arterials 79.0 → 64.0 min, Delhi Gate #1 on congested roads 56.4 → 72.4 min.

## 5. Candidate routes and route choice

From the eligible road node nearest the station (≤ 300 m) we build two kinds of route on a **directed** graph of
eligible roads, so that every route is legal on one-way streets (40% of eligible road edges are one-way, mostly the
two carriageways of divided arterials):

- **out-and-back**, 1.5–7 km each way, to targets where many people live far from existing bus stops; the return leg
  is searched separately and may use the opposite carriageway or a parallel road, with its own stops;
- **loops** station → *a* → *b* → station, 3–7 km in total, in a legal direction.

Since 6 Dec the candidate pool is larger (`tsh.p4_candidates`, `docs/p4_candidates.md`, configuration "a80 + b + c + d"):
(a) 80 targets per station at least 500 m apart (was 40, 700 m); (b) out-and-back routes through one **via point** in a
populated unserved area — outbound station → via → target at most 1.6 × the shortest path to the target and ≤ 7 km,
no node visited twice, up to 60 via × target pairs per station; (c) outbound legs on the shortest path with edge cost
length × (1 − α × unserved people near the edge), α = 0.5 and 0.8, kept only if the true length is ≤ 7 km; (d) loops
from 24 targets and 180 pairs (was 12 and 60). Every candidate passes the same checks (eligible roads, one-way streets,
7 km, the 70% copy rule). The pool grows from 1,817 to **4,857 candidates** (2,544 shortest out-and-back and base loops,
1,878 via-point, 172 population-weighted, 263 extra loops).

Stops every 400 m; a person is reached if they live within 400 m of a stop (WorldPop 2025, 100 m cells). People
already within 400 m of an existing bus stop do not count as newly reached, nor do people outside Delhi NCT (no bus
GTFS there, so they would wrongly look unserved). A candidate that shares more than 70% of its length with any single
existing bus line is dropped ("avoid routes that only copy an existing bus service"); the UP and DOWN route_ids of a
GTFS line (route_short_name without the trailing UP/DOWN) count as one line, so an out-and-back feeder that runs out
on a line's DOWN direction and back on its UP direction is caught. Sharing a wide arterial with many routes is fine,
since most eligible road length already carries some bus (section 9.5).

**Route choice is a budgeted maximum-coverage integer programme** over all candidates of all stations
(`scipy.optimize.milp`, HiGHS):

  maximise Σ_i *w_i* *y_i*  subject to  *y_i* ≤ Σ_{r covers i} *x_r*,  Σ_r *c_r* *x_r* ≤ 0.6 × 500,
  Σ_{r ∈ station s} *x_r* ≤ 3,  *x_r* ∈ {0, 1},  0 ≤ *y_i* ≤ 1,

where *w_i* is the number of people in cell *i* not yet within 400 m of a bus stop and *c_r* = ⌈cycle time at
18:00 / 20 min⌉ is the number of buses route *r* needs for a 20-minute service. Each person counts once across all
stations. The remaining 40% of the fleet raises frequency where demand is high (section 6). Cells covered by the
same set of routes are merged (exact), and the problem solves to proven optimality in seconds.

**Second stage: riders within 0.25% of the best coverage** (`Strategy.coverage_slack = 0.0025`,
`tsh.p4_tradeoff.two_stage`). Many route sets reach almost the same coverage but very different numbers of riders
(section 9.7). So, with *C\** the optimum above, we solve the same integer programme again, now maximising the
estimated riders of the chosen routes (existing transfers + induced, middle, each candidate at its 20-minute base
service, `tsh.p4_riders`) subject to coverage ≥ (1 − 0.0025) *C\**. Overlapping cells are assigned to one chosen route
(an approximation of the plan's equal split; section 9.7). The rule needs no hand-picked routes, so it works for any
set of stations. With the slack at 0, the planner returns to pure maximum coverage (`max_coverage_only` in
`tsh.p4_compare`): 731,121 people, 18,433 riders a day, against 729,321 and 22,757 now.

Why not greedy: our first version kept the 3 best routes per station by people reached, then added routes greedily
by people per bus. Against the proven optimum on the same candidates, the network-stage greedy reaches 99.0%, but the
per-station shortlist kept long, bus-hungry routes and the two-stage plan reached only **91.9%** of the optimum
(83.4% on the larger candidate set of an earlier plan)
(`docs/p4_optimality.md`). With a budget in buses, ratio-greedy also has no constant worst-case guarantee (the
(1 − 1/e) bound of Nemhauser, Wolsey & Fisher 1978 holds for a cardinality limit; Khuller, Moss & Naor 1999 give the
budgeted versions), so we solve the integer programme directly.

## 6. Sharing 500 buses: the square-root rule

Let route *r* have *d_r* riders per hour and cycle time *C_r*. With *f_r* buses per hour, the average wait is half
the headway, so total waiting time per hour is

  *W* = Σ_r *d_r* / (2 *f_r*), subject to Σ_r *f_r* *C_r* = *N* (buses in service).

Setting the Lagrangian derivative to zero gives *d_r* / (2 *f_r*²) = λ *C_r*, so

  *f_r* = √(*d_r* / (2λ *C_r*)),  buses *N_r* = *f_r* *C_r* ∝ √(*d_r* *C_r*).

A route with four times the riders gets twice the frequency, not four times — no high-frequency service at quiet
stations. Headways are kept between 5 and 20 minutes: *N_r* = clip(*t* √(*d_r C_r*), ⌈*C_r*/20⌉, ⌊*C_r*/5⌋), with *t*
found by bisection so that Σ *N_r* = 500 (the KKT conditions of the bounded problem). The fleet is sized at the
slowest hour (18:00).

**Through the day** we use the same λ, so in period *b* a route runs *N_rb* = *N_r* √(*d_rb C_rb* / (*d_r C_r*)) buses
(at least enough for a 20-minute headway, at most *N_r*). Quiet periods get fewer buses, and the buses left over charge.

**Route demand *d_r* = estimated riders.** The buses are shared by each route's estimated daily riders *R_r* —
today's metro users who would switch the home-to-station leg to the feeder plus the new metro trips the feeder
creates, middle estimate (sections 9.3 and 9.6; `tsh.p4_riders`, computed inside the plan from the routes' stops and
headways): *d_r(h)* = *R_r* × *s_r(h)*. The shape over the day *s_r(h)* is that of the station's entries + exits,
(entries + exits at *s*, hour *h*) / Σ_h (entries + exits). New trips depend on the headway (a shorter wait brings
the station closer), so the plan iterates buses → riders → buses, at most three times, until no route's bus count
changes. The route choice (section 5) does not use riders and is unchanged.

The previous version used a population-based demand, *d_r(h)* = α × (entries + exits at *s*, hour *h*) × (people
newly reached by *r* / people within 3.5 km of *s*) with feeder share α = 15%. That plan is kept for comparison
(`fleet_by_population` in `tsh.p4_compare`; section 9.6). α scales all routes alike, so it never changed how buses
were shared.

## 7. Timetable and charging, bus by bus

Assumptions (the brief asks us to assume; the mentors confirmed them as fair on 5 Dec): **100 km usable range per
charge** (the low end of the 100–120 km the mentors suggested), 1 kWh/km, 120 kW chargers at the station end, overnight depot charging to full; service 6:00–22:00.

- **Depot runs.** Each bus drives from the nearest bus depot (96 depots from GTFS stop names) to its station before
  6:00 and back after its last trip: 2 × 1.3 × straight-line distance, median 4.2 km, at most 13.8 km per bus per day.
  The bus starts the day with that much less charge and must keep enough to get back.
- **Simulation.** For every route we simulate each bus through the day. At the start of each period the buses with
  the most charge run, evenly spaced (headway = cycle / buses); the others rest at the station end and charge if they
  are at least 10 km below full. A running bus charges during its 5-minute layover at the station end each cycle
  (≈10 km at 120 kW; the recovery time of section 4 is not counted as charging, since a slow day uses it up). If any bus would run out, one bus is taken out of service in the period with the least demand
  per bus (headway still ≤ 20 min) so it can charge, and the day is simulated again.
- **Chargers.** Every charge is given a charger and a time. A station end may have at most **4 chargers** (four
  120 kW chargers fit one 500 kVA transformer and about 60 m of bus bay); a station over the cap shares its chargers
  among its routes and is re-simulated (`docs/p4_operations.md`).

Outputs: every departure of every bus (`feeder_departures.csv`), **when and where each bus charges**
(`feeder_charging_events.csv`), each bus's day with its lowest charge (`feeder_bus_day.csv`), chargers per station
end and period (`feeder_station_chargers.csv`).

## 8. Results

From 96 candidate stations, the plan serves **58 stations with 91 routes** (87 out-and-back, 4 loops; median length
5.8 km, every leg ≤ 7 km) using **500 buses** at the evening peak and **7,830 departures** per weekday.

| | |
|---|---|
| People newly within 400 m of a stop (today > 400 m from any bus stop, inside Delhi NCT) | **729,321** — 12.4% of the 5.86 million such people in Delhi (maximum possible 731,121) |
| People within 400 m of a feeder stop (incl. already served) | 7.91 million |
| Average wait (half the headway) | **3.68 min** weighted by estimated riders; 5.62 min weighted by the population-based demand; 6.14 min weighted by newly served people (section 9.6) |
| Estimated riders per weekday (existing + new trips, middle) | 22,757, 45.5 per bus; the fullest bus at the peak carries 36% of its 63 places |
| Median headway: 6–8 / 8–11 / 11–16 / 16–20 / 20–22 | 15.2 / 13.3 / 15.1 / 15.0 / 15.4 min |
| Every route ≤ 7 km, only eligible roads, legal on one-way streets, not a copy of an existing bus line (≤ 70%, both directions together), ≤ 20-min headway all day, traffic-aware | **yes** (`feeder_constraint_check.csv`) |
| Every bus within its 100 km range all day, depot runs included | **yes** (500 of 500); the lowest charge any bus reaches is 26.6 km |
| Chargers at station ends | 118, at most 4 at any station end |

Stations without a feeder (38), with the reason given for each: 16 did not fit in the fleet (few new people per bus),
18 have eligible roads that do not allow a legal 1.5 km out-and-back, 3 have no eligible road within 300 m, and 1 has
no candidate that both reaches new people and avoids tracing an existing bus line.

### Why this method — comparison with simpler methods

Same 500 buses, same constraints (`python -m tsh.p4_compare`, `results/p4/compare.csv`):

| Method | Newly served | vs ours | Avg wait ② (riders) | Avg wait ① (population-based demand) |
|---|---|---|---|---|
| **Ours** (two-stage integer programme; buses shared by estimated riders) | **729,321** | — | **3.68 min** | 5.62 min |
| Maximum coverage only (previous route choice; 18,433 riders vs our 22,757) | 731,121 | +0.2% | 3.69 min | 5.82 min |
| Same routes, buses shared by population-based demand | 729,321 | 0% | 5.10 min | 4.74 min |
| Same routes, same number of buses on every route | 729,321 | 0% | 6.06 min | 6.25 min |
| Earlier route choice (3 per station, then ratio-greedy) | 666,135 | −8.7% | 3.35 min | 5.96 min |
| Radial routes (6 directions, farthest node, population ignored) | 421,440 | **−42%** | 3.28 min | 5.87 min |
| Stations fixed in advance: top 62 by demand | 648,183 | −11% | 3.48 min | 5.67 min |
| Stations fixed in advance: top 62 by gap | 637,701 | −13% | 3.55 min | 5.60 min |
| No loop routes | 726,935 | −0.3% | 3.67 min | 5.50 min |
| *Not allowed:* ignoring one-way streets, the charger cap and depot runs | *940,388* | *+29%* | *3.69 min* | *5.92 min* |
| *Not allowed:* previous copy rule (UP and DOWN of a line counted separately) | *761,899* | *+4.5%* | *3.66 min* | *5.93 min* |

Each wait is weighted by that variant's own riders or demand, so waits compare cleanly only between rows with the
same routes (ours and the two rows after "maximum coverage only").

The last two rows show what the rules cost: routes that ran against one-way streets (42% of route length in that
variant) reached 29% more people, but they are not drivable; counting a bus line's two directions separately would
reach 4.5% more people, but 17 of its 95 routes would trace one existing line for more than 70% of their length.

- **Route choice** matters most: aiming routes at people without a bus reaches about 1.7 times as many people as radial
  routes, and solving the choice exactly reaches 9.5% more than our earlier greedy with the same buses.
- **The square-root rule** with estimated riders cuts the riders' average wait by 39% compared with sharing buses
  equally (3.68 vs 6.06 min) and by 28% compared with sharing them by population-based demand (5.10 min), with the
  same routes; weighted by population-based demand, it is 10% better than equal sharing and 19% worse than the
  population-based sharing (section 9.6).
- **Letting the network pick stations** beats a fixed list: choosing among all 96 candidates reaches 12.4% more people
  than the top 62 by demand. Our station score (gap) is no better than demand alone when the list is fixed in
  advance — the network-level choice is what helps, and we report that plainly.
- Loops add little once routes must be legal on one-way streets (only a few legal loops remain).

## 9. How we checked the plan

### 9.1 Is the route choice optimal?
See section 5 and `docs/p4_optimality.md`: the coverage stage is solved to proven optimality (the riders stage
to a 0.01% gap, keeping coverage within 0.25% of that optimum); the earlier
two-stage greedy reaches 91.9% of that optimum on the current candidates (1,817 candidates at 96 stations, 300 buses
for the base service; 83.4% on the larger candidate set of an earlier plan), and the network-stage greedy alone 99.0%
(`results/p4/optimality/`). In the full plan, pure maximum coverage reaches 9.8% more people than the two-stage
greedy with the same buses (731,121 vs 666,135), and our two-stage plan 9.5% more (729,321; `results/p4/compare.csv`).

### 9.2 Do the routes really run on roads ≥ 12 m wide?
We sampled 102 points on the roads used by the previous plan's routes, stratified by evidence, and judged each on
Esri World Imagery (30 cm) against a 12 m scale bar (`docs/p4_route_width_check.md`). Residential roads admitted by
bus GPS, tertiary roads admitted by PWD and secondary roads with no buses were mostly narrow; we removed those rules
(section 2) and rebuilt the plan. Even roads with GTFS bus routes were narrow at 5 of 18 visible points: a bus
running there shows that a bus fits, not that the road is 12 m wide. We keep existing bus roads as eligible and name
this as the main remaining risk. The sample and the satellite judgements were made on the routes of an earlier plan
and have not been redone for the current plan (`results/p4/width_check/` holds the earlier values); the road rules
they led to are the ones the current plan uses.

### 9.3 How many people would ride?
Coverage is the brief's criterion, but we also estimated riders (`docs/p4_ridership.md`). A rider is an existing
metro user who switches the home-to-station leg to the feeder. Metro use per resident comes from each station's
footfall and catchment population; people within about 1.2 km of the station walk (fitted to the 43.9% walk share
of Delhi metro access surveys); of the rest, about 20% take a bus (survey mode shares).

- **Conservative estimate: about 11,300 riders per weekday** (11,327; 6,358–19,733 depending on the bus share), 22.7 per bus.
  Only the home end of metro trips by people who have no bus stop today is counted — not the work/college end, not
  people already near a bus stop (86,595 per day if they also used the feeders), and not trips the new service
  creates (those are estimated in section 9.6).
- **Share of station demand near a feeder stop:** for the 58 stations with feeders, 58% of their home-end metro demand
  lives within 400 m of a feeder stop (50% over all 96 candidates); weighted by the share who do not walk to the
  metro, 22%.
- Loads are low: counting these riders only, the fullest bus carries 17% of a 63-person 12 m bus (36% with the new
  trips of section 9.6). Buses above the 20-minute floor are therefore shared by estimated riders (sections 6 and
  9.6): low-ridership routes run at the floor and the rest goes where riders are. Reallocating buses to more routes
  is a policy choice we quantify in section 9.4.

### 9.4 What if our assumptions are wrong?
The mentors asked that assumptions be reasonable and treated as variables. Every assumption is a parameter; we
reran the whole plan with one changed at a time (`python -m tsh.p4_sensitivity`, `results/p4/sensitivity/`):

Waits: ② weighted by estimated riders, ① weighted by population-based demand (section 9.6).

| Change (baseline) | Newly served | Avg wait ② / ① | Riders per day (mid) | Lowest charge left | Chargers | All constraints met |
|---|---|---|---|---|---|---|
| Baseline | 729,321 | 3.68 / 5.62 min | 22,757 | 26.6 km | 118 | yes |
| Feeder share α 10% / 25% (15%) | same, same routes and buses | 3.68 / 5.62 | 22,757 | 26.6 | 118 | yes |
| Bus range 80 / 120 / 160 km (100) | same, same routes and buses | 3.68 / 5.62 | 22,757 | 6.6 / 46.6 / 86.6 km | 118 | yes |
| Charger 60 / 150 kW (120) | same / same | 3.91 / 5.78; 3.68 / 5.62 | 22,219 / 22,757 | **−48.4** / 64.1 km | 155 / 100 | **no** / yes |
| Walking distance 300 / 500 m (400) | 1,024,257 / 522,173 | 3.29 / 6.39; 3.79 / 4.99 | 12,984 / 33,615* | 26.6 / 26.6 | 119 / 120 | yes |
| Max copy of one bus line, both directions, 50% / 90% (70%) | −13.9% / +4.3% | 3.53 / 5.20; 3.66 / 5.65 | 19,132 / 23,486 | 32.8 / 26.6 | 115 / 119 | yes |
| Fleet 400 / 600 (500) | −7.1% / +5.2% | 3.71 / 5.44; 3.64 / 5.42 | 22,496 / 23,105 | 26.6 / 26.6 | 96 / 138 | yes |
| Fleet share for the 20-min minimum service 80% / 100% (60%) | +7.7% / +12.6% | 4.99 / 6.44; 8.34 / 8.34 | 22,098 / 17,593 | 26.6 / 26.6 | 143 / 171 | yes |

\* Riders change with the walking radius around stops, but who counts as "already served" stays at 400 m in the
rider model, so this row's rider numbers are indicative only.

- **α does not change the plan** — same routes, same buses: buses are shared by estimated riders, and α no longer
  enters (it only set the population-based demand of the previous version).
- **Range is not binding:** the same timetable works from 80 to 160 km of range; only the margin changes. **Charger
  power is:** with 100 km of range, 60 kW chargers cannot put back enough during 5-minute layovers and some buses
  would run out even after service is cut, so the plan needs 120 kW (or more) chargers at the station ends.
- **Walking distance moves the headline most**, because it also changes who counts as "already served" (inside Delhi,
  9.0 million people have no bus stop within 300 m, 3.9 million within 500 m); the share reached is 11.3% / 12.4% /
  13.2% at 300 / 400 / 500 m.
- **Coverage against frequency:** spending the whole fleet on the 20-minute minimum service (more routes) reaches
  12.6% more people but more than doubles the riders' average wait (3.68 → 8.34 min) and carries fewer riders
  (17,593 vs 22,757 a day); at 80%, +7.7% people and a 36% longer riders' wait. We keep 60% as the balance; the slider
  is a single parameter.
- **The copy limit is the strongest of the route rules:** at 50% of one bus line (both directions) the plan reaches
  13.9% fewer people; at 90%, 4.2% more.

### 9.5 Do the routes just copy existing bus routes?
The brief asks us to avoid routes that merely trace existing ones. We measured all 90 routes on the plan's road
network, with existing bus roads = road edges within 20 m of a GTFS shape (`python -m tsh.p4_overlap`,
`results/p4/overlap/`, `docs/p4_overlap.md`). The plan's rule counts a GTFS line's UP and DOWN route_ids as one line
and allows at most 70% of a route's length on that line: every route meets it (mean 50%, max 69.8%). Against a single
route_id the maximum is 58.7%. **28.3% of the 852.2 feeder route-km run on roads with no bus today.** Overlap with
*any* bus is high (median 72.0%) because roads wide enough for a 12 m bus usually carry a bus already, so it cannot be
a constraint: capping it at 50% and rebuilding the plan leaves 37 routes on 364 buses and 152,312 people newly served
(−79%); at 30%, 2 routes and 18,219. Only 6.3% of feeder stops are more than 400 m from an existing stop — the new
coverage comes from 400 m circles reaching past today's ones, not from new corridors.

| Share of each route's length (90 routes) | Mean | Median | IQR | Max | Cap 50%: routes removed / newly served lost (no rebuild) |
|---|---|---|---|---|---|
| On roads with any existing bus | 71.0% | 72.0% | 63.8–81.3% | 93.1% | 86 / −91.6% |
| Shared with the most similar bus line, UP and DOWN together (plan rule ≤ 70%) | 49.5% | 49.8% | 39.5–61.5% | 69.8% | 44 / −39.2% |
| Shared with the most similar single GTFS route_id | 35.2% | 35.2% | 29.5–39.6% | 58.7% | 7 / −6.7% |

The rule was tightened on 5 Dec: counting UP and DOWN separately, as before, 17 of 95 routes traced one line for more
than 70% of their length (max 93.1%). The comparison (`python -m tsh.p4_overlap copy_merged`,
`results/p4/overlap/variant_copy_merged.json`, also `copy_per_direction` in `results/p4/compare.csv`):

| | Current rule (UP + DOWN as one line) | Previous rule (UP, DOWN separate) |
|---|---|---|
| Newly served | 729,321 | 761,899 (+4.5%) |
| Routes / stations / peak buses | 91 / 58 / 500 | 95 / 56 / 500 |
| Avg wait (riders / population-based demand) | 3.68 / 5.62 min | 3.66 / 5.93 min |
| Mean share on roads with any bus | 71.0% | 72.8% |
| Max share on one line, UP + DOWN (routes > 70%) | 69.8% (0) | 93.1% (17) |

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
Induced riders depend on the headway, so we iterate buses → riders → buses (at most 3 times): round 1: 178 buses changed; round 2: 12 buses changed; round 3: 0 buses changed.
Of the 500 buses, **312 are the floor** needed to run every route every 20 minutes all day and
188 follow demand; 46 of the 46 routes with fewer than 50 riders a day run at
the floor.

| | Low | Mid | High |
|---|---|---|---|
| Induced riders per weekday | 3,632 | **12,373** | 26,916 |
| Total with the conservative 12,497 | 16,129 | **24,870** | 39,413 |
| Riders per bus / per bus-km | 32.3 / 0.212 | **49.7 / 0.326** | 78.8 / 0.517 |
| Weights walk / wait / bus ride, boarding penalty, λ | 1.5 / 2.5 / 1.4, 10 min, 1,238 m | 1.75 / 2.0 / 1.2, 5 min, 696 m | 2.0 / 1.5 / 1.0, 2 min, 431 m |

| Buses shared by (same routes) | Population, α = 15% (previous) | **Estimated riders (plan)** |
|---|---|---|
| Floor / demand-led buses | 316 / 184 | 312 / 188 |
| Routes with < 50 riders/day: routes, buses, at the floor | 46, 223, 17 | **46, 145, 46** |
| Average wait ① weighted by population-based demand (previous definition) | 4.99 min | 5.94 min |
| Average wait ② weighted by estimated riders | 5.04 min | **3.80 min** |
| Average wait ③ weighted by newly served people, all day | 5.80 min | 6.38 min |
| Riders per weekday (existing + induced, mid) / per bus | 18,434 / 36.9 | **20,788 / 41.6** |
| Fullest bus at the peak (share of 63 places) | 0.327 | 0.327 |
| Lowest charge left (incl. depot runs) / chargers | 27.5 km / 119 | 27.5 km / 120 |

Waits ① and ③ weight by people and so favour the population-based sharing; ② weights by riders and favours the
rider-based sharing (the square-root rule minimises the wait weighted by the demand it is given), so we show all
three. The decay is fitted across stations, so central stations (residents close by, many non-resident users) may
still make it look steeper than it is; the range shows this.
<!-- /p4-induced:tech -->

### 9.7 Coverage vs ridership (Jarrett Walker's trade-off)
We added one constraint to the coverage-stage integer programme — "estimated riders of the chosen routes ≥ ε" — and
maximised people newly served for 10 values of ε between the two ends (ε-constraint method; same 1,817 candidates,
300-bus base budget, ≤ 3 routes per station; every point solved to ≤ 0.05% gap). A candidate's riders are fixed before
selection: riders per day if it alone ran the minimum service (existing transfers + induced, mid; same formulas as
`tsh.p4_riders`). Where routes overlap, the plan splits a cell's people equally (`cover_weights`); the ILP instead
assigns each group of identically covered cells to one chosen route, which counts coverage exactly as the coverage
ILP but overstates riders by 2.5–7.1% on these points, so the curve's vertical axis is recounted with the plan's
splitting (`python -m tsh.p4_tradeoff`, `results/p4/tradeoff/`, `docs/p4_tradeoff.md`, figure
`docs/img/p4_tradeoff.png`). Four points were then planned in full (500 buses, rider-based sharing, battery, chargers).

![Coverage vs ridership](img/p4_tradeoff.png)

| | **Plan (production)** | Previous plan (max coverage only) | Max coverage | Middle (ε4) | Knee (ε7) | Max ridership |
|---|---|---|---|---|---|---|
| People newly served | **729,321** | 731,121 | 731,121 | 729,293 | 721,013 | 580,093 |
| Riders/day at the base service, before sharing buses | 16,878 | 13,466 | 13,650 | 16,611 | 19,688 | 21,171 |
| Riders/day in the full plan (existing + induced, mid) | **22,757** | 18,433 | 18,578 | 22,546 | 26,448 | 26,997 |
| Riders per bus | 45.5 | 36.9 | 37.2 | 45.1 | 52.9 | 54.0 |
| Wait ① / ② / ③ (min) | 5.62 / 3.68 / 6.14 | 5.82 / 3.69 / 6.21 | 5.86 / 3.73 / 6.23 | 5.62 / 3.72 / 6.15 | 5.40 / 3.76 / 6.09 | 4.93 / 4.09 / 5.61 |
| Routes / stations | 91 / 58 | 91 / 53 | 91 / 54 | 91 / 57 | 92 / 54 | 93 / 55 |
| Floor / rider-led buses | 305 / 195 | 305 / 195 | 305 / 195 | 305 / 195 | 302 / 198 | 303 / 197 |
| Lowest charge / chargers | 26.6 km / 118 | 26.6 km / 118 | 26.6 km / 118 | 26.6 km / 118 | 26.6 km / 119 | 34.4 km / 117 |

**Where our plan sits:** since 6 Dec the production rule is the two-stage programme of section 5 with a 0.25% slack,
which lands in the steep middle of the curve (position 0.43 between maximum coverage = 0 and maximum ridership = 1).
In Walker's terms it spends 61% of the fleet (305 buses, the 20-minute floor on every route) on coverage and 39%
(195 buses shared by riders) on ridership. Against the previous maximum-coverage plan it gives up 0.25% of coverage
(1,800 people) for 23.5% more riders a day (18,433 → 22,757) and slightly shorter waits on all three measures. Going on
to the knee would give up another 1.1% of coverage for 16% more riders; maximum ridership adds only 2% beyond the knee
and loses another 140,920 people. Rider-weighted waits barely move along the curve (3.7–4.1 min) because buses are
re-shared by riders at every point.

### 9.8 E-bus stress test (timetable fixed, conditions worse)
Same routes, buses per band, depot runs and 4-charger cap; only energy use, trip times and charger power change, and
every bus is re-simulated (`python -m tsh.p4_stress`, `results/p4/stress/`). Energy use e kWh/km keeps the 100 kWh
battery, so range becomes 100/e km; a slow day multiplies the driving part of each trip by 1.2.

| kWh/km | Trip time | Charger | Range | All buses in range | Buses (routes) short | Lowest charge left | Chargers | Longest headway |
|---|---|---|---|---|---|---|---|---|
| 1.0 (plan) | ×1.0 | 120 kW | 100 km | yes | 0 | 26.6 kWh | 118 | 20.0 min |
| 1.0 | ×1.2 | 120 kW | 100 km | yes | 0 | 38.5 kWh | 114 | 23.3 min |
| 1.1 | ×1.0 | 120 kW | 90.9 km | yes | 0 | 4.2 kWh | 128 | 20.0 min |
| 1.1 | ×1.2 | 120 kW | 90.9 km | yes | 0 | 20.3 kWh | 125 | 23.3 min |
| 1.2 | ×1.0 | 120 kW | 83.3 km | **no** | **18 (9)** | −18.1 kWh | 133 | 20.0 min |
| 1.2 | ×1.2 | 120 kW | 83.3 km | yes | 0 | 2.2 kWh | 132 | 23.3 min |
| 1.3 | ×1.0 | 120 kW | 76.9 km | **no** | **66 (21)** | −40.4 kWh | 135 | 20.0 min |
| 1.3 | ×1.2 | 120 kW | 76.9 km | **no** | **27 (11)** | −16.0 kWh | 134 | 23.3 min |
| 1.2 | ×1.0 | **150 kW** | 83.3 km | **yes** | 0 | 19.4 kWh | 119 | 20.0 min |
| 1.3 | ×1.0 | **150 kW** | 76.9 km | no | 1 (1) | −2.9 kWh | 126 | 20.0 min |

The fixed timetable keeps every bus in range up to **1.11 kWh/km** with 120 kW chargers (1.21 on a slow day, which
drives fewer km but stretches headways to 23.3 min) and up to **1.28 kWh/km with 150 kW chargers**. Resting buses in
quiet bands, as the planner does, does not rescue 1.2 kWh/km at 120 kW: the routes that fall short already run at the
20-minute floor. References: ICCT measured **0.85 kWh/km** for 49 e-buses in Indore (median 148 km/day; checked on
the ICCT page, Oct 2026). NREL's Surat report (NREL/TP-5400-73600, 2019) gives 0.56–0.93 kWh/km for 25→40 °C
depending on mass — we could not open the PDF from our environment and took these values from a search excerpt,
which also quotes about 1.08 for a 14 t bus at 35 °C. Our 1.0 kWh/km is therefore above the measured Indian averages,
but not a worst case for a full, air-conditioned 12 m bus in a Delhi summer; for that case, 150 kW station chargers
are the answer we computed.

## 10. Assumptions and limitations

- **Road width** is the largest uncertainty: measured only in central Delhi; elsewhere we rely on existing buses
  (GTFS and GPS on major roads), PWD and OSM class. A road that buses use today is taken as wide enough, which a
  satellite check shows is not always true.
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
- Stations outside Delhi NCT are not considered (no bus GTFS or road network there in our data).
