#!/usr/bin/env bash
# Keeps the post log and the encrypted X sign-in on a separate "social-data" branch,
# so posting never touches the website on main.
set -euo pipefail
case "$1" in
  checkout)
    if git fetch -q --depth=1 origin social-data:social-data 2>/dev/null; then
      git worktree add -q data social-data
    else
      git worktree add -q --orphan -b social-data data
    fi
    ;;
  save)
    cd data
    git add -A
    if git diff --cached --quiet; then echo "Nothing to save"; exit 0; fi
    git -c user.name="hush-social-bot" -c user.email="hush-social-bot@users.noreply.github.com" \
      commit -q -m "$2"
    # Another run may have pushed meanwhile: rebase onto it and try again.
    for i in 1 2 3; do
      if git push -q origin social-data; then exit 0; fi
      git pull -q --rebase origin social-data || { git rebase --abort || true; }
      sleep $((i * 3))
    done
    echo "Could not save the post log" >&2; exit 1
    ;;
esac
