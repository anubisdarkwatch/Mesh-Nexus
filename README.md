# Mesh Nexus

**Anubis Darkwatch · Two networks. One Nexus.**

**[Open Mesh Nexus](https://anubisdarkwatch.github.io/Nexus-GO/nexus.html)** · [Hardware](https://anubisdarkwatch.github.io/Nexus-GO/nexus.html#devices) · [Downloads](https://anubisdarkwatch.github.io/Nexus-GO/nexus.html#downloads) · [Search the field guide](https://anubisdarkwatch.github.io/Nexus-GO/docs.html) · [Web flasher](https://anubisdarkwatch.github.io/Nexus-GO/#flasher)

Mesh Nexus connects one Meshtastic channel and one MeshCore channel. Try the simulator without hardware, or connect two native USB gateway radios to relay messages. For portable packet monitoring and logging, see [Nexus GO](https://github.com/anubisdarkwatch/Nexus-GO).

## Choose a build

| Build | Get started |
| --- | --- |
| [Mesh Nexus USB 1.0.0-rc.1](https://github.com/anubisdarkwatch/Mesh-Nexus/tree/release/v1.0.0) | [Download the candidate](https://github.com/anubisdarkwatch/Mesh-Nexus/archive/refs/heads/release/v1.0.0.zip). Extract into a new folder and run **Start Mesh Nexus.bat** on Windows or `sh start.sh` on macOS and Linux. See the [remaining hardware checks](https://github.com/anubisdarkwatch/Mesh-Nexus/blob/release/v1.0.0/RELEASE-CHECKS.md). |
| [USB 0.6.0](https://anubisdarkwatch.github.io/Nexus-GO/nexus.html#downloads) | [Desktop setup](https://anubisdarkwatch.github.io/Nexus-GO/docs.html#desktop) for Windows, macOS, Linux and Raspberry Pi OS. |
| [Pi 5 + Whisplay Plus preview](https://anubisdarkwatch.github.io/Nexus-GO/docs.html#whisplay) | Use the separate Pi archive and run `sh start-whisplay.sh`. |
| [Original Windows package](https://github.com/anubisdarkwatch/Mesh-Nexus/archive/refs/heads/main.zip) | This main branch still contains v0.4.5-beta.1. The instructions below apply to that version. |

## Windows v0.4.5-beta.1

![Mesh Nexus dashboard in simulator mode with forwarding paused](docs/dashboard.png)

## What you need

Start with 64-bit Windows 10 or 11, a browser and [64-bit Python 3.11 or 3.12](https://www.python.org/downloads/windows/). Install the Python launcher or add Python to PATH.

| Goal | Radios | Equipment |
| --- | ---: | --- |
| Try the dashboard and forwarding rules | 0 | The simulator runs with Python alone. |
| Connect both networks | 2 | One Meshtastic radio with serial API access and one MeshCore **USB Companion** radio. Connect both by USB data cable. Use suitable antennas. |
| Confirm delivery over the air in both directions | 4 total | Add a separate client radio on each network. Friends can supply these and use their usual apps. |

One operator runs the bridge for the group. Nexus GO, Nano Vision, a Tab5 and a Bluetooth adapter are all optional. Keep the gateway radios on their native firmware.

## First run

1. Extract the entire ZIP into a new writable folder. Open **START-HERE.html** locally for the step-by-step test instructions and feedback form.
2. Run **Start Beta.bat** and choose **1** for the simulator. Keep the console open. If the browser does not open, visit [the local dashboard](http://127.0.0.1:8765/).
3. With forwarding paused, enter `PAUSE-01` and select **Simulate MT RX**. You should see an incoming message with no corresponding MeshCore send.
4. Select **Enable forwarding**. Simulate MT RX with `SIM-A-02`. Look for `[NEXUS MT]` on MeshCore. Wait six seconds and simulate MC RX with `SIM-B-03`. Look for `[NEXUS MC]` on Meshtastic. Repeat the same MC input once to check duplicate blocking.
5. Pause forwarding. Press **Ctrl+C in the console** to stop the app. Closing the browser leaves it running.

## Connect real radios

Use dedicated, opt-in test channels. Tell participants that messages and displayed sender names can cross networks. Agree on a single operator for this channel pair to avoid loops.

1. In the native apps, set the correct region and check that the gateway and test client on each side share that network's radio and channel settings. Record each gateway's test channel index. The indices may differ. Avoid public channels and check slot 0 carefully.
2. Close any serial monitors, web clients or apps using the gateway radios. Run **Start Beta.bat** and choose **2**. The first USB run downloads Python dependencies into a local virtual environment.
3. Type **SET**. Pick the Meshtastic port first, then the MeshCore port. Use different COM ports and enter each test channel index from 0 to 7. Check the summary and type **START**. The launcher asks again each run so a changed port assignment is easy to catch.
4. Wait until both radios show **Connected**. Automatic forwarding starts paused. **Manual Send can still transmit.**
5. Enable forwarding. Send a short, unique test message from the independent Meshtastic node. Have the MeshCore tester confirm receipt. Wait at least six seconds, then reverse direction. A submitted send only confirms handoff to the local radio. Check delivery on the other client.
6. Pause forwarding and stop the console with **Ctrl+C**.

## Privacy and feedback

Live mode stores readable messages in `Bridge/history.sqlite3` and settings in `Bridge/config.json`. Keep the working folder private. Share the original download link. Use option **3** for the local test card and review the feedback text before sharing it. Leave out message contents, names, locations, keys, serial numbers and configuration files.

If a port disappears, check the USB data cable, driver and companion firmware. If port 8765 is busy, stop the previous console. This is an unsigned beta. Keep Windows security protections enabled.

[Developer checks](READ-ME.txt) · [Sample settings](Bridge/config.example.json) · [File checksums](SHA256SUMS.txt)

Bridge concept inspired by [Akita Engineering](https://github.com/AkitaEngineering/Akita-Meshtastic-Meshcore-Bridge). Bundled fonts include their individual license files in the Bridge folder.
