# Problem 4: do the planned routes really run on roads ≥ 12 m wide? (satellite check, 2026-12-05)

> **Note (2026-12-08):** the production plan after the integration (candidates a80 + b + c + d, route-level trip
> times, two-stage integer programme; 89 routes at 55 stations, 741,016 people newly served) uses the same road
> rules, but **this satellite check was made on routes from before the integration and has to be redone on the final
> routes**. The numbers below are about the earlier routes.

> **Note (2026-12-05, evening):** the sample and the satellite judgements (`results/p4/width_check/`) were made on the routes of an earlier plan and were not redone after the copy rule changed to whole bus lines (the plan then: 91 routes at 53 stations; the current plan since 2026-12-06: 91 routes at 58 stations, route choice that keeps 99.75% of the best coverage and maximises riders — its routes were not satellite-checked either). The road rules they led to are the ones the current plan uses.

> **Note (2026-12-05):** fixes 1–3 below were applied (technical note, section 2) and the plan was rebuilt: eligible road 6,639 → 4,483 km. Existing GTFS bus roads are still treated as eligible and remain the main risk.

## 0. The production plan (2026-12-08, 205 routes): the same judged points, mapped onto the final routes

`python -m tsh.p4_width_recheck` (needs only `results/p4/`). No new images: of the 102 points already judged, we
keep those within 12 m of a production route line and count, for every production route, the points it passes.
Outputs: `results/p4/width_check/production_recheck.csv` (points), `production_routes.csv` (routes),
`production_summary.json`.

| | |
|---|---|
| Judged points on production routes | **38** of 102 (14 wide, 7 borderline, **8 narrow**, 9 not visible) |
| Of the visible ones | 48% wide, 24% borderline, 28% narrow — about the same as on the earlier routes |
| Production routes with at least one judged point | 44 of 205 |
| **Routes that pass a point judged narrow (< 10 m)** | **19**: Samaypur Badli #2, Sultanpur #1, #3, #4, Ghitorni #1, Rithala #1, #2, #4, #5, #6, Chhattarpur #2, #4, Shahdara #3, Mansrover park #1, New Delhi #1, Rohini West #2, Shadipur #1, Jahangirpuri #1, Pul Bangash #1 |
| People newly served by those 19 routes | **151,864 (14.3%)**, with 54 of the 500 buses |

Narrow points on production routes, by the evidence that admitted the segment in the earlier road table: bus GPS 3
(p029, p062, p075), GTFS bus route 3 (p082, p087, p096), PWD register 2 (p047, p068). p087 may pass: OSM maps a twin
carriageway 16 m away, hidden by trees, and one-way roads now need only 6 m.

How to read it:

- **This is not a random sample of the production routes.** The points were drawn on an earlier plan's routes;
  161 of the 205 production routes have no judged point at all. The share of narrow length on the production routes
  is therefore not measured; the 28% above only says the earlier picture still holds where the routes overlap.
- `new_people` is each route's own share of the newly served (the 205 values add up to the total), so if the 19
  routes could not run and nothing were re-planned, coverage would fall by at most 151,864 to about 910,900. Re-planning
  with the freed 54 buses would win part of it back; that rerun needs `data/` (`python -m tsh.p4_report` after marking
  the segments at these points as ineligible).
- The road rules were tightened after the first check (fix 1–3 below), yet these points still lie on production
  routes. The evidence groups above are from the earlier road table; on the production road table (one-way at 6 m)
  the same segment may be admitted by other evidence. Checking that also needs `data/`.
- Next step: sample new points on the 205 production routes (`python -m tsh.p4_width_check sample` on the
  production plan) and judge them, and site-check the 19 routes before service.
- The map demo shows these results: a note in the side panel, and a warning in the popup of each of the 19 routes.

## Earlier routes (2026-12-05)

The problem says feeder buses may use only roads wider than 6 m on each side (a carriageway of about 12 m). There is
no width layer for Delhi, so `tsh.p4_roads` decides each road segment from the strongest evidence it has (technical
note, section 2). Road width is the biggest uncertainty in our plan. Here we check **the road segments our 81 routes
actually use**, on satellite images, with most points on the evidence we trust least.

**Short answer: not often enough.** Where the road could be seen, about half of the route length we checked is
clearly ≥ 12 m. We estimate that **about 30% of route length (136 of 447 km; 90% range 87–187 km) runs on carriageway
under 10 m**, and another ~20% is borderline (10–12 m). The problems are concentrated in identifiable groups of
segments (minor OSM roads made eligible by bus GPS or the PWD register, and "secondary" roads with no buses at all)
and in about 20 routes. One person judged the images, and each group has 4 to 21 visible points. Read the numbers as a
size estimate with wide error bars, not as a measurement.

## 1. What the routes run on

Each route line is the chain of road-network nodes the planner chose. We map each pair of consecutive nodes back to the
road segment the planner used. That is the shortest eligible segment between the two nodes, the same rule as
`tsh.p4_data.road_graph`. All 447 km match a segment, and every one is eligible (no route uses a segment the rules
reject). Out-and-back routes count both directions.

| Evidence for the segment | Route km | Share |
|---|---|---|
| `bus_route`: a GTFS bus route runs on it | 254.1 | 57% |
| `bus_gps`: ≥ 3 buses seen in October GPS (within 12 m) | 118.9 | 27% |
| `measured`: Papli width ≥ 6 m per side | 34.4 | 8% |
| `pwd`: PWD register says 4+ lanes or ROW ≥ 24 m | 20.3 | 5% |
| `osm_major`: OSM trunk / primary / secondary | 19.3 | 4% |
| `osm_lanes`: OSM lanes ≥ 4 | 0 | 0% |

Per-route breakdown: `results/p4/width_check/route_reason_km.csv`.

## 2. Method

- **Sample** (`python -m tsh.p4_width_check sample`, seed 20261205): points on the route segments, drawn at random
  with probability proportional to length within each evidence group. Points are at least 300 m apart, so no road
  (or the opposite carriageway) counts twice. Quotas lean on the weaker evidence: bus_gps 28, osm_major 18, pwd 16,
  bus_route 12 + 12 (second round, `extra`, because bus_route is 57% of route length), and measured 8 as calibration.
  Because measured-narrow segments never appear on routes, we also took **8 measured-narrow segments from off the
  routes**, to test whether we can recognise narrow roads. Total: 102 points.
- **Images** (`images`): Esri World Imagery tiles at z19 (about 0.26 m per pixel, the same source and yardstick as
  `docs/p4_road_width_check_ja.md`), cropped to about 94 m square and enlarged 2×. Three 12 m scale bars are drawn
  across the road's direction: at the point and 25 m either side, with dots marking 10 m. That comes to 589 tiles,
  fetched one at a time with a pause. Only tile coordinates were sent.
- **Judging**: each image was opened and judged as *wide* (carriageway ≥ 12 m; on a divided road, each carriageway
  well over 6 m), *borderline* (10–12 m), *narrow* (< 10 m), or *not visible* (trees, viaduct or station roof, or no
  clear road). The first 90 images were judged blind: file names are shuffled numbers, and the evidence group was
  joined only afterwards. The 12 second-round images were all known to be bus_route. Parked cars on the carriageway
  count as carriageway, and unpaved dirt counts only where it is clearly the running surface. When the OSM line sits a
  few metres off the road in the image, the parallel road under or beside it is judged.
- Points and judgements (public coordinates, OSM and PWD attributes, notes): `results/p4/width_check/width_check.csv`.
  Images are not committed. They can be rebuilt with the commands above.

## 3. Results by evidence

Counts are of points. Shares are of the points where the road could be seen.

| Evidence | Points | Not visible | Wide | Borderline | Narrow | Wide share |
|---|---|---|---|---|---|---|
| bus_gps | 28 | 7 | 7 | 5 | 9 | 33% |
| bus_route | 24 | 6 | 9 | 4 | 5 | 50% |
| osm_major | 18 | 0 | 10 | 3 | 5 | 56% |
| pwd | 16 | 1 | 1 | 7 | 7 | 7% |
| measured (on routes) | 8 | 1 | 6 | 1 | 0 | 86% |
| *measured narrow (off routes, calibration)* | 8 | 1 | 4 | 1 | 2 | — |

Split by OSM road class, the pattern is sharper than by evidence:

| Evidence / OSM class | Wide | Borderline | Narrow |
|---|---|---|---|
| bus_gps on trunk–secondary | 3 | 0 | 1 |
| bus_gps on tertiary / residential / unclassified | 4 | 5 | 8 |
| bus_route on trunk–secondary | 9 | 3 | 3 |
| bus_route on tertiary | 0 | 1 | 2 |
| pwd on tertiary / unclassified | 1 | 5 | 5 |
| osm_major (all secondary+) | 10 | 3 | 5 |

What we see:

- **Bus GPS on minor roads is the main leak.** All 6 visible `bus_gps` points on OSM `residential` roads were
  narrow (lanes of 4–8 m, dirt tracks). Two of them are clear GPS "bleed". At p013 (Guru Tegh Bahadur Nagar #2), a
  canal-side lane picks up GPS points from a bus road 15–25 m away. At p075 (Samaypur Badli #2), a dirt service track
  picks up points from the expressway beside it. The 12 m snapping distance is about the same as the GPS error, so a
  narrow lane next to a busy bus road can look as if hundreds of buses use it.
- **PWD only adds tertiary roads, and those are mostly not wide.** On routes, PWD-eligible segments are almost all
  OSM tertiary roads with a register ROW of 14–31 m and "4 lanes". Only 1 of 15 visible was clearly ≥ 12 m. PWD's
  hand-drawn lines matched by road name land on side roads, and "4 lanes" in the register often means about 7–9 m of
  asphalt. The earlier check (`docs/p4_road_width_check_ja.md`, group A) found 13 of 24 wide. The routes seem to pick
  the worst of the PWD roads: the planner is drawn to them because they open up new, unserved areas.
- **"Secondary" without buses is unreliable.** All 5 narrow `osm_major` points are OSM secondary roads with no bus
  seen in GPS: an outer corridor near Jahangirpuri / Samaypur Badli (village roads 9 m wide, PWD ROW 18 m, 2 lanes)
  and roads through the Central Ridge forest (Munirka, Durgabai Deshmukh South Campus). The trunk and secondary roads
  with buses on them were wide.
- **Existing bus routes are not proof of 12 m.** 5 of 18 visible bus_route points were narrow: three forest or
  village roads in Saket / Chhattarpur / Mehrauli, one near Jahangirpuri and one near Karol Bagh. DTC buses do run on
  roads narrower than 12 m. So `bus_route` shows that a bus fits, not that the problem's rule is met. One of them
  (p087) may be a single carriageway of a dual road whose other half is hidden by trees. If so, it passes.
- **Calibration.** On measured-wide segments, our judgement never said narrow (6 wide, 1 borderline). On the
  measured-narrow segments off the routes, we called 2 of 7 narrow and 4 of 7 wide. Those 4 are all divided arterials
  that clearly look more than 6 m per side. Two have Papli medians within about 1 ft of the 19.7 ft cut-off, and one
  has a value no 6-lane road could have. So our eye and Papli agree on wide roads, and where they disagree we are the
  more generous. If anything, the narrow counts above are an **under**-statement, not an over-call. (Papli measures
  one side of the road. We judge the whole carriageway, or each carriageway on divided roads.)

## 4. How much route length may be narrow

For each evidence group, the narrow share among visible points times that group's route length. Measured segments are
counted as 0. Ranges are 90% bootstrap intervals, resampling points within each group.

| | Route km | Narrow (< 10 m) | Narrow or borderline (< 12 m) |
|---|---|---|---|
| bus_route | 254.1 | 70.6 | 127.0 |
| bus_gps | 118.9 | 51.0 | 79.3 |
| pwd | 20.3 | 9.5 | 18.9 |
| osm_major | 19.3 | 5.4 | 8.6 |
| measured | 34.4 | 0 (assumed) | 0 (assumed) |
| **All routes** | **447** | **136 (87–187), ≈ 30%** | **234 (178–287), ≈ 52%** |

Splitting the groups by OSM class (major / minor) gives almost the same totals: 141 km and 234 km. The biggest term,
bus_route, rests on 18 visible points. Not-visible points (21 of 102) are left out. They are often under trees or
viaducts, where roads are no wider than average.

## 5. Routes with suspect segments

Narrow points (lat, lon) and the routes that use them:

| Area / cause | Points (narrow unless noted) | Routes |
|---|---|---|
| Outer corridor, secondary with no buses, PWD ROW 18 m | p014 (28.7543, 77.1567), p049 (28.7575, 77.1747), p057 (28.7578, 77.1808); p040 borderline | **Jahangirpuri #1, Samaypur Badli #1** |
| Central Ridge, secondary with no buses | p056 (28.5851, 77.1524), p077 (28.5825, 77.1600), p088 (28.5863, 77.1581); p035, p071 borderline | **Munirka #1, Durgabai Deshmukh South Campus #2** |
| Saket / Chhattarpur / Mehrauli village and forest roads | p029 (28.4823, 77.1603), p032 (28.4958, 77.1882), p034 (28.5213, 77.1906), p051 (28.5259, 77.1843), p082 (28.5007, 77.1705), p087 (28.5107, 77.1810) | Chhattarpur #1, #2; Saket #1, #2 |
| PWD tertiary roads | p003 (28.5346, 77.2906), p006 (28.6626, 77.2605), p023 (28.6904, 77.1449), p047 (28.6894, 77.2952), p068 (28.6538, 77.2165), p072 (28.6360, 77.1262), p074 (28.5232, 77.2328) | Badarpur Border #2, Akshardham #1, Netaji Subash Place #1, Dilshad Garden #1, Shahdara #1, Rajiv Chowk #1, Mayapuri #1, Malviya Nagar #2 |
| GPS bleed from a parallel bus road | p013 (28.7090, 77.2255), p075 (28.7607, 77.1468) | Guru Tegh Bahadur Nagar #2, Samaypur Badli #2 |
| Residential / unclassified roads with bus GPS | p002 (28.6235, 77.0534), p024 (28.6087, 77.0129), p062 (28.7244, 77.1023), p073 (28.6272, 76.9933) | Palam #3, Dwarka Sector-14 #3, Rithala #2, Dwarka Mor #1 |
| Other | p096 (28.6303, 77.1379) | Karol Bagh #3, Mayapuri #2, Shadipur #2 |

`results/p4/width_check/suspect_routes.csv` gives, for every route, the length on the three groups that were mostly
narrow: bus_gps on minor roads (25.9 km in total), pwd (20.3 km), and osm_major with no bus GPS (16.4 km). Together
they are 62.5 km, 14% of route length. 19 routes have at least 1 km on them, and 9 have at least 2 km. The top ones
are Samaypur Badli #1 (4.0 of 6.9 km), New Delhi #1 (3.4 of 5.9), Jahangirpuri #1 (3.2 of 6.6), Netaji Subash
Place #2, Mayur Vihar-I #2, Dwarka Sector-14 #3 and Guru Tegh Bahadur Nagar #2 (about 2.5 each). Mayur Vihar-I #2's
no-bus segments were wide on the images (a new bridge and its approaches), so that route is a false alarm.

## 6. Proposed fixes (not applied; the pipeline is unchanged)

1. **Bus GPS only on tertiary roads and above.** Do not let `bus_gps` make `residential`, `unclassified`,
   `living_street` or `service` roads eligible. Alternatively, require that no eligible major road lies within about
   25 m in parallel, which removes the GPS bleed. This drops about 26 route-km. The planner would then move those
   routes onto the parallel bus road, which is what a real bus would do anyway.
2. **Use PWD only with a stronger value.** For OSM tertiary and unclassified roads, require ROW ≥ 30 m and 6 lanes,
   or drop PWD as the only evidence. On routes this affects at most 20 km. Network-wide it reverses part of the
   +293 km that PWD added on 2026-12-03, so that earlier visual check should be re-weighted by what the planner
   actually picks.
3. **OSM secondary needs some bus or lane evidence.** Treat `osm_major` segments with no bus GPS and no lanes tag as
   ineligible, or as eligible only inside the urban core. This affects 16 route-km, mostly Jahangirpuri #1,
   Samaypur Badli #1, Munirka #1 and Durgabai Deshmukh South Campus #2.
4. **Reroute or drop the clearly problematic routes**: Jahangirpuri #1 and Samaypur Badli #1 (same outer corridor),
   and Munirka #1 and Durgabai Deshmukh South Campus #2 (Ridge forest roads). Rerun `tsh.p4_plan` after fixes 1–3
   and check these routes again.
5. **Say plainly that `bus_route` means "a bus fits"**, not "≥ 12 m". More than a quarter (5 of 18) of the visible bus_route
   points were narrower than 10 m, all on roads DTC buses already use. Unless the 12 m rule is to be applied more strictly
   than current practice, keep bus_route, but report it as the main remaining risk.

## 7. Caveats

- One judge, 102 points, and small groups (4–21 visible each). The intervals in section 4 cover sampling error only,
  not judging error.
- Carriageway width is estimated against a drawn 12 m bar on 30 cm imagery. Errors of 1–2 m are likely, so the
  10–12 m band is honestly uncertain. Edges are hard to see on unpaved roads, under parked vehicles, and in shadow.
- On divided roads mapped as two one-way OSM ways, a single carriageway of 7–9 m meets "6 m per side". We judged
  divided roads by each carriageway. Undivided two-way roads need 12 m in total.
- Imagery dates are unknown. Some roads may have been widened or built since (p055 was under construction).
- Calibration uses Papli, which is itself noisy near the cut-off. Our agreement with it is 8 of 14 visible points.
