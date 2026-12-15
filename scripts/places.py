#!/usr/bin/env python3
"""WayMark places: the car parks, pubs, cafes, toilets, water, shelters, camping, hostels,
information points, bus stops and stations within 15 km of a WayMark hill.

Rebuilt 15 Dec 2026 (Joe: "why has it failed and can we fix?"). The old weekly job
(scripts/places.js) asked OpenStreetMap's free Overpass servers for every map square in turn.
They are busy and turned it away, so every run hit GitHub's 6-hour limit; and since BF5 it
also looked for the hill list in index.html, where it no longer is. This builds the places the
way the November files were made, which worked: from Geofabrik's whole-country OpenStreetMap
extracts (ODbL, (c) OpenStreetMap contributors), one download per country, no servers to queue for.

  places.py one <country.osm.pbf | country.gpkg.zip> <out.json>   keep the places near hills, delete the big file
  places.py split <places dir> <a.json> ...     cut them into the half-degree squares the app reads

The squares are only replaced when the new build looks whole (see check()). If anything is
wrong the job stops with an error and the places on the site stay exactly as they were. """
import sqlite3, struct, json, math, sys, os, re, zipfile, shutil, datetime, glob
from collections import Counter

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
R = 15.0  # km from a hill

def hills():
    """every hill's position, from the app itself (index.html, or since BF5 the app file it loads)"""
    html = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    srcs = [html] + [open(os.path.join(ROOT, f), encoding='utf-8').read()
                     for f in dict.fromkeys(re.findall(r'(waymark-[A-Za-z0-9_.-]+?\.js)', html)) if os.path.exists(os.path.join(ROOT, f))]
    for s in srcs:
        i = s.find('const DATA = ')
        if i < 0: continue
        j = s.index('\n', i)
        data = json.loads(s[i + 13:j].rstrip().rstrip(';'))
        out = [(h['a'], h['o']) for h in data['hills'] if isinstance(h.get('a'), (int, float)) and isinstance(h.get('o'), (int, float))]
        if len(out) > 1000: return out
    sys.exit('Could not find the hill list in index.html or the app file it loads.')

# ---- everything from here to build() is the November build, unchanged ----
TAG = {
 'parking': {'amenity': 'parking'},
 'pub': {'amenity': 'pub'}, 'bar': {'amenity': 'bar'}, 'biergarten': {'amenity': 'biergarten'},
 'cafe': {'amenity': 'cafe'}, 'restaurant': {'amenity': 'restaurant'}, 'fast_food': {'amenity': 'fast_food'},
 'toilet': {'amenity': 'toilets'}, 'drinking_water': {'amenity': 'drinking_water'}, 'shelter': {'amenity': 'shelter'},
 'camp_site': {'tourism': 'camp_site'}, 'caravan_site': {'tourism': 'caravan_site'}, 'hostel': {'tourism': 'hostel'},
 'alpine_hut': {'tourism': 'alpine_hut'}, 'hotel': {'tourism': 'hotel'}, 'guesthouse': {'tourism': 'guest_house'},
 'tourist_info': {'tourism': 'information'},
 'bus_stop': {'highway': 'bus_stop'}, 'bus_station': {'amenity': 'bus_station'}, 'railway_station': {'railway': 'station'},
}
KIND = {'parking':'parking','pub':'pub','bar':'pub','biergarten':'pub','hotel':'pub','guesthouse':'pub','cafe':'food','restaurant':'food','fast_food':'food',
 'toilet':'toilets','drinking_water':'water','shelter':'camp','camp_site':'camp','caravan_site':'camp','hostel':'camp','alpine_hut':'camp',
 'tourist_info':'info','bus_stop':'transport','bus_station':'transport','railway_station':'transport'}
TABLES = [('gis_osm_traffic_free', 'node'), ('gis_osm_traffic_a_free', 'way'), ('gis_osm_pois_free', 'node'), ('gis_osm_pois_a_free', 'way'),
          ('gis_osm_transport_free', 'node'), ('gis_osm_transport_a_free', 'way')]

def xy(g):
    """centre of a GeoPackage geometry: a point's own x/y, else its envelope's middle"""
    flags = g[3]; le = '<' if flags & 1 else '>'; env = (flags >> 1) & 7
    if env:
        minx, maxx, miny, maxy = struct.unpack(le + '4d', g[8:40]); return (minx + maxx) / 2, (miny + maxy) / 2
    w = g[8:]; wle = '<' if w[0] == 1 else '>'
    t = struct.unpack(wle + 'I', w[1:5])[0]
    if t == 1: return struct.unpack(wle + '2d', w[5:21])
    return None

def build(path, near):
    c = sqlite3.connect(path); out = {}
    have = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    for tbl, typ in TABLES:
        if tbl not in have: sys.exit('Geofabrik changed its files: no table ' + tbl + ' in ' + os.path.basename(path))
        q = 'select osm_id, fclass, name, geom from "%s" where fclass in (%s)' % (tbl, ','.join('?' * len(TAG)))
        for oid, fc, name, g in c.execute(q, list(TAG)):
            p = xy(g)
            if not p: continue
            lo, la = p
            if not near(la, lo): continue
            # an unnamed board or bus stop is noise; car parks, toilets, water and shelters count without a name
            if fc in ('tourist_info',) and not name: continue
            t = dict(TAG[fc])
            if name: t['name'] = name
            pid = typ + str(oid)
            out[pid] = {'id': pid, 'kind': KIND[fc], 'la': round(la, 5), 'lo': round(lo, 5), 't': t}
    c.close()
    return list(out.values())
# ---- end of the November build ----

# ---- the same thing from an .osm.pbf (15 Dec: Geofabrik refuses GitHub's computers, "Could not connect
#      to server", so the job downloads from download.openstreetmap.fr instead). Each object gets the class
#      Geofabrik would give it, so the files come out the same shape and the same kinds as November. ----
def fclass(t):
    a, to, i = t.get('amenity'), t.get('tourism'), t.get('information')
    if a == 'parking' and t.get('parking') not in ('multi-storey', 'underground'): return 'parking'
    if a in ('pub', 'bar', 'biergarten', 'cafe', 'restaurant', 'fast_food', 'drinking_water', 'shelter', 'bus_station'): return a
    if a == 'toilets': return 'toilet'
    if to in ('camp_site', 'caravan_site', 'hostel', 'alpine_hut', 'hotel'): return to
    if to == 'guest_house': return 'guesthouse'
    if to == 'information' and i not in ('map', 'board', 'guidepost'): return 'tourist_info'
    if t.get('highway') == 'bus_stop' or (t.get('public_transport') == 'stop_position' and t.get('bus') == 'yes'): return 'bus_stop'
    if t.get('railway') == 'station': return 'railway_station'
    return None

PAIRS = [('amenity', v) for v in ('parking', 'pub', 'bar', 'biergarten', 'cafe', 'restaurant', 'fast_food', 'toilets', 'drinking_water', 'shelter', 'bus_station')] + \
        [('tourism', v) for v in ('camp_site', 'caravan_site', 'hostel', 'alpine_hut', 'hotel', 'guest_house', 'information')] + \
        [('highway', 'bus_stop'), ('public_transport', 'stop_position'), ('railway', 'station')]

def build_pbf(path, near):
    import osmium
    out = {}
    fp = osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY).with_locations().with_filter(osmium.filter.TagFilter(*PAIRS))
    for o in fp:
        t = {k: v for k, v in o.tags}
        fc = fclass(t)
        if not fc: continue
        if o.is_node():
            if not o.location.valid(): continue
            la, lo, typ = o.location.lat, o.location.lon, 'node'
        else:
            xs = [n.lon for n in o.nodes if n.location.valid()]; ys = [n.lat for n in o.nodes if n.location.valid()]
            if not xs: continue
            lo, la, typ = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, 'way'
        if not near(la, lo): continue
        name = t.get('name')
        if fc == 'tourist_info' and not name: continue
        tt = dict(TAG[fc])
        if name: tt['name'] = name
        pid = typ + str(o.id)
        out[pid] = {'id': pid, 'kind': KIND[fc], 'la': round(la, 5), 'lo': round(lo, 5), 't': tt}
    return list(out.values())

def nearfn(hs):
    grid = {}
    for la, lo in hs: grid.setdefault((int(la * 10), int(lo * 10)), []).append((la, lo))
    def near(la, lo):
        gi, gj = int(la * 10), int(lo * 10)
        k = math.cos(math.radians(la))
        for di in range(-2, 3):
            for dj in range(-4, 5):
                for hla, hlo in grid.get((gi + di, gj + dj), ()):
                    dx = (lo - hlo) * 111.32 * k; dy = (la - hla) * 110.57
                    if dx * dx + dy * dy <= R * R: return True
        return False
    return near

def one(zpath, outjson):
    hs = hills(); print(len(hs), 'hills')
    if zpath.endswith('.pbf'):
        places = build_pbf(zpath, nearfn(hs)); os.remove(zpath)
        json.dump(places, open(outjson, 'w'), separators=(',', ':'))
        print(os.path.basename(outjson), len(places), Counter(p['kind'] for p in places).most_common(12)); return
    work = os.path.dirname(os.path.abspath(outjson))
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n.endswith('.gpkg')]
        if len(names) != 1: sys.exit('Expected one .gpkg inside ' + zpath + ', found ' + str(names))
        z.extract(names[0], work); gp = os.path.join(work, names[0])
    os.remove(zpath)                       # the download is not needed once unpacked (disk space)
    places = build(gp, nearfn(hs))
    os.remove(gp)
    json.dump(places, open(outjson, 'w'), separators=(',', ':'))
    print(os.path.basename(outjson), len(places), Counter(p['kind'] for p in places).most_common(12))

def check(new_cells, total, old_idx):
    """the new build must look whole before it replaces anything on the site"""
    old_total = sum(v for v in (old_idx.get('cells') or {}).values() if isinstance(v, int) and v > 0)
    old_n = len(old_idx.get('cells') or {})
    probs = []
    if total < 200000: probs.append('only %d places (expected about 370,000)' % total)
    if old_total and total < old_total * 0.9: probs.append('%d places, more than 10%% fewer than the %d on the site' % (total, old_total))
    if old_n and len(new_cells) < old_n * 0.9: probs.append('%d squares, fewer than the %d on the site' % (len(new_cells), old_n))
    for k in ('parking', 'pub', 'toilets'):
        if not any(p['kind'] == k for lst in new_cells.values() for p in lst[:2000]): probs.append('no ' + k)
    return probs

def split(outdir, files):
    seen = {}
    for f in files:
        for p in json.load(open(f)): seen[p['id']] = p
    cells = {}
    for p in seen.values():
        k = '%.1f_%.1f' % (math.floor(p['la'] * 2) / 2, math.floor(p['lo'] * 2) / 2)
        cells.setdefault(k, []).append(p)
    try: old = json.load(open(os.path.join(outdir, 'index.json')))
    except Exception: old = {}
    probs = check(cells, len(seen), old)
    if probs: sys.exit('Not replacing the places on the site: ' + '; '.join(probs))
    tmp = outdir.rstrip('/') + '.new'
    shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    for k, lst in cells.items():
        json.dump({'list': lst}, open(os.path.join(tmp, k + '.json'), 'w'), separators=(',', ':'))
    json.dump({'made': datetime.date.today().isoformat(),
               'source': 'OpenStreetMap contributors (ODbL)',
               'cells': {k: len(v) for k, v in sorted(cells.items())}},
              open(os.path.join(tmp, 'index.json'), 'w'), separators=(',', ':'))
    # swap in: squares that no longer have anything near a hill go, the rest are replaced
    os.makedirs(outdir, exist_ok=True)
    for f in glob.glob(os.path.join(outdir, '*.json')): os.remove(f)
    for f in os.listdir(tmp): shutil.move(os.path.join(tmp, f), os.path.join(outdir, f))
    shutil.rmtree(tmp)
    sizes = sorted(os.path.getsize(os.path.join(outdir, k + '.json')) for k in cells)
    print(len(seen), 'places', len(cells), 'squares', 'total %.1f MB' % (sum(sizes) / 1e6), 'largest %.0f KB' % (sizes[-1] / 1e3))

if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'one': one(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 4 and sys.argv[1] == 'split': split(sys.argv[2], sys.argv[3:])
    else: sys.exit(__doc__)
