"""Sterowanie obwodami LED SmartRoom i odczyt ich rzeczywistego stanu z MQTT."""
from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from .led_scenes import TOPIC as SCENES

from .light_commands import normalize, parse_command, target_from, raw_brightness

from .topic_catalog import DEFAULT_FILE, TopicCatalog, decode_value, encode_value, spoken_value

try:
    DEFAULT_CATALOG = TopicCatalog(DEFAULT_FILE)
except (OSError, ValueError) as exc:
    logging.error("Niepoprawny katalog MQTT: %s", exc)
    DEFAULT_CATALOG = None

# Zachowaj publiczne nazwy używane przez narzędzia z poprzedniego etapu.
_default_entries = DEFAULT_CATALOG.entries if DEFAULT_CATALOG else {}
AVAILABILITY = _default_entries.get("controller", {}).get("state")
LED_TARGETS = {"bed": "przy łóżku", "shelf": "na półce"}
DEVICES = {key: (label, _default_entries[key + "_power"]["state"].removesuffix("/state"))
           for key, label in LED_TARGETS.items() if key + "_power" in _default_entries}
STATE_TOPICS = list(DEFAULT_CATALOG.states) if DEFAULT_CATALOG else []


def reply(text, status):
    return {"type": "answer", "text": text, "source": "mqtt", "device_status": status}


def read_config(path):
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return validate_config(data)


def validate_config(data):
    if not isinstance(data, dict) or set(data) - {"host", "port", "username", "password"}:
        raise ValueError("Niepoprawny plik mqtt.local.json")
    host = data.get("host", "")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,253}", host):
        raise ValueError("Podaj adres IP lub nazwę istniejącego brokera MQTT")
    port = data.get("port", 1883)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Niepoprawny port MQTT")
    for key in ("username", "password"):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 1024 or any(ord(c) < 32 for c in value):
            raise ValueError("Niepoprawne dane logowania MQTT")
    if data.get("password") and not data.get("username"):
        raise ValueError("Hasło MQTT wymaga nazwy użytkownika")
    return {"host": host, "port": port, "username": data.get("username", ""), "password": data.get("password", "")}


class DisabledLights:
    enabled = False

    def __init__(self, message="Sterowanie LED nie jest skonfigurowane. Uruchom konfigurację MQTT na Pi 5."):
        self.message = message

    def execute(self, command):
        return {"type": "answer", "text": self.message, "source": "mqtt", "device_status": "unavailable"}


def mqtt_client():
    import paho.mqtt.client as mqtt
    options = {"client_id": "ewa-led-" + uuid.uuid4().hex[:12], "clean_session": True}
    if hasattr(mqtt, "CallbackAPIVersion"):
        options["callback_api_version"] = mqtt.CallbackAPIVersion.VERSION2
    return mqtt.Client(**options)


class MQTTLights:
    enabled = True

    def __init__(self, config, client=None, timeout=2.0, catalog=None):
        self.catalog = catalog if catalog is not None else TopicCatalog()
        self.generation = 0
        self.client = client if client is not None else mqtt_client()
        self.timeout = timeout
        self.scene_id = self.scene_ack = None
        self.command_lock = threading.Lock()
        self.condition = threading.Condition()
        self.connected = False
        self.subscribed = False
        self.availability = None
        self.states = {}
        # Keep both edges: /state can return to 0 before the waiting thread runs.
        self.button_receipts = {}
        self.sequence = 0
        if config.get("username"):
            self.client.username_pw_set(config["username"], config.get("password", ""))
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = self.on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)
        self.client.connect_async(config["host"], config.get("port", 1883), keepalive=30)
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason, properties=None):
        with self.condition:
            self.generation += 1
            self.connected = reason == 0
            self.subscribed = False
            self.availability = None
            self.states.clear()
            self.button_receipts.clear()
            if self.connected:
                client.subscribe([(topic, 0) for topic in self.catalog.states] + [(SCENES + "/ack", 0)])
            self.condition.notify_all()

    def on_subscribe(self, client, userdata, mid, reasons, properties=None):
        with self.condition:
            self.subscribed = bool(reasons) and all(not getattr(reason, "is_failure", False)
                                                   and (not isinstance(reason, int) or reason < 128)
                                                   for reason in reasons)
            self.condition.notify_all()

    def on_disconnect(self, client, userdata, *args):
        with self.condition:
            self.connected = self.subscribed = False
            self.availability = None
            self.states.clear()
            self.button_receipts.clear()
            self.condition.notify_all()

    def on_message(self, client, userdata, message):
        if message.topic == SCENES + "/ack":
            if message.retain or len(message.payload) > 128:
                return
            try:
                data = json.loads(message.payload.decode("ascii"))
            except (UnicodeError, ValueError):
                return
            with self.condition:
                if (self.scene_id and isinstance(data, dict) and data.get("id") == self.scene_id
                        and isinstance(data.get("ok"), bool)):
                    self.scene_ack = data["ok"]
                    self.condition.notify_all()
            return
        key = self.catalog.states.get(message.topic)
        if key is None or len(message.payload) > 128:
            return
        entry = self.catalog.entries[key]
        try:
            value = decode_value(entry, message.payload.decode("ascii"))
        except (UnicodeError, ValueError):
            return
        with self.condition:
            if key == "controller":
                self.availability = value
            if key in self.catalog.online_keys and value == "offline":
                for item in self.catalog.entries.values():
                    if item.get("online") == key:
                        self.states.pop(item["state"], None)
            self.sequence += 1
            self.states[message.topic] = (value, self.sequence, bool(message.retain))
            if entry["type"] == "button" and not message.retain:
                if value == 1:
                    self.button_receipts[key] = (self.generation, self.sequence, None)
                elif key in self.button_receipts:
                    generation, started, _ = self.button_receipts[key]
                    self.button_receipts[key] = (generation, started, self.sequence)
            self.condition.notify_all()

    def online(self, entry):
        key = entry.get("online")
        if key is None:
            # Older DeskLamp firmware did not publish availability.
            if entry is self.catalog.entries.get("desk_lamp_button"):
                lamp = self.catalog.entries.get("lamp_controller", {})
                if self.states.get(lamp.get("state"), (None,))[0] == "offline":
                    return "offline"
            return "online"
        state = self.states.get(self.catalog.entries[key]["state"])
        return state[0] if state else None

    def execute(self, command):
        action = command["action"]
        with self.command_lock:
            if action == "scene":
                return self._scene(command["scene"])
            if action in ("read", "write"):
                key = command.get("key")
                if key not in self.catalog.entries:
                    raise ValueError("Nieznana pozycja katalogu MQTT.")
                return self._entry(key, action, command.get("value"))
            target, value = command.get("target"), command.get("value")
            limits = {"adjust_brightness": (-100, 100), "brightness": (0, 255), "power": (0, 1)}
            if target not in (*self.catalog.roles, *LED_TARGETS, "all") or action not in (*limits, "status"):
                raise ValueError("Nieznane polecenie LED.")
            if action in limits:
                low, high = limits[action]
                if type(value) is not int or not low <= value <= high:
                    raise ValueError("Wartość spoza zakresu LED.")
            if target != "all":
                return self._legacy(target, action, value)
            feature = "power" if action in ("power", "status") else "brightness"
            results = {key: self._legacy(key, action, value) for key, roles in self.catalog.roles.items()
                       if feature in roles}
            if not results:
                return reply("Brak pasujących obwodów w katalogu MQTT.", "unavailable")
        statuses = {item["device_status"] for item in results.values()}
        summary = reply(" ".join(item["text"] for item in results.values()),
                        next(iter(statuses)) if len(statuses) == 1 else "partial")
        return {**summary, "devices": results}

    def _scene(self, scene):
        with self.condition:
            self.condition.wait_for(lambda: self.connected and self.subscribed and
                                    self.availability in ("online", "offline"), timeout=self.timeout)
            if not self.connected or not self.subscribed or self.availability != "online":
                return reply("Nie mam połączenia ze sterownikiem LED.", "offline")
            self.scene_id = uuid.uuid4().hex
            self.scene_ack = None
            generation = self.generation
            try:
                payload = json.dumps({**scene, "id": self.scene_id}, separators=(",", ":"))
                info = self.client.publish(SCENES + "/set", payload, qos=0, retain=False)
                if info.rc:
                    return reply("Nie udało się wysłać sceny LED.", "failed")
                self.condition.wait_for(lambda: self.scene_ack is not None or not self.connected
                                        or generation != self.generation or self.availability != "online",
                                        timeout=self.timeout)
                if (self.scene_ack is None or generation != self.generation or not self.connected
                        or self.availability != "online"):
                    return reply("Nie dostałam potwierdzenia sceny od sterownika.", "sent_unconfirmed")
                if not self.scene_ack:
                    return reply("Sterownik odrzucił ustawienia sceny.", "rejected")
                if scene["effect"] == "sleep":
                    return reply("Dobranoc. Śpij dobrze.", "confirmed")
                return reply("Sterownik przyjął scenę.", "confirmed")
            except (ValueError, RuntimeError, OSError):
                return reply("Błąd wysyłania sceny.", "failed")
            finally:
                self.scene_id = None

    def _legacy(self, target, action, value):
        roles = self.catalog.roles.get(target, {})
        power, level = roles.get("power"), roles.get("brightness")
        key = power if action in ("power", "status") else level
        if key not in self.catalog.entries:
            return reply("Brak tej funkcji w bieżącym katalogu MQTT.", "unavailable")
        if action == "status":
            result = self._entry(power, "read")
            with self.condition:
                brightness = self.states.get(self.catalog.entries.get(level, {}).get("state"))
            if result["device_status"] == "reported" and brightness:
                result["text"] = result["text"].rstrip(".") + f", jasność około {round(brightness[0]*100/255)} procent."
            return result
        if action == "adjust_brightness":
            entry = self.catalog.entries[level]
            # Odczyt i ustalenie nowej wartości są szeregowane z innymi komendami.
            with self.condition:
                current = self._entry(level, "read")
                if current["device_status"] != "reported":
                    return current
                step = raw_brightness(abs(value)) * (1 if value >= 0 else -1)
                value = min(255, max(0, self.states[entry["state"]][0] + step))
                return self._entry(level, "write", value)
        return self._entry(key, "write", value)

    def _entry(self, key, action, value=None):
        entry = self.catalog.entries[key]
        if entry["type"] == "button":
            return self._button(key, action, value)
        topic, name = entry["state"], entry["name"]
        if action == "write":
            if "set" not in entry:
                return reply(f"{name} obsługuje tylko odczyt.", "read_only")
            payload = encode_value(entry, value)
            value = decode_value(entry, payload)
        with self.condition:
            self.condition.wait_for(lambda: self.connected and self.subscribed and
                                    (self.online(entry) == "offline" or
                                     (action == "write" and self.online(entry) == "online") or topic in self.states),
                                    timeout=self.timeout)
            if not self.connected or not self.subscribed:
                return reply("Brak połączenia z brokerem MQTT lub dostępu do subskrypcji.", "disconnected")
            online = self.online(entry)
            if online == "offline":
                return reply(f"{name}. Sterownik zgłasza offline.", "offline")
            previous = self.states.get(topic)
            if action == "read":
                if previous is None:
                    return reply(f"{name}. Czekam na pierwszy stan od urządzenia.", "unknown")
                return reply(f"{name}. Ostatni zgłoszony stan to {spoken_value(entry, previous[0])}.", "reported")
            if online is None:
                return reply(f"{name}. Czekam na informację o dostępności sterownika.", "unknown")
            description = spoken_value(entry, value)
            if key == "lamp_angle" and self.states.get("smartroom/workshop/lamp/state", (None,))[0] == 1:
                return reply("Poczekaj na powrót ramienia lampki.", "busy")
            if previous and previous[0] == value and entry["type"] != "rgb":
                return reply(f"{name}. Ostatni zgłoszony stan już odpowiada ustawieniu {description}.", "reported")
            if value == 0 and entry.get("keep_one") and previous and previous[0] == 1:
                others = (self.catalog.entries[k]["state"] for k in self.catalog.groups[entry["keep_one"]] if k != key)
                if all(self.states.get(t, (None,))[0] == 0 for t in others):
                    return reply(f"{name}. Najpierw włącz inny efekt. Jeden musi pozostać aktywny.", "rejected")
            # A repeated colour command exits a running animation even with the same base colour.
            baseline, generation = self.sequence, self.generation
            target = entry.get("light_target")
            mode_topic = self.catalog.entries.get(str(target) + "_current", {}).get("state")
            same_color = entry["type"] == "rgb" and previous and previous[0] == value

            def confirmed():
                state = self.states.get(topic)
                mode = self.states.get(mode_topic)
                fresh = state and state[1] > baseline and not state[2]
                if same_color and mode and mode[0] == "solid" and mode[1] > baseline and not mode[2]:
                    fresh = True
                return (state is not None and state[0] == value and fresh
                        and self.generation == generation and self.connected and self.online(entry) == "online")

            try:
                info = self.client.publish(entry["set"], payload, qos=0, retain=False)
            except (ValueError, RuntimeError, OSError):
                logging.exception("Publikacja MQTT nie powiodła się dla %s", key)
                return reply("Błąd wysyłania polecenia MQTT.", "failed")
            if info.rc != 0:
                return reply("Broker nie przyjął publikacji.", "failed")
            self.condition.wait_for(lambda: confirmed() or not self.connected or self.generation != generation
                                    or self.online(entry) == "offline", timeout=self.timeout)
            if confirmed():
                return reply(f"{name}. Sterownik zgłosił {description}.", "confirmed")
            return reply(f"{name}. Wysłałam polecenie. Brak nowego potwierdzenia stanu.", "sent_unconfirmed")

    def _button(self, key, action, value):
        """One publish, fresh 1→0 acknowledgement, no assumed lamp power state."""
        entry = self.catalog.entries[key]
        name, topic = entry["name"], entry["state"]
        if action == "read":
            return reply(f"{name}. Nie znam stanu światła. Sterownik porusza przyciskiem, "
                         "ale nie mierzy, czy lampka świeci.", "unknown")
        payload = encode_value(entry, value)
        with self.condition:
            self.condition.wait_for(lambda: self.connected and self.subscribed, timeout=self.timeout)
            if not self.connected or not self.subscribed:
                return reply("Brak połączenia z brokerem MQTT lub dostępu do subskrypcji.", "disconnected")
            online = self.online(entry)
            if online != "online":
                return reply(f"{name}. Brak potwierdzonej dostępności sterownika.",
                             "offline" if online == "offline" else "unknown")
            previous = self.states.get(topic)
            if previous and previous[0] == 1:
                return reply(f"{name}. Ostatni stan serwa wskazuje trwające naciśnięcie. "
                             "Czekam na zakończenie; nie wysyłam kolejnego impulsu.", "busy")
            baseline, generation = self.sequence, self.generation

            def accepted():
                receipt = self.button_receipts.get(key)
                return (receipt is not None and receipt[0] == generation and receipt[1] > baseline
                        and self.generation == generation and self.connected
                        and self.online(entry) == "online")

            def completed():
                return accepted() and self.button_receipts[key][2] is not None

            try:
                info = self.client.publish(entry["set"], payload, qos=0, retain=False)
            except (ValueError, RuntimeError, OSError):
                logging.exception("Publikacja przycisku MQTT nie powiodła się dla %s", key)
                return reply("Błąd wysyłania impulsu. Nie ponawiam go automatycznie.", "failed")
            if info.rc != 0:
                return reply("Nie udało się wysłać impulsu. Nie ponawiam go automatycznie.", "failed")
            self.condition.wait_for(lambda: completed() or not self.connected
                                    or self.generation != generation or self.online(entry) == "offline",
                                    timeout=self.timeout)
            if completed():
                return reply(f"{name}. Sterownik potwierdził cykl naciśnięcia przycisku.", "confirmed")
            if accepted():
                return reply(f"{name}. Sterownik rozpoczął naciśnięcie, "
                             "ale nie potwierdził jeszcze zakończenia.", "started")
            return reply(f"{name}. Wysłałam impuls, ale nie otrzymałam potwierdzenia. "
                         "Nie ponawiam go automatycznie.", "sent_unconfirmed")

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()


def load_lights(config):
    if config is None:
        return DisabledLights()
    try:
        return MQTTLights(config)
    except ImportError:
        return DisabledLights("Brakuje modułu MQTT na Pi 5. Zainstaluj python3-paho-mqtt i zrestartuj ewa-brain.")
    except (OSError, ValueError) as exc:
        logging.error("Nie można wczytać katalogu MQTT: %s", exc)
        return DisabledLights("Błąd katalogu MQTT na Pi 5. Sprawdź go przez instalation/mqtt_topics.py.")

