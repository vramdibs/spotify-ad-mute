# Spotify Flatpak

Ярлык запускает обертку вместо голого Flatpak. Системный файл пакета не меняется.

Из корня клона:

    bash pc/install-user-desktop.sh
    systemctl --user enable --now spotify-ad-watch.path

Скрипт пишет пользовательский unit с путём этого клона и ярлык в `~/.local/share/applications`. Если `com.spotify.Client` не установлен, ярлык не пишется, но unit все равно записывается.

Пока плеер закрыт, процесса `spotify_ad_watch.py` нет. При новом запуске без уже открытой сессии обёртка обнуляет `~/.var/app/com.spotify.Client/data/spotify-ad.log` и поднимает Spotify с `--log-file` и `--debug-level=1`.

Глушит и жмёт Next по паре в журнале: `track_uri` и `ad: yes/no`. MPRIS (`playerctl` или D-Bus) без строки в журнале только глушит, Next не шлёт — кратковременный `spotify:ad` в метаданных во время трека не перескакивает очередь.

Проверка:

- запуск ярлыка, в `ps` есть `spotify_ad_watch.py` и `com.spotify.Client`
- закрыть плеер, через пару секунд `pgrep -f spotify_ad_watch.py` пустой
- на `spotify:ad:` звук Spotify пропадает, звук другого приложения остается
- на `spotify:track:` звук Spotify возвращается
- карточка Advertisement в ленте при обычном треке громкость не меняет
