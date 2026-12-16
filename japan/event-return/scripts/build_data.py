"""Builds web/data/*.json for 終演時刻アラート (熊本県 POC) from data/raw/.

Inputs (data/raw/):
  kumamoto_gtfs.json      GTFSデータリポジトリ 熊本県の7フィード（16時以降に走る便、平日12/16・土曜12/19・日曜12/20）
                           ブラウザでGTFSデータリポジトリのAPIから取り出したもの（手順は README.md）
  mesh_rows.json          令和2年国勢調査 4次メッシュ（500m）人口総数 [lat, lon, pop]（メッシュの中心）
  mesh_muni_43_pairs.json 総務省統計局 市区町村別メッシュ・コード一覧（熊本県）: 3次メッシュ -> 市区町村
  rail_stations_n02.json  国土数値情報 鉄道 N02-24 の駅（熊本県付近）
Outputs (web/data/):
  net.json    stops, routes, patterns, time profiles, headsigns, trips (compact)
  mesh.json   熊本県内の500mメッシュ [lat, lon, pop, muni, flag]  flag 1 = GTFSにない鉄道の駅から1km以内
  venues.json 会場
  meta.json   フィード一覧（出典表示）、市区町村名
"""
import json, math, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, 'data', 'raw')
OUT = os.path.join(ROOT, 'web', 'data')
os.makedirs(OUT, exist_ok=True)

def dist(a, b, c, d):
    x = (d - b) * math.pi / 180 * math.cos((a + c) / 2 * math.pi / 180)
    y = (c - a) * math.pi / 180
    return math.hypot(x, y) * 6371000

g = json.load(open(os.path.join(RAW, 'kumamoto_gtfs.json'), encoding='utf-8'))
# routes: [feed, short, long, type] -> [name, type]
routes = [[(r[1] or r[2] or '').strip(), r[3]] for r in g['routes']]
stops = [[s[0], s[1], s[2], s[3]] for s in g['stops']]
net = {'dates': g['dates'], 'routes': routes, 'stops': stops, 'pats': g['pats'], 'profs': g['profs'],
       'heads': g['heads'], 'trips': g['trips']}
json.dump(net, open(os.path.join(OUT, 'net.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))

# 3次メッシュ code of a point (center of a 500m mesh lies strictly inside its 1km parent)
def mesh3(lat, lon):
    p = lat * 1.5; u = lon - 100
    a, b = int(p), int(u)
    c, d = int((p - a) * 8), int((u - b) * 8)
    e, f = int(((p - a) * 8 - c) * 10), int(((u - b) * 8 - d) * 10)
    return a * 1000000 + b * 10000 + c * 1000 + d * 100 + e * 10 + f

mm = json.load(open(os.path.join(RAW, 'mesh_muni_43_pairs.json'), encoding='utf-8'))
munis = [m[1] for m in mm['munis']]
m2muni = {}
for code, mi in mm['pairs']:
    m2muni.setdefault(code, mi)
rows = json.load(open(os.path.join(RAW, 'mesh_rows.json'), encoding='utf-8'))
rail = json.load(open(os.path.join(RAW, 'rail_stations_n02.json'), encoding='utf-8'))['rows']
IN_GTFS = {'熊本市', '熊本電気鉄道'}  # 市電と熊本電鉄はGTFSにある
other_rail = [(r[3], r[4], r[1], r[0]) for r in rail if r[1] not in IN_GTFS]
# grid index of other-rail stations
cell = 0.02
grid = {}
for la, lo, op, nm in other_rail:
    grid.setdefault((int(la / cell), int(lo / cell)), []).append((la, lo))
def near_other_rail(la, lo, r=1000):
    ci, cj = int(la / cell), int(lo / cell)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for a, b in grid.get((ci + di, cj + dj), []):
                if dist(la, lo, a, b) <= r:
                    return True
    return False

mesh = []
tot = 0; jr = 0
for la, lo, p in rows:
    code = mesh3(la, lo)
    if code not in m2muni:
        continue
    flag = 1 if near_other_rail(la, lo) else 0
    mesh.append([round(la, 5), round(lo, 5), p, m2muni[code], flag])
    tot += p; jr += p if flag else 0
json.dump({'munis': munis, 'rows': mesh}, open(os.path.join(OUT, 'mesh.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))

venues = [
    {'id': 'egao', 'name': 'えがお健康スタジアム', 'area': '熊本市東区（県民総合運動公園）', 'lat': 32.84272, 'lon': 130.791931, 'kind': 'スタジアム', 'clear': 40},
    {'id': 'grandmesse', 'name': 'グランメッセ熊本', 'area': '益城町', 'lat': 32.793385, 'lon': 130.791534, 'kind': '展示場', 'clear': 30},
    {'id': 'jyohall', 'name': '熊本城ホール', 'area': '熊本市中央区桜町', 'lat': 32.799633, 'lon': 130.702332, 'kind': 'ホール', 'clear': 20},
    {'id': 'kengeki', 'name': '熊本県立劇場', 'area': '熊本市中央区大江', 'lat': 32.802521, 'lon': 130.728561, 'kind': 'ホール', 'clear': 20},
    {'id': 'kentai', 'name': '熊本県立総合体育館', 'area': '熊本市西区上熊本', 'lat': 32.823929, 'lon': 130.701263, 'kind': 'アリーナ', 'clear': 25},
    {'id': 'shimin', 'name': '熊本市民会館', 'area': '熊本市中央区桜町', 'lat': 32.80246, 'lon': 130.704559, 'kind': 'ホール', 'clear': 20},
    {'id': 'fujisaki', 'name': '藤崎台県営野球場', 'area': '熊本市中央区宮内', 'lat': 32.806046, 'lon': 130.698196, 'kind': '野球場', 'clear': 30},
]
json.dump(venues, open(os.path.join(OUT, 'venues.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
meta = {'feeds': [{'org': f[0], 'name': f[1], 'license': f[2], 'id': f'{f[3]}/{f[4]}'} for f in g['feeds']],
        'other_rail_ops': sorted({r[2] for r in other_rail}),
        'pop_total': tot, 'pop_other_rail': jr}
json.dump(meta, open(os.path.join(OUT, 'meta.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('stops', len(stops), 'trips', len(g['trips']), 'mesh', len(mesh), 'pop', tot, 'near other rail', jr, sorted({r[2] for r in other_rail}))
