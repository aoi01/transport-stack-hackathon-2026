# Transport Stack Hackathon 2026 — Team Promon

Team **Promon** (Doshisha University, Miyazaki Seminar) ·
[Transport Stack Hackathon 2026](https://delhi.transportstack.in/hackathon/), Delhi.

| Phase | Problem | Jump to |
|---|---|---|
| **Phase 2 (finale)** | **Problem 4: Feeder bus routes for metro stations** (500 electric buses) | [Phase 2 — Problem 4](#phase-2--problem-4-feeder-bus-routes-for-metro-stations) |
| Phase 1 (shortlisted) | Problem 1: Real-time bus traffic model and journey planner | [Phase 1 — Problem 1](#phase-1--problem-1-journey-planner-from-observed-gps) |
| Also explored | Problem 5: metro and bus crowding by segment and hour | `src/tsh/metro*.py`, `crowding.py`, `results/p5_*` |

## Phase 2 — Problem 4: Feeder bus routes for metro stations

A feeder route network, fleet plan, per-bus timetable and charging plan for about **500 electric buses**, on roads
wider than 6 m per side, for Delhi metro stations. Rerunnable for any set of stations.

> **This version assumes one-way streets are usable with a 6 m carriageway (not yet confirmed by the mentors). If that
> is not confirmed, feat/p4-final is the production plan.**
>
> Numbers updated on 2026-12-08 to the plan after the integration (candidates a80 + b + c + d, route-level trip times,
> two-stage integer programme), on the one-way 6 m road network. The production plan of feat/p4-final (one-way streets
> held to 12 m: 741,016 people newly served, 24,868 riders a day) is the row "One-way streets held to 12 m" below.

### At a glance

| What the brief asks for | Where it is |
|---|---|
| Route paths as GeoJSON, with the stops of each route | [`results/p4/feeder_routes.geojson`](results/p4/feeder_routes.geojson) |
| Fleet plan and timetable: buses per route, how often by time of day, trip times | [`feeder_timetable.csv`](results/p4/feeder_timetable.csv) (route × period), [`feeder_departures.csv`](results/p4/feeder_departures.csv) (every departure, every bus) |
| Charging schedule, with a check that every bus stays within range | [`feeder_charging_events.csv`](results/p4/feeder_charging_events.csv) (when and where each bus charges), [`feeder_bus_day.csv`](results/p4/feeder_bus_day.csv) (each bus's day and lowest charge), [`feeder_charging.csv`](results/p4/feeder_charging.csv) (per route) |
| Coverage numbers | [`feeder_summary.json`](results/p4/feeder_summary.json) and per route in the GeoJSON |
| A check that every route meets every constraint | [`feeder_constraint_check.csv`](results/p4/feeder_constraint_check.csv) |
| Code and a short technical note; rerun for a different set of stations | [`docs/p4_technical_note.md`](docs/p4_technical_note.md); [Run](#run-problem-4) below |
| Why this method is better (with formulas) | Technical note, sections 5–6, 8 and 9 ([comparison](#compared-with-simpler-methods)) |
| Map demo | [`docs/p4/index.html`](docs/p4/index.html) — routes, stops, headways, charging, and why each station did or did not get a feeder |

### In one paragraph

We decide which road segments a 12 m bus can use from the strongest evidence available — Papli AI measured widths,
roads that buses use today (GTFS shapes, and October 2026 GPS on major roads), the Delhi PWD road register, then
OpenStreetMap class — and tighten the rules where a satellite check of our own routes found narrow roads, leaving
**4,524 km** of usable road (4,483 km, plus 41.4 km of one-way streets that this version allows with a 6 m
carriageway, judged from OSM lane counts). Around each of the 96 busiest Delhi metro stations we build out-and-back and loop routes
up to 7 km on a **directed** road graph (legal on one-way streets) that aim at people who live more than 400 m from
any bus stop today (WorldPop 2025) — shortest paths, detours through a populated via point (at most 1.6 × the
shortest path), paths weighted towards unserved people, and loops, 5,109 candidates in all — drop routes that copy an existing bus line (both directions counted together), and choose routes **across the whole
network with a two-stage integer programme**: first the most people newly served (budgeted maximum coverage,
solved to proven optimality), then, keeping at least 99.75% of that coverage, the most estimated riders. Buses are shared with
the **square-root rule** N_r ∝ √(d_r C_r) with d_r the estimated riders (metro users switching + new trips the feeders create), which minimises riders' total waiting time, also period by period through the day;
trip times use the October 2026 bus GPS speed, by hour and direction, on the roads each route actually uses, plus a
recovery buffer so the timetable holds on 85% of weekdays. Finally every bus is simulated through the day, depot runs
included, to make the timetable and to say **when and where each bus charges**, with at most 4 chargers per station.

### Results

| | |
|---|---|
| Stations served / routes | **54 stations, 91 routes** (85 out-and-back, 6 loops), median 5.8 km, every leg ≤ 7 km |
| People newly within 400 m of a feeder stop (no bus stop within 400 m today, inside Delhi) | **789,037** — 13.45% of the 5.86 million such people in Delhi (the most possible is 790,980; we give up 0.25% for 21% more riders, see below) |
| Average wait (half the headway) | **3.8 min** weighted by estimated riders; 5.7 min weighted by the population-based demand; 6.4 min weighted by newly served people |
| Riders per weekday (estimate) | **27,622** (17,639–43,765 over the range of new trips): 12,953 existing metro users switching + 14,669 new metro trips the feeders create (4,686–30,812); **55.2 per bus** (35.3–87.5), 0.356 per bus-km |
| How the 500 buses are used | shared by estimated riders (square-root rule); 310 run every route every 20 min all day (the floor), 190 follow riders; 44 of 44 routes with < 50 riders/day run at the floor; fullest bus 0.368 of capacity |
| Median headway 6–8 / 8–11 / 11–16 / 16–20 / 20–22 h | 14.2 / 13.9 / 15.3 / 15.2 / 15.5 min (every route ≤ 20 min all day) |
| Departures per weekday | 7,387 |
| Every bus within its 100 km range all day, depot runs included | **yes** — the lowest charge any bus reaches is 27.5 km; 116 chargers, at most 4 per station end |
| Every route meets every constraint (incl. one-way streets, no route shares > 70% with one existing bus line in both directions) | **yes** (all 9 checks in `feeder_constraint_check.csv`) |

#### Compared with simpler methods

Same 500 buses and constraints (`python -m tsh.p4_compare`):

| Method | Newly served | Riders per weekday | Avg wait, weighted by riders | Avg wait, weighted by population-based demand |
|---|---|---|---|---|
| **Ours** (most riders within 0.25% of the maximum coverage; buses shared by estimated riders; one-way streets at 6 m) | **789,037** | **27,622** | **3.79 min** | 5.69 min |
| Maximum coverage only | 790,980 (+0.2%) | 22,881 | 3.84 min | 5.71 min |
| One-way streets held to 12 m like two-way roads, otherwise as ours (= the production plan of feat/p4-final) | 741,016 (−6.1%) | 24,868 | 3.83 min | 5.68 min |
| Previous production plan's method (fewer candidates, station-average trip times, maximum coverage only) on the same one-way 6 m roads (main itself, on 12 m roads: 731,121) | 771,353 (−2.2%) | 18,889 | 3.70 min | 5.91 min |
| Earlier candidate pool only, otherwise as ours | 760,422 (−3.6%) | 26,489 | 3.72 min | 5.69 min |
| Same routes, buses shared by population-based demand | 789,037 | 24,494 | 5.01 min | 4.97 min |
| Same routes, same number of buses on every route | 789,037 | 22,363 | 6.53 min | 6.81 min |
| Earlier route choice (3 per station, then greedy) | 718,314 (−9.0%) | 19,842 | 3.47 min | 5.95 min |
| Radial routes (population ignored) | 397,588 (−49.6%) | 7,940 | 3.27 min | 6.65 min |
| Stations fixed in advance: top 62 by demand | 714,784 (−9.4%) | 26,830 | 3.67 min | 6.05 min |
| *Previous copy rule (UP and DOWN of a bus line counted separately)* | *805,363 (+2.1%)* | *28,861* | *3.79 min* | *5.76 min* |

Riders here are the planner's own estimate (existing + induced, mid) for each method (27,622 for ours, the same total
as above, which is counted route by route in `results/p4/induced/`). All rows: `results/p4/compare.csv`.
Waits are compared within the same routes; across route choices they are weighted by different riders.

#### How we checked it

| Check | Result | Details |
|---|---|---|
| Is the route choice optimal? | Integer programme: the most people newly served, proven optimal (C* = 790,980), then the most riders within 0.25% of it (proven gap 0.01%); our earlier greedy reaches 90.8% of the coverage optimum | [`docs/p4_optimality.md`](docs/p4_optimality.md) |
| Do more candidate routes help? | Via points, population-weighted paths and more loops: 1,817 → 5,109 candidates, +3.8% people with the same rules (760,422 → 789,037) | [`docs/p4_candidates.md`](docs/p4_candidates.md) |
| Are the roads really ≥ 12 m? | Satellite check of 102 points; road rules tightened where roads were narrow. The check was made on routes from before the 2026-12-08 integration and must be redone on the final routes — first of all on the 41.4 km of one-way road that only this version allows | [`docs/p4_route_width_check.md`](docs/p4_route_width_check.md) |
| One-way streets at 6 m? | **Not confirmed by the mentors.** Asking a one-way street for half the two-way width (OSM 2+ lanes) adds 41.4 km of usable road and 6.5% more people newly served (741,016 → 789,037); those roads rest on OSM lane counts only | [`docs/p4_oneway_experiment.md`](docs/p4_oneway_experiment.md) |
| One-way streets, chargers per station, depot runs | Measured, then built into the plan | [`docs/p4_operations.md`](docs/p4_operations.md) |
| How many would ride? | Conservative estimate of metro riders using the feeders | [`docs/p4_ridership.md`](docs/p4_ridership.md) |
| New riders the feeders create? | Distance decay of metro use fitted on our data (λ = 696 m) + TAG M3.2 weights for walk, wait and ride: +14,669 per weekday (4,686–30,812). Buses are shared by these riders: rider-weighted wait 5.01 → 3.79 min (population-weighted 4.97 → 5.69 min) | [`docs/p4_induced_demand.md`](docs/p4_induced_demand.md) |
| Are the trip times realistic for each route? | Bus GPS speed on each route's own roads, by hour and direction (GPS on 65.7% of route length; the rest uses the station-area speed), plus recovery time for the 85th-percentile weekday (route median ×1.114 at 18:00) | [`docs/p4_route_speed.md`](docs/p4_route_speed.md) |
| What if the assumptions are wrong? | Plan rerun with each assumption changed | [`docs/p4_sensitivity.md`](docs/p4_sensitivity.md) |
| Coverage vs ridership? | ε-constraint on the route-choice ILP: the curve is steep near maximum coverage, so we give up 0.25% of coverage (1,943 people) for 21% more riders (22,881 → 27,622 a day against maximum coverage only); 62% of buses run the 20-min floor (coverage), 38% follow riders | [`docs/p4_tradeoff.md`](docs/p4_tradeoff.md) |
| Hotter, fuller, slower days? | Timetable fixed: every bus stays in range up to 1.09 kWh/km (plan 1.0); at 1.1 kWh/km 1 bus falls short (resting buses in quiet hours fixes it), at 1.2 kWh/km 10, but with 150 kW chargers all fit up to 1.27 kWh/km | [`docs/p4_tradeoff.md`](docs/p4_tradeoff.md) |
| Do routes just copy existing buses? | No route shares > 70% with one bus line (both directions; max 69.8%); 29.5% of feeder km on roads with no bus today | [`docs/p4_overlap.md`](docs/p4_overlap.md) |

Assumptions (100 km e-bus range, 120 kW chargers, max 4 per station, 400 m walk, 12 m roads) were
confirmed as fair by the mentors on 5 Dec; all are parameters. One-way streets at 6 m is this version's own reading
of "about 6 m per direction" and has **not** been confirmed (`Strategy.oneway_6m`; off = feat/p4-final). Limitations (road width is the largest uncertainty)
are listed in the technical note, section 10.

### Run (Problem 4)

```bash
pip install -r requirements.txt
export PYTHONPATH=src
python -m tsh.p4_pwd          # download the public Delhi PWD road register
python -m tsh.p4_roads        # roads wider than 6 m per side
python -m tsh.p4_oneway roads # one-way streets at 6 m (this version's road table) -> data/processed_v2/p4_final_oneway/
python -m tsh.p4_stations     # station demand and existing bus supply
python -m tsh.p4_link_days    # bus link times by day and hour (for the slow-day buffer) -> data/processed_v2/p4_route_speed/
python -m tsh.p4_report       # the plan and all deliverables -> results/p4/
python -m tsh.p4_report "Mayur Vihar-I" "Dwarka Sector - 14"   # same, for stations you choose
python -m tsh.p4_compare      # comparison with simpler methods
python -m tsh.p4_route_speed_compare && python -m tsh.p4_route_speed_compare routes && python -m tsh.p4_route_speed_compare summary   # trip-time methods -> results/p4/route_speed/
python -m tsh.p4_induced --ridership  # riders (existing + created), fleet floor vs demand -> results/p4/ridership, induced/; rewrites the induced numbers in the docs
python -m tsh.p4_demo         # data for the map -> docs/p4/data.json
python -m http.server -d docs 8765   # map at http://localhost:8765/p4/
```

Data needed under `data/raw/` (not committed): OSM drive network and Delhi boundary (`osm/`, downloaded by osmnx),
Papli AI road widths (`papli_road/`, Delhi Transport Stack), DMRC hourly footfall (`metro_footfall/`) and metro GTFS
(`metro_gtfs/`), bus GTFS (`gtfs_static/`), WorldPop 2025 100 m population (`worldpop/`), and the Phase 1 bus GPS
products (link speeds by hour, `data/processed_v2/`).

## Phase 1 — Problem 1: Journey planner from observed GPS

Phase 1 submission for **Problem 1: Real-time bus traffic model and journey planner**.

![Journey planner: route list and the steps of one route](docs/img/planner.jpg)

### Submission at a glance

| What the brief asks for | Where it is |
|---|---|
| Proposal | [`docs/proposal.md`](docs/proposal.md) |
| A documented API that returns journey options as JSON | `GET /journeys` — [API](#api) below; interactive docs at `/docs` when running |
| A simple map-based screen to inspect the results | `http://localhost:8000/` (screenshot above); stop-passage inspector at `/passages` |
| Short technical note: linking GPS to routes, travel time per stretch, combining live and historical data | [`docs/technical_note.md`](docs/technical_note.md), sections 2–4 |
| Validation report: estimates vs actual bus trip times **and vs Google Maps** for the same pairs and times | [Results](#results-1) below; method and details in the technical note, sections 5–7 |
| Code and instructions that let someone else run the system | [Run](#run) below; code in `app/` and `src/tsh/` |
| Short demo video | uploaded with the submission form |
| Full lab notebook, every experiment including failures (Japanese) | [`docs/phase1_prototype.md`](docs/phase1_prototype.md) |

### In one paragraph

Delhi's GTFS timetable does not describe what buses do: ride times are off by 25%, and leaving at the latest time the
timetable allows gets you there on time only 30% of the time. We rebuilt **when every bus passed every stop** from the
October 2026 GPS (96% of passages), learned ride times and waits from those passages, use live GTFS-RT positions when
you leave now, and **replay every recommended journey on past days** to give a median time and an honest
"safe arrival" (85th percentile). Everything is validated on a held-out week by replaying the recommended journey on
that week's real GPS, and compared with Google Maps on the same trips.

### Results

Held-out test week 25–31 Oct 2026, never used while building. Models trained on 1–24 Oct; every tuned value was
chosen on 18–24 Oct only. "Actual" = what happened when the recommended journey is followed on the test week's GPS.

**Against actual bus trip times and the GTFS timetable**

| | This prototype | GTFS timetable |
|---|---|---|
| Ride time, median abs. error (20,000 rides) | **9.4%** (10.5% without live data) | 25.2% |
| Wait + ride from a stop, median abs. error (3,000 cases) | **20.4%** | 36.5% |
| Door-to-door, **leaving now** (600 OD pairs, top option replayed on GPS) | **13.6%** | 25.3% |
| Door-to-door, **planning ahead** | **16.1%**; ±10 min 43.6%; picked the actually fastest 67.5% | 24.1% |
| "Safe" arrival met (target 85%) | 79.1% leaving now · 76.3% planning ahead | — |
| **Arrive by** a given time: arrived in time | **79.6%** | 29.6% (57% > 10 min late) |
| Query time | ~1–4 s | — |

**Against Google Maps** (same pairs and departure times; Google = Routes API, transit with buses only; technical
note 6.1)

| Door-to-door, median abs. error | This prototype | Google Maps | GTFS timetable |
|---|---|---|---|
| Planning ahead (378 pairs) | **15.4%** | 29.3% (median 18.5 min too optimistic) | 23.9% |
| Leaving now (357 pairs) | **13.8%** | 27.7% | — |
| Each estimate against its own route replayed on GPS (89 pairs) | **17.6%** | 32.2% | — |

The gap to Google when planning ahead is −13.9 points (95% bootstrap interval −16.8 to −9.7). Google's
API does not accept past departures, so it was asked about the same weekday and time in the week of 30 Nov 2026.

Why the remaining error is mostly waiting (short-turning, line switching, missed trips) and what did not work:
[`docs/technical_note.md`](docs/technical_note.md), section 7.

### API

`GET /journeys` returns up to 6 journey options (direct or one transfer, walking up to 800 m).

| Parameter | Meaning |
|---|---|
| `from`, `to` | `lat,lng` |
| `depart` | ISO 8601 in India time, e.g. `2026-11-17T08:30`. Default: now (live bus positions are used) |
| `arrive` | Arrive-by time instead of `depart`: returns the latest departure that made it on 85% of past days |
| `sort` | `fastest` (default), `comfort` (crowding-weighted) or `fewer_transfers` |
| `n` | number of options, 1–6 (default 3) |
| `realtime` | `false` to ignore live positions |

Example: `GET /journeys?from=28.6676,77.2285&to=28.5494,77.2510&depart=2026-11-17T08:30&n=1` (shortened):

```json
{
 "depart": "2026-11-17T08:30:00", "day_type": "weekday", "sort": "fastest",
 "options": [{
   "total_min": 82.0, "arrive": "09:52", "arrive_safe": "10:37",
   "walk_min": 5.1, "wait_min": 20.7, "ride_min": 52.0, "transfers": 1, "crowding_worst": "standing",
   "total_source": "Replayed on 21 past days of the same type (arrived on 100% of them), recalibrated so that it matched actual trip times on a calibration week",
   "legs": [
    {"mode": "walk", "to_stop": "ISBT Kashmiri Gate", "minutes": 1.5, "meters": 88},
    {"mode": "bus", "route": "214DOWN", "headsign": "New Seema Puri to Ajmeri Gate / Kamla Market",
     "board": {"stop": "ISBT Kashmiri Gate", "seq": 16}, "alight": {"stop": "Red Fort", "seq": 19}, "stops": 3,
     "board_time": "08:35", "wait_min": 3.5, "wait_source": "when buses actually passed this stop on past days",
     "ride_min": 5.1, "ride_min_p85": 6.6, "ride_min_timetable": 4.6,
     "crowding": {"level": "standing", "load": 42, "prob": {"seats": 0.57, "standing": 0.14, "crowded": 0.29}, "confidence": "high"}},
    "…"
   ]
 }]
}
```

- `arrive` is the median arrival, `arrive_safe` the 85th percentile; `wait_source` says where each wait came from
  (live bus upstream, bus about to turn back at the terminus, or past passages); `ride_min_timetable` is the GTFS
  time for comparison; `crowding` comes from e-tickets.
- Other endpoints: `GET /stops?q=nehru` (stop search), `GET /live` (status of the live feed), `GET /health`.

### Run

```bash
pip install -r requirements.txt
python -m uvicorn app.server:app --app-dir . --port 8000
# http://localhost:8000/  (planner)   http://localhost:8000/passages  (inspector)   http://localhost:8000/docs  (API)
```

The server needs the passages and models built from the raw data (not in the repository, see [Data](#data)).
Live waits need a Delhi Transport Stack GTFS-RT key in `.env` (`DTS_API_KEY=…`); without it the planner uses history.

**Rebuild from the raw data** (run from the repository root with `PYTHONPATH=src`; times on a 20-core laptop):

```bash
python scripts/gps_to_parquet.py all            # GPS SQLite -> Parquet, de-duplicated (~30 min)
python -m tsh.passages                          # stop passages, GPS point within 60 m (inspector, live link speeds)
python -m tsh.passages_v2                       # stop passages by projecting GPS onto the route and interpolating (96%)
python -m tsh.passages_term                     # terminal fill, used only for the ground truth
python -m tsh.traveltime schedule               # GTFS timetable times (baseline)
python -m tsh.traveltime train                  # travel-time tables on 1-24 Oct (for validation)
python -m tsh.traveltime all                    # travel-time tables on the whole month (for the API)
python -m tsh.seg_ml                            # LightGBM ride models (median and quantiles)
python -m tsh.crowding tickets                  # match e-ticket stop names to GTFS stops (~10 min)
python -m tsh.crowding all                      # crowding per route x segment x hour
python -m tsh.validate_journeys plancal         # calibration week 18-24 Oct, planning ahead
python -m tsh.plan_calib                        # -> quantile recalibration used by the API
python -m tsh.validate_journeys livecal         # calibration week, leaving now
python -m tsh.live_excess                       # -> distribution of live-wait misses used by the API
python -m tsh.recorder                          # optional: record GTFS-RT for live link speeds
```

**Reproduce the validation**: `python -m tsh.validate_p1` (ride and wait), `python -m tsh.validate_journeys`
(planning ahead), `python -m tsh.validate_journeys live` (leaving now), `python -m tsh.validate_journeys arrive`
(arrive by), and `python experiments/p1_google/compare.py pairs|fetch|replay|score` (Google Maps; needs
`GOOGLE_MAPS_API_KEY` in `.env`). Metrics are written to `results/*.json`.

Code map: `src/tsh/passages*.py` (stop passages), `traveltime.py`, `seg_ml.py` (ride models), `waitmodel.py`,
`realtime.py`, `live_excess.py` (waits), `planner.py` (search, replay, calibration), `validate_*.py` (evaluation),
`app/` (API and screens), `experiments/` (one folder per investigation), `results/` (metrics JSON). Code comments
are in Japanese; all user-facing text, the API and the documents above are in English.

### Data

Data comes from [Delhi Transport Stack](https://delhi.transportstack.in) and is **not** committed (see `.gitignore`).
Place downloaded files under `data/raw/`:

| Folder | Dataset | Size |
|---|---|---|
| `data/raw/bus_gps/` | Bus GPS, DTC, Oct 2026 | 16.1 GB .7z / 124 GB unpacked |
| `data/raw/gtfs_static/` | Delhi Buses: GTFS Static (DTC / DoT), feed v32 | 30 MB .zip |
| — | Delhi Buses: GTFS-RT feed (API, `x-api-key`) | ~0.6 MB per call |
| `data/raw/ticketing/` | Bus e-ticketing, Oct 2026 (used for crowding, below) | 66 MB .zip |

Details: [`docs/data.md`](docs/data.md).

### Also in this repository: crowding (Problem 2 work)

The planner also shows expected crowding per leg (seat / standing / crowded probabilities) estimated from e-tickets:
91.4% of tickets matched to both stops on the GTFS route; week-to-week error 31% at route × segment × hour, of which
20% is the noise floor of app tickets alone. Details (Japanese): `docs/phase1_prototype.md` sections 6–7, 13 and 15.

## Credits

- Open-source libraries: GeoPandas, OSMnx, NetworkX, Shapely, Rasterio, pyxlsb, DuckDB, pandas, NumPy, Polars, PyArrow, LightGBM, SciPy, RapidFuzz, FastAPI, Uvicorn,
  Matplotlib, gtfs-realtime-bindings, py7zr, Playwright (demo recording), Leaflet, Material Symbols icons; map tiles
  © OpenStreetMap contributors.
- Data: Delhi Transport Stack (DTC bus GPS, GTFS static, GTFS-RT via Open Transit Data, DMRC hourly footfall and
  metro GTFS, Papli AI road widths); WorldPop 2025 population (CC BY 4.0); OpenStreetMap (ODbL); Delhi PWD road
  register (public website).
- Comparison baseline: Google Maps Platform Routes API (only aggregate error statistics are stored in this repository).
- AI tools: code, analyses and documents were developed with **Claude Code (Anthropic)** as an AI pair-programmer and
  research assistant. All reported numbers come from running the code in this repository on the hackathon data.
- Methods we build on are cited in the technical note and the lab notebook (e.g. quantile recalibration,
  Kuleshov et al. 2018; robust routing from past days, Böhmová et al. 2013/2015; optimizer's curse, Smith & Winkler 2006; for Problem 4, greedy maximum coverage, Nemhauser, Wolsey & Fisher 1978 and Khuller, Moss &
  Naor 1999; square-root frequency rule).
