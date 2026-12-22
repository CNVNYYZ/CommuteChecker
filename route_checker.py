"""
Commute traffic-report checker (prototype).

Pipeline:  transcript text -> incidents -> match against your 401 route.
Step 1 (audio -> transcript) is done by run_checker.py using Whisper.
Step 2 here is a rule-based extractor that keeps context between sentences
(radio reports say "eastbound 401" once, then talk about Leslie, Warden...).
You can later swap extract() for an LLM call (see LLM_PROMPT).

NOTE: the interchange order below comes from OpenStreetMap data (build_geo.py
checks it). Pharmacy, Garden and Anderson could not be located yet. Matching
works purely off this ordering, so a wrong order gives wrong answers.
"""
import re
from dataclasses import dataclass

# 401 interchanges, ordered WEST -> EAST. Each entry: canonical name + aliases.
# VERIFY THIS LIST. Add/remove entries to match reality.
HWY_401 = [
    ("yonge",        ["yonge", "yonge street"]),
    ("bayview",      ["bayview"]),
    ("leslie",       ["leslie"]),
    ("don mills",    ["don mills"]),
    ("dvp/404",      ["dvp", "don valley parkway", "404", "highway 404"]),
    ("victoria park",["victoria park"]),
    ("pharmacy",     ["pharmacy"]),
    ("warden",       ["warden"]),
    ("birchmount",   ["birchmount"]),
    ("kennedy",      ["kennedy"]),
    ("mccowan",      ["mccowan", "mccown", "mccowen"]),
    ("markham rd",   ["markham road", "markham rd"]),
    ("neilson",      ["neilson", "nielsen", "nielson"]),
    ("morningside",  ["morningside"]),
    ("meadowvale",   ["meadowvale"]),
    ("port union",   ["port union"]),
    ("whites",       ["whites", "whites road"]),
    ("liverpool",    ["liverpool"]),
    ("brock (pick.)",["brock road", "brock rd"]),
    ("church",       ["church street", "church st"]),
    ("westney",      ["westney"]),
    ("harwood",      ["harwood"]),
    ("salem",        ["salem"]),
    ("brock (whitby)",["brock street", "brock st", "highway 12"]),
    ("thickson",     ["thickson"]),
    ("garden",       ["garden street", "garden st"]),
    ("anderson",     ["anderson"]),
]

# YOUR ROUTE: edit the exits you actually use.
ROUTES = {
    "to_work":   {"direction": "eastbound", "enter": "yonge",  "exit": "thickson"},
    "going_home":{"direction": "westbound", "enter": "thickson","exit": "yonge"},
}

NAMES = [n for n, _ in HWY_401]
LAST = len(HWY_401) - 1

def resolve(text):
    """Map free text like 'Leslie' or 'the Don Valley Parkway' to an index."""
    t = text.lower().strip()
    best = None
    for i, (_, aliases) in enumerate(HWY_401):
        for a in aliases:
            if re.search(r"\b" + re.escape(a) + r"\b", t):
                if best is None or len(a) > best[1]:
                    best = (i, len(a))
    return None if best is None else best[0]

@dataclass
class Incident:
    direction: str
    start: int      # index, west-most end of affected stretch
    end: int        # index, east-most end
    kind: str
    lane: str       # collectors / express / unknown
    quote: str

# Checked in order; first hit wins.
KINDS = [
    ("closure",      r"closed|shut|closure"),
    ("collision",    r"collision|crash|accident"),
    ("stalled",      r"stall|disabled|broken down"),
    ("construction", r"construction|maintenance|road ?work"),
    ("lane drop",    r"single lane|one lane|down to \w+ lane|lanes? blocked"),
    ("slow",         r"slow|delay|busy|volume|backed up|heavy"),
]
OTHER_ROADS = {
    "gardiner": r"gardiner", "400": r"\b400\b", "427": r"\b427\b",
    "qew": r"\bqew\b", "407": r"\b407\b", "410": r"\b410\b",
    "dvp": r"\bdvp\b|don valley parkway", "404": r"\b404\b",
}
CLEAR = r"moving (just |pretty )?(fine|well)|no delays|not seeing any delays|looks good|no problems|good drive|good time"

def find_locations(s):
    """Interchanges mentioned in a sentence, in order: [(index, text_position)]."""
    hits = []
    for i, (_, aliases) in enumerate(HWY_401):
        for a in aliases:
            for m in re.finditer(r"\b" + re.escape(a) + r"\b", s):
                hits.append((m.start(), m.end(), i))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    out, last_end = [], -1
    for st, en, i in hits:
        if st >= last_end:          # drop overlapping shorter matches
            out.append((i, st))
            last_end = en
    return out

def adjust(s, i, pos, direction):
    """Apply words just before a place name: 'east of X', 'beyond X'..."""
    prefix = s[max(0, pos - 14):pos]
    if re.search(r"east of\s*$", prefix):
        return i, min(i + 1, LAST)
    if re.search(r"west of\s*$", prefix):
        return max(i - 1, 0), i
    if re.search(r"(beyond|past)\s*$", prefix):
        return (max(i - 1, 0), i) if direction == "westbound" else (i, min(i + 1, LAST))
    return i, i

def extract(transcript):
    """
    Returns (incidents, clear_directions).
    Keeps context between sentences: 'Collectors moving slowly through Leslie'
    has no road or direction, so it inherits them from earlier sentences.
    """
    incidents, clear = [], set()
    road, direction, lane = None, None, "unknown"
    for sent in re.split(r"(?<=[.!?])\s+", transcript):
        s = sent.lower()

        # --- update context ---
        if "401" in s:
            road = "401"
        else:
            for name, pat in OTHER_ROADS.items():
                if re.search(pat, s):
                    road = name
                    break
        m = re.search(r"\b(east|west|north|south)bound\b", s)
        if m:
            direction = m.group(1) + "bound"
        if "collector" in s and "express" not in s:
            lane = "collectors"
        elif "express" in s and "collector" not in s:
            lane = "express"
        elif "collector" in s and "express" in s:
            lane = "express/collectors"

        if road != "401" or direction is None:
            continue

        # --- all-clear statements ---
        if re.search(CLEAR, s):
            clear.add(direction)
            continue

        kind = next((k for k, pat in KINDS if re.search(pat, s)), None)
        locs = find_locations(s)
        if kind is None or not locs:
            continue

        # --- work out the affected stretch(es) ---
        spans = [adjust(s, i, pos, direction) for i, pos in locs]
        if len(spans) >= 2 and not re.search(r"transfers?|ramps?", s):
            # "Kennedy to Markham Road": one continuous stretch
            spans = [(min(x[0] for x in spans), max(x[1] for x in spans))]
        # (ramps/transfers listed together are separate points: keep as is)
        for a, b in spans:
            incidents.append(Incident(direction, a, b, kind, lane, sent.strip()))
    return incidents, clear

def check(route_key, incidents, margin=1):
    r = ROUTES[route_key]
    lo = min(resolve(r["enter"]), resolve(r["exit"]))
    hi = max(resolve(r["enter"]), resolve(r["exit"]))
    on, near = [], []
    for inc in incidents:
        if inc.direction != r["direction"]:
            continue
        if inc.start <= hi and inc.end >= lo:
            on.append(inc)
        elif inc.start <= hi + margin and inc.end >= lo - margin:
            near.append(inc)
    return on, near

def _span(i):
    a, b = NAMES[i.start], NAMES[i.end]
    return a if a == b else f"{a} to {b}"

def report(route_key, transcript):
    incidents, clear = extract(transcript)
    note = bool(re.search(r"overnight|tonight|this evening", transcript.lower()))
    on, near = check(route_key, incidents)
    r = ROUTES[route_key]
    print(f"== {route_key}: 401 {r['direction']} {r['enter']} -> {r['exit']} ==")
    for i in on:
        print(f"ON YOUR ROUTE: {i.kind} at {_span(i)} ({i.lane})\n   \"{i.quote}\"")
    for i in near:
        print(f"Just outside: {i.kind} at {_span(i)} ({i.lane})\n   \"{i.quote}\"")
    if not on and not near:
        if r["direction"] in clear:
            print(f"Report says 401 {r['direction']} is moving fine. Nothing for your route.")
        else:
            print(f"Nothing mentioned for 401 {r['direction']}.")
    if note:
        print("Note: the report mentions tonight/overnight work, which may not apply at other times of day.")

LLM_PROMPT = """From this Toronto traffic report transcript, return JSON only: a list of
incidents on Highway 401 with fields: direction (eastbound/westbound), lane_type
(collectors/express/both/unknown), from, to (cross streets; same value if a single
point), type, lanes_blocked, quote (verbatim sentence). Ignore other roads.
Carry direction and lane type forward across sentences until the report changes road.
Transcript:
"""

if __name__ == "__main__":
    import sys
    text = open(sys.argv[1]).read() if len(sys.argv) > 1 else ""
    for k in ROUTES:
        report(k, text)
        print()
