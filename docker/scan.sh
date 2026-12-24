#!/usr/bin/env bash
# Scan a local image with a pinned Trivy; a fixable vulnerability fails.
# Usage: docker/scan.sh IMAGE [docker|podman] [SBOM_FILE]
set -euo pipefail

readonly IMAGE=${1:?usage: docker/scan.sh IMAGE [docker|podman] [SBOM_FILE]}
readonly ENGINE=${2:-docker}
readonly SBOM_FILE=${3:-}               # empty: no software list is written
# Raise version and checksums together.
readonly TRIVY_VERSION=0.77.0
# SHA-256 of the release archives, from the checksums file of the release.
readonly SHA_AMD64=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
readonly SHA_ARM64=fd74c0251b136a68532f1cdbe38c3a52c2da1b4f11b0b81f643babfbc36ca595
readonly DOWNLOADS=https://github.com/aquasecurity/trivy/releases/download

# install_trivy — download and verify the scanner for this machine.
# Args:    $1 target directory
# Returns: 0 when installed; 1 on unknown architecture or wrong checksum
# Globals: reads TRIVY_VERSION, SHA_AMD64, SHA_ARM64
install_trivy() {
  # Filled by the case below.
  local platform checksum release
  local target_dir=$1 archive="$1/trivy.tar.gz"
  # Release names use their own words for the architectures.
  case "$(uname -m)" in
    x86_64) platform=Linux-64bit checksum=$SHA_AMD64 ;;
    aarch64 | arm64) platform=Linux-ARM64 checksum=$SHA_ARM64 ;; # macOS says arm64
    *) echo "no Trivy for $(uname -m)" >&2; return 1 ;;
  esac
  # Version and platform name the file of the release.
  release="v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_${platform}.tar.gz"
  curl -fsSL -o "$archive" "$DOWNLOADS/$release"
  # A changed or truncated download never runs.
  echo "$checksum  $archive" | sha256sum -c - > /dev/null
  tar -xzf "$archive" -C "$target_dir" trivy
}

# main — export the image and scan the archive twice.
# Args:    none
# Returns: 0 without fixable findings; 1 otherwise
# Globals: reads IMAGE, ENGINE
main() {
  local work_dir
  work_dir=$(mktemp -d)
  # shellcheck disable=SC2064  # the directory is known now
  trap "rm -rf '$work_dir'" EXIT
  install_trivy "$work_dir"
  # The archive form works with both engines and needs no daemon socket.
  "$ENGINE" save -o "$work_dir/image.tar" "$IMAGE"
  local scan=("$work_dir/trivy" image --input "$work_dir/image.tar"
    --cache-dir "$work_dir/cache" --scanners vuln --no-progress)
  # Information: everything, also what has no fix yet.
  "${scan[@]}"
  # Gate: all severities that can be fixed by an update.
  "${scan[@]}" --ignore-unfixed --exit-code 1 --quiet
  # The release attests this list of everything the image contains.
  [[ -z $SBOM_FILE ]] || "$work_dir/trivy" image --input "$work_dir/image.tar" \
    --cache-dir "$work_dir/cache" --format spdx-json --output "$SBOM_FILE" --quiet
}

main
