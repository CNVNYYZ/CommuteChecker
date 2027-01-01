"""
Reads a traffic-report transcript and works out which highway incidents
affect your commute. Uses site/geo.json (built by build_geo.py) for the
places along each highway, so it can follow the report across the GTA.
"""
import json, pathlib, re

GEO = pathlib.Path(__file__).parent / "site" / "geo.json"
OFF = 0.0009        # draw the two directions slightly apart (about 100 m)

# YOUR ROUTES: edit the places you actually use (names as in the map data).
ROUTES = {
    "to_work":    {"label": "To work", "hwy": "401", "direction": "eastbound", "enter": "yonge", "exit": "thickson"},
    "going_home": {"label": "Going home", "hwy": "401", "direction": "westbound", "enter": "thickson", "exit": "yonge"},
}

HWY_WORDS = [("401", r"\b401\b"), ("gardiner", r"gardiner"), ("dvp404", r"\bdvp\b|don valley|\b404\b"),
             ("400", r"\b400\b"), ("qew", r"\bqew\b|queen elizabeth"), ("427", r"\b427\b"),
             ("410", r"\b410\b"), ("403", r"\b403\b"), ("407", r"\b407\b")]
KINDS = [
    ("closure",      r"closed|shut|closure"),
    ("collision",    r"collision|crash|accident"),
    ("stalled",      r"stall|disabled|broken down"),
    ("construction", r"construction|maintenance|road ?work"),
    ("lane drop",    r"single lane|one lane|down to \w+ lane|lanes? blocked"),
    ("slow",         r"slow|delay|busy|volume|backed up|heavy"),
]
CLEAR = r"moving (just |pretty )?(fine|well)|no delays|not seeing any delays|looks good|no problems|good drive|good time|eased off|cleared up|have cleared|has cleared|no longer"

# Signed directions that differ from how the map lays these out: spoken -> map direction
SIGNED = {"403": {"eastbound": "northbound", "westbound": "southbound"},
          "410": {"northbound": "westbound", "southbound": "eastbound"}}

# City or district named without a cross street: (lat, lon) of its middle
AREAS = {"mississauga": (43.59, -79.65), "brampton": (43.69, -79.76), "oakville": (43.47, -79.69),
         "etobicoke": (43.65, -79.55), "north york": (43.76, -79.41), "scarborough": (43.77, -79.26),
         "vaughan": (43.80, -79.54), "richmond hill": (43.87, -79.43), "markham": (43.86, -79.34),
         "newmarket": (44.05, -79.46), "pickering": (43.84, -79.09), "ajax": (43.85, -79.03),
         "whitby": (43.88, -78.94), "oshawa": (43.90, -78.86), "barrie": (44.39, -79.69)}
AREA = re.compile(r"\b(?:in|through|around|near|out in|into)\s+(%s)\b(?!\s+(?:road|rd|avenue|ave|street)\b)" % "|".join(AREAS))

def area_pin(H, name):
    """Point on the highway closest to the area, or None if the highway doesn't go near it."""
    lat, lon = AREAS[name]
    dist = lambda p: (p[0] - lat) ** 2 + ((p[1] - lon) * 0.72) ** 2
    p = min(H["line"], key=dist)
    return p if dist(p) < 0.07 ** 2 else None

def load_net():
    return json.loads(GEO.read_text())

def first_hwy(s):
    best = None
    for k, pat in HWY_WORDS:
        m = re.search(pat, s)
        if m and (best is None or m.start() < best[0]): best = (m.start(), k)
    return best[1] if best else None

def split_clauses(sent):
    return [c for c in re.split(r",\s*(?=(?:and |then |but )?(?:on the |on )?(?:the )?(?:north|south|east|west)bound\b)", sent) if c.strip()]

def find_locations(s, H):
    hits = []
    for i, st in enumerate(H["stops"]):
        for a in st["a"]:
            for m in re.finditer(r"\b" + re.escape(a) + r"\b", s):
                hits.append((m.start(), m.end(), i))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    out, last = [], -1
    for st, en, i in hits:
        if st >= last:
            out.append((i, st)); last = en
    return out

def adjust(s, i, pos, sign, n):
    pre = s[max(0, pos - 14):pos]
    if re.search(r"(east|north) of\s*$", pre): return i, min(i + 1, n - 1)
    if re.search(r"(west|south) of\s*$", pre): return max(i - 1, 0), i
    if re.search(r"(beyond|past)\s*$", pre): return (i, min(i + 1, n - 1)) if sign > 0 else (max(i - 1, 0), i)
    return i, i

def dirs_for(H): return ("eastbound", "westbound") if H["axis"] == "x" else ("northbound", "southbound")

def offset(H, direction):
    if H["axis"] == "x": return (-OFF, 0) if direction == "eastbound" else (OFF, 0)
    return (0, OFF) if direction == "northbound" else (0, -OFF)

def path(H, a, b, direction=None):
    pa, pb = H["stops"][a]["p"], H["stops"][b]["p"]
    ax = 1 if H["axis"] == "x" else 0                      # p is [lat, lon]
    lo, hi = sorted((pa[ax], pb[ax]))
    mid = [p for p in H["line"] if lo < p[ax] < hi]
    pts = sorted([pa] + mid + [pb], key=lambda p: p[ax])
    dy, dx = offset(H, direction) if direction else (0, 0)
    return [[round(p[0] + dy, 5), round(p[1] + dx, 5)] for p in pts]

def stop_index(H, name):
    for i, st in enumerate(H["stops"]):
        if name.lower() in st["a"]: return i
    return None

def analyze(text, net):
    H_all = net["hwys"]
    incidents, clear, unplaced = [], [], []
    hwy, direction, lane = None, None, "unknown"
    for sent in re.split(r"(?<=[.!?])\s+", text):
        for cl in split_clauses(sent):
            s = cl.lower()
            m = first_hwy(s)
            if m and m != hwy:
                hwy, direction, lane = m, None, "unknown"
            d = re.search(r"\b(east|west|north|south)bound\b", s)
            if d: direction = d.group(1) + "bound"
            if hwy in ("qew", "403"):                      # "Toronto bound" and the like
                if re.search(r"toronto[- ]?bound", s): direction = "eastbound"
                elif re.search(r"(hamilton|niagara)[- ]?bound", s): direction = "westbound"
            if "collector" in s and "express" not in s: lane = "collectors"
            elif "express" in s and "collector" not in s: lane = "express"
            elif "collector" in s and "express" in s: lane = "express/collectors"
            if hwy not in H_all: continue
            H = H_all[hwy]
            names = SIGNED.get(hwy) or {x: x for x in dirs_for(H)}
            d_ok = direction if direction in names else ""    # "" = direction not said
            gd = names.get(d_ok, "")
            if re.search(CLEAR, s):
                clear.append({"h": hwy, "d": d_ok}); continue
            kind = next((k for k, pat in KINDS if re.search(pat, s)), None)
            if kind is None: continue
            area = AREA.search(s)
            # "in Mississauga" means the city, not Mississauga Road
            locs = find_locations(AREA.sub(lambda m: " " * len(m.group()), s), H)
            base = {"h": hwy, "hl": H["label"], "d": d_ok, "kind": kind, "lane": lane, "quote": cl.strip().rstrip(",")}
            if not locs:
                if area:
                    base["area"] = area.group(1).title()
                    p = area_pin(H, area.group(1))
                    if p: base["at"] = p
                unplaced.append(base); continue
            sign = 1 if gd in ("eastbound", "northbound") else -1
            n = len(H["stops"])
            spans = [adjust(s, i, pos, sign, n) for i, pos in locs]
            ramp = bool(re.search(r"transfers?|ramps?", s))
            if len(spans) >= 2 and not ramp:
                spans = [(min(x[0] for x in spans), max(x[1] for x in spans))]
            for a, b in spans:
                inc = dict(base, ramp=ramp, a=a, b=b, frm=H["stops"][a]["n"], to=H["stops"][b]["n"])
                if ramp or a == b:
                    p = H["stops"][a]["p"]; dy, dx = (0, 0) if ramp or not gd else offset(H, gd)
                    inc["at"] = [round(p[0] + dy, 5), round(p[1] + dx, 5)]
                else:
                    inc["path"] = path(H, a, b, gd)
                incidents.append(inc)
    routes = {}
    for k, r in ROUTES.items():
        H = H_all[r["hwy"]]
        e, x = stop_index(H, r["enter"]), stop_index(H, r["exit"])
        if e is None or x is None:
            bad = r["enter"] if e is None else r["exit"]
            routes[k] = {"label": r["label"], "hwy": r["hwy"], "dir": r["direction"], "items": [], "path": [],
                         "clear": False, "clearpath": [], "problem": f"'{bad}' was not found on the map data"}
            continue
        lo, hi = min(e, x), max(e, x)
        items = [j for j, i in enumerate(incidents) if i["h"] == r["hwy"] and i["d"] == r["direction"] and i["a"] <= hi and i["b"] >= lo]
        routes[k] = {"label": r["label"], "hwy": r["hwy"], "dir": r["direction"], "items": items,
                     "path": path(H, lo, hi),
                     "clear": any(c["h"] == r["hwy"] and c["d"] == r["direction"] for c in clear) and not any(
                         i["h"] == r["hwy"] and i["d"] == r["direction"] for i in incidents),
                     "clearpath": path(H, lo, hi, r["direction"])}
        for j in items: incidents[j].setdefault("on", []).append(k)
    seen, up = set(), []
    for u in unplaced:
        if u["quote"] not in seen: seen.add(u["quote"]); up.append(u)
    for i in incidents:
        i.pop("a"); i.pop("b")
    return {"incidents": incidents, "routes": routes, "clear": clear, "unplaced": up[:15]}

def summary(data):
    out = []
    for k, r in data["routes"].items():
        out.append(f"== {k}: {r['hwy']} {r['dir']} ==")
        if r.get("problem"):
            out.append("Cannot check this route: " + r["problem"] + "."); out.append(""); continue
        for j in r["items"]:
            i = data["incidents"][j]
            out.append(f"ON YOUR ROUTE: {i['kind']} {i['frm']} to {i['to']} ({i['lane']})\n   \"{i['quote']}\"")
        if not r["items"]:
            out.append("Report says moving fine. Nothing for your route." if r["clear"] else "Nothing mentioned for your route.")
        out.append("")
    return "\n".join(out)

if __name__ == "__main__":
    import sys
    print(summary(analyze(open(sys.argv[1]).read(), load_net())))
