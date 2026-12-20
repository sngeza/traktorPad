#!/bin/sh
# Starts the TraktorPad server with the LED panel. Traktor may already be
# running. Extra options are passed on, e.g.:
#   ./start.sh --led-brightness 0.1
#   ./start.sh --simulate
cd "$(dirname "$0")" || exit 1
exec python3 server/traktorpad.py --led auto "$@"
