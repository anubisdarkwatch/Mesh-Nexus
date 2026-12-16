# Windows beta v0.4.5-beta.1

**December 16, 2026 · Beta 01**

This portable beta packages the Mesh Nexus 0.4.5 dashboard for supervised testing. The dashboard displays the base version. The ZIP includes local fonts, the Windows launcher, the simulator, USB setup, a test card and a feedback form.

- Start in simulation or choose two USB gateway radios. Automatic forwarding starts paused.
- Select one channel per network. Test broadcast text, source markers, duplicate handling and reconnection.
- Keep local settings separate from the blank example. Start a new installation in a fresh folder.

## Scope of verification

The simulator HTTP smoke test covers pause, forwarding in both directions and duplicate blocking. The automated checks also cover session recovery, telemetry and dashboard behavior. These tests run without radios.

The first USB setup requires Internet access. The launcher is unsigned. Physical delivery, Windows driver behavior and reconnects on individual hardware remain beta test items. Use independent receiving nodes to confirm delivery. Avoid private messages, unattended operation and overlapping bridges.
