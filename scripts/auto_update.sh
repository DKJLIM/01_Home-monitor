#!/usr/bin/env bash
# auto_update.sh — pull new code from GitHub and restart the dashboard.
#
# Run by home-monitor-update.timer every few minutes, so pushing to GitHub is
# all it takes to deploy; nothing has to connect into the Pi.
#
# Safety:
#   * fast-forward only — never overwrites or merges local changes
#   * the new code must at least compile, otherwise it is rolled back and the
#     dashboard keeps running the previous version
#   * the service is only restarted when the code actually changed
#
# Manual run:  ./scripts/auto_update.sh
# Other branch: AUTO_UPDATE_BRANCH=release ./scripts/auto_update.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BRANCH="${AUTO_UPDATE_BRANCH:-main}"
SERVICE="home-monitor"
PYTHON="$REPO_DIR/.venv/bin/python"

cd "$REPO_DIR"

# Only follow $BRANCH. If the Pi has been switched to another branch for testing
# (e.g. dev/custom-luts), leave it alone instead of merging $BRANCH into it.
CURRENT="$(git rev-parse --abbrev-ref HEAD)"
if [ "$CURRENT" != "$BRANCH" ]; then
    echo "on branch $CURRENT (auto-update follows $BRANCH) — skipping"
    exit 0
fi

git fetch --quiet origin "$BRANCH"
OLD="$(git rev-parse HEAD)"
NEW="$(git rev-parse "origin/$BRANCH")"

if [ "$OLD" = "$NEW" ]; then
    echo "up to date at ${OLD:0:7}"
    exit 0
fi

if ! git merge-base --is-ancestor "$OLD" "$NEW"; then
    echo "ERROR: local ${OLD:0:7} is not an ancestor of origin/$BRANCH ${NEW:0:7} — not updating" >&2
    exit 1
fi

echo "updating ${OLD:0:7} -> ${NEW:0:7}"
git merge --ff-only --quiet "origin/$BRANCH"

# The new code must compile (syntax check only — nothing is executed or written).
check_compiles() {
    "$PYTHON" - <<'PY'
import glob, sys
files = glob.glob("src/*.py") + glob.glob("src/modules/*.py") + glob.glob("scripts/*.py")
bad = 0
for f in files:
    try:
        compile(open(f, encoding="utf-8").read(), f, "exec")
    except SyntaxError as exc:
        print(f"SYNTAX ERROR in {f}: {exc}", file=sys.stderr)
        bad += 1
sys.exit(1 if bad else 0)
PY
}

if ! check_compiles; then
    echo "ERROR: new code does not compile — rolling back to ${OLD:0:7}" >&2
    git reset --hard --quiet "$OLD"
    exit 1
fi

if ! git diff --quiet "$OLD" "$NEW" -- requirements.txt pyproject.toml; then
    echo "WARNING: dependencies changed — run ./scripts/start.sh to install them" >&2
fi

# Restart only if code or dependencies changed. Docs, scripts and config.ini don't
# need it (config.ini is re-read on every refresh), so those updates cost no flash.
if git diff --name-only "$OLD" "$NEW" | grep -qE '^(src/|pyproject\.toml$|requirements\.txt$)'; then
    echo "restarting $SERVICE"
    sudo -n systemctl restart "$SERVICE"
else
    echo "no code changes — leaving $SERVICE running"
fi
echo "now at ${NEW:0:7}"
