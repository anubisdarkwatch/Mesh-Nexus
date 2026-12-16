# USB beta v0.5.0-beta.1

**December 16, 2026 · Cross-platform tester build**

- Added a shared terminal launcher for macOS and Linux. The Windows batch launcher remains available.
- Added OS-specific Python package selection, a USB check that lists candidate devices without opening them, and support for Python 3.11 through 3.13.
- Preserved mixed-case macOS callout device names and added Linux USB and ACM devices. Setup checks for a changed device before saving your port choices.
- Added a headless Raspberry Pi launcher and an SSH guide. The dashboard listens on 127.0.0.1 only.
- Automatic forwarding starts paused. Manual sends can transmit.

## Verification scope

Linux x86-64 tests cover channel handling, duplicate suppression, launcher choices, reconnect logic, USB permissions and serial path selection. The virtual serial test uses two pseudo-terminals and both radio libraries. The HTTP test exercises both simulated routes. Browser checks exercise the dashboard and startup animation.

Binary package resolution was checked for Intel and Apple silicon macOS, x86-64 Linux and Windows, and ARM64 Linux. Platform resolution does not test USB drivers, attached hardware or actual over-the-air delivery. Test each combination separately.

# Windows beta v0.4.5-beta.1

**December 16, 2026 · Beta 01**

This portable beta packages the Mesh Nexus 0.4.5 dashboard for supervised testing. The dashboard displays the base version. The ZIP includes local fonts, the Windows launcher, the simulator, USB setup, a test card and a feedback form.

- Start in simulation or choose two USB gateway radios. Automatic forwarding starts paused.
- Select one channel per network. Test broadcast text, source markers, duplicate handling and reconnection.
- Keep local settings separate from the blank example. Start a new installation in a fresh folder.

## Scope of verification

The simulator HTTP smoke test covers pause, forwarding in both directions and duplicate blocking. The automated checks also cover session recovery, telemetry and dashboard behavior. These tests run without radios.

The first USB setup requires Internet access. The launcher is unsigned. Physical delivery, Windows driver behavior and reconnects on individual hardware remain beta test items. Use independent receiving nodes to confirm delivery. Avoid private messages, unattended operation and overlapping bridges.
