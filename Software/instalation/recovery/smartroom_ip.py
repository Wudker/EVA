#!/usr/bin/python3
"""Adres brokera na domowym Wi-Fi. NetworkManager nadal prowadzi DHCP, DNS i trasę."""
import fcntl
import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path

IFACE, ADDRESS = "wlan0", "192.168.0.34/24"
HOST = ADDRESS.split("/")[0]
NETWORK = ipaddress.ip_interface(ADDRESS).network
LABEL = IFACE + ":ewa"
HOME_SSID = Path("/etc/ewa-recovery/home-ssid")


def decision(addresses, ssid, homes, enroll=False):
    own = any(a.get("label") == LABEL for a in addresses)
    local = [a for a in addresses if a.get("label") != LABEL and
             (a["local"] == HOST or
              ipaddress.ip_interface(f"{a['local']}/{a['prefixlen']}").network == NETWORK)]
    if not ssid or not local or (homes and ssid not in homes and not enroll):
        return "remove" if own else "skip"
    if own or any(a["local"] == HOST for a in local):
        return "present"
    return "probe"


def main(args, enroll=False):
    if len(args) != 2 or args[0] != IFACE or args[1] not in ("up", "dhcp4-change", "reapply", "down"):
        return
    if not Path("/sys/class/net", IFACE).exists():
        return
    device = json.loads(subprocess.check_output(["ip", "-j", "-4", "addr", "show", "dev", IFACE]))
    addresses = device[0]["addr_info"] if device else []
    uid = os.environ.get("CONNECTION_UUID") or subprocess.check_output(
        ["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", IFACE], text=True).strip()
    ssid = b""
    if args[1] != "down" and uid and uid != "--":
        ssid = subprocess.check_output(["nmcli", "-e", "no", "-g", "802-11-wireless.ssid",
                                        "connection", "show", "uuid", uid]).rstrip(b"\n")
    homes = HOME_SSID.read_bytes().splitlines() if HOME_SSID.exists() else []
    action = decision(addresses, ssid, homes, enroll)
    if action == "remove":
        subprocess.run(["ip", "-4", "addr", "del", ADDRESS, "dev", IFACE], check=True)
    if action == "probe":
        result = subprocess.run(["arping", "-q", "-D", "-c", "3", "-w", "4", "-I", IFACE, HOST])
        if result.returncode:
            print("SmartRoom: adres .34 zajęty lub błąd ARP. Pozostawiono DHCP.", file=sys.stderr)
            return
        subprocess.run(["ip", "-4", "addr", "add", ADDRESS, "dev", IFACE, "label", LABEL], check=True)
    if ssid not in homes and action in ("probe", "present"):
        temporary = HOME_SSID.with_suffix(".tmp")
        temporary.write_bytes(b"\n".join([*homes, ssid]) + b"\n")
        os.replace(temporary, HOME_SSID)
        HOME_SSID.chmod(0o600)


if __name__ == "__main__":
    with open("/run/ewa-smartroom-ip.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        main(sys.argv[1:3], sys.argv[3:] == ["--enroll"])
