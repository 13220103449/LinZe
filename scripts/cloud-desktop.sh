#!/bin/sh
# Only for a disposable VM. Keep the admin URL private.
set -eu
if [ "$(id -u)" = 0 ] || [ "${LINZE_DISPOSABLE:-}" != yes ]; then
    echo 'Use an unprivileged account in a disposable VM with LINZE_DISPOSABLE=yes' >&2
    exit 2
fi
umask 077
cd "$(dirname "$0")/.."
for cmd in xvfb-run xauth openbox mousepad python3; do command -v "$cmd" >/dev/null; done
exec xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' sh -ec '
    unset DBUS_SESSION_BUS_ADDRESS
    python3 -c "import pyautogui, PIL.ImageGrab"
    openbox &
    mousepad --disable-server &
    exec python3 -m linze serve --test-desktop --no-open --data .linze/cloud-desktop --mobile-port 18797
'
