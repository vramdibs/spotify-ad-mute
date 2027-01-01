# Mute during an ad

Install Spotify:

    flatpak install flathub com.spotify.Client

The package `ru.stabilnoitochka.spotifyadmute` is built with `./gradlew :app:assembleDebug`. Gradle 8.7 runs on JDK 17 or 21 (21 is recommended). JDK 25 does not work. If needed, set `JAVA_HOME` or `org.gradle.java.home` in a local `gradle.properties`. The Android SDK directory goes in `local.properties` (`sdk.dir=...`). Sample: [`local.properties.example`](local.properties.example).

`adb install -r` installs the apk into the personal profile. Download: [spotifyadmute-1.0.2.apk](https://github.com/vramdibs/spotify-ad-mute/releases). Shelter is not supported because accessibility settings are required, and there is no icon in the app drawer. The app icon follows the light theme, the dark theme, and the themed monochrome icon.

Android 14 needs two switches.

Accessibility reads the Spotify screen. The package is not from the store, so the row is gray. To unlock it:

1. Settings, Apps, All apps, Spotify ad mute.
2. Three dots, Allow access to settings.
3. Accessibility, Downloaded apps, Spotify ad mute. The switch is no longer gray.
4. Turn the switch on. In the dialog Allow the "Spotify ad mute" service to control your device?, tap Allow.

Notification access is a separate switch. While the shade is in front, an update to an already posted notification does not reach accessibility. The line «Advertisement • 1 of 2» on that pause is read only with this access.

1. Settings, Notifications, Notifications on devices and in apps.
2. Spotify ad mute in the Not allowed list.
3. Turn on Notification access.
4. In the dialog Allow the "Spotify ad mute" app to access notifications?, tap Allow.

Android warns that the package is not from the store. That is expected. Leave the service on in the full-access check: without it, muting stops.

The service lowers the music volume on the ad screen when the player shows a pause timer or a line such as «Advertisement • 1 of 2», including while Spotify is in front. The same line in the notification mutes even if the media session still names the previous song. If the screen is off or the shade is in front, there is no window event. If the notification still says «Advertisement» and the player session changes to a song title, the volume is restored from the session. An Advertisement card in the feed leaves the volume unchanged. Android music is one stream, so another app on that stream can get quieter for the length of the ad. The package has no internet. While Spotify is closed, the service receives no events and does not write the volume.

Check:

- ad screen with a pause timer or «Advertisement • 1 of 2», Spotify in front: the sound is zero, and after the screen the previous volume is back
- a feed card while a track is playing: the volume stays the same
- turn the service off in the middle of an ad: the volume comes back immediately
