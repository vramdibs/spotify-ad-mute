#!/usr/bin/env python3
"""Live monitor: log MPRIS + log lines until ad break is handled (for manual tests)."""

import subprocess
import sys
import time
from pathlib import Path

PC = Path(__file__).resolve().parent
sys.path.insert(0, str(PC))

from spotify_ad_watch import (  # noqa: E402
    LogCursor,
    read_mpris_track_uri,
    uri_from_mpris_line,
)

LOG = Path.home() / ".var/app/com.spotify.Client/data/spotify-ad.log"


def player_status():
    completed = subprocess.run(
        ["playerctl", "-p", "spotify", "status"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return "?"
    return completed.stdout.strip()


def sink_spotify_muted():
    completed = subprocess.run(
        ["pactl", "-f", "json", "list", "sink-inputs"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    import json

    payload = json.loads(completed.stdout)
    if isinstance(payload, dict):
        payload = payload.get("sink_inputs") or payload.get("sink-inputs") or []
    for item in payload:
        props = item.get("properties") or {}
        if props.get("application.process.binary") == "spotify" or props.get(
            "application.name"
        ) == "Spotify":
            return bool(item.get("mute"))
    return None


def main():
    print("catch_ad_live: monitoring (Ctrl+C to stop)", flush=True)
    print("log:", LOG, flush=True)
    if not LOG.is_file():
        print("WARN: no spotify-ad.log yet", flush=True)

    cursor = LogCursor()
    last_mpris = None
    last_status = None
    offset = LOG.stat().st_size if LOG.is_file() else 0

    while True:
        now = time.strftime("%H:%M:%S")
        status = player_status()
        mpris = read_mpris_track_uri()
        if status != last_status:
            print("[%s] playback: %s" % (now, status), flush=True)
            last_status = status
        if mpris and mpris != last_mpris:
            print("[%s] MPRIS -> %s" % (now, mpris), flush=True)
            last_mpris = mpris
            if mpris.startswith("spotify:ad:"):
                muted = sink_spotify_muted()
                print(
                    "[%s] AD detected; sink muted=%s (watcher should mute+next)"
                    % (now, muted),
                    flush=True,
                )

        if LOG.is_file():
            size = LOG.stat().st_size
            if size < offset:
                offset = 0
            if size > offset:
                with open(LOG, "r", encoding="utf-8", errors="replace") as handle:
                    handle.seek(offset)
                    chunk = handle.read()
                    offset = handle.tell()
                for line in chunk.splitlines():
                    if "track_uri:" not in line and "ad:" not in line.lower():
                        continue
                    uri = cursor.feed(line + "\n")
                    tag = line.strip()
                    if uri:
                        print("[%s] LOG event -> %s (%s)" % (now, uri, tag), flush=True)
                    elif "track_uri:" in line or " ad:" in line.lower():
                        print("[%s] LOG line %s" % (now, tag), flush=True)

        time.sleep(0.25)


if __name__ == "__main__":
    main()