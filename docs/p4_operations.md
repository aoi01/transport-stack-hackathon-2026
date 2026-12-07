# Problem 4: making the feeder plan operationally realistic

> **Note (2026-12-05):** this note describes the change on the previous plan. The final plan (stricter road rules, integer-programme route choice — since 2026-12-06 the most riders within 0.25% of the best coverage —, the copy rule on whole bus lines, and buses shared by estimated riders on top of these fixes) is in the technical note, section 8: 58 stations, 91 routes, 0% wrong-way, 118 chargers (at most 4 per station end), lowest charge 26.6 km of a 100 km range with depot runs.
> **Note (2026-12-05):** this note describes the change on the previous plan. The final plan (stricter road rules, integer-programme route choice, the copy rule on whole bus lines, and buses shared by estimated riders on top of these fixes) is in the technical note, section 8. Since 2026-12-06 trip times use each route's own roads' GPS speeds by hour and direction, with recovery time for the 85th-percentile weekday (`docs/p4_route_speed.md`): 55 stations, 90 routes, 0% wrong-way, 120 chargers (at most 4 per station end), lowest charge 27.5 km of a 100 km range with depot runs.
> **Numbers updated on 2026-12-08 to the plan after the integration, in the version where one-way streets are usable
> with a 6 m carriageway** (this branch; not yet confirmed by the mentors — if it is not confirmed, feat/p4-final, which
> keeps 12 m for one-way streets, is the production plan). Candidates a80 + b + c + d, route-level trip times,
> two-stage integer programme, one-way 6 m road network; technical note, section 8: 54 stations, 91 routes, 0% wrong-way
> (91 of 91 routes respect one-way streets — the 6 m rule changes which one-way streets are eligible, not the direction
> rule), 116 chargers (at most 4 per station end; 5 stations were over the cap before capping), lowest charge 27.5 km
> of a 100 km range with depot runs, 7,387 departures per weekday. (One-way 12 m, feat/p4-final: 55 stations,
> 89 routes, 115 chargers, 27.5 km, 7,323 departures.) The tables below describe the change on the earlier plan and
> are kept as a record.

This note covers three checks on the feeder plan: one-way streets, how many chargers each station end needs, and the depot runs at the start and end of the day. It also covers the new per-bus charging schedule. For each check we measured the plan first and then fixed it where the problem was real. The code is in `src/tsh/p4_data.py`, `p4_routes.py`, `p4_schedule.py` and `p4_plan.py`. The outputs are in `results/p4/`.

## Headline numbers

The "previous plan" is the plan before this change. It is still produced as the `ignore_operations` variant in `results/p4/compare.csv`. The table shows it as committed and as recomputed with the current code.

| | Previous plan (as committed) | Previous plan (recomputed) | One-way only | One-way + depot runs | **Final plan (all three)** |
|---|---|---|---|---|---|
| Route km driven against a one-way street | 39.5 % | 39.4 % | 0 % | 0 % | **0 %** |
| Routes that respect one-way streets | 0 / 81 | 0 / 81 | 82 / 82 | 82 / 82 | **82 / 82** |
| Stations with routes / routes | 52 / 81 | 52 / 81 | 50 / 82 | 50 / 82 | **50 / 82** |
| People newly within 400 m of a bus stop | 990,284 | 990,188 | 916,538 | 916,538 | **916,538 (8.5 % of the 10.8 M without one)** |
| People within 400 m of a feeder stop | 6.55 M | 6.56 M | 7.37 M | 7.37 M | **7.37 M** |
| Mean wait, demand-weighted (min) | 4.54 | 4.50 | 4.41 | 4.41 | **4.41** |
| Station-end chargers, total | 128 | 123 | 114 | 118 | **116** |
| Most chargers at one station end | 6 | 5 | 5 | 5 | **4 (cap)** |
| Lowest battery left of any bus (km of 160) | 90.0 | 90.0 | 95.8 | 91.7 | **91.7** (includes the depot runs) |
| Buses within range all day | 500 / 500 | 500 / 500 | 500 / 500 | 500 / 500 | **500 / 500** |

Source: `data/processed_v2/p4/operations/steps.json` (local only, not committed) and `results/p4/compare.csv`.

Why the two "previous plan" columns differ:
- The recomputed routes are identical. The coverage figures differ by about 100 people because the road graph now also carries the bus routes on the reverse direction of each road.
- Charger totals dropped from 128 to 123 because of a scheduling refinement (see section 2). An idle bus now only plugs in when it is at least 10 km below full. Its charging is also given to a specific charger at a specific time, instead of being counted as average charger use.

All constraint columns in `results/p4/feeder_constraint_check.csv` are True for all 82 routes, including the three new ones:
- `respects_oneway`
- `station_chargers_within_cap`
- `within_range_including_depot_runs`

## (a) One-way streets

**What we measured.** Routes were built on an undirected graph of eligible roads. We matched every route of the previous plan back to OSM drive-network edges and checked each step against the direction of travel:
- **Out-and-back routes:** both the outbound and the return leg must be legal.
- **Loops:** the better of the two directions was counted.

**Result:**
- 39.5 % of all route-km ran against a one-way street.
- All 81 routes had some wrong-way running, and 79 had more than 10 %.

**Why it was so bad.** About 40 % of the eligible road edges in Delhi are one-way in OSM (`oneway=yes`). Almost all of them are the two carriageways of divided arterials, which OSM maps as two separate one-way ways. Our "wide road" rule mostly selects exactly these arterials.

We checked the graphml: an edge has a reverse edge if and only if `oneway=False`, with 101 exceptions where two opposite one-way ways share nodes. So the directed edges in `roads.parquet` are the legal directions.

**What changed:**
- `p4_data.road_digraph()` builds a **directed** graph.
  - It contains every eligible edge, plus the reverse of an eligible edge when OSM has that reverse edge.
  - Road width belongs to the road, not to one direction. Only the evidence for "wide" is directional: bus GPS traces and bus routes are recorded per direction. So if either direction of a two-way road is eligible, both directions may be used. This keeps the same set of roads as before.
- **Out-and-back routes** (`p4_routes.candidate_round_trips`):
  - Outbound is the shortest legal path from the station to the target.
  - Return is computed separately, as the shortest legal path from the target back to the station. On a divided road this is the opposite carriageway.
  - Both legs must be at most 7 km. The "route length" reported is the longer leg. The cycle distance is the outbound plus the return leg.
  - The return leg gets its own stops. A return stop within 50 m of an outbound stop counts as the same stop pair, across the road.
- **Loops** (`candidate_loops`) try both directions round. A loop is kept only if the direction it runs in is legal.
- The previous undirected behaviour is still available as `Strategy(oneway=False)`, and `p4_data.road_graph()` still returns the undirected graph.

**Effect:**
- Wrong-way running is 0 %. We confirmed this independently by re-matching the new route geometries to OSM.
- All 80 out-and-back routes now use a different road on at least part of the return leg.
- Newly served people fell by 7.4 %, from 990 k to 917 k:
  - More stations have no legal route. The number of candidate stations whose wide roads cannot take a bus at least 1.5 km out and back within 7 km each way rose from 10 to 19.
  - Some targets are only reachable by a longer legal detour.
  - The 500-bus budget then goes to other stations, so the number of stations with routes only drops from 52 to 50.
- People within 400 m of a feeder stop rose by 12 %, because each direction now has its own stops.
- Mean wait fell slightly, from 4.50 to 4.41 min, because the fleet allocation changed.

## (b) Chargers per station end

**What we measured.** The previous plan sized chargers route by route. Each route had a charger count: the most chargers it needed in any time period, counting buses charging during layovers and idle buses topping up. The plan then summed these over all routes, which gave 128.

**Result:**
- Summed per station end, the most was 6 chargers, at Badarpur Border (3 routes, 23 buses).
- Most stations needed 1 to 4.

**What changed:**
1. **Chargers per station are now counted per time period.** The station-end count is the most, over the five time periods, of the sum across that station's routes. This is never more than the sum of each route's own peak (`p4_plan.station_chargers`), because routes do not all peak in the same time period. The result is written to `results/p4/feeder_station_chargers.csv`, broken down by time period.
2. **There is a configurable cap: `MAX_CHARGERS_PER_STATION = 4`** (`Strategy.charger_cap`). Why 4:
   - Four 120 kW chargers draw 480 kW, which fits on one 500 kVA distribution transformer.
   - Four 12 m buses need about 60 m of kerb or bus-bay space beside a metro station.
   - That is a realistic size for a station-side bay without land acquisition.
   - Each station has at most 3 feeder routes, so every route keeps at least one charger.
3. **When a station exceeds the cap:**
   - The cap is split among its routes (`charger_allowance`). Each route starts at its own need, and the route with the largest allowance loses one charger at a time until the total fits.
   - Each route is then re-simulated with its allowance (`schedule_route(max_chargers=…)`):
     - Layover charging shares the allowed chargers, so each layover gets fewer minutes on the charger.
     - Idle buses use the remaining charger minutes, lowest battery first.
   - If a bus would then run out of range, service is reduced in the time period with the least demand per bus, down to the 20-minute headway floor. This is the same rule the range check already uses.
4. **Scheduling refinement.** An idle bus plugs in only when it is at least `IDLE_TOPUP_KM = 10` km below full, which is 5 minutes of charging. Each idle charge is also given to a specific charger and time. Before, a bus that was 2 km down would occupy a charger for a whole time period in the count.

**Effect in the final plan:**
- Before the cap, 2 station ends were above 4 chargers: Munirka (5) and Tughlakabad Station (5). After the cap, both have 4 (`capped = True`).
- No service reduction was needed. With fewer minutes per layover charge, every bus still stays within range: the lowest battery left at these two stations is 98.9 km. The network mean wait is the same as without the cap, 4.41 min.
- Total chargers: 116, compared with 118 uncapped and 128 in the previous plan.

| Chargers per station end, final plan | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| Stations | 12 | 19 | 10 | 9 |

## (c) Depot runs

**What we measured.** The battery check started every bus full at 06:00 at the station end and ignored its trips to and from the depot.

**What changed:**
- Each station end gets a depot deadhead: 2 × 1.3 × the straight-line distance to the nearest bus depot, in km per bus per day. That is one run in the morning and one at night.
- **Where the depots come from.** We took the GTFS stops whose name contains "Depot", which gives 96 distinct DTC and cluster depots across Delhi. We excluded metro or DMRC train depots, "Ordinance" and "Supply" depots, and "Depot Crossing" stops.
- **Why 1.3.** It is a typical road-network detour factor for urban trips.
- **How the battery check uses it** (`schedule_route(depot_km=…)`):
  - Each bus leaves the depot full and reaches the station with `160 − depot/2` km left.
  - After its last trip it must still have at least `depot/2` km to get back to the depot.
  - The minimum battery left is checked across the whole day, including both runs.
  - The daily km per bus includes the deadhead.
- The value can be set to one number for every station with `DEPOT_KM_PER_DAY`, or switched off with `Strategy(depot=False)`.

**Result:**
- Depot deadhead per bus per day: median 4.8 km, 75th percentile 7.0 km, maximum 24.9 km (Arjan Garh).
- **Every one of the 500 buses stays within range** with the depot runs included. The lowest battery left on any bus during the day is 91.7 km of the 160 km usable range, compared with 95.8 km without depot runs.
- Starting slightly below full adds a few idle top-ups: 4 more chargers before the cap.

## Per-bus charging schedule ("when and where each bus charges")

The simulation now records every charging event (`RoutePlan.charge_events`) and a per-bus daily battery check. Both are written by `tsh.p4_report`:

- **`results/p4/feeder_charging_events.csv`** has one row per charge: route, bus, station end, start and end time (HH:MM), minutes, km of range added, battery km before and after, and kind.
  - `layover` is the 5-minute charge at the station end at the end of each round trip, using the last minutes of the cycle.
  - `idle` is a top-up while the bus is resting in a lower-service time period.
  - The final plan has 7,171 layover charges and 141 idle charges.
- **`results/p4/feeder_bus_day.csv`** has one row per bus: trips, km driven including the depot runs, depot km, number of charges, minimum battery left during the day (including the run back to the depot), battery left on arriving at the depot at night, and whether the bus stays within range.
  - All 500 buses do. The per-bus minimum ranges from 91.7 to 153.8 km.
- `results/p4/feeder_charging.csv` keeps its previous columns and adds `depot_km_per_bus_day` and `charger_allowance` (empty when the station is not capped).

## Assumptions

| Assumption | Value | Why |
|---|---|---|
| Legal direction of travel | an edge u→v exists in the OSM drive graph | OSMnx keeps only drivable directions. Checked against `oneway` in the graphml. |
| Width eligibility of a two-way road | eligible if either direction is eligible | Width is a property of the road. Only the evidence (bus GPS, bus routes) is directional. |
| Route length (≤ 7 km) for out-and-back | the longer of the outbound and return legs | Both legs must meet the brief's limit. |
| Stop dedup between directions | 50 m | Covers stops facing each other across a divided road. |
| Chargers per station end | at most 4 × 120 kW | One 500 kVA transformer and about 60 m of bay. Each route keeps at least 1. |
| Idle top-up threshold | 10 km below full (5 min) | Avoids holding a charger for a few km. |
| Depot deadhead | 2 × 1.3 × distance to nearest GTFS "Depot" stop | Nearest real depot with a 1.3 road detour factor. Median 4.8 km per day, max 24.9. |
| Battery, chargers, layover | 160 km usable, 1 kWh/km, 120 kW, 5 min layover charge | Unchanged from `docs/p4_technical_note.md`. |

## Limits and open points

- **Depot distance.** We used the straight-line distance times 1.3, not a routed distance. We also did not check depot capacity, or whether the nearest depot runs electric buses.
- **Splitting chargers at capped stations.** Chargers are split among routes as a fixed number per route for the whole day, which is conservative. Sharing chargers between routes time period by time period could do better. This only matters at the 2 capped stations, and service was not reduced there.
- **Stations with no route.** One-way streets leave 9 more candidate stations without a legal route of at least 1.5 km. Allowing a short U-turn or loop near the station could recover some of them. We did not try this.
- **Trade-off between variants.** The comparison now shows `no_loops` very slightly ahead of `ours` on newly served people, by 0.4 %. With one-way streets enforced, only 2 legal loops survive, so loops no longer add much.
