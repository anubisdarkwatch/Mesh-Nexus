#!/bin/sh
# Interactive setup for a Pi over SSH. No changes to networking or boot services.
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s)" != Linux ] || [ "$(getconf LONG_BIT)" != 64 ]; then
    echo "This headless setup targets 64-bit Raspberry Pi OS or Linux." >&2
    exit 1
fi
echo "Headless mode. Dashboard address on this host: http://127.0.0.1:8765/"
echo "From another computer, use the SSH tunnel in docs/raspberry-pi.md."
echo "Keep this session open. Press Ctrl+C here to stop."
exec sh ./start.sh --no-browser
