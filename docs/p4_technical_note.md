# Problem 4 — Feeder bus routes for metro stations: technical note

Team **Promon** (Doshisha University) · Transport Stack Hackathon 2026, Phase 2

## 1. What we built

For a list of metro stations, the pipeline proposes feeder routes on roads wide enough for a bus, shares a fleet of
**500 electric buses** across them, sets how often each route runs at different times of day, plans midday
charging so that every bus stays within its range, and reports how many people each route and the network reach.
Every step is a script, and the station list is an input, so the plan can be rerun for any set of stations.

| Step | Module | Output |
|---|---|---|
| Which roads a bus may use (wider than 6 m per side) | `tsh.p4_roads` | `data/processed_v2/p4/roads.parquet`, `results/p4/roads_summary.json` |
| Station demand and existing bus supply | `tsh.p4_stations` | `data/processed_v2/p4/station_table.parquet` |
| Traffic-aware speeds by hour around each station | `tsh.p4_speed` | used by the planner |
| Candidate routes (out-and-back and loops), coverage | `tsh.p4_routes` | used by the planner |
| Route and network choice, buses by period | `tsh.p4_plan`, `tsh.p4_fleet` | used by the report |
| Timetable and battery, bus by bus | `tsh.p4_schedule` | used by the report |
| Deliverables | `tsh.p4_report` | `results/p4/feeder_routes.geojson`, `feeder_timetable.csv`, `feeder_departures.csv`, `feeder_charging.csv`, `feeder_constraint_check.csv`, `feeder_summary.json` |
| Comparison with simpler methods | `tsh.p4_compare` | `results/p4/compare.csv` |
| Map | `tsh.p4_demo` | `docs/p4/index.html` + `data.json` |

Run: `python -m tsh.p4_pwd` (downloads the public PWD register), `python -m tsh.p4_roads`, `python -m tsh.p4_stations`, `python -m tsh.p4_report`, `python -m tsh.p4_compare`,
`python -m tsh.p4_demo` (with `PYTHONPATH=src`). To plan for a different set of stations, pass their
names: `python -m tsh.p4_report "Mayur Vihar-I" "Dwarka Sector - 14"` (any Delhi NCT station with at least 20,000
weekday entries + exits).

## 2. Roads wider than 6 m per side

There is no public road-width layer for Delhi. In OpenStreetMap, `width` is tagged on 0.5% of road length and `lanes`
on about 10%. We therefore decide each road segment from the strongest evidence available, in this order:

1. **Measured** — Papli AI road widths (Delhi Transport Stack, "Delhi Road: Static Data"; ~77,000 usable points).
   A segment with at least 3 points within 15 m is eligible if the median width is at least 19.7 ft (6 m).
2. **Existing bus route** — a segment that today's DTC / cluster buses use (GTFS `shapes`) is eligible: 12 m buses
   already run on it.
3. **Bus GPS** — a segment where at least 3 different buses were seen running (October 2026 GPS, points within 12 m)
   is eligible, even if it is missing from GTFS.
4. **Delhi PWD road register** — PWD manages roads with a right of way of 60 ft or more. A segment matched to a PWD road
   (within 20 m, direction within 30°) with 4+ lanes, or a 24 m+ right of way, is eligible. PWD is used only to say
   "wide": on satellite images (Esri, 30 cm), 6 of 10 arterials that PWD lists as narrow were in fact wide, so a narrow
   PWD value is left to the next rule (`docs/p4_road_width_check_ja.md`).
5. **OpenStreetMap class** — otherwise, trunk / primary / secondary roads (and their links) or roads tagged with
   4+ lanes are eligible; everything else is not.

Data issue we found and fixed: in the Papli file the `lat` / `long` columns are misaligned with the rows. Coordinates
embedded in `image_url` are the right ones — neighbouring points have width correlation 0.98 with them versus 0.42
with `lat` / `long`. Widths saturate near 25 ft (7.6 m), so we read them as the width of the carriageway driven.

Result (Delhi NCT, 33,302 directed km): **6,639 km eligible** — 3,245 km seen in bus GPS only, 2,875 km existing
bus routes, 303 km measured wide, 99 km PWD, 121 km major OSM roads (3,766 km without bus GPS and PWD). Where
measurements exist, the OSM-class rule alone agrees with them only **63%** of the time and calls 13% of
measured-narrow segments wide — which is why measurements and bus evidence take priority.

Checked against the measurements (hiding each measured segment's own measurement, 404 km): the rules find 91% of the
wide road (83% before bus GPS and PWD) at 77% precision (78% before). In central Delhi, where the measurements are, 75%
of road is wide anyway, so the rules add only a little over that base rate there; their value is in the rest of the
city, where no measurement exists. We treat road width as the largest uncertainty in the plan.

## 3. Which stations

For each DMRC station *s* inside Delhi NCT:

- demand *D_s* = weekday entries + exits per day (DMRC hourly footfall, Sep 2024 – Feb 2025, holidays removed);
- existing supply *B_s* = scheduled bus departures per weekday at bus stops within 500 m (bus GTFS);
- gap *g_s* = *D_s* / (1 + *B_s*) — metro riders per existing bus departure.

Every station with *D_s* ≥ 20,000 is a candidate (no service to quiet stations; **96 stations**). Stations outside
Delhi NCT are excluded because the bus GTFS and road network cover only Delhi; there they would look like
"0 departures" for lack of data. Which candidates finally get feeders is decided at the network level (section 5):
a station without a wide road nearby, or whose routes would reach few new people per bus, drops out on its own, and
the reason is reported for each.

## 4. Traffic-aware trip times

From October 2026 bus GPS (Phase 1), we have the median running time of every stop-to-stop link by hour (dwell time
included). Around each station (3.5 km) the speed by hour is

  *v_s(h)* = Σ link length / Σ link time (weekday, hour *h*).

Median over the 62 stations with the largest gap: **17.2 km/h at 8:00, 14.1 at 12:00, 11.1 at 18:00** — the evening trip takes about 50%
longer than the morning one, as the brief anticipates. One-way trip time = length / *v_s(h)* + 5 min layover; a cycle
is two trips.

## 5. Candidate routes and route choice

From the eligible road node nearest the station (≤ 300 m) we build two kinds of route, on eligible roads only:

- **out-and-back**, 1.5–7 km one way, to targets where many people live far from existing bus stops;
- **loops** station → *a* → *b* → station, 3–7 km in total, through two such targets.

Stops every 400 m; a person is reached if they live within 400 m of a stop (WorldPop 2025, 100 m cells). People
already within 400 m of an existing bus stop do not count as newly reached. A candidate that shares 70% or more of its
length with any single existing bus route is dropped ("avoid routes that only copy an existing bus service"); sharing a
wide arterial with many routes is fine, since most eligible road length already carries some bus.

**At each station** we keep up to three routes, greedily by newly reached population. **Across the network** we then
add routes greedily by *newly reached people per bus needed for a 20-minute service*, counting each person once across
all stations, until the minimum service uses 60% of the fleet (the rest raises frequency where demand is high).
Maximising coverage is monotone submodular, so the greedy choice reaches at least (1 − 1/e) ≈ 63% of the optimum
(Nemhauser, Wolsey & Fisher, 1978); with a budget, ratio-greedy is the standard approximation (Khuller, Moss & Naor,
1999). Counting people once across stations matters: counted per station, two neighbouring stations' routes reach the
same people twice and the network picks overlapping routes.

## 6. Sharing 500 buses: the square-root rule

Let route *r* have *d_r* riders per hour and cycle time *C_r*. With *f_r* buses per hour, the average wait is half
the headway, so total waiting time per hour is

  *W* = Σ_r *d_r* / (2 *f_r*), subject to Σ_r *f_r* *C_r* = *N* (buses in service).

Setting the Lagrangian derivative to zero gives *d_r* / (2 *f_r*²) = λ *C_r*, so

  *f_r* = √(*d_r* / (2λ *C_r*)),  buses *N_r* = *f_r* *C_r* ∝ √(*d_r* *C_r*).

A route with four times the riders gets twice the frequency, not four times — the efficiency principle the jury asked
for (no high-frequency service at quiet stations). Headways are kept between 5 and 20 minutes; routes hitting a bound
are fixed there and the rest re-solved. The fleet is sized at the slowest hour (18:00).

**Through the day** we use the same λ, so in period *b* a route runs *N_rb* = *N_r* √(*d_rb C_rb* / (*d_r C_r*)) buses
(at least enough for a 20-minute headway, at most *N_r*). Quiet periods get fewer buses, and the buses left over charge.

Route demand: *d_r(h)* = α × (entries + exits at *s*, hour *h*) × (people newly reached by *r* / people within
3.5 km of *s*), with feeder share α = 15% (assumption; demand is taken as fixed, as agreed at the AMA). α scales all
routes alike, so it does not change which routes are chosen or how buses are shared.

## 7. Timetable and charging, bus by bus

Assumptions (the brief asks us to assume): 160 km usable range per charge (air-conditioning, 20% reserve kept),
1 kWh/km, 120 kW chargers at the station end, overnight depot charging to full; service 6:00–22:00.

For every route we simulate each bus through the day. At the start of each period the buses with the most charge
run, evenly spaced (headway = cycle / buses); the others rest at the station end and charge. A running bus charges
during its 5-minute layover at the station end each cycle (≈10 km at 120 kW). If any bus would run out, we take one
bus out of service in the period with the least demand per bus (as long as the headway stays ≤ 20 min) so it can
charge, and simulate again. Chargers at a station end = buses charging at layover (*N_rb* × 5 / *C_rb*) + resting
buses' charging minutes ÷ period length, maximum over the day. The output is a departure list for every route and
every bus (`feeder_departures.csv`) and the lowest charge any bus reaches (`feeder_charging.csv`).

## 8. Results

From 96 candidate stations, the plan serves **52 stations with 81 routes** (75 out-and-back, 6 loops; median
5.9 km, all ≤ 7 km) using **500 buses** at the evening peak and **7,048 departures** per weekday.

| | |
|---|---|
| People newly within 400 m of a stop (today > 400 m from any bus stop) | **990,284** — 9.2% of the 10.8 million such people in Delhi |
| People within 400 m of a feeder stop (incl. already served) | 6.6 million |
| Average wait, weighted by riders | **4.5 min** |
| Median headway: 6–8 / 8–11 / 11–16 / 16–20 / 20–22 | 15.4 / 10.8 / 13.6 / 12.4 / 14.0 min |
| Every route ≤ 7 km, only wide roads, not a copy of an existing route, ≤ 20-min headway all day, traffic-aware | **yes** (`feeder_constraint_check.csv`) |
| Every bus within its 160 km range all day | **yes**; the lowest charge any bus reaches is 90.0 km |
| Chargers at station ends | 128 |

Stations without a feeder (44), with the reason given for each: 32 did not fit in the fleet (few new people per bus),
10 have wide roads that are cut off within 1.5 km, 2 have no wide road within 300 m.

Effect of the bus-GPS roads: they are 19% of the planned route length, and only 2 of 81 routes run more than half on
them (18,000 of the newly served). Using them, the plan reaches 51% more people than with 3,766 km of road
(655,168), mainly because routes can now get into dense areas that were cut off.

### Why this method — comparison with simpler methods

Same 500 buses, same constraints (`python -m tsh.p4_compare`, `results/p4/compare.csv`):

| Method | Newly served | vs ours | Avg wait |
|---|---|---|---|
| **Ours** | **990,284** | — | **4.54 min** |
| Radial routes (6 directions, farthest node, population ignored) | 566,723 | **−43%** | 5.05 min |
| Same number of buses on every route | 990,284 | 0% | 5.37 min (**+18%**) |
| Stations fixed in advance: top 62 by demand | 928,883 | −6% | 4.59 min |
| Stations fixed in advance: top 62 by gap | 925,348 | −7% | 4.47 min |
| No loop routes | 976,154 | −1.4% | 4.91 min (+8%) |

- **Route choice** matters most: aiming routes at people without a bus reaches 75% more people than radial routes.
- **The square-root rule** cuts the average wait by 15% compared with sharing buses equally, with the same coverage.
- **Letting the network pick stations** beats any fixed list: choosing among all 96 candidates by new people per bus
  reaches 7% more people than the top 62 by demand. Our station score (gap) is about as good as demand alone when
  the list is fixed in advance — the network-level choice is what helps, and we report that plainly.
- **Loops** reach 1.4% more people and cut the wait by 8%: a loop serves people in both directions with one cycle.

## 9. Assumptions and limitations

- Road widths: measured only in central Delhi; elsewhere we rely on existing buses (GTFS and GPS), PWD and OSM class.
  A road that buses use today is taken as wide enough, which may not hold for every segment.
- People living along a road that buses use today (GPS) but with no GTFS stop count as "unserved" — some may in fact
  be served by buses missing from GTFS.
- One-way streets are ignored when building routes.
- Feeder share α = 15% is an assumption; it scales every route alike, so it does not change which routes are chosen or
  how buses are shared, only absolute rider numbers. Demand is taken as fixed (no induced demand), as agreed at the AMA.
- Electric bus figures (160 km usable range, 1 kWh/km, 120 kW chargers) are assumptions; the brief asks us to assume.
- Data periods differ: metro footfall 2024-09 to 2025-02, bus GPS 2026-10, population 2025.
- Stations outside Delhi NCT are not considered (no bus GTFS or road network there in our data).
