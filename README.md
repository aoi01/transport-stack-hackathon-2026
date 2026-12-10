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

### Demo video

| English (4 min 14 s) | 日本語 (5 min 7 s) |
|---|---|
| [![Demo video in English](docs/video/poster_en.jpg)](docs/video/demo_en.mp4) | [![日本語のデモ動画](docs/video/poster_ja.jpg)](docs/video/demo_ja.mp4) |

Finale versions, following the scripts in [`docs/p4_pitch.md`](docs/p4_pitch.md) (offline demo, synthetic voice, burnt-in
captions; built on 8 December with `python scripts/p4_video/build.py r1 r2`): [Round 1, 2 min 25 s](docs/video/finale_r1_en.mp4) ·
[Round 2, 4 min 8 s](docs/video/finale_r2_en.mp4).

On 10 December the script in `scripts/p4_video/build.py` was extended (team introduction, more scenes) and re-voiced with a
natural voice (ElevenLabs): Round 1, 2 min 55 s; Round 2, 4 min 55 s. The full script with a Japanese translation and the
purpose of each scene is in [`docs/p4_video_guide_ja.md`](docs/p4_video_guide_ja.md). The silent picture tracks and scene timings are in
[`docs/video/silent/`](docs/video/silent/); the narrated files are kept in ElevenLabs, not in this repository.

The longer videos above cover the problem, how each constraint in the brief is met, how the routes are chosen (integer programming), the result on
the map, the 10 automatic checks, the comparison with simpler methods, and who is still not reached. Click a picture
to open the video. The interactive map is [`docs/p4/index.html`](docs/p4/index.html).

> Numbers updated on 2026-12-08 (evening) to the **maximum-coverage production plan with one-way roads**: all 183
> Delhi metro stations with demand, a 30-minute service floor on every route all day, all 500 buses on that floor, no
> cap on routes per station, and one-way roads usable when their carriageway is wider than 6 m (confirmed by the
> mentors on 8 Dec). Earlier plans are kept for comparison in [`docs/p4_max_coverage.md`](docs/p4_max_coverage.md)
> and [`docs/p4_maxcov_oneway.md`](docs/p4_maxcov_oneway.md).

### At a glance

| What the brief asks for | Where it is |
|---|---|
| Route paths as GeoJSON, with the stops of each route | [`results/p4/feeder_routes.geojson`](results/p4/feeder_routes.geojson) |
| Fleet plan and timetable: buses per route, how often by time of day, trip times | [`feeder_timetable.csv`](results/p4/feeder_timetable.csv) (route × period), [`feeder_departures.csv`](results/p4/feeder_departures.csv) (every departure, every bus) |
| Charging schedule, with a check that every bus stays within range | [`feeder_charging_events.csv`](results/p4/feeder_charging_events.csv) (when and where each bus charges), [`feeder_bus_day.csv`](results/p4/feeder_bus_day.csv) (each bus's day and lowest charge), [`feeder_charging.csv`](results/p4/feeder_charging.csv) (per route) |
| Coverage numbers | [`feeder_summary.json`](results/p4/feeder_summary.json), per route in the GeoJSON, per station in [`feeder_stations.csv`](results/p4/feeder_stations.csv) |
| A check that every route meets every constraint | [`feeder_constraint_check.csv`](results/p4/feeder_constraint_check.csv) |
| Code and a short technical note; rerun for a different set of stations | [`docs/p4_technical_note.md`](docs/p4_technical_note.md); [Run](#run-problem-4) below |
| Why this method is better (with formulas) | Technical note, sections 5–6, 8 and 9 ([comparison](#compared-with-simpler-methods)) |
| Map demo | [`docs/p4/index.html`](docs/p4/index.html) — routes, stops, headways, each route's battery through the day, routes flagged by the satellite width check, 20- vs 30-minute plans, and why each station did or did not get a feeder. Runs offline (Leaflet bundled; without map tiles it draws Delhi from our own population grid) |

### In one paragraph

We decide which road segments a 12 m bus can use from the strongest evidence available — Papli AI measured widths,
roads that buses use today (GTFS shapes, and October 2026 GPS on major roads), the Delhi PWD road register, then
OpenStreetMap class — and tighten the rules where a satellite check of our own routes found narrow roads. A two-way
road needs more than 6 m per direction (12 m); a one-way road needs more than 6 m (confirmed by the mentors). That
leaves **4,524 km** of usable road. Around **every Delhi metro station with demand (183)** we build out-and-back and loop routes
up to 7 km on a **directed** road graph (legal on one-way streets) that aim at people who live more than 400 m from
any bus stop today (WorldPop 2025) — shortest paths, detours through a populated via point (at most 1.6 × the
shortest path), paths weighted towards unserved people, and loops, **8,951 candidates** in all — drop routes that copy
an existing bus line (both directions counted together), and choose routes **across the whole network with an integer
programme** (budgeted maximum coverage, solved to proven optimality): the most people newly served, where each route
costs the buses it needs to run **every 30 minutes or better all day**, then, keeping at least 99.75% of that
coverage, the most estimated riders. All 500 buses go to that floor, because the judging criterion is coverage. Trip times use the October 2026 bus GPS speed, by hour and direction, on the roads each
route actually uses, plus a recovery buffer so the timetable holds on 85% of weekdays. Finally every bus is simulated
through the day, depot runs included, to make the timetable and to say **when and where each bus charges**; at busy
stations (up to 8 routes) the routes **take turns on at most 4 chargers** and their departures are staggered.

### Results

| | |
|---|---|
| Stations served / routes | **106 of 183 stations, 205 routes** (198 out-and-back, 7 loops), median 5.72 km, every leg ≤ 7 km. Why the other 77 stations have none: [`feeder_stations.csv`](results/p4/feeder_stations.csv) (38 not worth a bus within 500, 32 no usable road 1.5 km out, 7 no usable road within 300 m) |
| People newly within 400 m of a feeder stop (no bus stop within 400 m today, inside Delhi) | **1,062,764** — **18.12%** of the 5.86 million such people in Delhi (the most possible is 1,065,426; we keep 99.75% of it for more riders) |
| Average wait (half the headway) | **11.8 min** weighted by estimated riders; 11.9 min weighted by the population-based demand; 11.7 min weighted by newly served people |
| Riders per weekday (estimate, mid) | **17,292**: 13,114 existing metro users switching + 4,178 new metro trips the feeders create; 34.6 per bus |
| How the 500 buses are used | all 500 run the 30-minute floor; 140 routes carry < 50 riders a day; fullest bus 0.81 of capacity at the peak |
| Median headway 6–8 / 8–11 / 11–16 / 16–20 / 20–22 h | 21.9 / 20.7 / 23.0 / 25.4 / 23.3 min; the longest gap between two departures on any route is **30 min** (checked on the timetable itself) |
| Departures per weekday | 8,876 |
| Every bus within its 100 km range all day, depot runs included | **yes** — the lowest charge any bus reaches is 24.0 km; 206 chargers, at most 4 buses charging at once at any station end |
| Every route meets every constraint (incl. one-way streets, no route shares > 70% with one existing bus line in both directions) | **yes** (all 10 checks in `feeder_constraint_check.csv`) — road width is inferred, not measured (see below) |

#### Coverage against waiting: the plans we built

The brief says to balance reach against frequency. With the same 500 buses and the same hard constraints (one-way
roads at 6 m):

| | 20-min floor | **Production plan (30-min floor)** |
|---|---:|---:|
| Stations considered / served | 96 / 54 | 183 / 106 |
| Routes | 91 | 205 |
| **People newly served** | 789,037 (13.45%) | **1,062,764 (18.12%)** |
| Average wait, population-based demand | 5.7 min | 11.9 min |
| Riders per weekday (mid) | 27,622 | 17,292 |

The judging criterion is coverage, so the production plan takes +273,727 people (+34.7%) at the cost of about twice
the wait. One-way roads at 6 m add 48,593 people to the 30-minute plan (1,014,171 without them). Details:
[`docs/p4_maxcov_oneway.md`](docs/p4_maxcov_oneway.md), [`docs/p4_max_coverage.md`](docs/p4_max_coverage.md).

#### Compared with simpler methods

Same 183 stations, 500 buses and constraints, including one-way roads at 6 m (`python -m tsh.p4_compare`, the main
8 variants):

| Method | Stations / routes | Newly served | Riders per weekday | Every bus in range |
|---|---|---|---|---|
| **Ours** | 106 / 205 | **1,062,764** | 17,292 | yes |
| Maximum coverage only (fewer riders) | 107 / 205 | 1,065,441 (+0.3%) | 12,729 | yes |
| Previous candidates and trip times | 106 / 223 | 1,051,252 (−1.1%) | 11,355 | yes |
| Ours, but one-way roads need 12 m like two-way roads | 100 / 206 | 1,011,729 (−4.8%) | 15,381 | yes |
| Stations fixed in advance: top 62 by demand | 44 / 193 | 875,645 (−17.6%) | 17,866 | **no** |
| Stations fixed in advance: top 62 by demand per bus departure | 40 / 190 | 768,778 (−27.7%) | 10,721 | **no** |
| Radial routes (population ignored) | 100 / 172 | 624,002 (−41.3%) | 5,748 | yes |
| Same routes, buses shared equally or by population | 106 / 205 | 1,062,764 | 17,292 | yes |

Our second stage keeps 99.75% of the maximum coverage and then takes the most riders: 0.3% fewer people than maximum
coverage alone, 36% more riders. Sharing rules make no difference because every bus is on the floor. All rows:
`results/p4/compare.csv`.

#### How we checked it

The checks below were made on the **previous plan** (20-minute floor, 89 routes) unless the row says otherwise; the
methods are the same, the numbers have not yet been redone for the production plan.

| Check | Result | Details |
|---|---|---|
| Is the route choice optimal? | Production plan: coverage proven optimal (C* = 1,065,426, gap 0); the riders stage stopped at 900 s within 0.72% of its optimum. Previous plan: both stages optimal; greedy reached 91.0% of the optimum | [`docs/p4_optimality.md`](docs/p4_optimality.md) |
| Departure gaps and chargers in the timetable itself | Production plan: every route's longest gap ≤ 30 min (median 28 min); at most 4 buses charging at once at any station end | [`docs/p4_max_coverage.md`](docs/p4_max_coverage.md) |
| Do more candidate routes help? | Via points, population-weighted paths and more loops: +2.5% people with the same rules (previous plan) | [`docs/p4_candidates.md`](docs/p4_candidates.md) |
| Are the roads really ≥ 12 m? | Satellite check of 102 points on earlier routes: about 30% of route length looked under 10 m; road rules were tightened. **Production plan:** 38 judged points lie on the final routes (8 narrow); **19 of 205 routes pass a narrow point** (151,864 newly served people, 14.3%, 54 buses) and need a site check. No new random sample on the production routes yet — the largest uncertainty | [`docs/p4_route_width_check.md`](docs/p4_route_width_check.md) (section 0) |
| One-way streets, chargers per station, depot runs | Measured, then built into the plan; one-way roads at 6 m (+41.4 km of usable road) confirmed by the mentors on 8 Dec | [`docs/p4_oneway_experiment.md`](docs/p4_oneway_experiment.md), [`docs/p4_operations.md`](docs/p4_operations.md) |
| How many would ride? | Conservative estimate of metro riders using the feeders | [`docs/p4_ridership.md`](docs/p4_ridership.md) |
| New riders the feeders create? | Distance decay of metro use fitted on our data (λ = 696 m) + TAG M3.2 weights for walk, wait and ride | [`docs/p4_induced_demand.md`](docs/p4_induced_demand.md) |
| Are the trip times realistic for each route? | Bus GPS speed on each route's own roads, by hour and direction, plus recovery time for the 85th-percentile weekday | [`docs/p4_route_speed.md`](docs/p4_route_speed.md) |
| What if the assumptions are wrong? | Plan rerun with each assumption changed (previous plan) | [`docs/p4_sensitivity.md`](docs/p4_sensitivity.md) |
| Coverage vs ridership? | ε-constraint on the route-choice ILP (previous plan) | [`docs/p4_tradeoff.md`](docs/p4_tradeoff.md) |
| Who is still not covered, and why? | Production plan: of the 5.86 million people > 400 m from a bus stop, at most **21.9% (1.29 million) can be reached by 12 m buses within 7 km of a metro station, whatever the fleet**; we reach 18.1%. **54.3% have only narrow roads** and 21.3% are near usable roads not reachable ≤ 7 km from a metro | [`docs/p4_uncovered.md`](docs/p4_uncovered.md) |
| Do routes just copy existing buses? | No route shares > 70% with one bus line (both directions), checked on every production route | [`docs/p4_overlap.md`](docs/p4_overlap.md) |

Assumptions (100 km e-bus range, 120 kW chargers, max 4 per station, 400 m walk, 12 m roads) were
confirmed as fair by the mentors on 5 Dec; all are parameters. Limitations (road width is the largest uncertainty)
are listed in the technical note, section 10.

### Run (Problem 4)

```bash
pip install -r requirements.txt
export PYTHONPATH=src
python -m tsh.p4_pwd          # download the public Delhi PWD road register
python -m tsh.p4_roads        # roads wider than 6 m per side
python -m tsh.p4_stations     # station demand and existing bus supply
python -m tsh.p4_link_days    # bus link times by day and hour (for the slow-day buffer) -> data/processed_v2/p4_route_speed/
python -m tsh.p4_report       # the plan and all deliverables -> results/p4/
python -m tsh.p4_report "Mayur Vihar-I" "Dwarka Sector - 14"   # same, for stations you choose
python -m tsh.p4_report stations   # only results/p4/feeder_stations.csv, from the current results
python -m tsh.p4_compare      # comparison with simpler methods
python -m tsh.p4_route_speed_compare && python -m tsh.p4_route_speed_compare routes && python -m tsh.p4_route_speed_compare summary   # trip-time methods -> results/p4/route_speed/
python -m tsh.p4_induced --ridership  # riders (existing + created), fleet floor vs demand -> results/p4/ridership, induced/; rewrites the induced numbers in the docs
python -m tsh.p4_width_recheck   # satellite width judgements mapped onto the production routes -> results/p4/width_check/production_*
python -m tsh.p4_demo         # data for the map -> docs/p4/data.json (`python -m tsh.p4_demo patch` refreshes it from results/p4 only)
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
