"""Print the network port the Dante devices are on (the Windows counterpart of dante_iface.sh).

Uses $DANTE_IF if set, as long as that port is up with an IPv4 address. Otherwise it listens
for Dante devices announcing themselves over mDNS (_netaudio-arc._udp) for a moment and picks
the port whose network holds most of them. Prints nothing and exits 1 when no Dante devices
are seen (cable out, network down), so callers can wait and try again.

Also importable: detect() returns the name or None.
"""
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netif  # noqa: E402

SERVICE = "_netaudio-arc._udp.local."


def _device_addresses(listen_s=2.0):
    from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf

    names = set()

    class Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            names.add(name)

        def update_service(self, zc, type_, name):
            names.add(name)

        def remove_service(self, zc, type_, name):
            pass

    zc = Zeroconf(ip_version=IPVersion.V4Only)
    try:
        ServiceBrowser(zc, SERVICE, Listener())
        time.sleep(listen_s)
        addrs = []
        for name in list(names):
            info = zc.get_service_info(SERVICE, name, timeout=800)
            if info:
                addrs += info.parsed_addresses(IPVersion.V4Only)
        return addrs
    finally:
        zc.close()


def detect(chosen=None):
    chosen = chosen if chosen is not None else os.environ.get("DANTE_IF")
    if chosen:
        return chosen if netif.ipv4(chosen) else None
    try:
        addrs = _device_addresses()
    except Exception:
        return None
    ports = Counter(p for p in (netif.port_for(a) for a in addrs) if p)
    return ports.most_common(1)[0][0] if ports else None


if __name__ == "__main__":
    name = detect()
    if not name:
        sys.exit(1)
    print(name)
