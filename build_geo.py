"""
One-time builder for site/geo.json (run by the "Build map data" workflow).
Downloads highway shapes from OpenStreetMap (Overpass), finds where each
interchange sits on the 401, and checks the interchange ORDER used in
route_checker.py against the real map.
"""
import json, re, statistics, sys, time, urllib.parse, urllib.request
import route_checker as rc

BBOX = "43.58,-79.70,43.92,-78.75"          # south,west,north,east
MIRRORS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter"]
# Cross street for each interchange, same order as route_checker.HWY_401.
# "DVP" is special: the DVP/404 itself.
STREETS = ["Yonge Street", "Bayview Avenue", "Leslie Street", "Don Mills Road", "DVP",
           "Victoria Park Avenue", "Pharmacy( Avenue| Road| Ave)?", "Warden Avenue", "Birchmount Road",
           "Kennedy Road", "McCowan Road", "Markham Road", "Neilson Road", "Morningside Avenue",
           "Meadowvale Road", "Port Union Road", "Whites Road", "Liverpool Road", "Brock Road",
           "Church Street", "Westney Road", "Harwood Avenue", "Salem Road", "Brock Street",
           "Thickson Road", "Garden( Street| St)?", "Anderson( Street| St)?"]
# (Entries are patterns; the order must match HWY_401 in route_checker.py.)

def overpass(q):
    for _ in range(3):
        for url in MIRRORS:
            try:
                req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": q}).encode(),
                                             headers={"User-Agent": "commute-checker/0.1"})
                with urllib.request.urlopen(req, timeout=150) as r:
                    return json.load(r)
            except Exception as e:
                print("overpass failed:", url, e)
        time.sleep(15)
    sys.exit("Could not reach Overpass.")

def pts(way):  # [(lon, lat)]
    return [(g["lon"], g["lat"]) for g in way.get("geometry", [])]

def rdp(p, eps=0.00008):
    if len(p) < 3: return p
    (x1, y1), (x2, y2) = p[0], p[-1]
    dx, dy = x2 - x1, y2 - y1
    L = (dx * dx + dy * dy) ** .5 or 1e-12
    d, k = max(((abs(dy * (x - x1) - dx * (y - y1)) / L), i) for i, (x, y) in enumerate(p[1:-1], 1))
    if d <= eps: return [p[0], p[-1]]
    return rdp(p[:k + 1], eps)[:-1] + rdp(p[k:], eps)

def classify(t):
    ref, name = t.get("ref", ""), t.get("name", "")
    s = ref + " " + name
    if "401" in ref.split(";") or re.search(r"\b401\b", s) and ";" not in ref: return "401"
    if re.search(r"\b404\b|DVP|Don Valley", s): return "DVP / 404"
    if "Gardiner" in s: return "Gardiner"
    for c in ("427", "400", "QEW", "407", "410", "409", "403", "412", "27"):
        if re.search(r"\b%s\b" % c, ref): return c
    return "other"

def seg_hit(a, b, c, d):
    def cr(o, p, q): return (p[0]-o[0])*(q[1]-o[1]) - (p[1]-o[1])*(q[0]-o[0])
    d1, d2, d3, d4 = cr(c, d, a), cr(c, d, b), cr(a, b, c), cr(a, b, d)
    if d1 * d2 < 0 and d3 * d4 < 0:
        t = d3 / (d3 - d4)
        return (c[0] + t * (d[0] - c[0]), c[1] + t * (d[1] - c[1]))
    return None

def build(mot, roads):
    ways = [(classify(w.get("tags", {})), w) for w in mot["elements"] if w.get("geometry")]
    # centerline of the 401: median latitude in small longitude bins
    bins = {}
    for c, w in ways:
        if c == "401" and w["tags"].get("ref", "").split(";") == ["401"]:
            for x, y in pts(w):
                if -79.45 < x < -78.75: bins.setdefault(round(x / 0.0015), []).append(y)
    line = sorted((k * 0.0015, statistics.median(v)) for k, v in bins.items() if len(v) >= 2)
    if len(line) < 20: sys.exit("Could not find the 401 in the map data.")
    cand = {}
    for w in roads["elements"]:
        if w.get("geometry") and w.get("tags", {}).get("name"):
            cand.setdefault(w["tags"]["name"], []).append(pts(w))
    stops, approx = [None] * len(STREETS), []
    for i, st in enumerate(STREETS):
        if st == "DVP":
            lists = [pts(w) for c, w in ways if c == "DVP / 404"]
        else:
            lists = [p for n, v in cand.items() if re.match(r"^(%s)( North| South| N| S)?$" % st, n) for p in v]
        found = None
        for p in lists:
            for a, b in zip(p, p[1:]):
                for c, d in zip(line, line[1:]):
                    h = seg_hit(a, b, c, d)
                    if h and found is None: found = h
        if found: stops[i] = found
        else: approx.append(i)
    known = [(i, s) for i, s in enumerate(stops) if s]
    for i in approx:   # fill gaps by interpolating along the centerline between neighbours
        lo = max([k for k in known if k[0] < i], default=None, key=lambda k: k[0])
        hi = min([k for k in known if k[0] > i], default=None, key=lambda k: k[0])
        if not lo or not hi: continue       # leave unplaced (null); the page uses the nearest placed one
        f = (i - lo[0]) / (hi[0] - lo[0]); x = lo[1][0] + f * (hi[1][0] - lo[1][0])
        y = min(line, key=lambda p: abs(p[0] - x))[1]
        stops[i] = (x, y)
    order = sorted((i for i in range(len(stops)) if stops[i]), key=lambda i: stops[i][0])
    mw, best = [], {}
    for c, w in ways:
        p = rdp(pts(w))
        if len(p) < 2: continue
        mw.append({"c": c, "p": [[round(y, 5), round(x, 5)] for x, y in p]})
        if c != "other" and (c not in best or len(p) > len(best[c][0])): best[c] = (p, w)
    labels = [{"t": c, "at": [round(p[len(p)//2][1], 5), round(p[len(p)//2][0], 5)]} for c, (p, _) in best.items()]
    return {"motorways": mw, "labels": labels,
            "line": [[round(y, 5), round(x, 5)] for x, y in line],
            "stops": [[round(s[1], 5), round(s[0], 5)] if s else None for s in stops],
            "approx": approx, "order_ok": order == sorted(order)}, order

if __name__ == "__main__":
    mot = overpass(f'[out:json][timeout:120];way["highway"="motorway"]({BBOX});out geom;')
    names = "|".join(s for s in STREETS if s != "DVP")
    roads = overpass(f'[out:json][timeout:120];way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]["name"~"^({names})"]({BBOX});out geom;')
    geo, order = build(mot, roads)
    rc_names = [n for n, _ in rc.HWY_401]
    print("Interchanges NOT found in the map data (guessed or left off):", [re.sub(r"\(.*", "", STREETS[i]).strip() for i in geo["approx"]] or "none")
    print("ORDER CHECK:", "matches route_checker.py" if geo["order_ok"] else
          "DIFFERENT. West-to-east order on the map: " + ", ".join(re.sub(r"\(.*", "", STREETS[i]).strip() for i in order))
    json.dump(geo, open("site/geo.json", "w"), separators=(",", ":"))
    print("wrote site/geo.json", len(json.dumps(geo)) // 1024, "KB")
