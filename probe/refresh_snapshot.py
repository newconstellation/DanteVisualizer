"""Rewrite live_snapshot.json from a fresh read of devices, channels and routes.

The Windows counterpart of refresh_snapshot.sh (same steps, no shell tools). Read-only: one
`netaudio device list` (no metering, nothing that changes a device). The Dante port is found
by dante_iface.py unless DANTE_IF is set.

Environment: DV_DATA, where live_snapshot.json is written (default: this folder). Runs
netaudio with the same Python that runs this script.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dante_iface  # noqa: E402
import netif  # noqa: E402


def main():
    data = os.environ.get("DV_DATA") or HERE
    iface = dante_iface.detect()
    if not iface:
        return 1                        # no Dante devices visible: keep the last snapshot
    env = dict(os.environ, DANTE_IF=iface, DANTE_IP=netif.ipv4(iface) or "",
               PYTHONPATH=os.path.join(HERE, "shim"), PYTHONUTF8="1")
    py = sys.executable
    with tempfile.TemporaryDirectory() as tmp:
        raw = os.path.join(tmp, "raw_device_list.json")
        with open(raw, "wb") as out:
            r = subprocess.run([py, "-m", "netaudio", "--no-color", "--interface", iface, "--timeout", "3",
                                "-o", "json", "device", "list"], stdout=out, stderr=subprocess.DEVNULL, env=env)
        if r.returncode != 0:
            return r.returncode
        r = subprocess.run([py, os.path.join(HERE, "split_device_list.py"), raw, tmp], env=env)
        if r.returncode != 0:
            return r.returncode
        with open(raw, encoding="utf-8") as f:
            if not json.load(f).get("dante"):
                return 1
        return subprocess.run([py, os.path.join(HERE, "build_snapshot.py"), tmp, os.path.join(data, "live_snapshot.json")],
                              env=env, stdout=subprocess.DEVNULL).returncode


if __name__ == "__main__":
    sys.exit(main())
