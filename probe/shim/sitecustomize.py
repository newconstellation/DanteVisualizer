# Force every IPv4 socket onto the Dante interface via IP_BOUND_IF (macOS).
# Needed because macOS can have a 169.254/16 route on several interfaces; unbound sends
# go out the wrong one and fail with "No route to host". Active only when DANTE_IF is set.
# Windows has the same problem with several link-local ports; there it uses IP_UNICAST_IF.
import os, socket, sys
_IFNAME = os.environ.get("DANTE_IF")
if _IFNAME and sys.platform == "win32":
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import netif
        _IDX = netif.index(_IFNAME)
        del sys.path[0]
    except Exception:
        _IDX = None
    if _IDX:
        _IP_UNICAST_IF = 31
        _VALUE = socket.htonl(_IDX)     # IPv4 wants the index in network byte order
        _orig = socket.socket.__init__
        def _init(self, family=-1, type=-1, proto=-1, fileno=None):
            _orig(self, family, type, proto, fileno)
            if fileno is None and self.family == socket.AF_INET:
                try: self.setsockopt(socket.IPPROTO_IP, _IP_UNICAST_IF, _VALUE)
                except OSError: pass
        socket.socket.__init__ = _init
elif _IFNAME:
    try:
        _IDX = socket.if_nametoindex(_IFNAME)
    except OSError:
        _IDX = None
    if _IDX:
        _IP_BOUND_IF = 25
        _orig = socket.socket.__init__
        def _init(self, family=-1, type=-1, proto=-1, fileno=None):
            _orig(self, family, type, proto, fileno)
            if fileno is None and self.family == socket.AF_INET:
                try: self.setsockopt(socket.IPPROTO_IP, _IP_BOUND_IF, _IDX)
                except OSError: pass
        socket.socket.__init__ = _init
