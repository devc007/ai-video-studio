#!/bin/sh
# Writes the rate limits when the container starts. EDGE_LIMITS=off is for the load test only.
set -eu
general=10r/s auth=30r/m
if [ "${EDGE_LIMITS:-on}" = off ]; then general=100000r/s auth=100000r/s; fi
cat > /tmp/limits.conf <<CONF
limit_req_zone \$binary_remote_addr zone=general:10m rate=$general;
limit_req_zone \$binary_remote_addr zone=auth:10m rate=$auth;
CONF
