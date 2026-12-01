"""Network ports by name, the same way on Windows and macOS.

The name of a port is what netaudio's --interface takes: on macOS the BSD name (en9), on
Windows the adapter's description as ifaddr gives it ("Realtek USB GbE Family Controller").
netaudio's native daemon is the exception on Windows: it wants the connection's friendly
name ("Ethernet 2"), which daemon_name() gives.
Uses ifaddr, which netaudio already depends on, so there is nothing to install. The Mac
scripts keep using ifconfig; Windows has no ifconfig and uses this.
"""
import ipaddress


def _adapters():
    import ifaddr
    return ifaddr.get_adapters()


def _ipv4s(adapter):
    return [ip for ip in adapter.ips if isinstance(ip.ip, str)]


def find(name):
    """The adapter called `name` (its nice name, or its system name), or None."""
    if not name:
        return None
    for a in _adapters():
        if name in (a.nice_name, a.name):
            return a
    for a in _adapters():                 # a Windows friendly name ("Ethernet 2")
        if any(ip.nice_name == name for ip in a.ips):
            return a
    return None


def daemon_name(name):
    """The name netaudio's native daemon knows the port by: on Windows the friendly name
    (ifaddr keeps it on each address), elsewhere the name itself."""
    a = find(name)
    ips = _ipv4s(a) if a else []
    return ips[0].nice_name if ips and ips[0].nice_name else name


def ipv4(name):
    """The port's IPv4 address, or None when it has none (unplugged, disabled, gone)."""
    a = find(name)
    ips = _ipv4s(a) if a else []
    return ips[0].ip if ips else None


def network(name):
    """The port's IPv4 network, e.g. 169.254.0.0/16, or None."""
    a = find(name)
    ips = _ipv4s(a) if a else []
    if not ips:
        return None
    return ipaddress.ip_network(f"{ips[0].ip}/{ips[0].network_prefix}", strict=False)


def index(name):
    """The port's interface index (for IP_UNICAST_IF / IP_BOUND_IF), or None."""
    a = find(name)
    return getattr(a, "index", None) if a else None


def all_ipv4():
    """Every port with an IPv4 address except loopback: [{'name', 'ip', 'prefix'}], wired first."""
    out = []
    for a in _adapters():
        for ip in _ipv4s(a):
            if ip.ip.startswith("127."):
                continue
            out.append({"name": a.nice_name, "ip": ip.ip, "prefix": ip.network_prefix})
            break
    wireless = ("wi-fi", "wifi", "wireless", "wlan", "802.11")
    out.sort(key=lambda i: (any(w in i["name"].lower() for w in wireless), not i["ip"].startswith("169.254."), i["name"]))
    return out


def port_for(address):
    """The name of the port whose network holds `address`, or None."""
    try:
        addr = ipaddress.ip_address(address)
    except ValueError:
        return None
    for a in _adapters():
        for ip in _ipv4s(a):
            if addr in ipaddress.ip_network(f"{ip.ip}/{ip.network_prefix}", strict=False):
                return a.nice_name
    return None
