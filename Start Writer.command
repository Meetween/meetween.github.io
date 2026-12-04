#!/bin/bash
# Context: macOS can launch executable .command files from Finder.
# What it does: Run the shared first-time setup and writer launcher.
# Purpose: Writers can open the application without typing a terminal command.
# The braces make bash read the whole file first, so an automatic update of
# this file during the launch cannot disturb it.
{
  REPO_ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
  if ! bash "$REPO_ROOT/scripts/start-writer.sh" "$@"; then
    printf '\nThe writer did not start. Read the message above, or send it to your technical contact.\nPress Return to close this window.'
    read -r
    exit 1
  fi
  exit 0
}
