"""NetworkManager on the local radio. Credentials stay in D-Bus messages."""
import hashlib
import re
import time
import uuid

NM = "org.freedesktop.NetworkManager"
WIFI = "802-11-wireless"
SEC = WIFI + "-security"
IFACE = "wlan0"
AP_IP = "192.168.77.1"
AP_NAME = "EWA-Setup"
AP_UUID = "581c9940-5dc8-478a-9c89-25fb29b3851e"
TIMEOUT = 45


def validate(ssid, password):
    if not isinstance(ssid, str) or not 1 <= len(ssid.encode()) <= 32 or any(ord(c) < 32 for c in ssid):
        raise ValueError("Nazwa Wi-Fi musi mieć od 1 do 32 bajtów.")
    if ssid == AP_NAME:
        raise ValueError("Podaj nazwę sieci routera.")
    if not isinstance(password, str) or not (8 <= len(password.encode()) <= 63 or
                                               re.fullmatch(r"[a-fA-F0-9]{64}", password)):
        raise ValueError("Podaj hasło WPA Personal (8–63 bajty albo klucz szesnastkowy).")
    if any(ord(c) < 32 for c in password):
        raise ValueError("Hasło zawiera znak sterujący.")


class Wifi:
    def __init__(self):
        import dbus  # python3-dbus from Raspberry Pi OS
        self.dbus = dbus
        self.bus = dbus.SystemBus()
        self.manager = self.iface("/org/freedesktop/NetworkManager", "")
        self.settings = self.iface("/org/freedesktop/NetworkManager/Settings", ".Settings")

    def iface(self, path, suffix):
        return self.dbus.Interface(self.bus.get_object(NM, path), NM + suffix)

    def prop(self, path, suffix, name):
        obj = self.bus.get_object(NM, path)
        return self.dbus.Interface(obj, "org.freedesktop.DBus.Properties").Get(NM + suffix, name)

    def device(self):
        return self.manager.GetDeviceByIpIface(IFACE)

    def active(self):
        """Return (profile UUID, IPv4, infrastructure) for this radio only."""
        device = self.device()
        if self.prop(device, ".Device", "State") != 100:
            return "", "", False
        active = self.prop(device, ".Device", "ActiveConnection")
        config = self.prop(device, ".Device", "Ip4Config")
        if active == "/" or config == "/":
            return "", "", False
        addresses = self.prop(config, ".IP4Config", "AddressData")
        ip = str(addresses[0]["address"]) if addresses else ""
        return (str(self.prop(active, ".Connection.Active", "Uuid")), ip,
                self.prop(device, ".Device.Wireless", "Mode") == 2)

    def activate(self, profile):
        active = self.manager.ActivateConnection(profile, self.device(), "/")
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            state = self.prop(active, ".Connection.Active", "State")
            if state == 2:
                return
            if state in (3, 4):
                break
            time.sleep(0.5)
        raise RuntimeError("Aktywacja Wi-Fi nie powiodła się.")

    def delete(self, path):
        self.iface(path, ".Settings.Connection").Delete()

    def trial(self, ssid, password):
        validate(ssid, password)
        old_id = self.active()[0]
        d = self.dbus
        uid = str(uuid.uuid4())
        name = "EWA Wi-Fi " + hashlib.sha256(ssid.encode()).hexdigest()[:16]
        settings = {"connection": {"type": WIFI, "id": name, "uuid": uid, "interface-name": IFACE,
                                    "autoconnect": d.Boolean(False)},
                    WIFI: {"ssid": d.ByteArray(ssid.encode()), "mode": "infrastructure",
                           "hidden": d.Boolean(True)},
                    SEC: {"key-mgmt": "wpa-psk", "psk": password},
                    "ipv4": {"method": "auto", "may-fail": d.Boolean(False)},
                    "ipv6": {"method": "auto", "may-fail": d.Boolean(True)}}
        path = self.settings.AddConnectionUnsaved(settings)
        try:
            self.activate(path)
            active, ip, station = self.active()
            if active != uid or not station or not ip:
                raise RuntimeError("Brak adresu IPv4 z routera.")
            settings["connection"].update({"autoconnect": d.Boolean(True), "autoconnect-priority": d.Int32(20)})
            self.iface(path, ".Settings.Connection").Update(settings)
        except Exception:
            try:
                self.delete(path)
            finally:
                if old_id:
                    try:
                        self.manager.ActivateConnection(self.settings.GetConnectionByUuid(old_id), self.device(), "/")
                    except self.dbus.DBusException:
                        pass  # The previous AP/profile may already be gone.
            raise
        # Only retire older profiles created by this program for this same SSID.
        for other in self.settings.ListConnections():
            if other != path:
                try:
                    other_settings = self.iface(other, ".Settings.Connection").GetSettings()
                    if (other_settings["connection"]["id"] == name and
                            bytes(other_settings.get(WIFI, {}).get("ssid", b"")) == ssid.encode()):
                        self.delete(other)
                except self.dbus.DBusException:
                    pass
        return uid, ip

    def credentials(self, uid):
        profile = self.iface(self.settings.GetConnectionByUuid(uid), ".Settings.Connection")
        return (bytes(profile.GetSettings()[WIFI]["ssid"]).decode(),
                str(profile.GetSecrets(SEC)[SEC]["psk"]))

    def hotspot(self, password):
        d = self.dbus
        try:
            profile = self.settings.GetConnectionByUuid(AP_UUID)
        except d.DBusException:
            settings = {"connection": {"id": AP_NAME, "type": WIFI, "uuid": AP_UUID,
                                       "interface-name": IFACE, "autoconnect": d.Boolean(False)},
                        WIFI: {"ssid": d.ByteArray(AP_NAME.encode()), "mode": "ap", "band": "bg"},
                        SEC: {"key-mgmt": "wpa-psk", "psk": password, "proto": d.Array(["rsn"], signature="s")},
                        "ipv4": {"method": "shared", "never-default": d.Boolean(True),
                                 "address-data": d.Array([d.Dictionary(
                                     {"address": AP_IP, "prefix": d.UInt32(24)}, signature="sv")], signature="a{sv}")},
                        "ipv6": {"method": "disabled"}}
            profile = self.settings.AddConnectionUnsaved(settings)
        if self.active()[0] != AP_UUID:
            self.activate(profile)

    def release_hotspot(self):
        if self.active()[0] == AP_UUID:
            device = self.device()
            self.manager.DeactivateConnection(self.prop(device, ".Device", "ActiveConnection"))
            obj = self.bus.get_object(NM, device)
            self.dbus.Interface(obj, "org.freedesktop.DBus.Properties").Set(
                NM + ".Device", "Autoconnect", self.dbus.Boolean(True))
            try:
                self.iface(device, ".Device.Wireless").RequestScan(self.dbus.Dictionary({}, signature="sv"))
            except self.dbus.DBusException:
                pass  # NM may already be scanning for saved profiles.
