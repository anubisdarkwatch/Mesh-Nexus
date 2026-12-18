# Mesh Nexus USB v1.0.0-rc.1

**December 18, 2026 · Release candidate**

This candidate brings the v0.6.0 Command Center, USB setup, health charts and reviewed manual sends into the release branch. Use Start Mesh Nexus.bat on Windows or sh start.sh on macOS and Linux. Extract to a fresh folder. Diagnostics now identify this candidate. Radio firmware and the separate Whisplay preview are unchanged.

See [release checks](RELEASE-CHECKS.md) before using this build as a primary gateway.

# USB beta v0.6.0

**December 17, 2026 · Command Center**

- View both radio connections, channel mapping, chat and signal charts together. Filter chat by network and search observed senders by name or network.
- Inspect per-radio uptime, recent connection changes, retries, drops and recoveries under Network health. Download a diagnostic report without chat, sender names or radio addresses.
- Plot the last minute or five minutes of reported RSSI and SNR. In simulator mode, preview fictional traces without transmitting or adding entries to message history.
- Keep the 0.5.1 manual send review and per-network results. Automatic forwarding starts paused. Manual sends can transmit while paused.
- Extract into a fresh folder and close the old bridge and its tabs first. No firmware update is needed. This beta still needs physical radio testing.

# USB beta v0.5.1

**December 17, 2026 · Reviewed manual sends**

- Choose a destination in Unified Chat. Review the actual prefixed text and configured channel slots before confirming a manual send. The review expires after 60 seconds or a selected radio session change.
- The bridge checks capacity and connectivity for every selected radio under one lock. If either side fails this check, neither receives a queued copy. Each review can be submitted once.
- Recent sends shows one result per network. A disconnect discards queued work on that radio. If both copies are still waiting, losing one cancels the pair. Independent radio writes cannot be rolled back. Check each outcome before sending again.
- The local manual action now requires a review ticket. Close old tabs. The automatic channel relay still starts paused and retains its duplicate checks and rate limit.
- No device firmware or wireless pairing changes are needed.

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
