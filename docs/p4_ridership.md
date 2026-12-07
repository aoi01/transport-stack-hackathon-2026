# Problem 4 — How many people will ride the feeders? (ridership estimate)

> **Note (2026-12-05):** the tables below were computed on the previous plan (81 routes). On the final plan (91 routes at 58 stations: stricter road rules, one-way streets, integer-programme route choice that keeps 99.75% of the best coverage and then maximises riders — `docs/p4_tradeoff.md`, 2026-12-06 — and the copy rule counting a bus line's UP and DOWN together) the same model gives **11,327 riders per weekday** (6,358–19,733), 22.7 per bus, and 58% of the 58 feeder stations' home-end demand within 400 m of a feeder stop. Current numbers: `results/p4/ridership/` and the technical note, section 9.3. New metro trips the feeders create (not counted here): `docs/p4_induced_demand.md`. Since 2026-12-05 the plan shares its buses by these riders plus the new trips (middle estimate), so per-route loads and flags in `results/p4/ridership/` reflect that allocation; the rider counts themselves do not depend on it.

> **Numbers updated on 2026-12-08 to the plan after the integration, in the version where one-way streets are usable
> with a 6 m carriageway** (this branch; not yet confirmed by the mentors — if it is not confirmed, feat/p4-final, which
> keeps 12 m for one-way streets, is the production plan). Candidates a80 + b + c + d, route-level trip times,
> two-stage integer programme, one-way 6 m road network; 91 routes at 54 stations;
> `results/p4/ridership/ridership_summary.json`: **12,953 riders per weekday** (7,263–22,549), 25.9 per bus,
> 0.167 per bus-km; 92,774 a day if people already near a bus stop also took the feeder; 46 routes under 50 riders a
> day; top 10 routes carry 55.6%; fullest bus 17% of capacity counting these riders only. 57% of the 54 feeder
> stations' home-end demand lives within 400 m of a feeder stop (49% over all 96 candidates; 22% weighted by those who
> do not walk to the metro). (One-way 12 m, feat/p4-final: 12,497 riders per weekday at 55 stations.) The tables
> below are from the earlier 81-route plan and are kept as a record.

Team **Promon** · Transport Stack Hackathon 2026, Phase 2 · module `tsh.p4_ridership`
(`python -m tsh.p4_ridership`, with `PYTHONPATH=src`; reads the committed plan in `results/p4/` and the cached
population and station tables, ~40 s). Outputs are in `results/p4/ridership/`.

The main plan reports **coverage**: people newly within 400 m of a feeder stop. Here we estimate **riders**: how many
metro trips a day the feeders would carry, per route and for the network, per bus and per bus-km, and how full
the buses get. This is the "demand added by the new routes". It is a report only: routes and bus numbers are the
plan's own, unchanged.

## 1. Model

As agreed at the AMA, **demand is fixed**: the new routes do not create new metro trips. A feeder rider is someone
who already uses the metro and switches the trip between home and station to the feeder. We use only DMRC
station counts, WorldPop population and two survey values.

**(1) Metro use per resident, from each station's own counts.** Let *D_s* be weekday entries + exits at station *s*
(DMRC hourly footfall). Let *P_s* be the people whose nearest station is *s* and who live within 3.5 km of it
(WorldPop 2025, 100 m cells). Each catchment is counted once, so stations do not share residents. A home-based round
trip adds an entry and an exit at the home station and two more at the station at the other end, so half of a
station's count comes from people who live near it:

  *u_s* = *h* × min(*D_s* / *P_s*, 3 × Σ*D* / Σ*P*),  *h* = 0.5

*u_s* is the home-end station uses per resident per day. A station counts many more people than live around it when
it is a destination or interchange (New Delhi, Rajiv Chowk, Chandni Chowk). For those, the rate is capped at 3× the
city mean, because most of their count is not made by residents. Over the 81 routes, *u_s* runs from 0.04 to 0.41
(median 0.16).

**(2) Who walks to the metro.** The share walking at distance *d* from the nearest station, *p_walk(d)*, is 1 up to
500 m and falls in a straight line to 0 at *d₀*. We calibrate *d₀* on our own population: averaged over everyone in
Delhi station catchments, the walk share must equal the 43.9% observed in the Delhi metro user survey [1]. The fit
gives ***d₀* = 1,246 m**. That matches the 1.2–1.4 km 85th-percentile walking distance reported for Delhi
metro users [2].

**(3) Route riders.** Let cell *c* be an inhabited 100 m cell within 400 m of a stop of route *r* with no existing bus
stop within 400 m (the plan's "newly served"). Then

  *R_r* = Σ_c pop_c × w_rc × *u_s* × (1 − *p_walk*(*d_c*)) × φ × 1[*d_cs* ≤ *d_c* + 1 km] × *S_s*

- *w_rc* = 1 / (number of feeder routes covering *c*). A person rides one route, so a cell shared by routes is split
  between them.
- *d_c* = distance from *c* to the nearest station; *d_cs* = distance to route *r*'s station. If the route's station
  is more than 1 km farther than the nearest station, the person does not use it.
- **φ = 0.20**, the share of non-walking metro users who come by bus. In the Delhi survey, 11.2% of all access trips
  are by bus and 43.9% walk [1], so φ = 0.112 / (1 − 0.439). We assume a new feeder within 400 m reaches the same
  bus share among non-walkers that buses have today, where they exist.
- *S_s* = share of the station's entries + exits that fall between 6:00 and 22:00, when the feeders run.

**(4) Through the day and on the bus.** Riders heading to the station in hour *h* are proportional to entries(h) at
*s*, and riders coming home are proportional to exits(h). The busiest segment is the one at the station end. The load
there per departure is the one-way riders in the busiest hour of the band × headway / 60. The capacity of a 12 m
low-floor e-bus of the DTC type is 63 (39 seated + 24 standing) [3].

**Efficiency flag.** `too_high` means that even in the busiest band a bus is under 30% full and the headway is below
the 20-minute ceiling, so buses could be taken off. `floor` means under 30% full but already at or near the
20-minute minimum. `too_low` means a bus is over capacity in some band. Anything else is `ok`.

**Consistency with the plan's demand.** The plan shares buses with *d_r(h)* = α × *D_s(h)* × new people /
population within 3.5 km, with α = 15% assumed. Our formula has the same structure, with α replaced by *h* × φ ≈ 0.10
from data and surveys. In addition, catchments do not overlap, the cap is applied, and people who would walk are
removed. Network totals agree within a third: **10,551 vs 7,943 riders a day (×1.33)**. Rank correlation across
routes is only 0.37, because removing walkers reorders routes. Routes whose new people live within ~1 km of a station
drop to near zero. Routes into areas far from any station rise.

## 2. Results (weekday, 81 routes, 52 stations, 500 buses)

| | |
|---|---|
| Daily feeder riders (central) | **10,551** |
| Range, φ from 0.112 (overall bus share) to 0.35 (e-rickshaw share [4]) | 5,923 – 18,362 |
| Upper bound if people already near a bus stop also took the feeder to the station | 52,622 |
| Riders per bus (peak fleet) | **21** per day |
| Riders per bus-km (71,567 bus-km a day) | **0.15** |
| One-way riders in each route's busiest hour, summed | 810 |
| Busiest bus at the station end, any route, any band | 13% of capacity (8 people) |
| Newly served people / of whom do not walk to the metro | 990,282 / 356,150 |
| Route riders: p10 / p25 / median / p75 / p90 | 0 / 5 / 47 / 174 / 339 |
| Routes with fewer than 50 riders a day | 41 of 81 (12 have none) |
| Share of riders on the top 10 routes | 54% |

Top routes (full table: `route_riders.csv`; per band: `route_band_loads.csv`):

| route | kind | km | new people | riders/day | peak hr one-way | buses | riders/bus | riders/bus-km | load/dep. | min headway |
|---|---|---|---|---|---|---|---|---|---|---|
| New Delhi #1 | loop | 5.9 | 63,704 | 1,231 | 54 | 8 | 154 | 1.14 | 4.9 | 5.0 |
| Guru Tegh Bahadur Nagar #2 | out-and-back | 5.7 | 28,760 | 969 | 68 | 13 | 75 | 0.50 | 6.1 | 5.0 |
| Shahdara #1 | out-and-back | 3.4 | 18,327 | 735 | 63 | 6 | 123 | 0.88 | 7.4 | 6.6 |
| Nawada #1 | out-and-back | 6.1 | 23,551 | 507 | 50 | 9 | 56 | 0.41 | 8.0 | 7.9 |
| Chhattarpur #1 | out-and-back | 6.6 | 21,117 | 503 | 37 | 16 | 32 | 0.25 | 3.7 | 5.1 |
| Saket #1 | out-and-back | 2.7 | 8,584 | 407 | 34 | 7 | 58 | 0.59 | 3.8 | 5.9 |
| Rajiv Chowk #1 | out-and-back | 3.3 | 3,922 | 373 | 28 | 5 | 75 | 0.68 | 5.3 | 10.0 |
| Chhattarpur #2 | loop | 5.6 | 14,997 | 356 | 26 | 7 | 51 | 0.39 | 2.6 | 5.2 |
| Durgabai Deshmukh South Campus #2 | out-and-back | 3.4 | 11,135 | 339 | 31 | 5 | 68 | 0.46 | 3.5 | 6.8 |
| Malviya Nagar #2 | out-and-back | 4.1 | 8,615 | 309 | 20 | 7 | 44 | 0.40 | 2.9 | 8.0 |

**Efficiency.** All 81 routes are flagged `too_high`: no bus is more than 13% full even in its busiest hour. On these
routes, 198 buses run above what a 20-minute service all day would need. Measured by metro-access riders alone, the
part of the fleet that the square-root rule spends on extra frequency (≈40% of the fleet beyond the 20-minute
minimum) is not needed. Those buses would do more good as new routes reaching more people. No route is
short of capacity.

## 3. Share of station demand within walking distance of a feeder stop

The brief suggests coverage as "the share of station demand … within walking distance of a feeder stop". We use the
same quantities as above. A station's home-end demand is *u_s* × its catchment residents. Because *u_s* is constant
within a catchment, the share of that demand within 400 m of a feeder stop equals the share of catchment residents
within 400 m of any feeder stop, whichever station the stop belongs to. Network figures are weighted by station
demand. Per station: `station_demand_share.csv`.

| | 52 stations with feeders | all 96 candidate stations |
|---|---|---|
| Weekday entries + exits | 2.33 million | 3.97 million |
| Home-end demand within 400 m of a feeder stop | **47.7%** | **40.9%** |
| … of which from people with no bus stop within 400 m today | **5.1%** | **5.2%** |
| … weighted by the share who do not walk to the metro | 16.3% | 14.7% |

Most demand within 400 m of a feeder stop already has a bus stop nearby. That is expected, since feeders start at the
station on the same main roads. The share the feeders add, from people with no bus stop nearby today, is about 5% of
station demand.

## 4. Takeaways

1. **Coverage is large, ridership is small.** Under fixed demand, the feeders take over about **10,000 metro trips a
   day** (6,000–18,000), about 1% of the 990,000 people they newly serve. Two thirds of those people live within
   ~1.2 km of a metro station and mostly walk, and only about one non-walker in five takes a bus.
2. **Ridership is concentrated.** Ten routes carry half the riders, and half the routes carry under 50 a day. Routes
   into areas far from any station (Guru Tegh Bahadur Nagar #2, Nawada #1, Chhattarpur #1–2, Peera Garhi #2) earn
   their buses. Routes whose new people sit inside a station's walking zone (e.g. Mayapuri #1, Netaji Subash Place #2,
   Akshardham #1) have almost no metro riders and serve local trips, if any.
3. **Frequency above 20 minutes is not justified by metro-access riders.** No bus exceeds 13% of capacity. If riders
   rather than coverage were the goal, the ~200 buses spent on extra frequency would be better spent on more routes
   into the far-from-station areas.
4. **Use the coverage figures as the headline, and riders as a lower bound.** For scale, DMRC ran 291 feeder buses
   on 42 routes carrying about 200,000 passengers a day in 2017 [5], ≈ 690 per bus. Real feeders carry far more
   than this estimate counts (see limitations).

## 5. Limitations

- **Lower bound by construction.** Only the home end of metro trips by residents with no bus stop today is counted.
  Not counted: people travelling to jobs, colleges or markets near feeder stops (the other end of the trip; we have no
  employment data), local trips that do not involve the metro, people who already have a bus stop but no direct bus
  to the station (upper bound 52,622 a day), and trips the new service itself creates (excluded by the AMA's fixed
  demand rule).
- φ assumes a new feeder reaches today's average bus share among non-walkers. Good frequency and integrated fares
  could raise it, and competition from e-rickshaws could lower it (range above).
- *h* = 0.5 ignores trips that do not start or end at home. The 3× cap for destination stations is a judgement.
  Station counts do not identify how metro use falls with distance: the correlation between station counts and
  catchment population is near zero, because footfall is driven by destinations. The rate is therefore taken as flat
  within a catchment, and people 3.5–7 km out get their station's rate.
- Distances are straight-line, not along the road. Walk shares come from a survey about ten years old [1].
- Data periods differ: footfall Sep 2024 – Feb 2025, population 2025, plan inputs Oct 2026.

## Sources

1. R. Goel, G. Tiwari, "Access–egress and other travel characteristics of metro users in Delhi and its satellite
   cities", *IATSS Research* 39(2), 164–172, 2016; data also in Tiwari & Goel, *Promoting Low Carbon Transport in
   India: Case Study of Metro Rails in Indian Cities*, UNEP DTU, 2014 (access: walk 43.9%, bus 11.2%,
   rickshaw 6.5%).
2. *Sustainability* 11(16), 4295, 2019 (Delhi metro walking access distance, 85th percentile 1.2–1.4 km; threshold
   ~1.2 km).
3. Switch Mobility EiV12, 12 m low-floor e-bus supplied to Delhi: up to 63 passengers (39 seated + 24 standing).
4. On-board survey of Delhi metro users, Feb–Mar 2021: e-rickshaw 34.75% average share of access/egress trips (study on ResearchGate;
   exact citation still to be confirmed).
5. Business Standard, 5 Sep 2017, "Delhi Metro plans better last-mile connectivity": 291 feeder buses, 42 routes,
   ~2 lakh passengers a day.
