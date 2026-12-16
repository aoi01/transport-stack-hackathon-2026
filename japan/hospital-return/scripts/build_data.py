import json, math, collections, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = json.load(open(os.path.join(ROOT, 'data/raw/transit_mie_raw.json')))
M = json.load(open(os.path.join(ROOT, 'data/raw/mhlw_mie.json')))
H = M['hospitals']; P = M['pharmacies']
stops = T['stops']; prof = T['profiles']; labels = T['labels']

def dist(a, b, c, d):
    r = math.pi / 180
    x = (d - b) * r * math.cos((a + c) / 2 * r); y = (c - a) * r
    return math.sqrt(x * x + y * y) * 6371000

# places: same stop name within 400 m -> one place
byname = collections.defaultdict(list)
for i, s in enumerate(stops):
    byname[s[0]].append(i)
places = []; s2p = [None] * len(stops)
for name, idxs in byname.items():
    cl = []
    for i in idxs:
        s = stops[i]
        for c in cl:
            if dist(s[1], s[2], c['lat'], c['lon']) <= 400:
                c['m'].append(i); break
        else:
            cl.append({'lat': s[1], 'lon': s[2], 'm': [i]})
    for c in cl:
        la = sum(stops[i][1] for i in c['m']) / len(c['m'])
        lo = sum(stops[i][2] for i in c['m']) / len(c['m'])
        pi = len(places); places.append([name, round(la, 5), round(lo, 5)])
        for i in c['m']: s2p[i] = pi

hosp = []
for k, h in enumerate(H):
    o = T['hosp'].get(str(k), {'near': {}, 'trips': []})
    near = sorted([[int(si), d] for si, d in o['near'].items()], key=lambda x: x[1])
    # drop boardings that end 1-2 stops later within 1 km of the hospital: trips finishing at a nearby terminal
    def keep(t):
        pr = prof[t[2]]
        if labels[t[3]][4] == '2' or len(pr) >= 6: return True
        last = stops[pr[-2]]
        return dist(h['lat'], h['lon'], last[1], last[2]) >= 1000
    trips = sorted([t for t in o['trips'] if keep(t)], key=lambda t: t[1])
    hosp.append({'id': h['id'], 'n': h['name'], 's': h['short'], 'c': h['city'], 'a': h['addr'],
                 'la': h['lat'], 'lo': h['lon'], 'u': h['url'], 'b': h['beds'], 'r1': h['r1'], 's1': h['s1'],
                 'pm': h['pm'], 'sat': h['sat'], 'nd': h['nd'], 'near': near, 't': trips})

feeds = [[f[0], f[1], f[2], f[3], f[4], f[7]] for f in T['feeds']]
pharm = [[p['n'], p['a'], p['lat'], p['lon'], p['wk'], p['sa'], p['su']] for p in P]
stops_out = [[s[0], s[1], s[2], s[3], s2p[i]] for i, s in enumerate(stops)]

def dump(name, arr):
    with open(os.path.join(ROOT, 'web/data', name), 'w') as f:
        f.write('[\n' + ',\n'.join(json.dumps(x, ensure_ascii=False, separators=(',', ':')) for x in arr) + '\n]\n')

dump('hospitals.json', hosp)
dump('stops.json', stops_out)
dump('places.json', places)
dump('profiles.json', prof)
dump('labels.json', labels)
dump('pharmacies.json', pharm)
dump('feeds.json', feeds)
print('places', len(places), 'stops', len(stops), 'hosp', len(hosp), 'with trips', sum(1 for h in hosp if h['t']))
