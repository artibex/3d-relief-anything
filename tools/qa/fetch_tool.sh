#!/usr/bin/env bash
# Provide one pinned checker binary; every download is verified by checksum.
# Usage: tools/qa/fetch_tool.sh shellcheck|actionlint|oxlint   (prints the path)
set -euo pipefail

# Raise a version together with both checksums, taken from its release page.
readonly SHELLCHECK_VERSION=0.12.0
readonly ACTIONLINT_VERSION=1.7.12
readonly OXLINT_VERSION=1.99.0
# All three publish their binaries on GitHub.
readonly GITHUB=https://github.com
# Ignored by git; a kept binary is reused on the next run.
readonly CACHE_DIR=${RELIEF_TOOL_CACHE:-build/tools}

# release_of — archive URL, checksum and member name of a tool for this machine.
# Args:    $1 tool name; $2 machine as in `uname -m`
# Returns: 0 and stdout "URL SHA256 MEMBER"; 1 for an unknown tool or machine
# Globals: reads the version constants and GITHUB
release_of() {
  local base
  # One arm per tool and machine.
  case "$1 $2" in
    "shellcheck x86_64") # static binary for Intel and AMD
      base="$GITHUB/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION"
      echo "$base/shellcheck-v$SHELLCHECK_VERSION.linux.x86_64.tar.gz" \
        11b3672390576d2dc9d7172d52d51a90f917100b07e0f840a1a96bcc6bc9294e \
        "shellcheck-v$SHELLCHECK_VERSION/shellcheck" ;;
    "shellcheck aarch64") # the same release for ARM
      base="$GITHUB/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION"
      echo "$base/shellcheck-v$SHELLCHECK_VERSION.linux.aarch64.tar.gz" \
        67c620344c90f87fe229844d537bc45499c9e6bb93efeb136d0ccf05b6f51aed \
        "shellcheck-v$SHELLCHECK_VERSION/shellcheck" ;;
    "actionlint x86_64") # the archive holds the binary at its top level
      base="$GITHUB/rhysd/actionlint/releases/download/v$ACTIONLINT_VERSION"
      echo "$base/actionlint_${ACTIONLINT_VERSION}_linux_amd64.tar.gz" \
        8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8 actionlint ;;
    "actionlint aarch64") # named arm64 by this project
      base="$GITHUB/rhysd/actionlint/releases/download/v$ACTIONLINT_VERSION"
      echo "$base/actionlint_${ACTIONLINT_VERSION}_linux_arm64.tar.gz" \
        325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6 actionlint ;;
    "oxlint x86_64") # musl build, runs on any distribution
      base="$GITHUB/oxc-project/oxc/releases/download/oxlint_v$OXLINT_VERSION"
      echo "$base/oxlint-x86_64-unknown-linux-musl.tar.gz" \
        420cbad7bd54dd4842565ea9987ca87a8c990f5215d91cf69678d54aaafa730c \
        oxlint-x86_64-unknown-linux-musl ;;
    "oxlint aarch64") # musl build for ARM
      base="$GITHUB/oxc-project/oxc/releases/download/oxlint_v$OXLINT_VERSION"
      echo "$base/oxlint-aarch64-unknown-linux-musl.tar.gz" \
        4e7c9fbd66b627adab7bcf86919e09806b47edc269d6328d2cd79405689803bf \
        oxlint-aarch64-unknown-linux-musl ;;
    *) # a typo or an unsupported machine must fail, never skip
      echo "no pinned $1 for $2" >&2
      return 1 ;;
  esac
}

# install_tool — download, verify and unpack one tool into its cache folder.
# Args:    $1 URL; $2 SHA-256; $3 member inside the archive; $4 target file
# Returns: 0 when the target exists afterwards; 1 on a failed or wrong download
# Globals: none
install_tool() {
  local url=$1 checksum=$2 member=$3 target=$4
  local work_dir
  # Everything happens in a private folder that disappears on exit.
  work_dir=$(mktemp -d)
  # shellcheck disable=SC2064  # the directory is known now
  trap "rm -rf '$work_dir'" EXIT
  curl -fsSL --retry 3 -o "$work_dir/archive.tar.gz" "$url"
  # A changed or truncated download never runs.
  echo "$checksum  $work_dir/archive.tar.gz" | sha256sum -c - > /dev/null
  tar -xzf "$work_dir/archive.tar.gz" -C "$work_dir" "$member"
  # The cache folder may not exist yet.
  mkdir -p "$(dirname "$target")"
  # The finished file appears in one step, also with parallel runs.
  mv "$work_dir/$member" "$target.$$"
  chmod 755 "$target.$$"
  mv "$target.$$" "$target"
}

# main — print the path of the tool and install it first when it is missing.
# Args:    $1 tool name
# Returns: 0 with the path on stdout; 1 otherwise
# Globals: reads CACHE_DIR
main() {
  local name=${1:?usage: tools/qa/fetch_tool.sh shellcheck|actionlint|oxlint}
  local machine release url checksum member target
  # The kernel name of the processor decides the download.
  machine=$(uname -m)
  # macOS and some Linux systems say arm64.
  [[ $machine != arm64 ]] || machine=aarch64
  # A plain assignment, so an unknown tool ends the script here.
  release=$(release_of "$name" "$machine")
  read -r url checksum member <<< "$release"
  # The checksum in the path forces a new download after every version change.
  target="$CACHE_DIR/$name-${checksum:0:12}/$name"
  [[ -x $target ]] || install_tool "$url" "$checksum" "$member" "$target"
  # The caller runs what this path names.
  echo "$target"
}

main "$@"
