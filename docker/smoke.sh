#!/usr/bin/env bash
# Start the image hardened, offline and under a foreign user id, then run
# docker/smoke.py inside it: without any network nothing can be downloaded.
# Usage: docker/smoke.sh IMAGE [docker|podman] [photo-ai]
set -euo pipefail

readonly IMAGE=${1:?usage: docker/smoke.sh IMAGE [docker|podman] [photo-ai]}
readonly ENGINE=${2:-docker}
readonly VARIANT=${3:-}                 # "photo-ai" for the image with the model
readonly CONTAINER="relief-smoke-$$"    # unique per run
readonly FOREIGN_USER=12345:23456       # no such account in the image
readonly AI_MEMORY_LIMIT=12g            # as in docker-compose.photo-ai.yml

# remove_container — delete the test container and its anonymous volume.
# Args:    none
# Returns: 0 always
# Globals: reads ENGINE, CONTAINER
remove_container() {
  "$ENGINE" rm -f -v "$CONTAINER" > /dev/null 2>&1 || true
}

# start_container — run the image with the hardening of the compose files.
# Args:    none
# Returns: 0 when started; 1 otherwise
# Globals: reads IMAGE, ENGINE, VARIANT, CONTAINER, FOREIGN_USER, AI_MEMORY_LIMIT
start_container() {
  local limits=(--pids-limit 512)
  # The model run has to fit the limit that users get.
  [[ $VARIANT != photo-ai ]] || limits+=(--memory "$AI_MEMORY_LIMIT")
  # No network: the client runs inside and talks over the loopback device.
  "$ENGINE" run -d --name "$CONTAINER" --user "$FOREIGN_USER" --read-only \
    --tmpfs /tmp --volume /data --cap-drop ALL \
    --security-opt no-new-privileges --network none "${limits[@]}" \
    --volume "$PWD/docker:/smoke/docker:ro" \
    --volume "$PWD/examples:/smoke/examples:ro" "$IMAGE" > /dev/null
}

# check_contents — the model is in the AI image as recorded, and only there.
# Args:    none
# Returns: 0 when the image holds what its variant promises; 1 otherwise
# Globals: reads ENGINE, VARIANT, CONTAINER
check_contents() {
  # Compares the file with the checksum that the NOTICE next to it names.
  local model_check='cd /opt/relief/models && test -s LICENSE.BiRefNet &&
    sed -n "s/^SHA-256 *\(.*\)/\1  birefnet-lite.onnx/p" NOTICE | sha256sum -c -'
  # Neither model nor runtime may slip into the standard image.
  local absent_check='test ! -e /opt/relief && python -c "
import importlib.util, sys
sys.exit(importlib.util.find_spec(\"onnxruntime\") is not None)"'
  # One check per variant; errexit stops on a failure.
  if [[ $VARIANT == photo-ai ]]; then
    "$ENGINE" exec "$CONTAINER" sh -c "$model_check"
    echo "SMOKE-OK: model checksum and licence"
  else
    # The standard image stays free of everything the AI needs.
    "$ENGINE" exec "$CONTAINER" sh -c "$absent_check"
    echo "SMOKE-OK: no model and no model runtime"
  fi
}

# main — start, test, check the user and the health command, clean up.
# Args:    none
# Returns: 0 when every check passed; 1 otherwise, with the server log
# Globals: reads VARIANT, ENGINE, CONTAINER, FOREIGN_USER
main() {
  cd "$(dirname "$0")/.."
  # The container is removed however the script ends.
  trap remove_container EXIT
  # Hardened and without any network from here on.
  start_container
  # On failure the server log explains more than the client does.
  if ! "$ENGINE" exec --workdir /smoke "$CONTAINER" python docker/smoke.py \
    http://127.0.0.1:8000/ examples/logo.svg ${VARIANT:+"$VARIANT"}; then
    "$ENGINE" logs "$CONTAINER"
    return 1
  fi
  # What the image holds is checked on the same running container.
  check_contents
  # The command of HEALTHCHECK, because podman runs it only on a timer.
  "$ENGINE" exec "$CONTAINER" python /app/healthcheck.py
  echo "SMOKE-OK: health check command"
  # The process really runs as the foreign user.
  [[ "$("$ENGINE" exec "$CONTAINER" id -u)" == "${FOREIGN_USER%:*}" ]]
  echo "SMOKE-OK: foreign user id"
}

main
