#!/usr/bin/env bash
# Read EnvironmentFile with systemd's parser. Never source a service environment as root.
set -euo pipefail
exec /usr/bin/systemd-run --quiet --collect --wait --pipe \
    --uid=teamloop --gid=teamloop --working-directory=/opt/teamloop \
    --property=EnvironmentFile=/etc/teamloop.env --property=UMask=0077 \
    --property=NoNewPrivileges=yes --property=ProtectSystem=strict \
    --property=ReadWritePaths=/var/lib/teamloop \
    /usr/bin/python3 -I /opt/teamloop/scripts/ha.py "$@"
