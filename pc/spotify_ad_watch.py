from enum import Enum
from pathlib import Path
import json
import os
import subprocess
import sys
import threading
import time

try:
    import fcntl
except ImportError:
    fcntl = None


class Decision(Enum):
    NONE = "none"
    NEXT = "next"
    MUTE = "mute"
    UNMUTE = "unmute"


class Watcher:
    def __init__(self):
        self.armed_uri = None
        self.arm_at = None
        self.muted = False
        self.mute_applied = False
        self.in_ad_break = False

    def on_uri(self, uri, now):
        if isinstance(uri, str) and uri.startswith("spotify:ad:"):
            if self.armed_uri != uri:
                self.armed_uri = uri
                self.arm_at = now
                self.muted = True
                self.mute_applied = True
                return Decision.MUTE
            return Decision.NONE
        if isinstance(uri, str) and uri.startswith("spotify:track:"):
            leaving_ad = self.in_ad_break or self.muted
            self.in_ad_break = False
            if self.muted:
                self.muted = False
                self.mute_applied = False
                self.armed_uri = None
                self.arm_at = None
                return Decision.UNMUTE
            if leaving_ad:
                self.armed_uri = None
                self.arm_at = None
                self.mute_applied = False
                return Decision.UNMUTE
        self.armed_uri = None
        self.arm_at = None
        self.mute_applied = False
        return Decision.NONE


def log_line_stamp(line):
    if not line or not line.strip():
        return None
    parts = line.split(None, 1)
    if not parts:
        return None
    token = parts[0]
    if len(token) < 12 or token[2] != ":" or token[5] != ":":
        return None
    return token


class LogCursor:
    def __init__(self):
        self._uri = None
        self._last_track_stamp = None

    def feed(self, line):
        if "track_uri:" in line:
            self._uri = line.split("track_uri:", 1)[1].strip()
            return None
        flag = ad_flag(line)
        stamp = log_line_stamp(line)
        if flag is True and isinstance(self._uri, str) and self._uri.startswith("spotify:ad:"):
            if (
                stamp
                and self._last_track_stamp
                and stamp < self._last_track_stamp
            ):
                return None
            return self._uri
        if flag is False and isinstance(self._uri, str) and self._uri.startswith("spotify:track:"):
            if stamp:
                self._last_track_stamp = stamp
            return self._uri
        return None


def is_video_switch_line(line):
    if not line:
        return False
    lower = line.lower()
    compact = lower.replace("-", "").replace("_", "")
    if "switchedtovideo" in compact:
        return True
    if "songvideos" in compact:
        return True
    if "cosmostrackplayer" in compact and "start command" in lower:
        return True
    return False


def ad_flag(line):
    lower = line.lower()
    if "ad: yes" in lower or "ad: true" in lower:
        return True
    if "ad: no" in lower or "ad: false" in lower:
        return False
    return None


def decide_after(watcher, uri, now, sleep_fn, read_again_fn):
    del sleep_fn, read_again_fn
    decision = watcher.on_uri(uri, now)
    if decision is Decision.MUTE:
        watcher.in_ad_break = True
        return [Decision.MUTE]
    return [decision]


LOG_PATH = Path.home() / ".var/app/com.spotify.Client/data/spotify-ad.log"
AD_POLL_SLEEP = 0.03
IDLE_POLL_SLEEP = 0.2
MUTE_ENFORCER_INTERVAL = 0.5
ALIVE_CHECK_INTERVAL = 5.0
MPRIS_POLL_INTERVAL = 1.0
SINK_IDS_TTL = 2.0
LOG_TAIL_BYTES = 524_288


class TtlCache:
    """Memoize a zero-argument lookup for at most ttl seconds.

    Every cache miss spawns a subprocess (flatpak ps, playerctl, pactl), and
    each pactl call registers a new PipeWire client. That churn wakes
    pipewire-pulse on every loop tick, so lookups are throttled instead of
    being repeated at the poll rate.
    """

    def __init__(self, fetch, ttl, clock=time.monotonic):
        self._fetch = fetch
        self._ttl = ttl
        self._clock = clock
        self._value = None
        self._stamp = None
        self._primed = False

    def get(self):
        now = self._clock()
        if not self._primed or now - self._stamp >= self._ttl:
            self._value = self._fetch()
            self._stamp = now
            self._primed = True
        return self._value

    def invalidate(self):
        self._primed = False
        self._value = None


SPOTIFY_FLATPAK_APP_ID = "com.spotify.Client"


def spotify_sink_ids(sink_inputs):
    found = []
    for item in sink_inputs:
        props = item.get("properties") or {}
        binary = props.get("application.process.binary", "")
        name = props.get("application.name", "")
        node = props.get("node.name", "")
        media = props.get("media.name", "")
        portal = props.get("pipewire.access.portal.app_id", "")
        if (
            binary == "spotify"
            or name == "Spotify"
            or node == "spotify"
            or media == "Spotify"
            or portal == SPOTIFY_FLATPAK_APP_ID
        ):
            found.append(int(item["index"]))
    return found


def build_spotify_argv(log_mode, log_path):
    argv = ["flatpak", "run", "com.spotify.Client"]
    if log_mode:
        argv.append("--log-file=%s" % log_path)
        argv.append("--debug-level=1")
    return argv


def truncate_log(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")


def uri_from_mpris_line(line):
    text = line.strip()
    if text.startswith("spotify:ad:") or text.startswith("spotify:track:"):
        return text
    if text.startswith("/com/spotify/track/"):
        return "spotify:track:" + text.rsplit("/", 1)[-1]
    if text.startswith("/com/spotify/ad/"):
        return "spotify:ad:" + text.rsplit("/", 1)[-1]
    return None


def trackid_from_dbus_metadata(text):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "mpris:trackid" not in line:
            continue
        for follow in lines[index + 1 : index + 6]:
            stripped = follow.strip()
            if "string" not in stripped:
                continue
            quoted = stripped.rsplit("string", 1)[-1].strip().strip('"')
            uri = uri_from_mpris_line(quoted)
            if uri:
                return uri
    return None


def read_mpris_track_uri(runner=subprocess.run):
    completed = runner(
        ["playerctl", "-p", "spotify", "metadata", "mpris:trackid"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 0:
        return uri_from_mpris_line(completed.stdout)
    completed = runner(
        [
            "dbus-send",
            "--session",
            "--print-reply",
            "--dest=org.mpris.MediaPlayer2.spotify",
            "/org/mpris/MediaPlayer2",
            "org.freedesktop.DBus.Properties.Get",
            "string:org.mpris.MediaPlayer2.Player",
            "string:Metadata",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return trackid_from_dbus_metadata(completed.stdout)


def _mute_ad_slot(watcher, uri, now, set_muted, sink_ids_fn):
    decision = watcher.on_uri(uri, now)
    if decision is not Decision.MUTE:
        return False
    for sink_id in sink_ids_fn():
        set_muted(sink_id, True)
    return True


def touch_spotify_mute(set_muted, sink_ids_fn):
    for sink_id in sink_ids_fn():
        set_muted(sink_id, True)


def touch_spotify_unmute(set_muted, sink_ids_fn):
    for sink_id in sink_ids_fn():
        set_muted(sink_id, False)


def spotify_sink_mute_states(sink_inputs=None):
    if sink_inputs is None:
        completed = subprocess.run(
            ["pactl", "-f", "json", "list", "sink-inputs"],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0 or not completed.stdout.strip():
            return []
        payload = json.loads(completed.stdout)
        if isinstance(payload, dict):
            payload = payload.get("sink_inputs") or payload.get("sink-inputs") or []
        sink_inputs = payload
    states = []
    for sink_id in spotify_sink_ids(sink_inputs):
        for item in sink_inputs:
            if int(item.get("index", -1)) != sink_id:
                continue
            states.append((sink_id, bool(item.get("mute"))))
            break
    return states


def sink_input_volume_is_zero(item):
    volume = item.get("volume")
    if not isinstance(volume, dict) or not volume:
        return False
    for channel in volume.values():
        if isinstance(channel, dict):
            value = channel.get("value")
            percent = str(channel.get("value_percent") or "").strip()
            if value not in (0, "0") and percent not in ("0%", "0"):
                return False
        elif channel not in (0, "0", 0.0):
            return False
    return True


def _pactl_set_volume(sink_id, percent):
    subprocess.run(
        ["pactl", "set-sink-input-volume", str(sink_id), str(percent)],
        check=False,
    )


def restore_zero_volume_spotify_sinks(sink_inputs=None, set_volume=None):
    if sink_inputs is None:
        sink_inputs = _fetch_live_sink_inputs()
    if set_volume is None:
        set_volume = _pactl_set_volume
    ids = set(spotify_sink_ids(sink_inputs))
    for item in sink_inputs:
        try:
            sink_id = int(item.get("index", -1))
        except (TypeError, ValueError):
            continue
        if sink_id not in ids:
            continue
        if sink_input_volume_is_zero(item):
            set_volume(sink_id, "100%")


def ensure_spotify_audible(
    set_muted,
    sink_states_fn=spotify_sink_mute_states,
    sink_inputs_fn=None,
    set_volume=None,
):
    for sink_id, muted in sink_states_fn():
        if muted:
            set_muted(sink_id, False)
    if sink_inputs_fn is None:
        restore_zero_volume_spotify_sinks(set_volume=set_volume)
    else:
        restore_zero_volume_spotify_sinks(
            sink_inputs=sink_inputs_fn(), set_volume=set_volume
        )


def should_aggressive_poll(watcher, last_mpris_uri=None):
    del last_mpris_uri
    return watcher.muted or watcher.in_ad_break


class MuteEnforcer:
    def __init__(
        self,
        set_muted,
        sink_ids_fn,
        interval=MUTE_ENFORCER_INTERVAL,
        on_new_sink_input=None,
    ):
        self._set_muted = set_muted
        self._sink_ids_fn = sink_ids_fn
        self._interval = interval
        self._on_new_sink_input = on_new_sink_input
        self._stop = threading.Event()
        self._thread = None
        self._subscribe_thread = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._applied = {}
        self._active = False

    def sync(self, active):
        with self._lock:
            self._active = bool(active)
            if active:
                self._start()

    def shutdown(self):
        with self._lock:
            self._active = False
            self._stop_running()

    def _start(self):
        self._stop.clear()
        if not self._thread or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._loop, name="spotify-ad-mute", daemon=True
            )
            self._thread.start()
        if not self._subscribe_thread or not self._subscribe_thread.is_alive():
            self._subscribe_thread = threading.Thread(
                target=self._subscribe_loop,
                name="spotify-ad-pactl-sub",
                daemon=True,
            )
            self._subscribe_thread.start()

    def _stop_running(self):
        self._active = False
        self._stop.set()
        for attr in ("_thread", "_subscribe_thread"):
            thread = getattr(self, attr)
            setattr(self, attr, None)
            if thread and thread.is_alive():
                thread.join(timeout=0.4)
        self._stop = threading.Event()

    def apply_mute(self):
        """Mute each Spotify sink once, skipping ids already muted by us."""
        for sink_id in self._sink_ids_fn():
            with self._state_lock:
                if self._applied.get(sink_id) is True:
                    continue
            self._set_muted(sink_id, True)
            with self._state_lock:
                self._applied[sink_id] = True

    def clear_state(self):
        """Forget what we muted, so a later ad re-applies the mute."""
        with self._state_lock:
            self._applied.clear()

    def _loop(self):
        while not self._stop.is_set():
            if self._active:
                self.apply_mute()
            self._stop.wait(self._interval)

    def _subscribe_loop(self):
        while not self._stop.is_set():
            if not self._active:
                self._stop.wait(0.1)
                continue
            proc = None
            try:
                proc = subprocess.Popen(
                    ["pactl", "subscribe"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
            except OSError:
                self._stop.wait(0.5)
                continue
            while not self._stop.is_set() and self._active:
                line = proc.stdout.readline() if proc.stdout else ""
                if not line:
                    break
                lower = line.lower()
                if "new" not in lower:
                    continue
                if "sink-input" in lower or "sink input" in lower:
                    if self._on_new_sink_input is not None:
                        self._on_new_sink_input()
                    self.apply_mute()
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    proc.kill()


def _keep_ad_muted(
    watcher, uri, now, set_muted, sink_ids_fn, sleep_fn, enforcer=None
):
    del sleep_fn
    if watcher.armed_uri != uri:
        _mute_ad_slot(watcher, uri, now, set_muted, sink_ids_fn)
    if enforcer is not None:
        enforcer.apply_mute()
    else:
        touch_spotify_mute(set_muted, sink_ids_fn)


def advance_mpris(
    watcher,
    last_mpris_uri,
    read_mpris_fn,
    now,
    sleep_fn,
    next_fn,
    set_muted,
    sink_ids_fn,
    enforcer=None,
):
    """MPRIS is mute-only. Skip (Next) comes from the log pair only."""
    uri = read_mpris_fn()
    if uri is None:
        return last_mpris_uri
    if uri.startswith("spotify:track:"):
        prev_ad = isinstance(last_mpris_uri, str) and last_mpris_uri.startswith(
            "spotify:ad:"
        )
        if (
            uri != last_mpris_uri
            or watcher.muted
            or watcher.in_ad_break
            or prev_ad
        ):
            handle_uri(
                watcher,
                uri,
                now,
                sleep_fn,
                next_fn,
                set_muted,
                sink_ids_fn,
                enforcer=enforcer,
            )
        return uri
    if uri.startswith("spotify:ad:"):
        _keep_ad_muted(
            watcher, uri, now, set_muted, sink_ids_fn, sleep_fn, enforcer=enforcer
        )
        return uri
    return last_mpris_uri


def flatpak_app_running(ps_text, app_id="com.spotify.Client"):
    return app_id in ps_text


def cmdline_has_log(cmd):
    return b"--log-file=" in cmd and b"spotify" in cmd


def ensure_action(running, has_log, lock_free):
    if not lock_free:
        return "busy"
    if running and not has_log:
        return "relaunch"
    if running and has_log:
        return "follow"
    return "launch"


def apply_decision(decision, sink_ids, set_muted, next_fn):
    if decision is Decision.NEXT:
        next_fn()
        return
    if decision is Decision.MUTE:
        for sink_id in sink_ids:
            set_muted(sink_id, True)
        return
    if decision is Decision.UNMUTE:
        for sink_id in sink_ids:
            set_muted(sink_id, False)


def run_child(argv, on_exit):
    proc = subprocess.Popen(argv)
    try:
        return proc.wait()
    finally:
        on_exit()


def session_argv(mpris_seen, log_path):
    if mpris_seen:
        return build_spotify_argv(False, log_path)
    truncate_log(Path(log_path))
    return build_spotify_argv(True, log_path)


def press_next(runner=subprocess.run):
    runner(
        [
            "dbus-send",
            "--session",
            "--type=method_call",
            "--dest=org.mpris.MediaPlayer2.spotify",
            "/org/mpris/MediaPlayer2",
            "org.mpris.MediaPlayer2.Player.Next",
        ],
        check=False,
    )


def reapply_unmute(set_muted, sink_ids_fn, sleep_fn, muted_states_fn=None):
    if muted_states_fn is None:
        muted_states_fn = spotify_sink_mute_states
    for sink_id in sink_ids_fn():
        set_muted(sink_id, False)
    sleep_fn(0.5)
    for sink_id, muted in muted_states_fn():
        if muted:
            set_muted(sink_id, False)


def reapply_mute(set_muted, sink_ids_fn, sleep_fn):
    elapsed = 0.0
    for delay in (0.0, 0.15, 0.4, 1.0, 2.0, 3.0):
        if delay > elapsed:
            sleep_fn(delay - elapsed)
            elapsed = delay
        for sink_id in sink_ids_fn():
            set_muted(sink_id, True)


def handle_video_switch(
    watcher,
    last_mpris_uri,
    set_muted,
    sink_inputs_fn,
    sleep_fn,
    set_volume=None,
    invalidate_fn=None,
    enforcer=None,
):
    if watcher.muted or watcher.in_ad_break:
        return
    if isinstance(last_mpris_uri, str) and last_mpris_uri.startswith("spotify:ad:"):
        return
    if isinstance(last_mpris_uri, str) and last_mpris_uri.startswith("spotify:track:"):
        watcher.muted = False
        watcher.mute_applied = False
        watcher.in_ad_break = False
        watcher.armed_uri = None
        watcher.arm_at = None
    if enforcer is not None:
        enforcer.sync(False)
        enforcer.clear_state()

    def restore():
        inputs = sink_inputs_fn()
        ensure_spotify_audible(
            set_muted,
            sink_states_fn=lambda: spotify_sink_mute_states(inputs),
            sink_inputs_fn=lambda: inputs,
            set_volume=set_volume,
        )

    restore()
    if invalidate_fn is not None:
        invalidate_fn()
    sleep_fn(0.5)
    restore()


def handle_uri(
    watcher, uri, now, sleep_fn, next_fn, set_muted, sink_ids_fn, enforcer=None
):
    for decision in decide_after(watcher, uri, now, sleep_fn, lambda current=uri: current):
        if decision is Decision.UNMUTE:
            if enforcer is not None:
                enforcer.sync(False)
                enforcer.clear_state()
            touch_spotify_unmute(set_muted, sink_ids_fn)
            reapply_unmute(set_muted, sink_ids_fn, sleep_fn)
            continue
        if decision is Decision.MUTE:
            if enforcer is not None:
                enforcer.apply_mute()
            else:
                touch_spotify_mute(set_muted, sink_ids_fn)
            continue
        apply_decision(decision, sink_ids_fn(), set_muted, next_fn)


def apply_historical(watcher, uri, set_muted, sink_ids_fn, sleep_fn, now):
    if isinstance(uri, str) and uri.startswith("spotify:ad:"):
        watcher.armed_uri = uri
        watcher.arm_at = now - 1.0
        watcher.muted = True
        watcher.mute_applied = True
        watcher.in_ad_break = True
        touch_spotify_mute(set_muted, sink_ids_fn)
        return
    if isinstance(uri, str) and uri.startswith("spotify:track:"):
        watcher.muted = False
        watcher.mute_applied = False
        watcher.in_ad_break = False
        watcher.armed_uri = None
        watcher.arm_at = None
        touch_spotify_unmute(set_muted, sink_ids_fn)
        reapply_unmute(set_muted, sink_ids_fn, sleep_fn)


def catch_up_lines(lines, watcher, now, sleep_fn, next_fn, set_muted, sink_ids_fn):
    del next_fn
    cursor = LogCursor()
    last = None
    for line in lines:
        uri = cursor.feed(line)
        if uri:
            last = uri
    if last:
        apply_historical(watcher, last, set_muted, sink_ids_fn, sleep_fn, now)
    return cursor, last


def follow_lines(
    lines,
    now_fn,
    sleep_fn,
    next_fn,
    set_muted,
    sink_ids_fn,
    sink_inputs_fn=None,
    set_volume=None,
):
    watcher = Watcher()
    cursor = LogCursor()
    last_mpris_uri = None
    for line in lines:
        if is_video_switch_line(line):
            handle_video_switch(
                watcher,
                last_mpris_uri=last_mpris_uri,
                set_muted=set_muted,
                sink_inputs_fn=sink_inputs_fn or (lambda: []),
                sleep_fn=sleep_fn,
                set_volume=set_volume,
            )
            continue
        uri = uri_from_mpris_line(line)
        if uri is None and "ad:" not in line and "track_uri:" not in line:
            continue
        if uri is None:
            uri = cursor.feed(line)
        if not uri:
            continue
        handle_uri(watcher, uri, now_fn(), sleep_fn, next_fn, set_muted, sink_ids_fn)
        last_mpris_uri = uri


def first_mpris_uri(lines, elapsed_fn):
    for line in lines:
        uri = uri_from_mpris_line(line)
        if uri:
            return uri
        if elapsed_fn() >= 20:
            return None
    return None


def _pactl_set(sink_id, muted):
    subprocess.run(
        ["pactl", "set-sink-input-mute", str(sink_id), "1" if muted else "0"],
        check=False,
    )


def _fetch_live_sink_inputs():
    completed = subprocess.run(
        ["pactl", "-f", "json", "list", "sink-inputs"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    payload = json.loads(completed.stdout)
    if isinstance(payload, dict):
        payload = payload.get("sink_inputs") or payload.get("sink-inputs") or []
    return payload


def _fetch_live_sink_ids():
    return spotify_sink_ids(_fetch_live_sink_inputs())


_SINK_IDS_CACHE = TtlCache(_fetch_live_sink_ids, SINK_IDS_TTL)


def _live_sink_ids():
    return _SINK_IDS_CACHE.get()


def invalidate_sink_ids():
    _SINK_IDS_CACHE.invalidate()


def release_mute():
    for sink_id in _fetch_live_sink_ids():
        _pactl_set(sink_id, False)


def read_log_tail_lines(path, max_bytes=LOG_TAIL_BYTES):
    path = Path(path)
    if not path.is_file():
        return []
    with open(path, "rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        if size == 0:
            return []
        start = max(0, size - max_bytes)
        handle.seek(start)
        if start > 0:
            handle.readline()
        text = handle.read().decode("utf-8", errors="replace")
    return text.splitlines(keepends=True)


def reconcile_watcher_with_mpris(watcher, read_mpris_fn, set_muted, sink_ids_fn, now):
    """MPRIS overrides stale ad state left by log tail catch-up."""
    uri = read_mpris_fn()
    if isinstance(uri, str) and uri.startswith("spotify:ad:"):
        apply_historical(watcher, uri, set_muted, sink_ids_fn, time.sleep, now)
    elif isinstance(uri, str) and uri.startswith("spotify:track:"):
        apply_historical(watcher, uri, set_muted, sink_ids_fn, time.sleep, now)
    return uri


def follow_log(still_running, log_path, read_mpris_fn=read_mpris_track_uri):
    watcher = Watcher()
    enforcer = MuteEnforcer(
        _pactl_set, _live_sink_ids, on_new_sink_input=invalidate_sink_ids
    )
    mpris_fn = TtlCache(read_mpris_fn, MPRIS_POLL_INTERVAL).get
    alive_fn = cached_still_running
    try:
        _follow_log_loop(watcher, enforcer, alive_fn, log_path, mpris_fn)
    finally:
        enforcer.shutdown()


def _follow_log_loop(watcher, enforcer, still_running, log_path, read_mpris_fn):
    now = time.time()
    tail = read_log_tail_lines(log_path)
    cursor, _last_log_uri = catch_up_lines(
        tail,
        watcher,
        now,
        time.sleep,
        press_next,
        _pactl_set,
        _live_sink_ids,
    )
    last_mpris_uri = reconcile_watcher_with_mpris(
        watcher, read_mpris_fn, _pactl_set, _live_sink_ids, time.time()
    )
    if any(is_video_switch_line(line) for line in tail):
        handle_video_switch(
            watcher,
            last_mpris_uri=last_mpris_uri,
            set_muted=_pactl_set,
            sink_inputs_fn=_fetch_live_sink_inputs,
            sleep_fn=time.sleep,
            set_volume=_pactl_set_volume,
            invalidate_fn=invalidate_sink_ids,
            enforcer=enforcer,
        )
    enforcer.sync(should_aggressive_poll(watcher, last_mpris_uri))
    last_mpris_uri = advance_mpris(
        watcher,
        last_mpris_uri,
        read_mpris_fn,
        time.time(),
        time.sleep,
        press_next,
        _pactl_set,
        _live_sink_ids,
        enforcer=enforcer,
    )
    enforcer.sync(should_aggressive_poll(watcher, last_mpris_uri))
    with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
        handle.seek(0, 2)
        while still_running():
            last_mpris_uri = advance_mpris(
                watcher,
                last_mpris_uri,
                read_mpris_fn,
                time.time(),
                time.sleep,
                press_next,
                _pactl_set,
                _live_sink_ids,
                enforcer=enforcer,
            )
            enforcer.sync(should_aggressive_poll(watcher, last_mpris_uri))
            line = handle.readline()
            if line:
                if is_video_switch_line(line):
                    handle_video_switch(
                        watcher,
                        last_mpris_uri=last_mpris_uri,
                        set_muted=_pactl_set,
                        sink_inputs_fn=_fetch_live_sink_inputs,
                        sleep_fn=time.sleep,
                        set_volume=_pactl_set_volume,
                        invalidate_fn=invalidate_sink_ids,
                        enforcer=enforcer,
                    )
                    enforcer.sync(should_aggressive_poll(watcher, last_mpris_uri))
                    continue
                uri = cursor.feed(line)
                if uri:
                    handle_uri(
                        watcher,
                        uri,
                        time.time(),
                        time.sleep,
                        press_next,
                        _pactl_set,
                        _live_sink_ids,
                        enforcer=enforcer,
                    )
                    if uri.startswith("spotify:track:"):
                        last_mpris_uri = uri
                        ensure_spotify_audible(_pactl_set)
                    enforcer.sync(should_aggressive_poll(watcher, last_mpris_uri))
            else:
                pause = (
                    AD_POLL_SLEEP
                    if should_aggressive_poll(watcher, last_mpris_uri)
                    else IDLE_POLL_SLEEP
                )
                time.sleep(pause)


def spotify_still_running():
    completed = subprocess.run(
        ["flatpak", "ps", "--columns=application"],
        capture_output=True,
        text=True,
        check=False,
    )
    return flatpak_app_running(completed.stdout or "")


_ALIVE_CACHE = TtlCache(spotify_still_running, ALIVE_CHECK_INTERVAL)


def cached_still_running():
    return _ALIVE_CACHE.get()


def invalidate_alive():
    _ALIVE_CACHE.invalidate()


def release_mute_if_spotify_stopped(still_running_fn=None):
    """Avoid unmutes on watcher restart while Spotify is still playing."""
    if still_running_fn is None:
        still_running_fn = spotify_still_running
    if still_running_fn():
        return
    release_mute()


def _run_main_body():
    if spotify_still_running():
        follow_log(spotify_still_running, LOG_PATH)
        return
    log_path = str(LOG_PATH)
    proc = subprocess.Popen(session_argv(False, log_path))
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not spotify_still_running():
            time.sleep(0.2)
        if spotify_still_running():
            follow_log(spotify_still_running, LOG_PATH)
    finally:
        release_mute_if_spotify_stopped()
        if proc.poll() is None:
            proc.wait()


def main():
    lock = acquire_lock()
    if lock is None:
        return
    try:
        _run_main_body()
    finally:
        lock.close()


def any_cmdline_has_log():
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % name, "rb") as handle:
                cmd = handle.read()
        except OSError:
            continue
        if cmdline_has_log(cmd):
            return True
    return False


def acquire_lock():
    path = Path("/run/user/%s/spotify-ad-watch.lock" % os.getuid())
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def ensure():
    lock = acquire_lock()
    if lock is None:
        return
    try:
        action = ensure_action(spotify_still_running(), any_cmdline_has_log(), True)
        if action == "relaunch":
            subprocess.run(["flatpak", "kill", "com.spotify.Client"], check=False)
            deadline = time.monotonic() + 8
            while spotify_still_running() and time.monotonic() < deadline:
                time.sleep(0.2)
            action = "launch"
        if action == "follow":
            try:
                follow_log(spotify_still_running, LOG_PATH)
            finally:
                release_mute_if_spotify_stopped()
            return
        _run_main_body()
    finally:
        lock.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--ensure":
        ensure()
    else:
        main()
