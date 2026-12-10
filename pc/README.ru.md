# Spotify Flatpak

Ярлык запускает обертку вместо голого Flatpak. Системный файл пакета не меняется.

Из корня клона:

    bash pc/install-user-desktop.sh
    systemctl --user enable --now spotify-ad-watch.path

Скрипт пишет пользовательский unit с путём этого клона и ярлык в `~/.local/share/applications`. Если `com.spotify.Client` не установлен, ярлык не пишется, но unit все равно записывается.

Пока плеер закрыт, процесса `spotify_ad_watch.py` нет. При новом запуске без уже открытой сессии обёртка обнуляет `~/.var/app/com.spotify.Client/data/spotify-ad.log` и поднимает Spotify с `--log-file` и `--debug-level=1`.

Глушит по паре в журнале `track_uri` + `ad: yes/no` и по MPRIS (`playerctl` или D-Bus). Next вотчер не шлёт; пропуск вручную: `playerctl -p spotify next`. В брейке опрос около 30 ms; фоновый поток снова ставит mute примерно каждые 10 ms и на новые sink-input PipeWire. При рестарте вотчера mute не снимается, пока Flatpak Spotify ещё открыт.

Меняется только флаг mute; уровень громкости sink-input после рекламы не переписывается. Файловый lock в `/run/user/$UID/spotify-ad-watch.lock` держит один процесс вотчера: второй запуск с ярлыка или из `spotify-ad-watch.service` тихо выходит.

Проверка:

- запуск ярлыка, в `ps` есть `spotify_ad_watch.py` и `com.spotify.Client`
- закрыть плеер, через пару секунд `pgrep -f spotify_ad_watch.py` пустой
- на `spotify:ad:` звук Spotify пропадает, звук другого приложения остается
- на `spotify:track:` звук Spotify возвращается
- карточка Advertisement в ленте при обычном треке громкость не меняет
