#!/bin/sh
# Separate display only. Run from an unprivileged disposable Linux VM.
set -eu
if [ "${LINZE_DISPOSABLE:-}" != "yes" ]; then
    echo 'Use an empty disposable Linux environment with LINZE_DISPOSABLE=yes.' >&2
    exit 1
fi
exec xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' sh -ec '
    xmessage -geometry 480x180+120+100 "LinZe virtual screen" &
    exec python -m linze serve --test-desktop --no-open
'
