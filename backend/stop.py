"""Stop only the listener belonging to this checkout."""

from pathlib import Path

import psutil

root = Path(__file__).resolve().parents[1]
for sock in psutil.net_connections(kind="tcp4"):
    if sock.status != psutil.CONN_LISTEN or sock.laddr.port != 8765 or not sock.pid:
        continue
    proc = psutil.Process(sock.pid)
    args = proc.cmdline()
    if Path(proc.cwd()).resolve() != root or not any(
        x in args for x in ("backend.server", "backend.launch")
    ):
        raise SystemExit("Port belongs to another program")
    if (
        input("This clears the in-memory scan. Export first. Type STOP to stop: ")
        == "STOP"
    ):
        proc.terminate()
        proc.wait(10)
        print("Stopped.")
    break
else:
    print("Service is not running.")
