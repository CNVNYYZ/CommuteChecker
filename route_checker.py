"""
Commute traffic-report checker (prototype).

Pipeline:  transcript text -> incidents -> match against your 401 route.
Step 1 (audio -> transcript) is separate: run Whisper on the report audio
and pass the text in. Step 2 here is a regex extractor you can swap for an
LLM call (see LLM_PROMPT) once you see real transcripts.

IMPORTANT: the interchange order below is written from memory and MUST be
verified against a map (or OpenStreetMap) before you trust it. Matching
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
    ("dvp/404",      ["dvp", "don valley parkway", "404", "highway 404"]),
    ("don mills",    ["don mills"]),
    ("victoria park",["victoria park"]),
    ("pharmacy",     ["pharmacy"]),
    ("warden",       ["warden"]),
    ("birchmount",   ["birchmount"]),
    ("kennedy",      ["kennedy"]),
    ("mccowan",      ["mccowan"]),
    ("markham rd",   ["markham road", "markham rd"]),
    ("neilson",      ["neilson"]),
    ("morningside",  ["morningside"]),
    ("meadowvale",   ["meadowvale"]),
    ("port union",   ["port union"]),
    ("whites",       ["whites", "whites road"]),
    ("brock (pick.)",["brock road", "brock rd"]),
    ("liverpool",    ["liverpool"]),
    ("harwood",      ["harwood"]),
    ("westney",      ["westney"]),
    ("salem",        ["salem"]),
    ("church",       ["church street", "church st"]),
    ("thickson",     ["thickson"]),
    ("brock (whitby)",["brock street", "brock st", "highway 12"]),
    ("garden",       ["garden street", "garden st"]),
    ("anderson",     ["anderson"]),
]

# YOUR ROUTE: edit the exits you actually use.
ROUTES = {
    "to_work":   {"direction": "eastbound", "enter": "yonge",  "exit": "thickson"},
    "going_home":{"direction": "westbound", "enter": "thickson","exit": "yonge"},
}

NAMES = [n for n, _ in HWY_401]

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
    quote: str

KINDS = ["collision", "stalled", "construction", "closure", "lane", "debris",
         "slow", "delay", "congestion", "disabled"]

def extract(transcript):
    """Regex stand-in for the LLM. Splits into sentences, looks for 401."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", transcript):
        s = sent.lower()
        if "401" not in s:
            continue
        d = "eastbound" if "eastbound" in s else "westbound" if "westbound" in s else None
        if not d:
            continue
        m = re.search(r"between (.+?) and (.+?)(?:[,.]|$| with| due| because)", s)
        a = b = None
        if m:
            a, b = resolve(m.group(1)), resolve(m.group(2))
        else:
            m = re.search(r"\b(?:at|near|approaching|past) (?:the )?(.+?)(?:[,.]|$| with| due| because)", s)
            if m:
                a = b = resolve(m.group(1))
        if a is None or b is None:
            continue
        kind = next((k for k in KINDS if k in s), "incident")
        out.append(Incident(d, min(a, b), max(a, b), kind, sent.strip()))
    return out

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

def report(route_key, transcript):
    on, near = check(route_key, extract(transcript))
    r = ROUTES[route_key]
    print(f"== {route_key}: 401 {r['direction']} {r['enter']} -> {r['exit']} ==")
    if not on and not near:
        print("Nothing mentioned for your route.")
    for i in on:
        print(f"ON YOUR ROUTE: {i.kind} {NAMES[i.start]} to {NAMES[i.end]}\n   \"{i.quote}\"")
    for i in near:
        print(f"Just outside: {i.kind} {NAMES[i.start]} to {NAMES[i.end]}\n   \"{i.quote}\"")

LLM_PROMPT = """From this Toronto traffic report transcript, return JSON only: a list of
incidents on Highway 401 with fields: direction (eastbound/westbound), lane_type
(collectors/express/both/unknown), from, to (cross streets; same value if a single
point), type, lanes_blocked, quote (verbatim sentence). Ignore other roads.
Transcript:
"""

if __name__ == "__main__":
    sample = ("Eastbound 401 has a collision between Yonge and Leslie, "
              "blocking two lanes. Westbound 401 is slow at Morningside. "
              "The Gardiner is clear.")
    for k in ROUTES:
        report(k, sample)
