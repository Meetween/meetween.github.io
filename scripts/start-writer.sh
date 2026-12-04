#!/bin/bash
# Context: A first-time writer may not have Python or its environment tool.
# What it does: Update the writer, obtain a verified uv release, then hand setup
# to the Python package.
# Purpose: The same launch command works before and after installation, and
# writers always use the current version without typing Git commands.
#
# Everything runs inside main, called on the last line together with exit, so
# bash has read the whole file before an update can replace it.
set -euo pipefail

fail() { printf '\nSetup could not finish: %s\n' "$1" >&2; exit 1; }

update_writer() {
  # Only an ordinary clone on main is updated; maintainers on other branches
  # and folders with local edits are left untouched.
  [[ -d "$REPO_ROOT/.git" ]] && command -v git >/dev/null 2>&1 || return 0
  [[ -z "${MEETWEEN_WRITER_UPDATED:-}" ]] || return 0
  local branch before after
  branch="$(git -C "$REPO_ROOT" symbolic-ref --quiet --short HEAD 2>/dev/null)" || return 0
  if [[ "$branch" != main ]]; then
    printf 'Using branch %s; automatic update skipped.\n' "$branch"
    return 0
  fi
  if ! git -C "$REPO_ROOT" diff --quiet HEAD -- 2>/dev/null; then
    printf 'Files in the writer folder were changed on this computer; automatic update skipped.\n'
    return 0
  fi
  printf 'Checking for writer updates…\n'
  before="$(git -C "$REPO_ROOT" rev-parse HEAD)"
  if ! GIT_TERMINAL_PROMPT=0 git -C "$REPO_ROOT" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=20 \
      pull --ff-only --quiet origin main >/dev/null 2>&1; then
    printf 'Could not check for updates. Continuing with the version on this computer.\n'
    return 0
  fi
  after="$(git -C "$REPO_ROOT" rev-parse HEAD)"
  if [[ "$before" != "$after" ]]; then
    printf 'The writer was updated.\n'
    export MEETWEEN_WRITER_UPDATED=1
    exec bash "$REPO_ROOT/scripts/start-writer.sh" "$@"
  fi
}

main() {
  REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
  [[ "$(uname -s)" == Darwin ]] || fail 'This launcher is for macOS. Windows users should open Start Writer.bat.'
  update_writer "$@"
  TOOL_ROOT="${MEETWEEN_WRITER_TOOL_DIR:-$HOME/Library/Caches/meetween-writer/tools}"
  export MEETWEEN_WRITER_TOOL_DIR="$TOOL_ROOT"
  mkdir -p "$TOOL_ROOT/bin"
  export PATH="$TOOL_ROOT/bin:$PATH"
  UV_VERSION="$(cat "$REPO_ROOT/scripts/uv-version")"
  if ! command -v uv >/dev/null 2>&1; then
    printf 'First-time setup: downloading uv, which prepares Python and the writer.\n'
    case "$(uname -m)" in
      arm64) TARGET=aarch64-apple-darwin ;;
      x86_64) TARGET=x86_64-apple-darwin ;;
      *) fail 'This Mac processor is not supported. Ask your technical contact for help.' ;;
    esac
    WORK_DIR="$(mktemp -d)"
    trap 'rm -rf -- "$WORK_DIR"' EXIT
    ARCHIVE="uv-$TARGET.tar.gz"
    RELEASE="https://github.com/astral-sh/uv/releases/download/$UV_VERSION"
    curl --fail --location --silent --show-error --retry 3 "$RELEASE/$ARCHIVE" -o "$WORK_DIR/$ARCHIVE" || fail 'Could not download uv. Check your internet connection and try again.'
    curl --fail --location --silent --show-error --retry 3 "$RELEASE/$ARCHIVE.sha256" -o "$WORK_DIR/checksum" || fail 'Could not download the uv checksum. Try again.'
    EXPECTED="$(awk 'NR==1 {print $1}' "$WORK_DIR/checksum")"
    ACTUAL="$(shasum -a 256 "$WORK_DIR/$ARCHIVE" | awk '{print $1}')"
    [[ "$EXPECTED" == "$ACTUAL" ]] || fail 'The uv download was incomplete or failed verification. Please try again.'
    tar -xzf "$WORK_DIR/$ARCHIVE" -C "$WORK_DIR"
    install -m 755 "$WORK_DIR/uv-$TARGET/uv" "$TOOL_ROOT/bin/uv"
  fi
  uv --version
  printf 'Preparing the writer. The first launch may take a few minutes.\n'
  cd "$REPO_ROOT"
  uv run --locked --no-dev meetween-setup "$@"
}

main "$@"; exit $?
