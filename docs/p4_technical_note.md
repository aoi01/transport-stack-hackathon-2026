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
| Traffic-aware speeds by hour around each station | `tsh.p4_speed` | used by the planner |
| Candidate routes (out-and-back with a legal return leg, loops), coverage | `tsh.p4_routes`, `tsh.p4_data` | used by the planner |
| Route choice (integer programme) and buses by period | `tsh.p4_plan`, `tsh.p4_optimality`, `tsh.p4_fleet` | used by the report |
| Estimated riders per route (switching + new trips), used to share the buses | `tsh.p4_riders` (`tsh.p4_ridership`, `tsh.p4_induced`) | used by the planner; reports in `results/p4/{ridership,induced}/` |
| Timetable, charging and battery, bus by bus | `tsh.p4_schedule` | used by the report |
| Deliverables | `tsh.p4_report` | `results/p4/feeder_routes.geojson`, `feeder_timetable.csv`, `feeder_departures.csv`, `feeder_charging.csv`, `feeder_charging_events.csv`, `feeder_bus_day.csv`, `feeder_station_chargers.csv`, `feeder_constraint_check.csv`, `feeder_summary.json` |
| Comparison with simpler methods | `tsh.p4_compare` | `results/p4/compare.csv` |
| Checks: optimality, satellite road widths, ridership, sensitivity | `tsh.p4_optimality`, `tsh.p4_width_check`, `tsh.p4_ridership`, `tsh.p4_sensitivity` | `results/p4/{optimality,width_check,ridership,sensitivity}/` |
| Map | `tsh.p4_demo` | `docs/p4/index.html` + `data.json` |

Run (with `PYTHONPATH=src`): `python -m tsh.p4_pwd` (downloads the public PWD register), `python -m tsh.p4_roads`,
`python -m tsh.p4_stations`, `python -m tsh.p4_report`, `python -m tsh.p4_compare`, `python -m tsh.p4_demo`. To plan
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
included). Around each station (3.5 km) the speed by hour is

  *v_s(h)* = Σ link length / Σ link time (weekday, hour *h*).

Median over the busiest stations: **17.2 km/h at 8:00, 14.1 at 12:00, 11.1 at 18:00** — the evening trip takes about
50% longer than the morning one, as the brief anticipates. Cycle time = (outbound + return length) / *v_s(h)* + 5 min
layover at each end (one layover for loops).

## 5. Candidate routes and route choice

From the eligible road node nearest the station (≤ 300 m) we build two kinds of route on a **directed** graph of
eligible roads, so that every route is legal on one-way streets (40% of eligible road edges are one-way, mostly the
two carriageways of divided arterials):

- **out-and-back**, 1.5–7 km each way, to targets where many people live far from existing bus stops; the return leg
  is searched separately and may use the opposite carriageway or a parallel road, with its own stops;
- **loops** station → *a* → *b* → station, 3–7 km in total, in a legal direction.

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
  (≈10 km at 120 kW). If any bus would run out, one bus is taken out of service in the period with the least demand
  per bus (headway still ≤ 20 min) so it can charge, and the day is simulated again.
- **Chargers.** Every charge is given a charger and a time. A station end may have at most **4 chargers** (four
  120 kW chargers fit one 500 kVA transformer and about 60 m of bus bay); a station over the cap shares its chargers
  among its routes and is re-simulated (`docs/p4_operations.md`).

Outputs: every departure of every bus (`feeder_departures.csv`), **when and where each bus charges**
(`feeder_charging_events.csv`), each bus's day with its lowest charge (`feeder_bus_day.csv`), chargers per station
end and period (`feeder_station_chargers.csv`).

## 8. Results

From 96 candidate stations, the plan serves **53 stations with 91 routes** (87 out-and-back, 4 loops; median length
5.8 km, every leg ≤ 7 km) using **500 buses** at the evening peak and **7,833 departures** per weekday.

| | |
|---|---|
| People newly within 400 m of a stop (today > 400 m from any bus stop, inside Delhi NCT) | **731,121** — 12.5% of the 5.86 million such people in Delhi |
| People within 400 m of a feeder stop (incl. already served) | 7.70 million |
| Average wait (half the headway) | **3.69 min** weighted by estimated riders; 5.82 min weighted by the population-based demand; 6.21 min weighted by newly served people (section 9.6) |
| Estimated riders per weekday (existing + new trips, middle) | 18,433, 36.9 per bus; the fullest bus at the peak carries 30% of its 63 places |
| Median headway: 6–8 / 8–11 / 11–16 / 16–20 / 20–22 | 15.2 / 12.9 / 14.5 / 14.2 / 15.3 min |
| Every route ≤ 7 km, only eligible roads, legal on one-way streets, not a copy of an existing bus line (≤ 70%, both directions together), ≤ 20-min headway all day, traffic-aware | **yes** (`feeder_constraint_check.csv`) |
| Every bus within its 100 km range all day, depot runs included | **yes** (500 of 500); the lowest charge any bus reaches is 26.6 km |
| Chargers at station ends | 118, at most 4 at any station end |

Stations without a feeder (43), with the reason given for each: 21 did not fit in the fleet (few new people per bus),
18 have eligible roads that do not allow a legal 1.5 km out-and-back, 3 have no eligible road within 300 m, and 1 has
no candidate that both reaches new people and avoids tracing an existing bus line.

### Why this method — comparison with simpler methods

Same 500 buses, same constraints (`python -m tsh.p4_compare`, `results/p4/compare.csv`):

| Method | Newly served | vs ours | Avg wait ② (riders) | Avg wait ① (population-based demand) |
|---|---|---|---|---|
| **Ours** (integer programme over all candidates; buses shared by estimated riders) | **731,121** | — | **3.69 min** | 5.82 min |
| Same routes, buses shared by population-based demand (previous version) | 731,121 | 0% | 5.05 min | 4.89 min |
| Same routes, same number of buses on every route | 731,121 | 0% | 5.99 min | 6.27 min |
| Previous route choice (3 per station, then ratio-greedy) | 666,135 | −8.9% | 3.35 min | 5.96 min |
| Radial routes (6 directions, farthest node, population ignored) | 421,440 | **−42%** | 3.28 min | 5.87 min |
| Stations fixed in advance: top 62 by demand | 649,802 | −11% | 3.44 min | 5.66 min |
| Stations fixed in advance: top 62 by gap | 639,298 | −13% | 3.51 min | 5.73 min |
| No loop routes | 728,741 | −0.3% | 3.67 min | 5.74 min |
| *Not allowed:* ignoring one-way streets, the charger cap and depot runs | *942,706* | *+29%* | *3.64 min* | *5.93 min* |
| *Not allowed:* previous copy rule (UP and DOWN of a line counted separately) | *763,791* | *+4.5%* | *3.69 min* | *5.94 min* |

Each wait is weighted by that variant's own riders or demand, so waits compare cleanly only between rows with the
same routes (the first three).

The last two rows show what the rules cost: routes that ran against one-way streets (42% of route length in that
variant) reached 29% more people, but they are not drivable; counting a bus line's two directions separately would
reach 4.5% more people, but 16 of its 95 routes would trace one existing line for more than 70% of their length.

- **Route choice** matters most: aiming routes at people without a bus reaches about 1.7 times as many people as radial
  routes, and solving the choice exactly reaches 10% more than our earlier greedy with the same buses.
- **The square-root rule** with estimated riders cuts the riders' average wait by 38% compared with sharing buses
  equally (3.69 vs 5.99 min) and by 27% compared with sharing them by population-based demand (5.05 min), with the
  same routes; weighted by population-based demand, it is 7% better than equal sharing and 19% worse than the
  population-based sharing (section 9.6).
- **Letting the network pick stations** beats a fixed list: choosing among all 96 candidates reaches 12.5% more people
  than the top 62 by demand. Our station score (gap) is no better than demand alone when the list is fixed in
  advance — the network-level choice is what helps, and we report that plainly.
- Loops add little once routes must be legal on one-way streets (only a few legal loops remain).

## 9. How we checked the plan

### 9.1 Is the route choice optimal?
See section 5 and `docs/p4_optimality.md`: the integer programme is solved to proven optimality; the earlier
two-stage greedy reaches 91.9% of that optimum on the current candidates (1,817 candidates at 96 stations, 300 buses
for the base service; 83.4% on the larger candidate set of an earlier plan), and the network-stage greedy alone 99.0%
(`results/p4/optimality/`). In the full plan, the integer programme reaches 9.8% more people than the two-stage greedy
with the same buses (731,121 vs 666,135, `results/p4/compare.csv`).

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

- **Conservative estimate: about 8,500 riders per weekday** (8,510; 4,779–14,828 depending on the bus share), 17 per bus.
  Only the home end of metro trips by people who have no bus stop today is counted — not the work/college end, not
  people already near a bus stop (76,531 per day if they also used the feeders), and not trips the new service
  creates (those are estimated in section 9.6).
- **Share of station demand near a feeder stop:** for the 53 stations with feeders, 56% of their home-end metro demand
  lives within 400 m of a feeder stop (48% over all 96 candidates); weighted by the share who do not walk to the
  metro, 22%.
- Loads are low: counting these riders only, the fullest bus carries 9% of a 63-person 12 m bus (30% with the new
  trips of section 9.6). Buses above the 20-minute floor are therefore shared by estimated riders (sections 6 and
  9.6): low-ridership routes run at the floor and the rest goes where riders are. Reallocating buses to more routes
  is a policy choice we quantify in section 9.4.

### 9.4 What if our assumptions are wrong?
The mentors asked that assumptions be reasonable and treated as variables. Every assumption is a parameter; we
reran the whole plan with one changed at a time (`python -m tsh.p4_sensitivity`, `results/p4/sensitivity/`):

Waits: ② weighted by estimated riders, ① weighted by population-based demand (section 9.6).

| Change (baseline) | Newly served | Avg wait ② / ① | Riders per day (mid) | Lowest charge left | Chargers | All constraints met |
|---|---|---|---|---|---|---|
| Baseline | 731,121 | 3.69 / 5.82 min | 18,433 | 26.6 km | 118 | yes |
| Feeder share α 10% / 25% (15%) | same, same routes and buses | 3.69 / 5.82 | 18,433 | 26.6 | 118 | yes |
| Bus range 80 / 120 / 160 km (100) | same, same routes and buses | 3.69 / 5.82 | 18,433 | 6.6 / 46.6 / 86.6 km | 118 | yes |
| Charger 60 / 150 kW (120) | same / same | 3.98 / 6.01; 3.69 / 5.82 | 17,896 / 18,433 | **−48.4** / 64.1 km | 151 / 101 | **no** / yes |
| Walking distance 300 / 500 m (400) | 1,026,824 / 523,457 | 3.33 / 6.45; 3.76 / 6.30 | 10,780 / 25,208* | 26.6 / 26.6 | 119 / 117 | yes |
| Max copy of one bus line, both directions, 50% / 90% (70%) | −13.9% / +4.3% | 3.34 / 6.08; 3.75 / 5.89 | 15,055 / 19,331 | 29.7 / 26.6 | 116 / 117 | yes |
| Fleet 400 / 600 (500) | −7.1% / +5.2% | 3.76 / 6.10; 3.61 / 5.80 | 16,881 / 19,329 | 26.6 / 26.6 | 95 / 138 | yes |
| Fleet share for the 20-min minimum service 80% / 100% (60%) | +7.7% / +12.6% | 4.84 / 6.99; 8.36 / 8.30 | 17,792 / 13,564 | 26.6 / 26.6 | 145 / 169 | yes |

\* Riders change with the walking radius around stops, but who counts as "already served" stays at 400 m in the
rider model, so this row's rider numbers are indicative only.

- **α does not change the plan** — same routes, same buses: buses are shared by estimated riders, and α no longer
  enters (it only set the population-based demand of the previous version).
- **Range is not binding:** the same timetable works from 80 to 160 km of range; only the margin changes. **Charger
  power is:** with 100 km of range, 60 kW chargers cannot put back enough during 5-minute layovers and some buses
  would run out even after service is cut, so the plan needs 120 kW (or more) chargers at the station ends.
- **Walking distance moves the headline most**, because it also changes who counts as "already served" (inside Delhi,
  9.0 million people have no bus stop within 300 m, 3.9 million within 500 m); the share reached is 11.3% / 12.5% /
  13.3% at 300 / 400 / 500 m.
- **Coverage against frequency:** spending the whole fleet on the 20-minute minimum service (more routes) reaches
  12.6% more people but more than doubles the riders' average wait (3.69 → 8.36 min) and carries fewer riders
  (13,564 vs 18,433 a day); at 80%, +7.7% people and a 31% longer riders' wait. We keep 60% as the balance; the slider
  is a single parameter.
- **The copy limit is the strongest of the route rules:** at 50% of one bus line (both directions) the plan reaches
  13.9% fewer people; at 90%, 4.3% more.

### 9.5 Do the routes just copy existing bus routes?
The brief asks us to avoid routes that merely trace existing ones. We measured all 91 routes on the plan's road
network, with existing bus roads = road edges within 20 m of a GTFS shape (`python -m tsh.p4_overlap`,
`results/p4/overlap/`, `docs/p4_overlap.md`). The plan's rule counts a GTFS line's UP and DOWN route_ids as one line
and allows at most 70% of a route's length on that line: every route meets it (mean 49%, max 69.8%). Against a single
route_id the maximum is 58.7%. **28.2% of the 851.6 feeder route-km run on roads with no bus today.** Overlap with
*any* bus is high (median 72.1%) because roads wide enough for a 12 m bus usually carry a bus already, so it cannot be
a constraint: capping it at 50% and rebuilding the plan leaves 38 routes on 374 buses and 152,326 people newly served
(−79%); at 30%, 2 routes and 18,219. Only 6.3% of feeder stops are more than 400 m from an existing stop — the new
coverage comes from 400 m circles reaching past today's ones, not from new corridors.

| Share of each route's length (91 routes) | Mean | Median | IQR | Max | Cap 50%: routes removed / newly served lost (no rebuild) |
|---|---|---|---|---|---|
| On roads with any existing bus | 71.1% | 72.1% | 63.8–81.4% | 93.1% | 86 / −91.6% |
| Shared with the most similar bus line, UP and DOWN together (plan rule ≤ 70%) | 49.4% | 47.8% | 39.9–61.5% | 69.8% | 43 / −38.2% |
| Shared with the most similar single GTFS route_id | 34.9% | 35.5% | 29.5–39.3% | 58.7% | 6 / −6.3% |

The rule was tightened on 5 Dec: counting UP and DOWN separately, as before, 16 of 95 routes traced one line for more
than 70% of their length (max 93.1%). The comparison (`python -m tsh.p4_overlap copy_merged`,
`results/p4/overlap/variant_copy_merged.json`, also `copy_per_direction` in `results/p4/compare.csv`):

| | Current rule (UP + DOWN as one line) | Previous rule (UP, DOWN separate) |
|---|---|---|
| Newly served | 731,121 | 763,791 (+4.5%) |
| Routes / stations / peak buses | 91 / 53 / 500 | 95 / 57 / 500 |
| Avg wait (riders / population-based demand) | 3.69 / 5.82 min | 3.68 / 5.94 min |
| Mean share on roads with any bus | 71.1% | 72.7% |
| Max share on one line, UP + DOWN (routes > 70%) | 69.8% (0) | 93.1% (16) |

<!-- p4-induced:tech -->
### 9.6 Riders the feeders create (induced demand), and buses shared by riders
The estimate above counts only today's metro users. Feeders also shorten the trip to the station for the 731,121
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
Induced riders depend on the headway, so we iterate buses → riders → buses (at most 3 times): round 1: 192 buses changed; round 2: 10 buses changed; round 3: 0 buses changed.
Of the 500 buses, **305 are the floor** needed to run every route every 20 minutes all day and
195 follow demand; 48 of the 49 routes with fewer than 50 riders a day run at
the floor.

| | Low | Mid | High |
|---|---|---|---|
| Induced riders per weekday | 3,107 | **9,910** | 21,205 |
| Total with the conservative 8,510 | 11,617 | **18,420** | 29,715 |
| Riders per bus / per bus-km | 23.2 / 0.143 | **36.8 / 0.227** | 59.4 / 0.367 |
| Weights walk / wait / bus ride, boarding penalty, λ | 1.5 / 2.5 / 1.4, 10 min, 1,238 m | 1.75 / 2.0 / 1.2, 5 min, 696 m | 2.0 / 1.5 / 1.0, 2 min, 431 m |

| Buses shared by (same routes) | Population, α = 15% (previous) | **Estimated riders (plan)** |
|---|---|---|
| Floor / demand-led buses | 306 / 194 | 305 / 195 |
| Routes with < 50 riders/day: routes, buses, at the floor | 48, 233, 15 | **49, 157, 48** |
| Average wait ① weighted by population-based demand (previous definition) | 4.89 min | 5.82 min |
| Average wait ② weighted by estimated riders | 5.05 min | **3.69 min** |
| Average wait ③ weighted by newly served people, all day | 5.66 min | 6.21 min |
| Riders per weekday (existing + induced, mid) / per bus | 16,332 / 32.7 | **18,433 / 36.9** |
| Fullest bus at the peak (share of 63 places) | 0.301 | 0.301 |
| Lowest charge left (incl. depot runs) / chargers | 30.9 km / 122 | 26.6 km / 118 |

Waits ① and ③ weight by people and so favour the population-based sharing; ② weights by riders and favours the
rider-based sharing (the square-root rule minimises the wait weighted by the demand it is given), so we show all
three. The decay is fitted across stations, so central stations (residents close by, many non-resident users) may
still make it look steeper than it is; the range shows this.
<!-- /p4-induced:tech -->

### 9.7 Coverage vs ridership (Jarrett Walker's trade-off)
We added one constraint to the production route-selection ILP — "estimated riders of the chosen routes ≥ ε" — and
maximised people newly served for 10 values of ε between the two ends (ε-constraint method; same 1,817 candidates,
300-bus base budget, ≤ 3 routes per station; every point solved to ≤ 0.05% gap). A candidate's riders are fixed before
selection: riders per day if it alone ran the minimum service (existing transfers + induced, mid; same formulas as
`tsh.p4_riders`). Where routes overlap, the plan splits a cell's people equally (`cover_weights`); the ILP instead
assigns each group of identically covered cells to one chosen route, which counts coverage exactly as the production
ILP but overstates riders by 2.5–7.1% on these points, so the curve's vertical axis is recounted with the plan's
splitting (`python -m tsh.p4_tradeoff`, `results/p4/tradeoff/`, `docs/p4_tradeoff.md`, figure
`docs/img/p4_tradeoff.png`). Four points were then planned in full (500 buses, rider-based sharing, battery, chargers).

| | Plan (production) | Max coverage | Middle (ε4) | Knee (ε7) | Max ridership |
|---|---|---|---|---|---|
| People newly served | 731,121 | 731,121 | 729,293 | 721,013 | 580,093 |
| Riders/day at the base service, before sharing buses | 13,466 | 13,650 | 16,611 | 19,688 | 21,171 |
| Riders/day in the full plan (existing + induced, mid) | 18,433 | 18,578 | 22,546 | **26,448** | 26,997 |
| Riders per bus | 36.9 | 37.2 | 45.1 | 52.9 | 54.0 |
| Wait ① / ② / ③ (min) | 5.82 / 3.69 / 6.21 | 5.86 / 3.73 / 6.23 | 5.62 / 3.72 / 6.15 | 5.40 / 3.76 / 6.09 | 4.93 / 4.09 / 5.61 |
| Routes / stations | 91 / 53 | 91 / 54 | 91 / 57 | 92 / 54 | 93 / 55 |
| Floor / rider-led buses | 305 / 195 | 305 / 195 | 305 / 195 | 302 / 198 | 303 / 197 |
| Lowest charge / chargers | 26.6 km / 118 | 26.6 km / 118 | 26.6 km / 118 | 26.6 km / 119 | 34.4 km / 117 |

**Where our plan sits:** at the coverage end of the curve for route choice, and — in Walker's terms — spending 61% of
the fleet (305 buses, the 20-minute floor on every route) on coverage and 39% (195 buses shared by riders) on
ridership. The curve is very steep near that end: giving up 1.4% of coverage (10,108 people, the knee) raises riders
per day by 43% (18,433 → 26,448); going on to maximum ridership adds only 2% more riders and loses another 140,920
people. Rider-weighted waits barely move (3.7–4.1 min) because buses are re-shared by riders at every point. We kept
the production plan at the coverage end (the brief asks to extend coverage); the knee is a policy option.

### 9.8 E-bus stress test (timetable fixed, conditions worse)
Same routes, buses per band, depot runs and 4-charger cap; only energy use and trip times are made worse, and every
bus is re-simulated (`python -m tsh.p4_stress`, `results/p4/stress/`). Energy use e kWh/km keeps the 100 kWh battery
and 120 kW chargers, so range becomes 100/e km; a slow day multiplies the driving part of each trip by 1.2.

| kWh/km | Trip time | Range | All buses in range | Buses (routes) short | Lowest charge left | Chargers | Longest headway |
|---|---|---|---|---|---|---|---|
| 1.0 (plan) | ×1.0 | 100 km | yes | 0 | 26.6 kWh | 118 | 20.0 min |
| 1.0 | ×1.2 | 100 km | yes | 0 | 38.5 kWh | 113 | 23.3 min |
| 1.1 | ×1.0 | 90.9 km | yes | 0 | 4.2 kWh | 130 | 20.0 min |
| 1.1 | ×1.2 | 90.9 km | yes | 0 | 20.3 kWh | 126 | 23.3 min |
| 1.2 | ×1.0 | 83.3 km | **no** | **18 (9)** | −18.1 kWh | 133 | 20.0 min |
| 1.2 | ×1.2 | 83.3 km | yes | 0 | 2.2 kWh | 130 | 23.3 min |
| 1.3 | ×1.0 | 76.9 km | **no** | **66 (21)** | −40.4 kWh | 135 | 20.0 min |
| 1.3 | ×1.2 | 76.9 km | **no** | **27 (11)** | −16.0 kWh | 132 | 23.3 min |

The fixed timetable keeps every bus in range up to **1.11 kWh/km** (1.21 on a slow day, which drives fewer km but
stretches headways to 23.3 min). Resting buses in quiet bands, as the planner does, does not rescue 1.2 kWh/km: the routes
that fall short already run at the 20-minute floor. References: ICCT measured **0.85 kWh/km** for 49 e-buses in Indore
(median 148 km/day; checked on the ICCT page, Oct 2026). NREL's Surat report (NREL/TP-5400-73600, 2019) gives
0.56–0.93 kWh/km for 25→40 °C depending on mass — we could not open the PDF from our environment and took these
values from a search excerpt, which also quotes about 1.08 for a 14 t bus at 35 °C. Our 1.0 kWh/km is therefore above
the measured Indian averages, but not a worst case for a full, air-conditioned 12 m bus in a Delhi summer.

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
