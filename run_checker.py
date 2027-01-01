"""
Run the full pipeline: download audio -> transcribe -> check route.

Put this in the same folder as route_checker.py.
Setup:   pip install faster-whisper
Usage:   python run_checker.py                # picks route by time of day
         python run_checker.py to_work
         python run_checker.py going_home
"""
import datetime as dt
from email.utils import parsedate_to_datetime
import hashlib
import json
import pathlib
import re
import sys
import urllib.request
from zoneinfo import ZoneInfo

import route_checker as rc

AUDIO_URL = "https://pmd.680news.com/podcasts/traffic/680traffic.mp3"
WORKDIR = pathlib.Path(__file__).parent / "cache"
STATE = WORKDIR / "state.json"
AUDIO = WORKDIR / "report.mp3"
TRANSCRIPT = WORKDIR / "transcript.txt"
RESULT = WORKDIR / "result.txt"
SITE = pathlib.Path(__file__).parent / "site"
TZ = ZoneInfo("America/Toronto")

WHISPER_HINT = (
    "Traffic report for Toronto. Highway 401 eastbound and westbound, "
    "collectors and express lanes. Yonge, Bayview, Leslie, Don Valley "
    "Parkway, Highway 404, Don Mills, Victoria Park, Warden, Kennedy, "
    "McCowan, Markham Road, Neilson, Morningside, Meadowvale, Port Union, Whites "
    "Road, Brock Road, Liverpool, Harwood, Westney, Salem, Thickson, "
    "Garden Street, Anderson Street, Gardiner Expressway."
)

WORD_NUMS = {
    "zero": 0, "oh": 0, "o": 0,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "clock": 0,
}


def load_state():
    try:
        data = json.loads(STATE.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def download():
    """Download the mp3. Returns (bytes, sha256, last_modified_iso)."""
    req = urllib.request.Request(AUDIO_URL, headers={"User-Agent": "commute-checker/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
        lm_raw = r.headers.get("Last-Modified")
    lm_iso = ""
    if lm_raw:
        try:
            lm_iso = parsedate_to_datetime(lm_raw).astimezone(TZ).isoformat(timespec="seconds")
        except Exception:
            lm_iso = ""
    return data, hashlib.sha256(data).hexdigest(), lm_iso


def transcribe(path):
    from faster_whisper import WhisperModel  # imported here so the rest works without it
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(path), language="en", initial_prompt=WHISPER_HINT)
    return " ".join(seg.text.strip() for seg in segments).strip()


def parse_spoken_clock(text: str):
    """Extract (hour_12, minute) from phrases like '680 news time, five forty-one'."""
    m = re.search(
        r"(?:680\s+)?news\s+time[,:\s-]+([a-z0-9\s.'-]{1,40}?)(?=[.?!,;]|\s+(?:and|with|traffic|on|highway|gardiner|dvp|401)\b|$)",
        text.lower(),
    )
    if not m:
        return None
    raw = m.group(1).strip()

    dm = re.search(r"\b(\d{1,2})[:.](\d{2})\b", raw)
    if dm:
        h, mins = int(dm.group(1)), int(dm.group(2))
        return (h, mins) if 1 <= h <= 12 and 0 <= mins <= 59 else None

    tokens = [t.strip(".-'") for t in re.split(r"[\s-]+", raw) if t.strip(".-'")]
    if not tokens:
        return None
    if tokens[-1] == "clock" and len(tokens) >= 2 and tokens[-2] in WORD_NUMS:
        h = WORD_NUMS[tokens[-2]]
        return (h, 0) if 1 <= h <= 12 else None

    vals = [WORD_NUMS[t] for t in tokens if t in WORD_NUMS]
    if len(vals) == 1 and 1 <= vals[0] <= 12:
        return (vals[0], 0)
    if len(vals) >= 2 and 1 <= vals[0] <= 12:
        if vals[1] in (20, 30, 40, 50) and len(vals) >= 3 and vals[2] < 10:
            mins = vals[1] + vals[2]
        else:
            mins = vals[1]
        return (vals[0], mins) if 0 <= mins <= 59 else None
    return None


def resolve_report_iso(clock_hm, ref_now: dt.datetime) -> str:
    """Resolve a 12-hour (hour, minute) tuple to the nearest past Toronto ISO timestamp."""
    if not clock_hm:
        return ""
    h12, mins = clock_hm
    candidates = []
    for base_hour in (h12 % 12, (h12 % 12) + 12):
        cand = ref_now.replace(hour=base_hour, minute=mins, second=0, microsecond=0)
        if cand - ref_now > dt.timedelta(minutes=15):
            cand -= dt.timedelta(days=1)
        candidates.append(cand)
    past_or_near = [c for c in candidates if c <= ref_now + dt.timedelta(minutes=15)]
    best = max(past_or_near) if past_or_near else min(candidates, key=lambda c: abs((c - ref_now).total_seconds()))
    return best.isoformat(timespec="seconds")


def get_transcript():
    """Return (transcript, first_seen_iso, last_modified_iso, is_new)."""
    WORKDIR.mkdir(exist_ok=True)
    state = load_state()
    data, digest, lm_iso = download()
    now = dt.datetime.now(TZ).isoformat(timespec="seconds")

    first_seen = state.get("first_seen")
    if digest == state.get("sha256") and TRANSCRIPT.exists() and first_seen:
        return TRANSCRIPT.read_text(), first_seen, lm_iso or state.get("last_modified", ""), False

    AUDIO.write_bytes(data)
    text = transcribe(AUDIO)
    TRANSCRIPT.write_text(text)
    STATE.write_text(json.dumps({
        "sha256": digest,
        "first_seen": now,
        "last_modified": lm_iso,
    }))
    return text, now, lm_iso, True


def main():
    try:
        net = rc.load_net()
    except FileNotFoundError:
        sys.exit("site/geo.json is missing. Run the 'Build map data' workflow first.")
    except Exception as exc:
        sys.exit(f"Failed to load site/geo.json: {exc}")

    text, first_seen, audio_updated, is_new = get_transcript()
    now = dt.datetime.now(TZ)
    data = rc.analyze(text, net)

    clock_hm = parse_spoken_clock(text)
    ref_time = dt.datetime.fromisoformat(first_seen) if first_seen else now
    report_time_iso = resolve_report_iso(clock_hm, ref_time)
    report_clock = f"{clock_hm[0]}:{clock_hm[1]:02d}" if clock_hm else ""

    data.update({
        "checked_at": now.isoformat(timespec="seconds"),
        "audio_first_seen": first_seen,
        "audio_updated_at": audio_updated,
        "report_clock": report_clock,
        "report_time_iso": report_time_iso,
        "overnight": bool(re.search(r"overnight|tonight|this evening", text.lower())),
    })
    SITE.mkdir(exist_ok=True)
    (SITE / "data.json").write_text(json.dumps(data))
    out = rc.summary(data) + "\nTranscript:\n" + text + "\n"
    RESULT.write_text(out)
    print(out)


if __name__ == "__main__":
    main()
