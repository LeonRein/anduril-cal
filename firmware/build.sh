#!/usr/bin/env bash
# Build the Lume10 calibration firmware:
# a clone of the anduril submodule + firmware/overlay + cal-mode-hooks.patch + generated sequences.
# Output: build/out/anduril-cal.fireflies-lume10.{hex,elf}, timelines in sequences/.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SRC="$ROOT/anduril"
B="$ROOT/build/anduril"
OUT="$ROOT/build/out"

[ -e "$SRC/.git" ] || { echo "anduril submodule missing: git submodule update --init" >&2; exit 1; }

rm -rf "$B"
git clone -q --shared --no-checkout "$SRC" "$B"
git -C "$B" checkout -q --detach "$(git -C "$SRC" rev-parse HEAD)"

cp -r "$ROOT/firmware/overlay/." "$B/"
git -C "$B" apply "$ROOT/firmware/cal-mode-hooks.patch"
python3 "$ROOT/tools/sequences.py" --anduril "$B" \
    --header "$B/ui/anduril/cal-sequences.h" --timelines "$ROOT/sequences"

# commit, so the version string names this build (0453.0.<hash>);
# fixed dates make the hash depend only on the sources
git -C "$B" add -A
GIT_AUTHOR_DATE="2026-01-01T00:00:00Z" GIT_COMMITTER_DATE="2026-01-01T00:00:00Z" \
    git -C "$B" -c user.name=anduril-cal -c user.email=anduril-cal@localhost \
    commit -q -m "anduril-cal: calibration mode"

(cd "$B" && ./make lume10-cal)

mkdir -p "$OUT"
cp "$B/hex/anduril.fireflies-lume10-cal.hex" "$OUT/anduril-cal.fireflies-lume10.hex"
# anduril-emu needs the symbol table but no debug info (labels like .LVL123
# would hide the function names); keep the full ELF too
avr-strip --strip-debug --discard-locals -o "$OUT/anduril-cal.fireflies-lume10.elf" "$B/ui/anduril/anduril.elf"
cp "$B/ui/anduril/anduril.elf" "$OUT/anduril-cal.fireflies-lume10.debug.elf"
echo "built: $OUT/anduril-cal.fireflies-lume10.hex"
