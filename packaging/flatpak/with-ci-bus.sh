#!/bin/sh
set -eu

if [ "$#" -eq 0 ]; then
    echo "Usage: sh packaging/flatpak/with-ci-bus.sh COMMAND [ARGUMENT ...]" >&2
    exit 2
fi

exec dbus-run-session -- sh -c '
    export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"
    exec "$@"
' sh "$@"
