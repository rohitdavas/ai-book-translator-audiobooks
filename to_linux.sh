#!/usr/bin/env bash
# Copy this project to a Linux machine over SSH and set it up there:
#   ./to_linux.sh user@machine [folder]        (folder: default ~/ai-book-translator-audiobooks)
# Run it again to send changes or to continue a setup that was cut off. Nothing
# on the other machine is deleted, and files that are newer there are kept.
set -euo pipefail
cd "$(dirname "$0")"

host="${1:-}"
folder="${2:-ai-book-translator-audiobooks}"
folder="${folder#\~/}"  # SSH starts in the home folder anyway.
if [[ -z "$host" || "$host" == -* ]]; then
  echo "Usage: ./to_linux.sh user@machine [folder]" >&2; exit 2
fi
if [[ ! "$folder" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "The folder may only have letters, digits and . _ - /" >&2; exit 2
fi

# One shared connection, so a password is asked for once.
mkdir -p .cache
share=(-o ControlMaster=auto -o ControlPath=.cache/ssh -o ControlPersist=60)
trap 'ssh "${share[@]}" -O exit "$host" 2>/dev/null || true' EXIT

system="$(ssh "${share[@]}" "$host" "uname -sm; command -v rsync || true; mkdir -p '$folder'")"
[[ "$system" == "Linux x86_64"* ]] || { echo "$host is not a 64-bit Intel/AMD Linux machine: $system" >&2; exit 1; }
[[ "$system" == *rsync* ]] || { echo "On $host, first run: sudo apt install rsync" >&2; exit 1; }

echo "Copying to $host:$folder"
# Left out: what belongs to this computer, and what setup fetches over there.
rsync -az --update -e "ssh ${share[*]}" \
  --exclude=/.git --exclude=/.venv --exclude=/.cache/translate --exclude=/models/translate --exclude=/.cache/tools \
  --exclude=/.cache/python --exclude=/.cache/work --exclude='/.cache/ssh*' \
  --exclude=__pycache__ --exclude=.DS_Store ./ "$host:$folder/"

ssh -t "${share[@]}" "$host" "cd '$folder' && bash setup.sh"
echo
echo "To use it from this computer, run one of these and open the address it prints:"
echo "  ssh -t -L 8765:localhost:8765 $host 'cd $folder && .venv/bin/python translate.py'"
echo "  ssh -t -L 8765:localhost:8765 $host 'cd $folder && .venv/bin/python audiobook.py'"
