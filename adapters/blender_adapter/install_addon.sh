#!/usr/bin/env bash
# Install the Creative Adapter Bridge addon into Blender's user addons folder on macOS and Linux.
# Usage: install_addon.sh [--version X.Y] [--dry-run]
#   --version X.Y  install for this Blender version only (default: every version folder found)
#   --dry-run      print where the addon would be copied without copying
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_file="$here/addon/creative_adapter_bridge.py"
[ -f "$source_file" ] || { echo "Addon source not found: $source_file" >&2; exit 1; }

want_version=""
dry_run=0
while [ $# -gt 0 ]; do
  case "$1" in
    --version) [ $# -ge 2 ] || { echo "--version needs a value like 4.2" >&2; exit 2; }; want_version="$2"; shift 2 ;;
    --dry-run) dry_run=1; shift ;;
    -h|--help) sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ -n "$want_version" ] && ! [[ "$want_version" =~ ^[0-9]+\.[0-9]+$ ]]; then
  echo "Invalid --version '$want_version' (expected like 4.2)" >&2; exit 2
fi

# Blender config roots (the folder that holds one subfolder per version).
roots=()
case "$(uname -s)" in
  Darwin)
    roots+=("$HOME/Library/Application Support/Blender")
    ;;
  Linux)
    roots+=("${XDG_CONFIG_HOME:-$HOME/.config}/blender")
    roots+=("$HOME/.var/app/org.blender.Blender/config/blender")   # Flatpak
    ;;
  *)
    echo "Unsupported OS: $(uname -s). On Windows use install_addon.ps1." >&2; exit 1
    ;;
esac

targets=()
for root in "${roots[@]}"; do
  [ -d "$root" ] || continue
  for dir in "$root"/*/; do
    [ -d "$dir" ] || continue
    version="$(basename "$dir")"
    [[ "$version" =~ ^[0-9]+\.[0-9]+$ ]] || continue
    [ -z "$want_version" ] || [ "$version" = "$want_version" ] || continue
    targets+=("$root/$version/scripts/addons")
  done
done

# Nothing found: fall back to the first root with the requested (or default) version.
if [ ${#targets[@]} -eq 0 ]; then
  targets+=("${roots[0]}/${want_version:-5.0}/scripts/addons")
fi

for dir in "${targets[@]}"; do
  if [ "$dry_run" -eq 1 ]; then
    echo "would install: $dir/creative_adapter_bridge.py"
  else
    mkdir -p "$dir"
    cp -f "$source_file" "$dir/creative_adapter_bridge.py"
    echo "installed: $dir/creative_adapter_bridge.py"
  fi
done

[ "$dry_run" -eq 1 ] || echo "Next: in Blender, Preferences > Add-ons, enable \"Creative Adapter Bridge\"."
