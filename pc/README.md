# Spotify Flatpak: mute during an ad

The launcher starts a wrapper instead of plain Flatpak. The package file on the system stays as it is.

From the clone root:

    bash pc/install-user-desktop.sh
    systemctl --user enable --now spotify-ad-watch.path

The script writes a user unit with this clone's path and a launcher in `~/.local/share/applications`. If `com.spotify.Client` is not installed, the launcher is skipped and the unit is still written.

While the player is closed, there is no `spotify_ad_watch.py` process. On a fresh launch without an existing session, the wrapper truncates `~/.var/app/com.spotify.Client/data/spotify-ad.log` and starts Spotify with `--log-file` and `--debug-level=1`.

Detection uses the log pair `track_uri` plus `ad: yes/no` and MPRIS (`playerctl` or D-Bus) for mute only. The watcher does not press Next; skip ads manually with `playerctl -p spotify next` if you want. During an ad break the loop polls about every 30 ms; a background thread re-applies mute about every 10 ms and reacts to new PipeWire sink-inputs. On watcher restart, mute is not released while Spotify is still open.

Only the mute flag is toggled; sink-input volume is left unchanged when an ad ends. A file lock in `/run/user/$UID/spotify-ad-watch.lock` keeps a single watcher: a second start from the desktop launcher or from `spotify-ad-watch.service` exits quietly.

Check:

- start the launcher; `ps` shows `spotify_ad_watch.py` and `com.spotify.Client`
- close the player; after a couple of seconds `pgrep -f spotify_ad_watch.py` is empty
- on `spotify:ad:` the Spotify sound goes away and another application's sound stays
- on `spotify:track:` the Spotify sound comes back
- an Advertisement card in the feed during a normal track leaves the volume unchanged
