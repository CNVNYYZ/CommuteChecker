"""
Run the full pipeline: download audio -> transcribe -> check route.

Put this in the same folder as route_checker.py.
Setup:   pip install faster-whisper
Usage:   python run_checker.py                # picks route by time of day
         python run_checker.py to_work
         python run_checker.py going_home
"""
import datetime as dt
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


def load_state():
    try:
        data = json.loads(STATE.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def download():
    """Download the mp3. Returns (bytes, sha256)."""
    req = urllib.request.Request(AUDIO_URL, headers={"User-Agent": "commute-checker/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return data, hashlib.sha256(data).hexdigest()


def transcribe(path):
    from faster_whisper import WhisperModel  # imported here so the rest works without it
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(path), language="en", initial_prompt=WHISPER_HINT)
    return " ".join(seg.text.strip() for seg in segments).strip()


def get_transcript():
    """Return (transcript, fetched_at_iso, is_new)."""
    WORKDIR.mkdir(exist_ok=True)
    state = load_state()
    data, digest = download()
    now = dt.datetime.now(TZ).isoformat(timespec="seconds")

    first_seen = state.get("first_seen")
    if digest == state.get("sha256") and TRANSCRIPT.exists() and first_seen:
        return TRANSCRIPT.read_text(), first_seen, False

    AUDIO.write_bytes(data)
    text = transcribe(AUDIO)
    TRANSCRIPT.write_text(text)
    STATE.write_text(json.dumps({"sha256": digest, "first_seen": now}))
    return text, now, True


def main():
    try:
        net = rc.load_net()
    except FileNotFoundError:
        sys.exit("site/geo.json is missing. Run the 'Build map data' workflow first.")
    except Exception as exc:
        sys.exit(f"Failed to load site/geo.json: {exc}")

    text, first_seen, is_new = get_transcript()
    now = dt.datetime.now(TZ)
    data = rc.analyze(text, net)
    m = re.search(r"news time,?\s*(\d{1,2})[.:]?(\d{2})", text.lower())
    data.update({
        "checked_at": now.isoformat(timespec="seconds"),
        "report_clock": f"{m.group(1)}:{m.group(2)}" if m else "",
        "overnight": bool(re.search(r"overnight|tonight|this evening", text.lower())),
    })
    SITE.mkdir(exist_ok=True)
    (SITE / "data.json").write_text(json.dumps(data))
    out = rc.summary(data) + "\nTranscript:\n" + text + "\n"
    RESULT.write_text(out)
    print(out)


if __name__ == "__main__":
    main()
