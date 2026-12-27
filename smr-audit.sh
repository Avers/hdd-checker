#!/usr/bin/env bash
# Compatibility entry point for the read-only SMR audit.
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 2
if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' 'Error: Python 3.8 or newer is required.' >&2
  for arg in "$@"; do
    if [[ "$arg" == "--json" ]]; then
      printf '[]\n'
      break
    fi
  done
  exit 2
fi
exec python3 "$script_dir/lib/smr_audit.py" "$@"
