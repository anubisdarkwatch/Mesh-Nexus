"""USB port names and discovery. Nothing here opens or probes a radio."""
import os
import re
import stat
import sys

WINDOWS = re.compile(r"COM[1-9][0-9]{0,3}", re.I | re.ASCII)
LINUX = re.compile(r"/dev/tty(?:USB|ACM)[0-9]+")
MAC = re.compile(r"/dev/cu\.[A-Za-z0-9_+.-]{1,200}")
MAC_USB = re.compile(r"/dev/cu\.(?:usb|wchusb|SLAB_USB|CP210|FTDI|SiliconLabs)", re.I)


def normalize(port):
    """Only Windows names are case-insensitive."""
    if not isinstance(port, str):
        raise ValueError("Invalid serial port")
    port = port.strip()
    if WINDOWS.fullmatch(port):
        return port.upper()
    if LINUX.fullmatch(port) or (MAC.fullmatch(port) and "bluetooth" not in port.lower()):
        return port
    raise ValueError("Choose a listed USB serial port")


def discovery(entries, platform=None):
    platform = platform or sys.platform
    ports = {}
    for info in entries:
        try:
            name = normalize(info.device)
        except ValueError:
            continue
        if platform == "win32" and WINDOWS.fullmatch(name):
            pass
        elif platform.startswith("linux") and LINUX.fullmatch(name):
            pass
        elif platform == "darwin" and MAC.fullmatch(name):
            if info.vid is None and not MAC_USB.match(name):
                continue
        else:
            continue
        # Keep hardware serial numbers out of the saved configuration.
        ports[name] = info
    return dict(sorted(ports.items()))


def check_access(name):
    if os.name == "nt":
        return
    if not stat.S_ISCHR(os.lstat(name).st_mode):
        raise ValueError(f"{name} is not a serial device")
    if not os.access(name, os.R_OK | os.W_OK):
        raise PermissionError(f"Access denied for {name}. Check USB permissions in START-HERE.html.")


def fingerprint(info):
    return (info.vid, info.pid, info.serial_number, info.location)


def check_selection(settings, before, current):
    for role in ("MT", "MC"):
        name = settings[role]["port"]
        if name not in current or name not in before or fingerprint(before[name]) != fingerprint(current[name]):
            raise ValueError(f"{role} changed or disconnected. Refresh and reselect the radios.")
        check_access(name)


def report():
    from serial.tools import list_ports
    ports = discovery(list_ports.comports())
    print(f"Found {len(ports)} candidate serial ports. No radios opened.")
    for name in ports:
        try:
            check_access(name)
            print(name, "listed" if os.name == "nt" else "read/write permitted")
        except (OSError, ValueError) as exc:
            print(name, exc)
    if len(ports) < 2:
        print("The live bridge needs two USB gateways. You can still use the simulator.")


if __name__ == "__main__":
    report()
