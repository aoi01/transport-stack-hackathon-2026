# Problem 4 — Feeder bus routes for metro stations: technical note

Team **Promon** (Doshisha University) · Transport Stack Hackathon 2026, Phase 2

> Draft. Numbers marked **TBD** are filled in from `results/p4/*.json` after the full run.

## 1. What we built

For a list of metro stations, the pipeline proposes feeder routes on roads wide enough for a bus, shares a fleet of
**500 electric buses** across them, sets how often each route runs at different times of day, plans midday
charging so that every bus stays within its range, and reports how many people each route and the network reach.
Every step is a script, and the station list is an input, so the plan can be rerun for any set of stations.

| Step | Module | Output |
|---|---|---|
| Which roads a bus may use (wider than 6 m per side) | `tsh.p4_roads` | `data/processed_v2/p4/roads.parquet`, `results/p4/roads_summary.json` |
| Which stations to serve, and why | `tsh.p4_stations` | `results/p4/stations_selected.csv` |
| Traffic-aware speeds by hour around each station | `tsh.p4_speed` | used by the planner |
| Candidate routes and route choice | `tsh.p4_routes` | used by the planner |
| Fleet, frequency, charging | `tsh.p4_fleet` | used by the planner |
| The plan | `tsh.p4_plan` | `results/p4/feeder_routes.geojson`, `feeder_timetable.csv`, `feeder_charging.csv`, `feeder_constraint_check.csv`, `feeder_summary.json` |

## 2. Roads wider than 6 m per side

There is no public road-width layer for Delhi. In OpenStreetMap, `width` is tagged on 0.5% of road length and `lanes`
on about 10%. We therefore decide each road segment from the strongest evidence available, in this order:

1. **Measured** — Papli AI road widths (Delhi Transport Stack, "Delhi Road: Static Data"; ~77,000 usable points).
   A segment with at least 3 points within 15 m is eligible if the median width is at least 19.7 ft (6 m).
2. **Existing bus route** — a segment that today's DTC / cluster buses use (GTFS `shapes`) is eligible: 12 m buses
   already run on it.
3. **OpenStreetMap class** — otherwise, trunk / primary / secondary roads (and their links) or roads tagged with
   4+ lanes are eligible; everything else is not.

Data issue we found and fixed: in the Papli file the `lat` / `long` columns are misaligned with the rows. Coordinates
embedded in `image_url` are the right ones — neighbouring points have width correlation 0.98 with them versus 0.42
with `lat` / `long`. Widths saturate near 25 ft (7.6 m), so we read them as the width of the carriageway driven.

Result (Delhi NCT, 33,302 directed km): **3,766 km eligible** — 2,875 km existing bus routes, 303 km measured wide,
590 km major OSM roads. Where measurements exist, the OSM-class rule alone agrees with them only **63%** of the time
and calls 13% of measured-narrow segments wide — which is why measurements and existing bus routes take priority.

## 3. Which stations

For each DMRC station *s* inside Delhi NCT:

- demand *D_s* = weekday entries + exits per day (DMRC hourly footfall, Sep 2024 – Feb 2025, holidays removed);
- existing supply *B_s* = scheduled bus departures per weekday at bus stops within 500 m (bus GTFS);
- gap *g_s* = *D_s* / (1 + *B_s*) — metro riders per existing bus departure.

We keep stations with *D_s* ≥ 20,000 (no high-frequency service to quiet stations) and take the highest *g_s*, as many
as the fleet supports (500 buses / ~8 per station = **62 stations**). Stations outside Delhi NCT are excluded because
the bus GTFS and road network cover only Delhi; there they would look like "0 departures" for lack of data.

## 4. Traffic-aware trip times

From October 2026 bus GPS (Phase 1), we have the median running time of every stop-to-stop link by hour (dwell time
included). Around each station (3.5 km) the speed by hour is

  *v_s(h)* = Σ link length / Σ link time (weekday, hour *h*).

Median over the 62 stations: **17.2 km/h at 8:00, 14.1 at 12:00, 11.1 at 18:00** — the evening trip takes about 50%
longer than the morning one, as the brief anticipates. One-way trip time = length / *v_s(h)* + 5 min layover; a cycle
is two trips.

## 5. Candidate routes and route choice

From the eligible road node nearest the station (≤ 300 m), we build out-and-back routes of 1.5–7 km one way to targets
where many people live far from existing bus stops (WorldPop 2025, 100 m). Stops every 400 m; a person is reached if
they live within 400 m of a stop. People already within 400 m of an existing bus stop do not count as newly reached,
and candidates that overlap existing bus routes for more than half their length are dropped.

Per station we pick up to three routes greedily by newly reached population. Maximising coverage is a monotone
submodular problem, so the greedy choice is guaranteed to reach at least (1 − 1/e) ≈ 63% of the best possible
coverage (Nemhauser, Wolsey & Fisher, 1978).

## 6. Sharing 500 buses: the square-root rule

Let route *r* have *d_r* riders per hour and cycle time *C_r*. With *f_r* buses per hour, the average wait is half
the headway, so total waiting time per hour is

  *W* = Σ_r *d_r* / (2 *f_r*), subject to Σ_r *f_r* *C_r* = *N* (buses in service).

Setting the Lagrangian derivative to zero gives *d_r* / (2 *f_r*²) = λ *C_r*, so

  *f_r* = √(*d_r* / (2λ *C_r*)),  buses *N_r* = *f_r* *C_r* ∝ √(*d_r* *C_r*).

A route with four times the riders gets twice the frequency, not four times — the efficiency principle the jury asked
for (no high-frequency service at quiet stations). Headways are kept between 5 and 20 minutes; routes hitting a bound
are fixed there and the rest re-solved. The fleet is sized at the slowest hour (18:00); in other periods the same rule
runs on that period's demand and cycle time, capped at the peak allocation, and spare buses go to charging.

Route demand: *d_r(h)* = α × (entries + exits at *s*, hour *h*) × (people newly reached by *r* / people within
3.5 km of *s*), with feeder share α = 15% (assumption; demand is taken as fixed, as agreed at the AMA).

## 7. Charging plan

Assumptions (the brief asks us to assume): 160 km usable range per charge (air-conditioning, 20% reserve kept),
1 kWh/km, a 120 kW charger at the station end of each route, overnight depot charging to full. Each bus runs back and
forth from 6:00 to 22:00. We simulate every bus's day; if its range would drop below zero, we insert the shortest
charge (5-minute steps) in the midday window 11:00–16:00, when frequency is lower, and check again. Chargers needed
at a station = buses × charging minutes / window minutes, rounded up.

## 8. Results

**TBD** — routes, buses, people reached, people newly served, constraint check, chargers (from `feeder_summary.json`).

## 9. Assumptions and limitations

- Road widths: measured only in central Delhi; elsewhere we rely on existing bus routes and OSM class.
- One-way streets are ignored when building routes.
- Feeder share α = 15% is an assumption; it scales route demand but the square-root rule depends only on ratios.
- Data periods differ: metro footfall 2024-09 to 2025-02, bus GPS 2026-10, population 2025.
- Stations outside Delhi NCT are not considered (no bus GTFS or road network there in our data).
