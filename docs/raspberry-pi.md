# Raspberry Pi • USB bridge preview

Use 64-bit Raspberry Pi OS on a Pi 4 or 5, Python 3.11–3.13, two USB data cables and two gateway radios with antennas. Use the native Meshtastic serial API on one radio and MeshCore USB Companion on the other. The Pi replaces the host computer. No LoRa HAT or additional monitor is required.

## With a desktop

Extract the ZIP into a writable folder under your home directory. Open Terminal there and run `sh start.sh`. Follow the simulator and USB steps in START-HERE.html. Run as your normal account.

## Without a desktop

1. Use an existing SSH connection to a Pi that you administer. Copy the ZIP to the Pi and extract it into a new folder. Keep the guide available on your own computer.
2. On your own computer, open a terminal. Replace `user` and `pi-host` below with your Pi login and hostname. Leave local port 8765 free.

   ```sh
   ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 user@pi-host
   ```

3. In that session change to the extracted folder on the Pi. Check the OS and launch the console.

   ```sh
   getconf LONG_BIT
   python3 --version
   sh start-pi.sh
   ```

4. Confirm 64 bits. Choose **1** and visit [the dashboard](http://127.0.0.1:8765/) on your own computer. Use the exact address shown. Confirm **Simulator** and **Bridge paused**. Stop with Ctrl+C.
5. Run `sh start-pi.sh` again with **4** to install dependencies and list the USB ports. The initial install needs internet access. Run it once more with **2** for live USB mode. Select by list number, check each channel and confirm START. Check both links before enabling forwarding.

Keep the terminal session open during the test. Pause forwarding and stop the program with Ctrl+C before closing SSH. This release uses an interactive session and starts paused on every launch. No boot services, router changes or publicly accessible dashboard are needed. Anyone with access to this host account may be able to read message history.

## Troubleshooting

- If Python cannot create the virtual environment on Raspberry Pi OS, install the matching venv package, typically `sudo apt install python3-venv`, and retry from a fresh extraction.
- If a device reports access denied, check its owner and group using `ls -l /dev/ttyACM0` with the actual device path. Compare with `id -nG`. Have the administrator grant serial access if required and start a new login session. Run the bridge without sudo.
- If a port changes after unplugging a device, stop the app and remap both devices. Use one bridge per test channel pair.
- ARM64 package availability was checked separately. Pi hardware and actual radio delivery still need field testing.
