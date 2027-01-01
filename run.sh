#!/bin/sh
set -e

# Options de l'add-on (absentes en Docker seul, où LOG_LEVEL est une variable).
if [ -f /data/options.json ]; then
    LOG_LEVEL=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('log_level', 'info'))")
    export LOG_LEVEL
    # Mot de passe de l'accès direct par le port ; vide, seul Ingress est accepté.
    NIDOREPLAY_PASSWORD=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('admin_password') or '')")
    export NIDOREPLAY_PASSWORD
fi

cd /opt/nidoreplay
exec python3 -m app
