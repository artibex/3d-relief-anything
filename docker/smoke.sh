#!/usr/bin/env bash
# Start the image hardened under a foreign user id and run docker/smoke.py.
# Usage: docker/smoke.sh IMAGE [docker|podman]
set -euo pipefail

readonly IMAGE=${1:?usage: docker/smoke.sh IMAGE [docker|podman]}
readonly ENGINE=${2:-docker}
readonly CONTAINER="relief-smoke-$$"  # unique per run
readonly FOREIGN_USER=12345:23456     # no such account in the image

# remove_container — delete the test container and its anonymous volume.
# Args:    none
# Returns: 0 always
# Globals: reads ENGINE, CONTAINER
remove_container() {
  "$ENGINE" rm -f -v "$CONTAINER" > /dev/null 2>&1 || true
}

# published_port — ask the engine which host port maps to the server.
# Args:    none
# Returns: 0 on success; stdout: the port number
# Globals: reads ENGINE, CONTAINER
published_port() {
  "$ENGINE" port "$CONTAINER" 8000/tcp | head -n 1 | awk -F: '{print $NF}'
}

# main — start, test, check the user and the health command, clean up.
# Args:    none
# Returns: 0 when every check passed; 1 otherwise, with the server log
# Globals: reads IMAGE, ENGINE, CONTAINER, FOREIGN_USER
main() {
  cd "$(dirname "$0")/.."
  # The container is removed however the script ends.
  trap remove_container EXIT
  # Same hardening as the compose file: read-only root, no capabilities.
  "$ENGINE" run -d --name "$CONTAINER" --user "$FOREIGN_USER" --read-only \
    --tmpfs /tmp --volume /data --cap-drop ALL \
    --security-opt no-new-privileges --publish 127.0.0.1::8000 "$IMAGE" > /dev/null
  # On failure the server log explains more than the client does.
  if ! python3 docker/smoke.py "http://127.0.0.1:$(published_port)/" examples/logo.svg; then
    "$ENGINE" logs "$CONTAINER"
    return 1
  fi
  # The command of HEALTHCHECK, because podman runs it only on a timer.
  "$ENGINE" exec "$CONTAINER" python /app/healthcheck.py
  echo "SMOKE-OK: health check command"
  # The process really runs as the foreign user.
  [[ "$("$ENGINE" exec "$CONTAINER" id -u)" == "${FOREIGN_USER%:*}" ]]
  echo "SMOKE-OK: foreign user id"
}

main
