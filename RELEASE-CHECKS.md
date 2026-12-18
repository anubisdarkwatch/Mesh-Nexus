# Mesh Nexus USB 1.0.0-rc.1

This build contains the USB bridge and simulator. The separate Pi touchscreen package and device firmware have independent release cycles. Use a fresh directory and back up your existing folder. To roll back, stop the candidate and launch your original copy.

## Verified in Linux x86-64 on December 18, 2026

- Python 3.12 with pinned USB dependencies imported successfully. Both serial libraries exchanged test frames with independent virtual terminals.
- 76 unit tests passed. The HTTP simulation passed both forwarding directions, paused mode, duplicates, manual review and diagnostic privacy checks.
- Startup and appearance checks passed, including Chromium intro dismissal, replay, preference persistence and reduced motion.

## Before a stable Windows release

Use a Windows 10 or 11 x64 host, a fresh extraction and Python 3.12. Log the tested build, OS and pass/fail results. Keep identifying data and logs private.

- [ ] Run Start Mesh Nexus.bat. Choose 1, confirm the dashboard starts paused and try both simulation directions. Stop with Ctrl+C.
- [ ] Use option 4 to install packages and list ports. Attach two native gateway radios with antennas, close serial clients, then use option 2 and SET. Confirm both private channel slots before START.
- [ ] With one bridge operator, verify no automatic relay while paused. Enable forwarding. Send a unique message from a separate Meshtastic client and observe it on a separate MeshCore client. Wait six seconds and reverse the route.
- [ ] Check manual send confirmation and separate network outcomes. Check a repeated inbound message is blocked.
- [ ] Pause, reconnect each gateway in turn and inspect link recovery. Recheck the selected channels, confirm both routes and stop cleanly.
- [ ] Resolve failures, repeat tests on the final version, regenerate checksums and review before tagging v1.0.0. Keep macOS, Linux and Pi hardware support marked as previews until verified separately.
