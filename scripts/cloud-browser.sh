#!/bin/sh
# Run inside a dedicated, low-privilege Linux VM. Only the loopback interface is used.
set -eu
if [ "$#" -eq 0 ] || [ "$(id -u)" = 0 ]; then
  echo 'Run as a non-root user with one or more trusted HTTPS host names.' >&2
  exit 2
fi
cd "$(dirname "$0")/.."
exec python3 - "$@" <<'PY'
import os, re, sys
hosts=sys.argv[1:]
if any(not re.fullmatch(r"[A-Za-z0-9.-]+",h) or h.startswith("-") for h in hosts):
    raise SystemExit("Expected host names, without URLs or wildcards.")
os.umask(0o077)
args=[sys.executable,"-m","linze","serve","--no-open","--port","18861","--data",".linze/cloud"]
for host in hosts:
    args.extend(["--host-allow",host.lower()])
os.execv(sys.executable,args)
PY
