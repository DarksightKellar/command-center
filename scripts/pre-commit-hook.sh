#!/bin/sh
# Block direct commits to master. All work must happen in worktrees.
# Merges from other branches are still allowed.

branch=$(git branch --show-current 2>/dev/null)

if [ "$branch" = "master" ]; then
    echo "⛔ Direct commits to master are blocked."
    echo "   Create a worktree branch and work there instead."
    echo "   Merges from worktree branches are allowed."
    exit 1
fi
