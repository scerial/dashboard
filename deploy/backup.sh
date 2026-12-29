#!/bin/bash
set -euo pipefail
umask 077
cd "$HOME/dashboards"
out="$HOME/dashboards-backup"
mkdir -p "$out"
items=()
for p in study-dashboard/data study-dashboard/AGENTS.md study-dashboard/CODE_AGENTS.md study-dashboard/HANDOFF.md gichul-cards/state gateway/apps.json gateway/profiles.json gateway/profiles cards-friends/state cards-friends/private/members.json; do
  if [ -e "$p" ]; then items+=("$p"); fi
done
name="$out/$(TZ=Asia/Seoul date +%F).tar.gz"
tar czf "$name.part" "${items[@]}"
tar tzf "$name.part" > /dev/null
mv "$name.part" "$name"
ls -1 "$out"/????-??-??.tar.gz | head -n -30 | xargs -r rm --
