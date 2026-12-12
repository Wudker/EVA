# Odbudowa E.W.A. z GitHuba i zmiana Wi-Fi

Raspberry Pi 3 A+ (`EVA`) obsługuje ReSpeaker i broker SmartRoom. Raspberry Pi 5 (`EVA-AI`) obsługuje Brain, Piper i awaryjny hotspot. Polecenia poniżej uruchamiaj jako zwykły użytkownik w głównym katalogu repozytorium. Instalator sam wywołuje `sudo`.

## Aktualizacja działającej E.W.A. do 2.1

Zacznij od [krótkiej aktualizacji 2.1](EWA_2_1.md). Wystarczy skopiować zawartość katalogu EVA z ZIP do repozytorium i wykonać opisane tam kroki na Pi 5 i Pi 3.

## Pełna reinstalacja usług na działających malinkach

1. Na PC skopiuj pliki z folderu EVA w ZIP do katalogu z `Ewa_demo.py`, `Software/` i `Hardware/`. Zatwierdź pliki z paczki i wypchnij commit na swój GitHub.
2. Zakończ rozmowę z Ewą. Na **Pi 3**, przez SSH z domowej sieci, wykonaj poniższe polecenia.

```bash
cd ~/EVA
git pull --ff-only
bash Software/instalation/recovery.sh pi3
```

3. Na **Pi 5** wykonaj poniższe polecenia. Zapisz wyświetlone przez ostatnie polecenie hasło hotspotu na telefonie lub w menedżerze haseł.

```bash
cd ~/EVA
git pull --ff-only
bash Software/instalation/recovery.sh pi5
sudo cat /etc/ewa-recovery/ap.pass
```

Jeżeli repo jest w innym miejscu, przejdź do katalogu zwracanego przez `git rev-parse --show-toplevel`. Opcja `--dry-run` wyświetla operacje przed instalacją. Ponowne uruchomienie instalatora naprawia usługi i instaluje pliki z bieżącego checkoutu. Profil USB, prywatne ustawienia oraz istniejący model `ewa` są wykorzystywane przy kolejnych uruchomieniach.

Starsze kopie aplikacji mogły mieć klucze, bazę SQLite, model Vosk i ustawienia audio obok katalogu `Software/`. Instalator kopiuje brakujące dane do nowych ścieżek. Wirtualne środowisko Vosk powstaje w docelowym katalogu. Z katalogu głównego Pi 3 uruchamiasz jak dotychczas `python3 Ewa_demo.py`.

## Wspólny klucz obu malin

Jeśli działające wcześniej sterowanie LED przez Ewę nadal odpowiada, obie malinki mają już wspólny `api.key`. Na nowej parze Pi 5 generuje klucz podczas instalacji i kopiuje go na Pi 3, jeśli ma już zaufane połączenie SSH po USB bez pytania o hasło. Porównaj pliki bez wyświetlania ich treści. Na **Pi 5** wykonaj:

```bash
cd ~/EVA
sha256sum Software/Eva-AI/EWA_Brain/config/api.key
ssh soul@10.77.77.2 'sha256sum ~/EVA/Software/Eva-hand/api.key'
```

Gdy plik na Pi 3 nie istnieje albo sumy są różne, skopiuj klucz aktualnej Pi 5 poniższym poleceniem. Konto `soul` i katalog `~/EVA` odpowiadają dotychczasowej instalacji.

```bash
scp -p Software/Eva-AI/EWA_Brain/config/api.key soul@10.77.77.2:EVA/Software/Eva-hand/api.key
```

## Zmiana routera z telefonu

1. Pi 5 przez 10 minut próbuje dołączyć do zapisanych sieci. Sprawdza połączenie Wi-Fi i lokalny adres IPv4. Awaria internetu u operatora przy działającym Wi-Fi nie uruchamia hotspotu.
2. Połącz telefon z **EWA-Setup** za pomocą zapisanego hasła. Telefon może poprosić o pozostanie w sieci bez internetu. W przeglądarce otwórz **http://192.168.77.1**.
3. Wpisz nazwę i hasło do domowego Wi-Fi, po czym wybierz **Sprawdź i połącz**. Formularz obsługuje domowe sieci WPA Personal z hasłem, w tym WPA2 i tryb mieszany WPA2/WPA3. Sieci firmowe 802.1X i logowanie przez stronę operatora wymagają osobnej konfiguracji.
4. Gdy USB i wspólny klucz działają, Pi 3 sprawdza uwierzytelnienie i adres z DHCP, podczas gdy telefon dalej widzi formularz. Po nieudanej próbie możesz poprawić dane. Komunikat obejmuje również brak zasięgu albo odpowiedzi DHCP, bo router nie zawsze podaje przyczynę.
5. Po potwierdzeniu Pi 5 przełącza własne radio na router. Wtedy telefon rozłącza się z hotspotem. Jeśli lokalna próba zawiedzie, **EWA-Setup wraca** i ponownie pokazuje formularz. Każda malinka utrwala swój profil po potwierdzonym połączeniu. Starsze zapisane sieci nadal mogą służyć do połączenia.
6. Przy wyłączonej Pi 3 Pi 5 sama testuje hasło. Po udanej próbie zapamiętuje identyfikator profilu i ponawia przekazanie po USB, gdy Pi 3 wróci. Po odpowiedzi odmownej Pi 3 można również wybrać **Sprawdź na samej Pi 5**. Dane między malinami są szyfrowane wspólnym kluczem przez prywatny kabel.
7. Jeśli router wróci bez zmiany hasła, a do hotspotu nie jest podłączony telefon, Pi 5 co 5 minut daje NetworkManagerowi 45 sekund na powrót do zapisanej sieci.

## SmartRoom i statyczny adres

| Połączenie | Adres |
| --- | --- |
| ESP32 → Mosquitto na Pi 3 w domowym Wi-Fi | `192.168.0.34:1883` |
| Pi 5 → Mosquitto na Pi 3 przez USB | `10.77.77.2:1883` |
| Pi 3 → Brain i Piper na Pi 5 przez USB | `10.77.77.1:8000` i `10.77.77.1:8001` |

Na sieci `192.168.0.0/24` Pi 3 zachowuje działający adres `.34` albo dodaje go jako drugi stały adres na `wlan0`. Dodatkowy adres pozwala zachować bramę, DNS i dotychczasową sesję SSH, gdy router przydzielił inny adres przez DHCP. Skrypt sprawdza `.34` przez ARP. Przy zajętym adresie działa dotychczasowe połączenie. W routerze zarezerwuj `192.168.0.34` dla MAC Wi-Fi Pi 3 lub wyłącz ten adres z puli DHCP. MAC pokaże `cat /sys/class/net/wlan0/address`.

Zapamiętywana jest pierwsza odpowiednia sieć oraz kolejne sieci wskazane przez formularz i potwierdzone na Pi 3. W obcej podsieci, np. `192.168.1.0/24`, nowy profil korzysta z DHCP. Pi 3 i Pi 5 nadal porozumiewają się po USB. Aby istniejące ESP32 działały po wymianie routera bez zmiany firmware, ustaw w nowym routerze tę samą podsieć, nazwę Wi-Fi i hasło. Dane zapisane w ESP32 są niezależne od formularza Ewy.

Na świeżym systemie broker dopuszcza sposób logowania używany przez sterownik LED i ogranicza port 1883 do ruchu lokalnego, prywatnych adresów IPv4 przez `wlan0` oraz Pi 5 przez USB. Istniejące ustawienia uwierzytelnienia Mosquitto mają pierwszeństwo. Pi 5 dostaje domyślnie adres brokera przez USB. Poprzedni adres `192.168.0.34` instalator zastępuje adresem USB po sprawdzeniu dostępności portu. Własny broker z logowaniem można wskazać przez `python3 Software/instalation/configure_mqtt.py --host 10.77.77.2`.

## Kopie na wypadek awarii karty SD

Po sprawdzeniu działającej konfiguracji wykonaj na **każdej malince** właściwe polecenie. Powtarzaj po zmianie routera, poziomów audio lub istotnych danych. GnuPG poprosi o hasło do kopii. Pi 3 na krótko zatrzyma broker, żeby zapisać spójną bazę Mosquitto.

```bash
# Pi 3
cd ~/EVA
bash Software/instalation/recovery.sh backup pi3
```

```bash
# Pi 5
cd ~/EVA
bash Software/instalation/recovery.sh backup pi5
```

**Skopiuj pliki na PC.** Przykład w Windows PowerShell, gdy obie nazwy `.local` są osiągalne:

```powershell
New-Item -ItemType Directory -Force "$HOME\EWA-kopie" | Out-Null
scp "soul@EVA.local:ewa-backups/ewa-recovery-pi3-*.gpg" "$HOME\EWA-kopie"
scp "soul@EVA-AI.local:ewa-backups/ewa-recovery-pi5-*.gpg" "$HOME\EWA-kopie"
```

| Kopia | Zawartość |
| --- | --- |
| Pi 3 | Profile sieciowe NetworkManager, domowe SSID SmartRoom, konfiguracja i baza Mosquitto, klucz API, `audio.local.json`, stan miksera ReSpeakera, lokalny katalog MQTT i standardowe pliki użytkownika Node-RED opisane w [wersji 2.1](EWA_2_1.md) |
| Pi 5 | Profile sieciowe, hasło hotspotu, klucz API, konfiguracja MQTT wraz z lokalnymi rozszerzeniami, token Google Calendar, baza rozmów SQLite, projekty, instrukcje i lokalny Modelfile, jeśli jest dostępny |

Wagi Ollamy i modele głosowe są pobierane ponownie. Gdy brakuje lokalnego Modelfile, kopia próbuje zidentyfikować tag zainstalowanego modelu bazowego po dokładnie tym samym pliku wag. Własny plik GGUF lub samodzielnie zbudowany model bez dostępnego źródła wymaga osobnego zapisania wag. Pełny obraz karty zachowuje również wersję OS, dodatkowe programy i modyfikacje poza Ewą.

## Powrót po awarii

1. Nagraj Raspberry Pi OS Lite z NetworkManagerem. Dla Pi 5 wybierz 64-bit. W Raspberry Pi Imager ustaw konto `soul`, SSH, kraj Wi-Fi i początkową działającą sieć. Zachowaj nazwy `EVA` / `EVA-AI` oraz dotychczasowy przewód USB i osobne zasilanie. Na pustej karcie instalator potrzebuje dostępu do pakietów i repozytorium.
2. Jeśli masz kopię, skopiuj ją z PC na odpowiednią malinkę, np. przez `scp` do `~/recovery.gpg`. Na świeżej karcie wstępnie skonfigurowany SSH powinien mieć nowy odcisk klucza hosta.
3. Zaloguj się na odbudowywaną Pi i pobierz najnowszy commit.

```bash
sudo apt update && sudo apt install -y git
cd ~
git clone https://github.com/Wudker/EVA.git
cd ~/EVA
```

4. Uruchom odpowiednie polecenie. Przed przywróceniem instalator zapisze dodatkową szyfrowaną kopię bieżących plików. Wybierz hasło również dla tej kopii.

```bash
# Na nowej Pi 3
bash Software/instalation/recovery.sh pi3 --restore ~/recovery.gpg
sudo reboot
```

```bash
# Na nowej Pi 5
bash Software/instalation/recovery.sh pi5 --restore ~/recovery.gpg
```

Bez kopii pomiń `--restore ~/recovery.gpg`. Świeża Pi 3 uruchamia gadget `dwc2/g_ether`, adres USB i overlay `respeaker-2mic-v2_0` po restarcie. Dla HAT v2 z kodekiem TLV320AIC3104 przygotowuje sterownik z systemu lub buduje go przy użyciu DKMS i nagłówków działającego kernela. Przy pierwszym starcie bez zapisanych poziomów ustawia profil producenta, PCM 65% i PGA 40 na obu kanałach. Przy każdym starcie wybiera Line1 i włącza nagrywanie. Kolejne strojenie wykonasz przez `alsamixer -c seeed2micvoicec`. Na Pi 5 bez kopii używany jest domyślny model obecnego instalatora. Do odzyskania kalendarza potrzebny jest token z kopii albo ponowna autoryzacja w `Software/instalation/authorize_calendar_pc.py`.

Po strojeniu zapisz wynik przez `sudo bash /usr/local/lib/ewa-recovery/alsa_init.sh --save`. Na świeżej Pi 3 instalowany jest też panel Node-RED dostępny przez tunel SSH. Aby go pominąć, uruchom recovery z opcją `--skip-node-red`. Szczegóły importu i przywracania są w [instrukcji 2.1](EWA_2_1.md).

## Sprawdzenie po ponownym uruchomieniu

**Pi 3**

```bash
cd ~/EVA
ip -br -4 addr
systemctl is-active mosquitto ewa-wifi-peer.socket ewa-mixer
python3 Software/instalation/diagnose_mic.py
arecord -l
aplay -l
ping -c 2 10.77.77.1
python3 Ewa_demo.py --check
```

**Pi 5**

```bash
cd ~/EVA
systemctl is-active ewa-wifi ewa-start.socket
python3 Software/instalation/doctor.py --role pi5
python3 Software/instalation/diagnose_mqtt.py
```

W razie problemu z hotspotem sprawdź `journalctl -u ewa-wifi -n 40 --no-pager` na Pi 5. Na Pi 3 stan brokera i miksera pokaże `journalctl -u mosquitto -u ewa-mixer -n 40 --no-pager`. Próbę awarii domowej sieci najłatwiej wykonać przez czasowe wyłączenie Wi-Fi routera, zachowując połączenie USB. W formularzu wpisz najpierw celowo błędne hasło, popraw je i po restarcie sprawdź zapisany profil oraz działanie LED.
