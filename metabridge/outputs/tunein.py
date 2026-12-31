"""Output adapter: TuneIn now-playing updates (TuneIn AIR API).

TuneIn accepts song updates from stations at:

    https://air.radiotime.com/Playing.ashx
        partnerId, partnerKey, id (station id, starts with "s"),
        title, artist, album, commercial=true (for ad breaks)

There is no artwork field: TuneIn picks the cover itself from its own music
database. What MetaBridge adds is one clean feed - the album MetaBridge matched
(helps TuneIn's lookup) and ad breaks flagged as commercials. Sent once per song
(never on the Cirrus reinforce/watchdog re-posts).

    METABRIDGE_TUNEIN_STATION_ID=s123456
    METABRIDGE_TUNEIN_PARTNER_ID=...
    METABRIDGE_TUNEIN_PARTNER_KEY=...     (secret; stored encrypted by the dashboard)
"""
from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..events import EnrichedTrackEvent, OutputResult, now

NAME = "tunein"
URL = os.environ.get("METABRIDGE_TUNEIN_URL", "https://air.radiotime.com/Playing.ashx")
TIMEOUT = float(os.environ.get("METABRIDGE_OUTPUT_TIMEOUT", "6"))

_lock = threading.Lock()
_last = {"key": None, "ts": 0.0}


def _cfg() -> tuple[str, str, str]:
    sid = os.environ.get("METABRIDGE_TUNEIN_STATION_ID", "").strip()
    if sid and not sid.lower().startswith("s"):
        sid = "s" + sid
    return sid, os.environ.get("METABRIDGE_TUNEIN_PARTNER_ID", "").strip(), os.environ.get("METABRIDGE_TUNEIN_PARTNER_KEY", "").strip()


def configured() -> bool:
    return all(_cfg())


def _post(params: dict, safe: dict) -> OutputResult:
    sid, pid, pkey = _cfg()
    q = urllib.parse.urlencode({"partnerId": pid, "partnerKey": pkey, "id": sid, **params})
    t0 = time.time()
    try:
        req = urllib.request.Request(URL + "?" + q, headers={"User-Agent": "AmpliPhy-MetaBridge/0.6"}, method="GET")
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read(600).decode("utf-8", "replace").strip()
            ok = 200 <= r.status < 300 and "error" not in body.lower() and "invalid" not in body.lower()
            res = OutputResult(NAME, ok, now(), f"HTTP {r.status} · {' '.join(body.split())[:120]}", safe)
    except urllib.error.HTTPError as e:
        body = e.read(300).decode("utf-8", "replace").strip() if e.fp else ""
        res = OutputResult(NAME, False, now(), f"HTTP {e.code} · {' '.join(body.split())[:120]}", safe)
    except Exception as e:  # network errors must never take the pipeline down
        res = OutputResult(NAME, False, now(), f"error: {e}", safe)
    res.roundtrip_ms = int((time.time() - t0) * 1000)
    return res


def send(enriched: EnrichedTrackEvent) -> OutputResult:
    sid, pid, pkey = _cfg()
    p = enriched.payload()
    safe = {"id": sid, "artist": p["artist"], "title": p["title"], "album": p.get("album", ""),
            "partnerKey": "***" if pkey else "(not set)"}
    if not (sid and pid and pkey):
        return OutputResult(NAME, False, now(), "skipped: TuneIn station ID / partner ID / partner key not set", safe)
    key = (p["artist"] or "").lower() + "|" + (p["title"] or "").lower()
    with _lock:
        if key == _last["key"] and time.time() - _last["ts"] < 600:
            return OutputResult(NAME, True, now(), "skipped: same song already sent", safe)
        _last["key"], _last["ts"] = key, time.time()
    params = {"title": p["title"] or "", "artist": p["artist"] or ""}
    if p.get("album"):
        params["album"] = p["album"]
    return _post(params, safe)


def send_commercial() -> OutputResult | None:
    """Tell TuneIn an ad break is on (so it does not keep showing the last song as playing)."""
    if not configured():
        return None
    with _lock:
        _last["key"], _last["ts"] = "__commercial__", time.time()
    return _post({"commercial": "true"}, {"commercial": True})
