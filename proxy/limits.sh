#!/bin/sh
# Writes the rate limits when the container starts. EDGE_LIMITS=off is for the load test only.
set -eu
client=10r/s address=50r/s auth=60r/m
# dry_run counts the requests above a limit, but does not reject them.
dry_run=off
if [ "${EDGE_LIMITS:-on}" = off ]; then dry_run=on; fi
cat > /tmp/limits.conf <<CONF
limit_req_zone \$limit_client zone=client:10m rate=$client;
limit_req_zone \$binary_remote_addr zone=address:10m rate=$address;
limit_req_zone \$binary_remote_addr zone=auth:10m rate=$auth;
limit_req_dry_run $dry_run;
CONF
