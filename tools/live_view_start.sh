#!/usr/bin/env bash
# Start only after an independently formed R2-GO/R5-Client WFD group is present.
set -euo pipefail

role="${1:?usage: live_view_start.sh go|client}"
if [[ "$role" != go && "$role" != client ]]; then
  echo 'role must be go or client' >&2
  exit 2
fi

base=/home/ubuntu/DPGR_TB4
token_file="$base/state/live-view-token"
if [[ ! -r "$token_file" ]]; then
  echo "missing token file: $token_file" >&2
  exit 1
fi
token="$(cat "$token_file")"
if [[ ${#token} -lt 16 ]]; then
  echo 'live-view token is too short' >&2
  exit 1
fi

expected_ip=10.77.1.1
if [[ "$role" == client ]]; then expected_ip=10.77.1.6; fi
ready=false
for _ in $(seq 1 120); do
  if ip -o -4 address show | grep -Fq " $expected_ip/"; then ready=true; break; fi
  sleep 2
done
if [[ "$ready" != true ]]; then
  echo "WFD IP $expected_ip did not appear within 240 seconds" >&2
  exit 1
fi

source /etc/turtlebot4/setup.bash
if [[ "$role" == client ]]; then
  export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=0
  export ROS2CLI_DISABLE_DAEMON=1
fi
exec python3 "$base/src/DPGR_TB4/tools/live_view_stream.py" "$role" --token "$token"
