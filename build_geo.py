"""
One-time builder for site/geo.json (run by the "Build map data" workflow).
Downloads highway shapes from OpenStreetMap (Overpass), builds a centreline
for each highway, and finds where each named cross street / interchange sits
on it. Order along each highway comes from the map, not from this file.
"""
import json, re, statistics, sys, time, urllib.parse, urllib.request

BBOX = "43.50,-79.85,44.45,-78.75"          # south,west,north,east (Mississauga to Barrie to Whitby)
MIRRORS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter"]
TYPES = r"\s+(Street|Avenue|Road|Boulevard|Drive|Parkway|Way|Lane)$"

def S(name, aliases=None, m=None, display=None):
    """A named place on a highway. m = ("street"|"hwy"|"water", pattern)."""
    kind, pat = m or ("street", name)
    disp = display or re.sub(TYPES, "", name)
    al = [a.lower() for a in (aliases or [])] + [disp.lower()]
    if aliases is None and kind == "street":
        al.append(name.lower())
    return {"name": disp, "aliases": sorted(set(al)), "kind": kind, "pat": pat}

def HW(num, aliases=None):
    return S(num, aliases or [num, "highway " + num], ("hwy", num.lower()), display=num)

DVP = S("DVP / 404", ["dvp", "don valley parkway", "404", "highway 404"], ("hwy", "dvp404"))
NETWORK = {
 "401": {"label": "401", "stops": [
   S("Winston Churchill Boulevard"), S("Mississauga Road"), S("Erin Mills Parkway"), S("Hurontario Street"),
   S("Mavis Road"), HW("403"), S("Dixie Road"), S("Cawthra Road", ["cawthra", "cothra", "cothbert", "cawthorn"]),
   HW("427"), S("Kipling Avenue"), S("Islington Avenue"), S("Martin Grove Road"), S("Weston Road"),
   S("Jane Street"), S("Keele Street"), S("Dufferin Street"), S("Bathurst Street"), S("Avenue Road"),
   S("Yonge Street"), S("Bayview Avenue"), S("Leslie Street"), S("Don Mills Road"), DVP,
   S("Victoria Park Avenue"), S("Warden Avenue"), S("Birchmount Road"), S("Kennedy Road"),
   S("McCowan Road", ["mccowan", "mccown", "mccowen"]), S("Markham Road"),
   S("Neilson Road", ["neilson", "nielsen", "nielson"]), S("Morningside Avenue"), S("Meadowvale Road"),
   S("Port Union Road"), S("Whites Road"), S("Liverpool Road"),
   S("Brock Road", ["brock road", "brock rd"], display="Brock Rd"), S("Church Street"), S("Westney Road"),
   S("Harwood Avenue"), S("Salem Road"),
   S("Brock Street", ["brock street", "brock st", "highway 12"], display="Brock St"),
   S("Thickson Road"), S("Garden Street", m=("street", "Garden( Street| St)?")),
   S("Anderson Street", m=("street", "Anderson( Street| St)?"))]},
 "gardiner": {"label": "Gardiner", "stops": [
   HW("427"), S("Kipling Avenue"), S("Islington Avenue"), S("Royal York Road"),
   S("Park Lawn Road", ["park lawn", "parklawn"]),
   S("Humber River", ["humber", "humber bridge", "humber river"], ("water", "Humber River")),
   S("Jameson Avenue", ["jameson", "jamison"]), S("Dufferin Street"), S("Spadina Avenue"),
   S("Bathurst Street"), S("Jarvis Street"), S("Cherry Street"), DVP]},
 "dvp404": {"label": "DVP / 404", "stops": [
   S("Lake Shore Boulevard", ["lake shore", "lakeshore"]), S("Bloor Street"), S("Danforth Avenue"),
   S("Eglinton Avenue"), S("Lawrence Avenue"), S("York Mills Road"), HW("401"), S("Sheppard Avenue"),
   S("Finch Avenue"), S("Steeles Avenue"), HW("407"), S("16th Avenue", ["16th", "sixteenth"]),
   S("Major Mackenzie Drive", ["major mackenzie", "mackenzie"]), S("Elgin Mills Road"),
   S("Stouffville Road"), S("Wellington Street"), S("Davis Drive"), S("Mulock Drive"), S("Green Lane")]},
 "400": {"label": "400", "stops": [
   S("Finch Avenue"), S("Steeles Avenue"), HW("407"), S("Rutherford Road"),
   S("Major Mackenzie Drive", ["major mackenzie", "mackenzie"]), S("King Road"),
   S("Innisfil Beach Road", ["innisfil beach road", "innisfil beach", "innisfil"]),
   S("Mapleview Drive"), S("Dunlop Street", ["dunlop", "dunlop street"]), S("Essa Road")]},
 "qew": {"label": "QEW", "stops": [
   S("Winston Churchill Boulevard"), S("Erin Mills Parkway"), S("Mississauga Road"), S("Hurontario Street"),
   S("Cawthra Road", ["cawthra", "cothra", "cothbert", "cawthorn"]), S("Dixie Road"), HW("427")]},
 "427": {"label": "427", "stops": [
   S("Lake Shore Boulevard", ["lake shore", "lakeshore"]), S("The Queensway", ["queensway"]),
   S("Burnhamthorpe Road", ["burnhamthorpe"]), HW("401"), S("Dundas Street"), S("Rathburn Road"),
   S("Eglinton Avenue"), S("Dixon Road"), S("Finch Avenue"), HW("407")]},
 "410": {"label": "410", "stops": [HW("401"), S("Steeles Avenue"), HW("407"), S("Bovaird Drive"), S("Queen Street")]},
 "403": {"label": "403", "stops": [HW("401"), S("Dixie Road"), S("Hurontario Street"), S("Mavis Road"),
   S("Erin Mills Parkway"), S("Mississauga Road"), S("Winston Churchill Boulevard")]},
 "407": {"label": "407", "stops": [HW("400"), HW("404", ["404", "highway 404"]), S("Yonge Street"), S("Weston Road"), S("Jane Street")]},
}
ALLOWED = {"401": {"401"}, "dvp404": {"404", "DVP"}, "qew": {"QEW"}, "427": {"427"}, "400": {"400"},
           "410": {"410"}, "403": {"403"}, "407": {"407"}}
# The "hwy" stops above use these keys; 404 on the 407 list means the DVP/404.
HWY_ALIAS = {"404": "dvp404"}

def overpass(q):
    for _ in range(3):
        for url in MIRRORS:
            try:
                req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": q}).encode(),
                                             headers={"User-Agent": "commute-checker/0.1"})
                with urllib.request.urlopen(req, timeout=290) as r:
                    return json.load(r)
            except Exception as e:
                print("overpass failed:", url, e)
        time.sleep(15)
    sys.exit("Could not reach Overpass.")

def pts(way): return [(g["lon"], g["lat"]) for g in way.get("geometry", [])]

def rdp(p, eps=0.00008):
    if len(p) < 3: return p
    (x1, y1), (x2, y2) = p[0], p[-1]
    dx, dy = x2 - x1, y2 - y1
    L = (dx * dx + dy * dy) ** .5 or 1e-12
    d, k = max(((abs(dy * (x - x1) - dx * (y - y1)) / L), i) for i, (x, y) in enumerate(p[1:-1], 1))
    if d <= eps: return [p[0], p[-1]]
    return rdp(p[:k + 1], eps)[:-1] + rdp(p[k:], eps)

def densify(p, step=0.004):
    out = [p[0]]
    for (x1, y1), (x2, y2) in zip(p, p[1:]):
        n = max(1, int(max(abs(x2 - x1), abs(y2 - y1)) / step))
        out += [(x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n) for k in range(1, n + 1)]
    return out

def tokens(t):
    return [x.strip().upper().replace("ON ", "").replace("HIGHWAY ", "") for x in re.split(r"[;/]", t.get("ref", "")) if x.strip()]

def hwy_key(t):
    toks, name = tokens(t), t.get("name", "")
    if "401" in toks: return "401"
    if "404" in toks or "DVP" in toks or "Don Valley" in name: return "dvp404"
    if "Gardiner" in name or any("GARDINER" in x for x in toks): return "gardiner"
    for k in ("QEW", "427", "400", "410", "403", "407", "409", "412"):
        if k in toks: return k.lower()
    return "other"

def pure(t, key):
    if key == "gardiner": return True
    return bool(tokens(t)) and set(tokens(t)) <= ALLOWED.get(key, set())

def seg_hit(a, b, c, d):
    def cr(o, p, q): return (p[0]-o[0])*(q[1]-o[1]) - (p[1]-o[1])*(q[0]-o[0])
    d1, d2, d3, d4 = cr(c, d, a), cr(c, d, b), cr(a, b, c), cr(a, b, d)
    if d1 * d2 <= 0 and d3 * d4 <= 0 and d3 != d4:
        t = d3 / (d3 - d4)
        return (c[0] + t * (d[0] - c[0]), c[1] + t * (d[1] - c[1]))
    return None

def centreline(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    axis = "x" if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else "y"
    bins = {}
    for x, y in points:
        a, o = (x, y) if axis == "x" else (y, x)
        bins.setdefault(round(a / 0.0015), []).append(o)
    pairs = sorted((k * 0.0015, statistics.median(v)) for k, v in bins.items() if len(v) >= 2)
    line = [(a, o) if axis == "x" else (o, a) for a, o in pairs]    # as (lon, lat)
    return axis, line

def build(mot, roads, water):
    ways = [(hwy_key(w.get("tags", {})), w) for w in mot["elements"] if w.get("geometry")]
    names = {}
    for w in roads["elements"] + water["elements"]:
        if w.get("geometry") and w.get("tags", {}).get("name"):
            names.setdefault(w["tags"]["name"], []).append(pts(w))
    hwys, streets, missing = {}, [], []
    for key, spec in NETWORK.items():
        raw = [pts(w) for k, w in ways if k == key and pure(w["tags"], key)]
        allp = [p for pl in raw for p in pl]
        if len(allp) < 20:
            print("WARNING: no map data for highway", key); continue
        axis, line = centreline(allp)
        if len(line) < 5: print("WARNING: could not build centreline for", key); continue
        ai = 0 if axis == "x" else 1                      # index of the axis coordinate in (lon, lat)
        clat = lambda x, l=line: min(l, key=lambda p: abs(p[0] - x))[1]
        stops = []
        for sp in spec["stops"]:
            if sp["kind"] == "hwy":
                k2 = HWY_ALIAS.get(sp["pat"], sp["pat"])
                lists = [pts(w) for k, w in ways if k == k2]
            else:
                rx = r"^(%s)( North| South| East| West| N| S)?$" % sp["pat"]
                lists = [p for n, v in names.items() if re.match(rx, n) for p in v]
            found = None
            for p in lists:
                crossed = False
                for a, b in zip(p, p[1:]):
                    for c, d in zip(line, line[1:]):
                        h = seg_hit(a, b, c, d)
                        if h:
                            crossed = True
                            if found is None: found = h
                if crossed and sp["kind"] == "street":
                    keep = [(x, y) for x, y in densify(p) if abs((y - clat(x)) if axis == "x" else
                            (x - min(line, key=lambda q: abs(q[1] - y))[0])) < 0.06]
                    if len(keep) >= 2:
                        streets.append({"n": sp["name"], "p": [[round(y, 5), round(x, 5)] for x, y in rdp(keep, 0.00005)]})
            if found:
                stops.append({"n": sp["name"], "a": sp["aliases"], "p": [round(found[1], 5), round(found[0], 5)],
                              "t": round(found[ai], 5)})
            else:
                missing.append((key, sp["name"], sp["pat"]))
        stops.sort(key=lambda s: s["t"])
        hwys[key] = {"label": spec["label"], "axis": axis, "stops": stops,
                     "line": [[round(y, 5), round(x, 5)] for x, y in line]}
    mw, best = [], {}
    for k, w in ways:
        p = rdp(pts(w), 0.0003 if k == "other" else 0.00008)
        if len(p) < 2: continue
        mw.append({"c": k, "p": [[round(y, 5), round(x, 5)] for x, y in p]})
        if k != "other" and (k not in best or len(p) > len(best[k])): best[k] = p
    lab = {k: NETWORK[k]["label"] for k in NETWORK}
    labels = [{"t": lab.get(k, k), "at": [round(p[len(p)//2][1], 5), round(p[len(p)//2][0], 5)]} for k, p in best.items()]
    return {"motorways": mw, "labels": labels, "streets": streets, "hwys": hwys}, missing

def street_patterns():
    out = set()
    for spec in NETWORK.values():
        for sp in spec["stops"]:
            if sp["kind"] == "street": out.add(sp["pat"])
    return out

if __name__ == "__main__":
    mot = overpass(f'[out:json][timeout:280][maxsize:1073741824];way["highway"="motorway"]({BBOX});out geom;')
    names = "|".join(sorted(street_patterns()))
    roads = overpass(f'[out:json][timeout:280][maxsize:1073741824];way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]["name"~"^({names})"]({BBOX});out geom;')
    water = overpass(f'[out:json][timeout:120];way["waterway"~"^(river|stream)$"]["name"~"^(Humber River|Don River)"]({BBOX});out geom;')
    geo, missing = build(mot, roads, water)
    for k, h in geo["hwys"].items():
        print(f"{k}: {len(h['stops'])} places placed (axis {h['axis']}): " + ", ".join(s["n"] for s in h["stops"]))
    print("NOT FOUND on the map:", [f"{k}: {n}" for k, n, _ in missing] or "none")
    stems = sorted({re.split(r"[( ]", p)[0] for k, n, p in missing if not p in ("401", "404", "407")})[:25]
    if stems:
        try:
            res = overpass('[out:json][timeout:90];way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified)$"]["name"~"%s",i](%s);out tags;' % ("|".join(stems), BBOX))
            seen = {}
            for e in res["elements"]:
                t = e.get("tags", {}); k = (t.get("name"), t.get("highway")); seen[k] = seen.get(k, 0) + 1
            print("Road names in the map data containing the missing words (name, road type, count):")
            for k, v in sorted(seen.items(), key=lambda kv: -kv[1])[:40]: print("  ", k, v)
        except SystemExit:
            pass
    json.dump(geo, open("site/geo.json", "w"), separators=(",", ":"))
    print("wrote site/geo.json", len(json.dumps(geo)) // 1024, "KB;", len(geo["streets"]), "cross-street lines")
