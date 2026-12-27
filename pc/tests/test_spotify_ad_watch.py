import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from spotify_ad_watch import (
    LOG_PATH,
    Decision,
    LogCursor,
    log_line_stamp,
    Watcher,
    apply_decision,
    build_spotify_argv,
    decide_after,
    first_mpris_uri,
    catch_up_lines,
    follow_lines,
    handle_uri,
    advance_mpris,
    press_next,
    read_mpris_track_uri,
    read_log_tail_lines,
    reconcile_watcher_with_mpris,
    release_mute_if_spotify_stopped,
    run_child,
    session_argv,
    spotify_sink_ids,
    trackid_from_dbus_metadata,
    truncate_log,
    uri_from_mpris_line,
    cmdline_has_log,
    ensure_action,
    flatpak_app_running,
)


def test_first_ad_uri_mutes_once():
    watcher = Watcher()
    assert watcher.on_uri("spotify:ad:a6de110d", now=0.0) is Decision.MUTE
    assert watcher.on_uri("spotify:ad:a6de110d", now=0.2) is Decision.NONE


def test_same_ad_uri_does_not_mute_again():
    watcher = Watcher()
    assert watcher.on_uri("spotify:ad:a6de110d", now=0.0) is Decision.MUTE
    assert watcher.on_uri("spotify:ad:a6de110d", now=1.0) is Decision.NONE


def test_track_after_mute_unmutes():
    watcher = Watcher()
    watcher.on_uri("spotify:ad:a6de110d", now=0.0)
    assert watcher.on_uri("spotify:track:12VRlypMnsX09G2iFGVSs5", now=30.0) is Decision.UNMUTE
    assert watcher.on_uri("spotify:track:12VRlypMnsX09G2iFGVSs5", now=31.0) is Decision.NONE


def test_track_clears_in_ad_break_without_muted_flag():
    watcher = Watcher()
    watcher.in_ad_break = True
    watcher.muted = False
    assert watcher.on_uri("spotify:track:abc", now=1.0) is Decision.UNMUTE
    assert watcher.in_ad_break is False


def test_second_ad_mutes_again():
    watcher = Watcher()
    watcher.on_uri("spotify:ad:a6de110d", now=0.0)
    assert watcher.on_uri("spotify:ad:f71e6526", now=28.0) is Decision.MUTE


def test_log_line_stamp_reads_time_prefix():
    assert log_line_stamp("02:36:12.632 I ad: no") == "02:36:12.632"
    assert log_line_stamp("noise") is None
    assert log_line_stamp("") is None
    assert log_line_stamp("\n") is None


def test_log_cursor_ignores_stale_ad_after_track_in_journal():
    cursor = LogCursor()
    assert cursor.feed("02:36:12.632 I track_uri: spotify:track:abc") is None
    assert cursor.feed("02:36:12.632 I ad: no") == "spotify:track:abc"
    assert cursor.feed("02:35:41.949 I track_uri: spotify:ad:lateid") is None
    assert cursor.feed("02:35:41.949 I ad: yes") is None


def test_log_cursor_pairs_uri_with_ad_flag():
    cursor = LogCursor()
    assert cursor.feed("17:47:57.897 I track_uri: spotify:ad:a6de110d") is None
    assert cursor.feed("17:47:57.897 I ad: yes") == "spotify:ad:a6de110d"
    assert cursor.feed("17:48:53.967 I track_uri: spotify:track:12VRlypMnsX09G2iFGVSs5") is None
    assert cursor.feed("17:48:53.967 I ad: no") == "spotify:track:12VRlypMnsX09G2iFGVSs5"


def test_log_cursor_accepts_true_and_false_ad_flag():
    cursor = LogCursor()
    assert cursor.feed("track_uri: spotify:ad:abc") is None
    assert cursor.feed("        ad: true") == "spotify:ad:abc"
    assert cursor.feed("track_uri: spotify:track:abc") is None
    assert cursor.feed("        ad: false") == "spotify:track:abc"


def test_decide_after_mutes_then_skips_without_waiting():
    watcher = Watcher()
    slept = []

    def sleep_fn(seconds):
        slept.append(seconds)

    actions = decide_after(
        watcher,
        "spotify:ad:a6de110d",
        now=10.0,
        sleep_fn=sleep_fn,
        read_again_fn=lambda: "spotify:ad:a6de110d",
    )
    assert actions == [Decision.MUTE]
    assert slept == []


def test_second_ad_in_break_mutes_without_skip():
    watcher = Watcher()
    assert decide_after(
        watcher,
        "spotify:ad:a6de110d",
        now=0.0,
        sleep_fn=lambda _seconds: None,
        read_again_fn=lambda: None,
    ) == [Decision.MUTE]
    assert decide_after(
        watcher,
        "spotify:ad:f71e6526",
        now=1.0,
        sleep_fn=lambda _seconds: None,
        read_again_fn=lambda: None,
    ) == [Decision.MUTE]


def test_sink_ids_match_spotify_only():
    rows = [
        {"index": 7, "properties": {"application.name": "Firefox", "application.process.binary": "firefox"}},
        {"index": 9, "properties": {"application.name": "Spotify", "application.process.binary": "spotify"}},
    ]
    assert spotify_sink_ids(rows) == [9]


def test_sink_ids_match_pipewire_node_name_without_binary():
    rows = [
        {
            "index": 99,
            "properties": {
                "application.name": "Spotify",
                "node.name": "spotify",
                "media.name": "Spotify",
            },
        },
    ]
    assert spotify_sink_ids(rows) == [99]


def test_sink_ids_match_flatpak_portal_chromium_video():
    rows = [
        {
            "index": 21,
            "properties": {
                "application.name": "Chromium",
                "media.name": "Playback",
                "pipewire.access.portal.app_id": "com.spotify.Client",
            },
        },
    ]
    assert spotify_sink_ids(rows) == [21]


def test_sink_ids_ignore_chromium_without_spotify_portal():
    rows = [
        {
            "index": 8,
            "properties": {
                "application.name": "Chromium",
                "media.name": "Playback",
            },
        },
        {
            "index": 9,
            "properties": {
                "application.name": "Chromium",
                "pipewire.access.portal.app_id": "org.chromium.Chromium",
            },
        },
    ]
    assert spotify_sink_ids(rows) == []


def test_argv_without_log_has_no_debug_flag():
    argv = build_spotify_argv(False, "/tmp/spotify-ad.log")
    assert argv == ["flatpak", "run", "com.spotify.Client"]


def test_argv_with_log_uses_debug_level_1():
    argv = build_spotify_argv(True, "/tmp/spotify-ad.log")
    assert argv == [
        "flatpak",
        "run",
        "com.spotify.Client",
        "--log-file=/tmp/spotify-ad.log",
        "--debug-level=1",
    ]


def test_truncate_log_makes_empty_file(tmp_path):
    path = tmp_path / "data" / "spotify-ad.log"
    path.parent.mkdir()
    path.write_text("old")
    truncate_log(path)
    assert path.read_text() == ""


def test_default_log_path_is_flatpak_data():
    assert str(LOG_PATH).endswith(".var/app/com.spotify.Client/data/spotify-ad.log")


def test_mpris_line_keeps_only_spotify_uri():
    assert uri_from_mpris_line("spotify:ad:a6de110d") == "spotify:ad:a6de110d"
    assert uri_from_mpris_line("spotify:track:12VRlypMnsX09G2iFGVSs5") == "spotify:track:12VRlypMnsX09G2iFGVSs5"
    assert uri_from_mpris_line("/com/spotify/track/4ztqlaGIZgiKzCRjHOn0NT") == "spotify:track:4ztqlaGIZgiKzCRjHOn0NT"
    assert uri_from_mpris_line("/com/spotify/ad/a6de110d") == "spotify:ad:a6de110d"
    assert uri_from_mpris_line("Advertisement") is None


def test_flatpak_ps_sees_spotify_instance():
    assert flatpak_app_running("com.spotify.Client\t120333\t4239102673\n") is True
    assert flatpak_app_running("") is False


def test_log_flag_is_required_for_an_already_open_player():
    assert cmdline_has_log(b"/app/extra/share/spotify/spotify --log-file=/tmp/spotify-ad.log --debug-level=1") is True
    assert cmdline_has_log(b"/app/extra/share/spotify/spotify") is False
    assert ensure_action(True, False, True) == "relaunch"
    assert ensure_action(True, True, True) == "follow"
    assert ensure_action(True, False, False) == "busy"


def test_apply_mute_sets_flag_true():
    calls = []
    apply_decision(
        Decision.MUTE,
        [9],
        set_muted=lambda sink_id, muted: calls.append((sink_id, muted)),
        next_fn=lambda: None,
    )
    assert calls == [(9, True)]


def test_apply_next_does_not_mute():
    calls = []
    sent = []
    apply_decision(
        Decision.NEXT,
        [9],
        set_muted=lambda sink_id, muted: calls.append((sink_id, muted)),
        next_fn=lambda: sent.append("next"),
    )
    assert calls == []
    assert sent == ["next"]


def test_apply_unmute_sets_flag_false():
    calls = []
    apply_decision(
        Decision.UNMUTE,
        [9],
        set_muted=lambda sink_id, muted: calls.append((sink_id, muted)),
        next_fn=lambda: None,
    )
    assert calls == [(9, False)]


def test_run_child_returns_when_process_exits_and_always_calls_on_exit():
    called = []
    code = run_child([sys.executable, "-c", "import sys; sys.exit(0)"], lambda: called.append("exit"))
    assert code == 0
    assert called == ["exit"]


def test_session_without_mpris_truncates_and_enables_log(tmp_path):
    log_path = tmp_path / "spotify-ad.log"
    log_path.write_text("stale")
    argv = session_argv(False, str(log_path))
    assert log_path.read_text() == ""
    assert "--debug-level=1" in argv


def test_session_with_mpris_uri_does_not_create_log(tmp_path):
    log_path = tmp_path / "spotify-ad.log"
    argv = session_argv(True, str(log_path))
    assert argv == ["flatpak", "run", "com.spotify.Client"]
    assert not log_path.exists()


def test_press_next_uses_mpris_method():
    calls = []
    press_next(runner=lambda argv, check: calls.append(argv))
    assert calls[0][-1] == "org.mpris.MediaPlayer2.Player.Next"


def test_follow_lines_mutes_ad_and_unmutes_track():
    muted = []
    follow_lines(
        [
            "spotify:ad:a6de110d",
            "spotify:ad:f71e6526",
            "spotify:track:12VRlypMnsX09G2iFGVSs5",
            "Advertisement",
        ],
        now_fn=lambda: 0.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: None,
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [9],
    )
    assert muted[0] is True
    assert muted[-1] is False


def test_separate_uri_events_still_unmute():
    watcher = Watcher()
    muted = []
    for uri in (
        "spotify:ad:a6de110d",
        "spotify:ad:f71e6526",
        "spotify:track:12VRlypMnsX09G2iFGVSs5",
    ):
        handle_uri(
            watcher,
            uri,
            now=0.0,
            sleep_fn=lambda _seconds: None,
            next_fn=lambda: None,
            set_muted=lambda sink_id, flag: muted.append(flag),
            sink_ids_fn=lambda: [9],
        )
    assert muted.count(True) >= 2
    assert muted[-2:] == [False, False]


def test_reapply_mute_reaches_sink_opened_later():
    from itertools import chain, repeat

    from spotify_ad_watch import reapply_mute

    cleared = []
    waves = chain([[], [14]], repeat([14]))
    reapply_mute(
        set_muted=lambda sink_id, flag: cleared.append((sink_id, flag)),
        sink_ids_fn=lambda: next(waves),
        sleep_fn=lambda _seconds: None,
    )
    assert (14, True) in cleared


def test_unmute_reaches_sink_opened_later():
    from spotify_ad_watch import reapply_unmute

    cleared = []
    reapply_unmute(
        set_muted=lambda sink_id, flag: cleared.append((sink_id, flag)),
        sink_ids_fn=lambda: [4],
        sleep_fn=lambda _seconds: None,
        muted_states_fn=lambda: [(11, True)],
    )
    assert cleared[0] == (4, False)
    assert (11, False) in cleared


def test_catch_up_last_track_unmutes_without_replaying_ads(monkeypatch):
    import spotify_ad_watch as mod

    monkeypatch.setattr(mod, "spotify_sink_mute_states", lambda sink_inputs=None: [])
    watcher = Watcher()
    muted = []
    sent = []
    catch_up_lines(
        [
            "track_uri: spotify:ad:a6de110d",
            "ad: yes",
            "track_uri: spotify:track:12VRlypMnsX09G2iFGVSs5",
            "ad: no",
        ],
        watcher,
        now=100.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: sent.append("next"),
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [9],
    )
    assert sent == []
    assert muted == [False, False]
    assert watcher.muted is False


def test_catch_up_last_ad_mutes_without_next():
    watcher = Watcher()
    muted = []
    sent = []
    catch_up_lines(
        [
            "track_uri: spotify:ad:a6de110d",
            "ad: yes",
        ],
        watcher,
        now=100.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: sent.append("next"),
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [9],
    )
    assert sent == []
    assert muted and all(muted)
    assert watcher.on_uri("spotify:ad:a6de110d", now=101.0) is Decision.NONE
    assert watcher.on_uri("spotify:track:12VRlypMnsX09G2iFGVSs5", now=102.0) is Decision.UNMUTE


def test_first_mpris_uri_returns_track():
    assert first_mpris_uri(["noise", "spotify:track:abc"], lambda: 0) == "spotify:track:abc"


def test_first_mpris_uri_none_after_deadline():
    assert first_mpris_uri(["noise"], lambda: 20) is None


def test_trackid_from_dbus_metadata_parses_ad_path():
    sample = """
       variant       array [
         dict entry(
            string "mpris:trackid"
            variant                string "/com/spotify/ad/345232a89e53486e8bae658afcea6a93"
         )
"""
    assert (
        trackid_from_dbus_metadata(sample)
        == "spotify:ad:345232a89e53486e8bae658afcea6a93"
    )


def test_read_mpris_track_uri_uses_playerctl_output():
    def runner(argv, capture_output, text, check):
        assert argv[:4] == ["playerctl", "-p", "spotify", "metadata"]
        class Result:
            returncode = 0
            stdout = "/com/spotify/ad/abc\n"

        return Result()

    assert read_mpris_track_uri(runner=runner) == "spotify:ad:abc"


def test_advance_mpris_mutes_ad_never_skips():
    watcher = Watcher()
    muted = []
    skipped = []
    last = advance_mpris(
        watcher,
        last_mpris_uri="spotify:track:12VRlypMnsX09G2iFGVSs5",
        read_mpris_fn=lambda: "spotify:ad:a6de110d",
        now=1.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: skipped.append("next"),
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [9],
    )
    assert last == "spotify:ad:a6de110d"
    assert True in muted
    assert skipped == []
    last = advance_mpris(
        watcher,
        last_mpris_uri=last,
        read_mpris_fn=lambda: "spotify:ad:a6de110d",
        now=2.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: skipped.append("next"),
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [9],
    )
    assert skipped == []


def test_advance_mpris_track_change_does_not_skip():
    watcher = Watcher()
    skipped = []
    new_track = "spotify:track:4ztqlaGIZgiKzCRjHOn0NT"
    last = advance_mpris(
        watcher,
        last_mpris_uri="spotify:track:old",
        read_mpris_fn=lambda: new_track,
        now=1.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: skipped.append("next"),
        set_muted=lambda sink_id, flag: None,
        sink_ids_fn=lambda: [9],
    )
    assert last == new_track
    assert skipped == []


def test_read_log_tail_lines_keeps_recent_lines(tmp_path):
    path = tmp_path / "spotify-ad.log"
    path.write_text("old\n" * 50 + "tail track_uri: spotify:ad:x\nad: yes\n")
    tail = read_log_tail_lines(path, max_bytes=64)
    joined = "".join(tail)
    assert "spotify:ad:x" in joined
    assert joined.count("old\n") < 50


def test_reconcile_mpris_overrides_catch_up_unmute():
    watcher = Watcher()
    watcher.muted = False
    muted = []
    uri = reconcile_watcher_with_mpris(
        watcher,
        read_mpris_fn=lambda: "spotify:ad:live",
        set_muted=lambda sink_id, flag: muted.append(flag),
        sink_ids_fn=lambda: [3],
        now=10.0,
    )
    assert uri == "spotify:ad:live"
    assert watcher.muted is True
    assert muted and all(muted)


def test_reconcile_mpris_track_unmutes_after_catch_up_ad():
    watcher = Watcher()
    watcher.on_uri("spotify:ad:stale", now=0.0)
    toggles = []
    uri = reconcile_watcher_with_mpris(
        watcher,
        read_mpris_fn=lambda: "spotify:track:now",
        set_muted=lambda sink_id, flag: toggles.append(flag),
        sink_ids_fn=lambda: [7],
        now=5.0,
    )
    assert uri == "spotify:track:now"
    assert watcher.muted is False
    assert watcher.in_ad_break is False
    assert False in toggles


def test_advance_mpris_same_track_unmutes_when_still_marked_muted():
    watcher = Watcher()
    watcher.on_uri("spotify:ad:a6de110d", now=0.0)
    cleared = []
    track = "spotify:track:12VRlypMnsX09G2iFGVSs5"
    last = advance_mpris(
        watcher,
        last_mpris_uri=track,
        read_mpris_fn=lambda: track,
        now=10.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: None,
        set_muted=lambda sink_id, flag: cleared.append(flag),
        sink_ids_fn=lambda: [4],
    )
    assert last == track
    assert watcher.muted is False
    assert False in cleared


def test_should_aggressive_poll_ignores_stale_mpris_ad():
    from spotify_ad_watch import should_aggressive_poll

    watcher = Watcher()
    watcher.muted = False
    watcher.in_ad_break = False
    assert should_aggressive_poll(watcher, "spotify:ad:a6de110d") is False


def test_sink_input_volume_is_zero_for_silent_channels():
    from spotify_ad_watch import sink_input_volume_is_zero

    silent = {
        "volume": {
            "front-left": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
            "front-right": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
        }
    }
    audible = {
        "volume": {
            "front-left": {"value": 65536, "value_percent": "100%", "db": "0.00 dB"},
            "front-right": {"value": 65536, "value_percent": "100%", "db": "0.00 dB"},
        }
    }
    assert sink_input_volume_is_zero(silent) is True
    assert sink_input_volume_is_zero(audible) is False


def test_restore_zero_volume_only_for_silent_spotify_flatpak_sink():
    from spotify_ad_watch import restore_zero_volume_spotify_sinks

    raised = []
    rows = [
        {
            "index": 21,
            "mute": False,
            "volume": {
                "aux0": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                "aux1": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
            },
            "properties": {
                "application.name": "Chromium",
                "pipewire.access.portal.app_id": "com.spotify.Client",
            },
        },
        {
            "index": 9,
            "mute": False,
            "volume": {
                "front-left": {"value": 40000, "value_percent": "61%", "db": "-12.00 dB"},
                "front-right": {"value": 40000, "value_percent": "61%", "db": "-12.00 dB"},
            },
            "properties": {"application.name": "Spotify"},
        },
        {
            "index": 3,
            "mute": False,
            "volume": {
                "front-left": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
            },
            "properties": {"application.name": "Firefox"},
        },
    ]
    restore_zero_volume_spotify_sinks(
        sink_inputs=rows,
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
    )
    assert raised == [(21, "100%")]


def test_video_switch_line_detected():
    from spotify_ad_watch import is_video_switch_line

    assert is_video_switch_line(
        "19:46:53.295 I [f:1115                          ]     reason_end: switched-to-video"
    )
    assert is_video_switch_line(
        "19:46:53.295 I [f:330                           ]   advance reason: SwitchedToVideo"
    )
    assert is_video_switch_line(
        "20:05:51.005 I [f:251                           ] CosmosTrackPlayer - start command recieved"
    )
    assert is_video_switch_line(
        "20:05:50.846 I [f:331                           ]   feature: song_videos"
    )
    assert is_video_switch_line(
        "20:05:50.846 I [f:1114                          ]     source_end: song_videos"
    )
    assert is_video_switch_line("track_uri: spotify:track:abc") is False
    assert is_video_switch_line(
        "19:49:33.135 I [f:259                           ] CosmosTrackPlayer - stop command recieved"
    ) is False


def test_video_switch_restores_audible_and_retries_after_sink_appears():
    from spotify_ad_watch import handle_video_switch

    watcher = Watcher()
    muted = []
    raised = []
    sleeps = []
    invalidated = []
    waves = [
        [],
        [
            {
                "index": 21,
                "mute": True,
                "volume": {
                    "aux0": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                    "aux1": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                },
                "properties": {
                    "application.name": "Chromium",
                    "pipewire.access.portal.app_id": "com.spotify.Client",
                },
            }
        ],
    ]

    def sink_inputs_fn():
        return waves.pop(0) if waves else [
            {
                "index": 21,
                "mute": False,
                "volume": {
                    "aux0": {"value": 65536, "value_percent": "100%", "db": "0.00 dB"},
                    "aux1": {"value": 65536, "value_percent": "100%", "db": "0.00 dB"},
                },
                "properties": {
                    "application.name": "Chromium",
                    "pipewire.access.portal.app_id": "com.spotify.Client",
                },
            }
        ]

    handle_video_switch(
        watcher,
        last_mpris_uri="spotify:track:abc",
        set_muted=lambda sink_id, flag: muted.append((sink_id, flag)),
        sink_inputs_fn=sink_inputs_fn,
        sleep_fn=lambda seconds: sleeps.append(seconds),
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
        invalidate_fn=lambda: invalidated.append("sinks"),
        enforcer=None,
    )
    assert watcher.muted is False
    assert watcher.in_ad_break is False
    assert (21, False) in muted
    assert (21, "100%") in raised
    assert sleeps == [0.5]
    assert invalidated == ["sinks"]


def test_video_switch_skipped_during_ad():
    from spotify_ad_watch import handle_video_switch

    watcher = Watcher()
    watcher.on_uri("spotify:ad:a6de110d", now=0.0)
    muted = []
    raised = []
    handle_video_switch(
        watcher,
        last_mpris_uri="spotify:ad:a6de110d",
        set_muted=lambda sink_id, flag: muted.append((sink_id, flag)),
        sink_inputs_fn=lambda: [
            {
                "index": 21,
                "mute": True,
                "volume": {
                    "aux0": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                },
                "properties": {
                    "pipewire.access.portal.app_id": "com.spotify.Client",
                },
            }
        ],
        sleep_fn=lambda _seconds: None,
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
        invalidate_fn=lambda: None,
        enforcer=None,
    )
    assert muted == []
    assert raised == []
    assert watcher.muted is True


def test_follow_lines_cosmos_video_start_restores_volume():
    from spotify_ad_watch import follow_lines

    muted = []
    raised = []
    follow_lines(
        [
            "spotify:track:4qg5zN9wjG2LwaTuNE4yaC",
            "20:05:51.005 I CosmosTrackPlayer - start command recieved",
        ],
        now_fn=lambda: 0.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: None,
        set_muted=lambda sink_id, flag: muted.append((sink_id, flag)),
        sink_ids_fn=lambda: [21],
        sink_inputs_fn=lambda: [
            {
                "index": 21,
                "mute": False,
                "volume": {
                    "front-left": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                    "front-right": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                },
                "properties": {
                    "application.name": "Chromium",
                    "pipewire.access.portal.app_id": "com.spotify.Client",
                },
            }
        ],
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
    )
    assert (21, "100%") in raised


def test_follow_lines_video_switch_restores_volume():
    from spotify_ad_watch import follow_lines

    muted = []
    raised = []
    follow_lines(
        [
            "spotify:track:12VRlypMnsX09G2iFGVSs5",
            "19:46:53.295 I     reason_end: switched-to-video",
        ],
        now_fn=lambda: 0.0,
        sleep_fn=lambda _seconds: None,
        next_fn=lambda: None,
        set_muted=lambda sink_id, flag: muted.append((sink_id, flag)),
        sink_ids_fn=lambda: [21],
        sink_inputs_fn=lambda: [
            {
                "index": 21,
                "mute": True,
                "volume": {
                    "aux0": {"value": 0, "value_percent": "0%", "db": "-inf dB"},
                },
                "properties": {
                    "application.name": "Chromium",
                    "pipewire.access.portal.app_id": "com.spotify.Client",
                },
            }
        ],
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
    )
    assert (21, False) in muted
    assert (21, "100%") in raised


def test_ensure_spotify_audible_unmutes_without_raising_nonzero_volume():
    from spotify_ad_watch import ensure_spotify_audible

    muted = []
    raised = []
    ensure_spotify_audible(
        set_muted=lambda sink_id, flag: muted.append((sink_id, flag)),
        sink_states_fn=lambda: [(9, True)],
        sink_inputs_fn=lambda: [
            {
                "index": 9,
                "mute": True,
                "volume": {
                    "front-left": {
                        "value": 40000,
                        "value_percent": "61%",
                        "db": "-12.00 dB",
                    },
                },
                "properties": {"application.name": "Spotify"},
            }
        ],
        set_volume=lambda sink_id, percent: raised.append((sink_id, percent)),
    )
    assert muted == [(9, False)]
    assert raised == []


def test_pactl_set_mute_only_no_volume_command():
    import spotify_ad_watch as mod

    calls = []
    original_run = mod.subprocess.run

    def run_stub(argv, check):
        calls.append(argv)
        class Result:
            returncode = 0

        return Result()

    mod.subprocess.run = run_stub
    try:
        mod._pactl_set(7, True)
        mod._pactl_set(7, False)
    finally:
        mod.subprocess.run = original_run
    assert calls == [
        ["pactl", "set-sink-input-mute", "7", "1"],
        ["pactl", "set-sink-input-mute", "7", "0"],
    ]


def test_reapply_unmute_at_most_two_passes():
    from spotify_ad_watch import reapply_unmute

    sleeps = []
    cleared = []
    reapply_unmute(
        set_muted=lambda sink_id, flag: cleared.append((sink_id, flag)),
        sink_ids_fn=lambda: [3],
        sleep_fn=lambda seconds: sleeps.append(seconds),
        muted_states_fn=lambda: [(5, True)],
    )
    assert sleeps == [0.5]
    assert cleared == [(3, False), (5, False)]


def test_main_exits_when_lock_busy():
    import spotify_ad_watch as mod

    launched = []
    original_popen = mod.subprocess.Popen
    original_acquire = mod.acquire_lock
    mod.subprocess.Popen = lambda *args, **kwargs: launched.append(True)
    mod.acquire_lock = lambda: None
    try:
        mod.main()
    finally:
        mod.subprocess.Popen = original_popen
        mod.acquire_lock = original_acquire
    assert launched == []


def test_release_mute_skipped_while_spotify_still_running():
    cleared = []
    import spotify_ad_watch as mod

    original = mod._pactl_set
    original_ids = mod._fetch_live_sink_ids
    mod._pactl_set = lambda sink_id, flag: cleared.append(flag)
    mod._fetch_live_sink_ids = lambda: [1]
    try:
        release_mute_if_spotify_stopped(still_running_fn=lambda: True)
        assert cleared == []
        release_mute_if_spotify_stopped(still_running_fn=lambda: False)
        assert cleared == [False]
    finally:
        mod._pactl_set = original
        mod._fetch_live_sink_ids = original_ids


def test_alive_check_cached_within_interval():
    from spotify_ad_watch import TtlCache

    clock = [0.0]
    calls = []

    def fetch():
        calls.append(1)
        return True

    cache = TtlCache(fetch, ttl=5.0, clock=lambda: clock[0])
    assert cache.get() is True
    assert cache.get() is True
    assert len(calls) == 1
    clock[0] = 4.9
    cache.get()
    assert len(calls) == 1
    clock[0] = 5.1
    cache.get()
    assert len(calls) == 2


def test_alive_cache_invalidate_forces_next_lookup():
    from spotify_ad_watch import TtlCache

    calls = []

    def fetch():
        calls.append(1)
        return True

    cache = TtlCache(fetch, ttl=60.0, clock=lambda: 0.0)
    cache.get()
    cache.invalidate()
    cache.get()
    assert len(calls) == 2


def test_enforcer_does_not_reapply_unchanged_mute():
    from spotify_ad_watch import MuteEnforcer

    calls = []
    enforcer = MuteEnforcer(
        set_muted=lambda sink_id, flag: calls.append((sink_id, flag)),
        sink_ids_fn=lambda: [9],
        interval=0.01,
    )
    enforcer.apply_mute()
    enforcer.apply_mute()
    assert calls == [(9, True)]
    enforcer.clear_state()
    enforcer.apply_mute()
    assert calls == [(9, True), (9, True)]


def test_enforcer_invalidates_sink_ids_cache_on_new_sink_input():
    from spotify_ad_watch import MuteEnforcer

    invalidated = []
    enforcer = MuteEnforcer(
        set_muted=lambda sink_id, flag: None,
        sink_ids_fn=lambda: [],
        on_new_sink_input=lambda: invalidated.append("new"),
    )
    # The subscribe loop is the only caller; call the callback path directly.
    enforcer._on_new_sink_input()
    assert invalidated == ["new"]


def test_sink_ids_cache_invalidated_on_new_sink_input():
    import spotify_ad_watch as mod

    calls = []
    original_fetch = mod._fetch_live_sink_ids
    mod._fetch_live_sink_ids = lambda: calls.append(1) or [3]
    try:
        cache = mod.TtlCache(mod._fetch_live_sink_ids, mod.SINK_IDS_TTL)
        assert cache.get() == [3]
        assert cache.get() == [3]
        assert len(calls) == 1
        cache.invalidate()
        assert cache.get() == [3]
        assert len(calls) == 2
    finally:
        mod._fetch_live_sink_ids = original_fetch
