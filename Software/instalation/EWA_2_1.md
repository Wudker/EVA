# E.W.A. 2.1 – aktualizacja działającej pary Raspberry Pi

Na Pi 3 działa ReSpeaker, Mosquitto i klient głosowy. Pi 5 obsługuje kalendarz, interpretuje polecenia i komunikuje się z brokerem przez USB. Node-RED korzysta z Mosquitto bezpośrednio na Pi 3. Rozmowa z Ewą działa również przy wyłączonym Node-RED.

## 1. Aktualizacja

Na PC skopiuj **zawartość folderu EVA** z paczki do swojego repozytorium EVA. Zachowaj istniejące pliki, których nie ma w paczce. Po wypchnięciu zmian na gałąź używaną na obu Pi zakończ rozmowę przez `q` i Enter. Dla tej aktualizacji wystarczą poniższe polecenia. Klucze, token Google, model, dane logowania Wi-Fi i działające połączenie USB zostają na miejscu.

**Pi 5 / EVA-AI**

```bash
cd ~/EVA
git pull --ff-only
python3 Software/instalation/mqtt_topics.py && sudo systemctl restart ewa-brain
python3 Software/instalation/diagnose_mqtt.py
```

Dla podstawowego sterownika powinno być 28 tematów, w tym 15 odczytów i 13 zapisów. Poza tym sprawdź, czy działa połączenie z brokerem i czy sterownik zgłasza `online`. Wyniki `diagnose_mqtt.py` mogą pochodzić z ostatniego stanu zapisanego na brokerze.

**Pi 3 / EVA**

```bash
cd ~/EVA
git pull --ff-only
bash Software/instalation/update_pi3_21.sh
python3 Software/instalation/diagnose_mic.py
python3 Ewa_demo.py
```

Skrypt aktualizuje tylko mikser i Node-RED. Pierwsza instalacja panelu wymaga internetu. Przed zmianami możesz wykonać `bash Software/instalation/update_pi3_21.sh --dry-run`. Aby pominąć instalację panelu, dodaj `--skip-node-red`. Opcja nie zatrzymuje już działającej usługi. Jeśli masz już zainstalowany Node-RED, zobacz punkt 4.

Po sprawdzeniu głosu zamknij klienta, uruchom Pi 3 ponownie i sprawdź raz jeszcze `python3 Software/instalation/diagnose_mic.py`. Przy pierwszej odbudowie karty użyj [pełnej procedury recovery](RECOVERY.md).

## 2. Szybka próba poleceń

Wypowiadaj po jednym poleceniu. Kolor, jasność i zasilanie są osobnymi ustawieniami. Jeśli pasek jest wyłączony, najpierw powiedz „Włącz pasek przy łóżku”. Okres zero daje stałą barwę.

| Powiedz lub wpisz | Wynik |
| --- | --- |
| Co ma dzisiaj w kalendarzu? | Odczyt dzisiejszego planu |
| Co ma w kalendzrzu na jutro? | Odczyt jutrzejszego planu |
| Zgaś wszyskie świata | Wyłączenie obu podstawowych pasków |
| Włącz tylko pasek LED łóżka | Włączenie paska łóżka |
| Ustaw okres oddychania na zero sekund | Światło ciągłe przy łóżku |
| Ustaw niebieski tylko na pasku LED łóżka | Jedna nastawa koloru `0000FF` |
| Ustaw kolor przy łóżku na RGB 255 80 20 | Kolor `FF5014` |
| Ustaw kolor przy łóżku na #30B8FF | Dokładny kolor, wygodny do wpisania |
| Jaki kolor ma pasek przy łóżku? | Odczyt barwy zgłoszonej przez ESP32 |
| Ustaw jasność na półce na 50 procent | Wartość 128 w skali 0–255 |
| Ustaw jasność na półce na 120 z 255 | Bezpośrednia wartość 120 |
| Przyciemnij pasek przy łóżku o dziesięć procent | Zmiana na podstawie ostatniego odczytu |
| Ustaw okres oddychania na cztery sekundy | Zakres 0–10 s |
| Włącz efekt tęczy na półce | Dodaje tęczę do cyklu |
| Wyłącz efekt komety | Usuwa kometę z cyklu, o ile zostaje inny efekt |
| Odczytaj efekt tęczy | Informacja, czy tęcza należy do cyklu |
| Jaki efekt jest teraz na półce? | Nazwa bieżącego efektu |
| Czy sterownik LED jest online? | Dostępność sterownika |
| Co obsługuje SmartRoom? | Lista funkcji z aktualnego katalogu |

Drobne błędy są poprawiane po rozpoznaniu mowy, lokalnie. Dotyczy to wybranych słów i połączeń wyrazów. Pytanie „dlaczego zgaś wszystkie światła” jest traktowane jako pytanie. Korekta nie zamienia „włącz” na „wyłącz”, nie usuwa negacji i nie zmienia dat, liczb ani tytułów wydarzeń. Zapis wydarzenia nadal wymaga potwierdzenia.

**Test bez wysyłania czegokolwiek na broker** działa na PC albo Pi z Pythonem 3.10 lub nowszym. Na Windows możesz użyć `python` zamiast `python3`.

```bash
python3 Software/instalation/mqtt_topics.py --say "ustaw kolor tylko na pasku LED łóżka na niebieski"
python3 Software/instalation/mqtt_topics.py --say "zgaś wszyskie świata"
```

Podgląd obejmuje pełne, samodzielne polecenia MQTT. W działającej Ewie wysyłka zależy także od stanu sterownika. Powtórzenie ustawionej wartości może zwrócić `reported` bez ponownego wysłania. `confirmed` oznacza nowy zgodny stan po wysyłce. `sent_unconfirmed` oznacza brak takiej odpowiedzi. Polecenia są wysyłane z `retain=false`.

## 3. ReSpeaker 2-Mics v2

Na starej instalacji usługa po pierwszym starcie pomijała przywracanie miksera. W 2.1 `ewa-mixer.service` czeka na kartę i odtwarza `/etc/ewa-recovery/mixer.state` przy każdym starcie. Dla tego HAT wybiera Line1L i Line1R, wyłącza wejścia Mic2 i włącza nagrywanie PGA. Zachowuje zapisane wzmocnienie. Przy inicjalizacji z profilu producenta ustawia PCM 65% i PGA 40 na obu kanałach. 40 oznacza wartość surową.

Instalator odkłada rozpoznaną ręczną poprawkę `override.conf` do kopii z datą. Nieznany własny plik pozostaje na miejscu. W razie problemu sprawdź aktywną definicję usługi.

```bash
systemctl cat ewa-mixer
systemctl is-active ewa-mixer
journalctl -u ewa-mixer -b --no-pager -n 40
arecord -l
python3 Software/instalation/diagnose_mic.py
```

Podczas testu mów przez 4 s. Zamknij wcześniej `Ewa_demo.py`, żeby zwolnić urządzenie. Test usuwa składową stałą przy obliczaniu mocy i nie zapisuje głosu na dysku. RMS poniżej 120 w najgłośniejszej ramce oznacza, że dźwięk nie osiągnął minimalnego progu detektora. Sam szum też może przekroczyć próg, dlatego ostatnim testem jest wypowiedzenie komendy.

Po ręcznym dostrojeniu zapisz własną czułość.

```bash
alsamixer -c seeed2micvoicec
sudo bash /usr/local/lib/ewa-recovery/alsa_init.sh --save
```

Tylko w razie utrzymującej się ciszy możesz wymusić docelowe wejścia i PGA 40. Poprzedni zapis zostanie w `/etc/ewa-recovery/mixer.previous`.

```bash
sudo bash /usr/local/lib/ewa-recovery/alsa_init.sh --repair
python3 Software/instalation/diagnose_mic.py
```

## 4. Panel SmartRoom w Node-RED

**Świeża instalacja.** Skrypt instaluje Node-RED 4 w katalogu użytkownika i ustawia automatyczny start usługi `nodered.service`. Używa wbudowanych węzłów HTTP, MQTT i Function. Nowy edytor oraz panel słuchają tylko na Pi 3 pod `127.0.0.1:1880`. Z komputera otwórz tunel w osobnym oknie PowerShell i zostaw je otwarte.

```powershell
ssh -N -L 1880:127.0.0.1:1880 soul@192.168.0.34
```

Otwórz [panel SmartRoom](http://127.0.0.1:1880/ewa) lub [edytor Node-RED](http://127.0.0.1:1880/). Jeśli zmieniłeś adres Pi, użyj jego aktualnej wartości w SSH. Zamknięcie tunelu nie wyłącza Ewy ani usługi. Domyślny broker panelu to Mosquitto na tej samej Pi pod `127.0.0.1:1883`. W przypadku własnego brokera ustaw logowanie w konfiguracji węzła MQTT w edytorze.

**Istniejąca instalacja.** Instalator zachowuje własną usługę lub dane użytkownika i generuje `~/.local/share/ewa-node-red/smartroom.json`. Ten sam przepływ z domyślnym katalogiem jest w paczce w folderze `Node-RED`. Zrób eksport dotychczasowych przepływów, a potem w swoim edytorze wybierz **Import → plik → nowa karta → Deploy**. Jeżeli istnieją już trasy `/ewa`, `/ewa/data` lub `/ewa/set`, usuń konflikt przed wdrożeniem. Nie importuj drugi raz do automatycznie zainstalowanego panelu. Nowy przepływ nie odtwarza układu dawnego panelu bez jego eksportu.

Przyjęcie polecenia przez panel nie potwierdza jeszcze zmiany na pasku. Obok sterowania jest ostatni zgłoszony stan, także z pamięci brokera. Panel odświeża go co 2,5 s. Zmiany wprowadzone w edytorze są chronione przed nadpisaniem przy kolejnej aktualizacji.

```bash
systemctl is-active mosquitto nodered
journalctl -u nodered -b -n 40 --no-pager
free -h
```

Na Pi 3 A+ sprawdź dostępny RAM po uruchomieniu Vosk. Jeżeli potrzebujesz porównać obciążenie, zatrzymaj na próbę sam panel przez `sudo systemctl stop nodered`. Włącz go ponownie przez `sudo systemctl start nodered`.

## 5. Dodanie urządzenia bez zmian w Pythonie

Główny katalog to `Software/Eva-AI/EWA_Brain/config/mqtt_topics.json`. Dla prywatnych dodatków utwórz obok niego `mqtt_extra.local.json`. Git ignoruje ten plik. Poniższy przykład dodaje dwa urządzenia z osobnymi tematami.

```json
{
  "version": 1,
  "entries": {
    "desk_lamp": {
      "name": "Lampka biurkowa",
      "aliases": ["lampkę biurkową", "lampka na biurku", "lampkę na biurku"],
      "type": "switch",
      "payloads": {"0": "OFF", "1": "ON"},
      "set": "dom/biurko/lampka/set",
      "state": "dom/biurko/lampka/state"
    },
    "room_temp": {
      "name": "Temperatura pokoju",
      "aliases": ["temperaturę pokoju", "temperaturę w pokoju"],
      "type": "number",
      "unit": "°C",
      "min": -30,
      "max": 80,
      "state": "dom/pokoj/temperatura"
    }
  }
}
```

Po zmianie na Pi 5 sprawdź katalog i przeładuj Brain.

```bash
python3 Software/instalation/mqtt_topics.py --say "włącz lampkę biurkową" && sudo systemctl restart ewa-brain
```

Powiedz „włącz lampkę na biurku” lub „odczytaj temperaturę w pokoju”. Jeśli dodatek ma się także pojawić w panelu, umieść ten sam lokalny plik na Pi 3. Przykład kopiowania z Pi 5 do domyślnego katalogu Pi 3 po USB, gdy plik docelowy nie zawiera własnych zmian.

```bash
scp Software/Eva-AI/EWA_Brain/config/mqtt_extra.local.json soul@10.77.77.2:EVA/Software/Eva-AI/EWA_Brain/config/
```

Na Pi 3 uruchom `bash Software/instalation/install_nodered.sh`. Własna instalacja lub edytowany przepływ wymaga ręcznego importu wygenerowanej wersji. Jeśli zmiany mają trafiać na obie Pi przez Git, dodaj je w głównym katalogu JSON, wykonaj pull na obu Pi i przeładuj odpowiadające im usługi.

| Pole w JSON | Znaczenie |
| --- | --- |
| `name`, `aliases` | Nazwa i pełne warianty, również z odmianą przez przypadki |
| `type` | `switch`, `level`, `integer`, `number`, `rgb` lub `enum` |
| `state` i `set` | Dokładny temat odczytu i opcjonalny temat zapisu. Brak `set` daje tylko odczyt |
| `payloads` | Opcjonalne pary dla przełącznika. Bez nich obowiązuje `0` i `1`. Stan i polecenie mają ten sam format |
| `min`, `max`, `unit` | Granice dla liczb całkowitych lub rzeczywistych oraz opcjonalna jednostka |
| `values` | Dla `enum` słownik wartości urządzenia i mówionych etykiet |
| `online` | Klucz wpisu `enum` raportującego `online` i `offline`. Pomiń, jeśli brak takiego sygnału |
| `light_target`, `light_role` | Opcjonalny identyfikator obwodu i funkcja. Dodanie np. `"light_target":"desk","light_role":"power"` świadomie włącza lampkę do „wszystkich świateł”. Jasność wymaga `brightness` i typu `level` |
| `keep_one` | Nazwa grupy efektów, z których co najmniej jeden musi pozostać aktywny |

Każdy wpis wymaga osobnego tematu stanu. Format obejmuje pojedyncze wartości tekstowe ASCII. Urządzenia z wielopolowym komunikatem JSON, binarnymi danymi lub bez informacji zwrotnej wymagają osobnego przekształcenia, np. w Node-RED. Katalog odrzuca zduplikowane nazwy i tematy, symbole wieloznaczne oraz nieprawidłowe zakresy. Nowe urządzenia obsługują polecenia z pełną nazwą. Skróty „trochę ciemniej” z zapamiętaniem miejsca dotyczą łóżka i półki.

## 6. SmartRoom i dodatkowy sterownik

Aktualny `SmartRoom_Led_Strip` udostępnia 13 tematów zapisu i 15 odczytu. Kolor RGB można ustawiać dla łóżka. W wersji bazowej ESP32 korzysta z tego samego koloru i okresu podczas efektu oddychania półki. Do pełnej niezależności w tym trybie wgraj na ESP32 osobną zmianę z folderu `SmartRoom` w ZIP. Po zmianie efekt na półce ma własne ustawienia domyślne, biel i 6 s. Pozostałe efekty i tematy MQTT są zachowane.

**Drugi projekt** `SmartRoom_scheme` obsługuje też trzy przełączniki `led_strip`, `lamp` i `main_light`. Włącz je tylko, jeśli używasz tego firmware. Gotowy plik `mqtt_scheme.example.json` skopiuj jako `mqtt_extra.local.json` lub dołącz jego trzy wpisy do istniejącego `entries`. Dla podstawowych LED pozostaw ustawienia domyślne. Przykładowe polecenia to „włącz dodatkowy pasek LED”, „wyłącz lampę warsztatową” i „włącz główne światło”. Ten kontroler publikuje stan po komendzie, więc przed pierwszym raportem możesz zobaczyć brak stanu.

## 7. Kopia i powrót

Po sprawdzeniu sprzętu wykonaj na właściwej Pi `bash Software/instalation/recovery.sh backup pi3` lub `bash Software/instalation/recovery.sh backup pi5`. Zachowaj kopie GPG poza kartami SD. W obu rolach uwzględniono lokalny katalog MQTT. Pi 3 dołącza standardowe pliki `flows*.json`, dane uwierzytelniające przepływów, `.config.runtime.json`, `settings.js`, wykaz pakietów i znacznik instalacji z `~/.node-red`. Przed wykonaniem kopii zakończ edycję i wdróż przepływy. Odtwarzaj tylko własną, zaufaną kopię.

Odtwarzanie automatyczne dotyczy zarządzanej instalacji Ewy na pustej karcie. Przy obcym lub zajętym katalogu pliki są wypakowywane do prywatnego katalogu `~/ewa-node-red-restore-…` do ręcznego importu. Dodatkowe moduły npm, projekty Node-RED, stan kontekstu i niestandardowe ścieżki wymagają osobnej kopii. Starsza kopia bez przepływów nadal działa.

Cofając kod, cofnij odpowiedni commit w repozytorium, zaktualizuj Pi i zrestartuj Brain na Pi 5. Zmiany systemowe Pi 3 pozostają po cofnięciu plików. Nową usługę panelu możesz wyłączyć przez `sudo systemctl disable --now nodered`. Zachowaj `mixer.state` oraz prywatne pliki użytkownika.

## Testy bez sprzętu

```bash
python3 -m unittest discover -s Software/instalation/tests
python3 -m unittest discover -s Software/Eva-hand/tests
cd Software/Eva-AI/EWA_Brain
python3 -m unittest discover -s tests
```

Test funkcji panelu wymaga Node.js. Do uruchomienia pozostałych testów nie jest potrzebna działająca usługa Node-RED. Dokumentacja producenta obejmuje [wersje Node.js](https://nodered.org/docs/faq/node-versions), [konfigurację](https://nodered.org/docs/user-guide/runtime/configuration) i [zabezpieczenie edytora](https://nodered.org/docs/user-guide/runtime/securing-node-red).
