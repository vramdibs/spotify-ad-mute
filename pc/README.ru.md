# Spotify Flatpak

Ярлык запускает обертку вместо голого Flatpak. Системный файл пакета не меняется.

Из корня клона:

    bash pc/install-user-desktop.sh
    systemctl --user enable --now spotify-ad-watch.path

Скрипт пишет пользовательский unit с путём этого клона и ярлык в `~/.local/share/applications`. Если `com.spotify.Client` не установлен, ярлык не пишется, но unit все равно записывается.

Пока плеер закрыт, процесса `spotify_ad_watch.py` нет. При новом запуске без уже открытой сессии обёртка обнуляет `~/.var/app/com.spotify.Client/data/spotify-ad.log` и поднимает Spotify с `--log-file` и `--debug-level=1`.

Глушит по паре в журнале `track_uri` + `ad: yes/no` и по MPRIS (`playerctl` или D-Bus). Next вотчер не шлёт; пропуск вручную: `playerctl -p spotify next`. В брейке опрос около 30 ms; фоновый поток снова ставит mute примерно каждые 500 ms и на новые sink-input PipeWire. При рестарте вотчера mute не снимается, пока Flatpak Spotify ещё открыт.

Каждый поиск, который запускает процесс, ограничен по частоте: вызов `pactl` регистрирует нового клиента PipeWire и будит `pipewire-pulse`. `flatpak ps` идёт не чаще раза в 5 s, `playerctl` — раз в 1 s, `pactl list sink-inputs` — раз в 2 s; список sink-input обновляется досрочно, когда появляется новый. Mute отправляется, только если вотчер ещё не глушил этот sink, поэтому брейк больше не даёт поток процессов `pactl`. Замер на одной машине: было около 4-5 процессов в секунду, стало меньше одного.

Меняется только флаг mute; уровень громкости sink-input после рекламы не переписывается. Файловый lock в `/run/user/$UID/spotify-ad-watch.lock` держит один процесс вотчера: второй запуск с ярлыка или из `spotify-ad-watch.service` тихо выходит.

Режим Video останавливает музыкальный renderer и открывает второй поток Flatpak (`application.name=Chromium`, `pipewire.access.portal.app_id=com.spotify.Client`). Этот поток может появиться с громкостью 0%. Вотчер считает portal-потоки Spotify. По строкам `switched-to-video`, `song_videos` или `CosmosTrackPlayer - start` в журнале снимает mute и поднимает нулевую громкость до 100%. Ненулевой уровень после рекламы по-прежнему не трогается.

Проверка:

- запуск ярлыка, в `ps` есть `spotify_ad_watch.py` и `com.spotify.Client`
- закрыть плеер, через пару секунд `pgrep -f spotify_ad_watch.py` пустой
- на `spotify:ad:` звук Spotify пропадает, звук другого приложения остается
- на `spotify:track:` звук Spotify возвращается
- карточка Advertisement в ленте при обычном треке громкость не меняет
- переключить тот же трек в Video: звук остаётся, без ручного `pactl`
