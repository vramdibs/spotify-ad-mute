# Spotify Flatpak: mute during an ad

The launcher starts a wrapper instead of plain Flatpak. The package file on the system stays as it is.

From the clone root:

    bash pc/install-user-desktop.sh
    systemctl --user enable --now spotify-ad-watch.path

The script writes a user unit with this clone's path and a launcher in `~/.local/share/applications`. If `com.spotify.Client` is not installed, the launcher is skipped and the unit is still written.

While the player is closed, there is no `spotify_ad_watch.py` process. On a fresh launch without an existing session, the wrapper truncates `~/.var/app/com.spotify.Client/data/spotify-ad.log` and starts Spotify with `--log-file` and `--debug-level=1`.

Detection uses the log pair `track_uri` plus `ad: yes/no` and MPRIS (`playerctl` or D-Bus) for mute only. The watcher does not press Next; skip ads manually with `playerctl -p spotify next` if you want. During an ad break the loop polls about every 30 ms; a background thread re-applies mute about every 500 ms and reacts to new PipeWire sink-inputs. On watcher restart, mute is not released while Spotify is still open.

Every lookup that spawns a process is throttled, because each `pactl` call registers a new PipeWire client and wakes `pipewire-pulse`. `flatpak ps` runs at most once per 5 s, `playerctl` once per 1 s, `pactl list sink-inputs` once per 2 s; the sink list is refreshed early when a new sink-input appears. The mute flag is sent only when the sink is not already muted by the watcher, so an ad break no longer produces a stream of `pactl` processes. Measured on one host: about 4-5 subprocesses per second before, under 1 per second after.

Only the mute flag is toggled; sink-input volume is left unchanged when an ad ends. A file lock in `/run/user/$UID/spotify-ad-watch.lock` keeps a single watcher: a second start from the desktop launcher or from `spotify-ad-watch.service` exits quietly.

Video mode stops the music renderer and opens a second Flatpak stream (`application.name=Chromium`, `pipewire.access.portal.app_id=com.spotify.Client`). That stream can appear at volume 0%. The watcher treats portal streams as Spotify. On `switched-to-video`, `song_videos`, or `CosmosTrackPlayer - start` in the log it unmutes them and raises a zero volume to 100%. A non-zero level after an ad is still left as it is.

Check:

- start the launcher; `ps` shows `spotify_ad_watch.py` and `com.spotify.Client`
- close the player; after a couple of seconds `pgrep -f spotify_ad_watch.py` is empty
- on `spotify:ad:` the Spotify sound goes away and another application's sound stays
- on `spotify:track:` the Spotify sound comes back
- an Advertisement card in the feed during a normal track leaves the volume unchanged
- switch the same track to Video: sound stays, without a manual `pactl` volume change
