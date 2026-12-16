# Mesh Nexus

**Anubis Darkwatch · USB beta v0.5.0-beta.1**

Mesh Nexus connects one Meshtastic channel to one MeshCore channel through a computer. You can try both directions in the simulator before connecting any hardware. For a live bridge, the computer runs the software and each network has its own USB radio.

**[Raspberry Pi setup](docs/raspberry-pi.md)** · [Beta notes](CHANGELOG.md) · [Portable receiver project](https://github.com/anubisdarkwatch/Nexus-GO)

![Mesh Nexus dashboard in simulator mode with forwarding paused](docs/dashboard.png)

## What you need

Use a browser and [64-bit Python 3.11, 3.12 or 3.13](https://www.python.org/downloads/) with venv support. Python 3.12 is a good starting point. Run as your regular user. Test on private channels with permission from both groups.

| Host | Start from the extracted folder | Typical USB ports |
| --- | --- | --- |
| macOS, Apple silicon or Intel | Open Terminal and run `sh start.sh` | `/dev/cu.usbmodem…`, `/dev/cu.SLAB_USBtoUART` |
| Linux, x86-64 | Open a terminal and run `sh start.sh` | `/dev/ttyUSB0`, `/dev/ttyACM0` |
| Raspberry Pi OS, 64-bit | `sh start.sh` on desktop or [headless via SSH](docs/raspberry-pi.md) | Same as Linux |
| Windows 10 or 11 x64 | `Start Beta.bat` | `COM7`, `COM15` |

The kit includes the simulator and USB bridge. Linux has automated and virtual serial coverage. macOS and Pi are preview targets awaiting physical testers. Bluetooth and network radios are outside this test plan.

| Goal | Radios | Equipment |
| --- | ---: | --- |
| Try the dashboard and forwarding rules | 0 | The simulator runs with Python alone. |
| Connect both networks | 2 | One Meshtastic radio with serial API access and one MeshCore **USB Companion** radio. Connect both by USB data cable. Use suitable antennas. |
| Confirm delivery over the air in both directions | 4 total | Add a separate client radio on each network. Friends can supply these and use their usual apps. |

One operator runs the bridge for the group. Nexus GO, Nano Vision, a Tab5 and a Bluetooth adapter are all optional. Keep the gateway radios on their native firmware.

## First run

1. Extract the entire ZIP into a new writable folder. Open **START-HERE.html** locally for the step-by-step test instructions and feedback form.
2. Run the launcher above and choose **1** for the simulator. Keep the console open. If the browser does not open, visit [the local dashboard](http://127.0.0.1:8765/).
3. With forwarding paused, enter `PAUSE-01` and select **Simulate MT RX**. You should see an incoming message with no corresponding MeshCore send.
4. Select **Enable forwarding**. Simulate MT RX with `SIM-A-02`. Look for `[NEXUS MT]` on MeshCore. Wait six seconds and simulate MC RX with `SIM-B-03`. Look for `[NEXUS MC]` on Meshtastic. Repeat the same MC input once to check duplicate blocking.
5. Pause forwarding. Press **Ctrl+C in the console** to stop the app. Closing the browser leaves it running.

## Connect real radios

Use dedicated, opt-in test channels. Tell participants that messages and displayed sender names can cross networks. Agree on a single operator for this channel pair to avoid loops.

1. In the native apps, set the correct region and check that the gateway and test client on each side share that network's radio and channel settings. Record each gateway's test channel index. The indices may differ. Avoid public channels and check slot 0 carefully.
2. Close any serial monitors, web clients or apps using the gateway radios. Choose **4** to install the USB dependencies and check available ports without opening them. Then launch again with **2**. First use needs internet access and creates an isolated virtual environment.
3. Type **SET**. Pick the Meshtastic port first, then the MeshCore port. On Mac or Linux use the numbered list or the exact device path. On Windows enter the COM number. Choose different devices and enter each test channel index from 0 to 7. Check the summary and type **START**. The launcher asks again each run so a changed port assignment is easy to catch.
4. Wait until both radios show **Connected**. Automatic forwarding starts paused. **Manual Send can still transmit.**
5. Enable forwarding. Send a short, unique test message from the independent Meshtastic node. Have the MeshCore tester confirm receipt. Wait at least six seconds, then reverse direction. A submitted send only confirms handoff to the local radio. Check delivery on the other client.
6. Pause forwarding and stop the console with **Ctrl+C**.

## Privacy and feedback

Live mode stores readable messages in `Bridge/history.sqlite3` and settings in `Bridge/config.json`. Keep the working folder private. Share the original download link. Use option **3** for the local test card and review the feedback text before sharing it. Leave out message contents, names, locations, keys, serial numbers and configuration files.

On Linux, compare your groups from `id -nG` with the device group from `ls -l /dev/ttyACM0` using the actual port. Ask your administrator for serial access if needed. If a port disappears, check the USB data cable, driver and companion firmware. If port 8765 is busy, stop the previous console. This is an unsigned beta. Keep system security protections enabled.

[Developer checks](READ-ME.txt) · [Sample settings](Bridge/config.example.json) · [File checksums](SHA256SUMS.txt)

Bridge concept inspired by [Akita Engineering](https://github.com/AkitaEngineering/Akita-Meshtastic-Meshcore-Bridge). Bundled fonts include their individual license files in the Bridge folder.
