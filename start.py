"""Mesh Nexus USB launcher. One dedicated USB gateway per network."""
import argparse
import hashlib
import platform
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

root = Path(__file__).resolve().parent
app = root / "Bridge"
sys.path.insert(0, str(app))
sys.dont_write_bytecode = True
os.environ.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
from usb_ports import WINDOWS, check_selection, discovery, normalize


def run(args):
    subprocess.run(list(map(str, args)), cwd=app, check=True)


def available():
    with socket.socket() as sock:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", 8765))
        except OSError as exc:
            raise ValueError("Port 8765 is busy. Stop the other dashboard console.") from exc


def inputs(label):
    value = input(label + " > ").strip()
    if value.upper() == "Q":
        raise KeyboardInterrupt
    return value


def mapping(ports, old):
    import nexus
    names = [normalize(p) for p in ports]
    if len(set(names)) < 2:
        raise ValueError("Two USB serial devices are needed. Check data cables and companion firmware.")
    windows = all(WINDOWS.fullmatch(name) for name in names)
    new = {}
    for role, label in [("MT", "Meshtastic"), ("MC", "MeshCore USB Companion")]:
        print("\n" + label)
        while True:
            raw = inputs("COM number" if windows else "List number or exact device path")
            if windows:
                port = "COM" + raw if raw.isdecimal() else raw.upper()
            elif raw.isdecimal() and len(raw) <= 5 and 1 <= int(raw) <= len(names):
                port = names[int(raw) - 1]
            else:
                port = raw
            if port in names and port != new.get("MT", {}).get("port"):
                break
            print("Choose a different listed device.")
        while True:
            slot = inputs("Authorized channel index (0-7)")
            if slot in list("01234567"):
                break
        new[role] = dict(transport="usb", port=port, channel=int(slot))
    return nexus.validate_settings(new, old)


def usb(browser):
    from serial.tools import list_ports
    path = app / "config.json"
    cfg = json.loads((path if path.exists() else app / "config.example.json").read_text(encoding="utf-8"))
    print("Close apps using the gateway radios. Connect one at a time to identify each. Q cancels.")
    while True:
        ports = discovery(list_ports.comports())
        for i, (name, device) in enumerate(ports.items(), 1):
            desc = "".join(ch if ch.isprintable() else " " for ch in (device.description or ""))
            print(" " if os.name == "nt" else f" [{i}]", name, desc)
        if len(ports) < 2:
            print(f"Found {len(ports)} eligible ports. Connect two USB gateways with data cables.")
        command = inputs("Type SET to choose radios or press Enter to refresh")
        if command.upper() != "SET" or len(ports) < 2:
            continue
        new = mapping(ports, cfg)
        print("\nCheck your private test channels in each native app.")
        for role in ("MT", "MC"):
            print(role, new[role]["port"], "channel", new[role]["channel"])
        print("Index 0 often means public. Each radio has its own channel list.")
        print("Forwarding starts paused. Manual Send can transmit.")
        print("Live messages are stored locally in plaintext. Keep this folder private.")
        if inputs("Type START to save and connect, or press Enter to reselect").upper() != "START":
            continue
        try:
            check_selection(new, ports, discovery(list_ports.comports()))
        except (FileNotFoundError, ValueError) as exc:
            print(exc)
            continue
        available()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(new, indent=2), encoding="utf-8")
        tmp.replace(path)
        return run([sys.executable, "nexus.py", *browser])


def prepare():
    env = root / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    spec = app / "requirements.txt"
    key = hashlib.sha256(spec.read_bytes() + str((sys.platform, sys.version_info[:2])).encode()).hexdigest()
    flag = env / "ready-usb-v1"
    if not python.exists() or not (env / "pyvenv.cfg").exists():
        run([sys.executable, "-m", "venv", env])
    if not flag.exists() or flag.read_text(encoding="utf-8") != key:
        run([python, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "-r", spec])
    run([python, "-m", "pip", "check"])
    run([python, "preflight.py"])
    flag.write_text(key, encoding="utf-8")
    return python


def main():
    if sys.version_info[:2] not in [(3, 11), (3, 12), (3, 13)]:
        raise ValueError("Use Python 3.11, 3.12 or 3.13.")
    if os.name == "posix":
        os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true", help="Keep the dashboard on localhost without opening a browser")
    parser.add_argument("--usb", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    browser = ["--no-browser"] if args.no_browser else []
    if args.usb:
        return usb(browser)
    print("ANUBIS DARKWATCH    /    MESH NEXUS    /    1.0.0-rc.1")
    print(platform.system(), platform.machine(), " / Python", platform.python_version())
    print("1   Simulator       No radios or packages needed")
    print("2   USB bridge      Two gateway radios. First run downloads Python packages")
    print("3   Test card       Local setup and feedback page")
    print("4   Check USB       Install dependencies and list ports without opening radios")
    print("Q   Quit")
    mode = inputs("Choose 1, 2, 3 or 4")
    if mode == "3":
        import webbrowser
        guide = (root / "START-HERE.html").as_uri()
        print(guide)
        if not args.no_browser:
            webbrowser.open(guide)
        return
    if mode == "4":
        return run([prepare(), "usb_ports.py"])
    if mode not in ("1", "2"):
        return
    available()
    print("Keep this console open. Ctrl+C stops the bridge. Closing the browser leaves it running.", flush=True)
    if mode == "1":
        return run([sys.executable, "nexus.py", "--simulate", *browser])
    run([prepare(), Path(__file__).resolve(), "--usb", *browser])


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
    except Exception as exc:
        print("Stopped", exc)
        print("See START-HERE.html for setup and troubleshooting.")
        sys.exit(1)
