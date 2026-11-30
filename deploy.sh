#!/usr/bin/env bash
# Deploy billbot to the Oracle VPS by rsync (same pattern as combinescanner).
# Secrets (billbot.env) and logs are NEVER pushed — you fill billbot.env on the box once.
#
#   ./deploy.sh            # push code
#   ./deploy.sh --cron     # push code + install the daily 9pm IST cron line if missing
#
# Override the target if needed:
#   SSH_KEY=~/.ssh/oracle_cloud.pem  VPS=ubuntu@141.148.196.30  REMOTE_DIR=~/billbot  ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

SSH_KEY="${SSH_KEY:-$HOME/.ssh/oracle_cloud.pem}"
VPS="${VPS:-ubuntu@141.148.196.30}"
REMOTE_DIR="${REMOTE_DIR:-/home/ubuntu/billbot}"
SSH="ssh -i $SSH_KEY $VPS"

echo "→ rsync code to $VPS:$REMOTE_DIR"
$SSH "mkdir -p $REMOTE_DIR"
rsync -az --delete \
  --exclude 'billbot.env' --exclude 'cards.txt' --exclude '*.log' --exclude '__pycache__' --exclude '.git' \
  -e "ssh -i $SSH_KEY" \
  billbot.py qr.jpeg billbot.env.example cards.txt.example SETUP.md README.md AGENTS.md CLAUDE.md \
  "$VPS:$REMOTE_DIR/"
$SSH "chmod +x $REMOTE_DIR/billbot.py"

# pypdf + pypdfium2 read the password-protected statement PDFs (hybrid engine).
$SSH "python3 -m pip install --user -q 'pypdf[crypto]' 'pypdfium2>=5' || pip3 install --user -q 'pypdf[crypto]' 'pypdfium2>=5'" || \
  echo "⚠  Could not install PDF libs on the box — SSH in and run: pip3 install --user 'pypdf[crypto]' 'pypdfium2>=5'"

# First deploy: seed billbot.env + cards.txt from the examples so the box has files to edit.
if ! $SSH "test -f $REMOTE_DIR/billbot.env"; then
  $SSH "cp $REMOTE_DIR/billbot.env.example $REMOTE_DIR/billbot.env && chmod 600 $REMOTE_DIR/billbot.env"
  echo "⚠  Created $REMOTE_DIR/billbot.env from the example — SSH in and fill it with real creds:"
  echo "   $SSH ; nano $REMOTE_DIR/billbot.env"
fi
if ! $SSH "test -f $REMOTE_DIR/cards.txt"; then
  $SSH "cp $REMOTE_DIR/cards.txt.example $REMOTE_DIR/cards.txt && chmod 600 $REMOTE_DIR/cards.txt"
  echo "⚠  Created $REMOTE_DIR/cards.txt from the example — add your cards (bank | last-4 | PDF password)."
fi

if [[ "${1:-}" == "--cron" ]]; then
  LINE="0 21 * * * $REMOTE_DIR/billbot.py >> $REMOTE_DIR/billbot.log 2>&1"
  # Strip the obsolete run.sh wrapper line from older deploys, else it + billbot.py both
  # fire at 9am and the digest sends twice. (billbot.py now self-loads its env via __file__.)
  $SSH "crontab -l 2>/dev/null | grep -qF '$REMOTE_DIR/run.sh' && \
        ( crontab -l 2>/dev/null | grep -vF '$REMOTE_DIR/run.sh' | crontab - ) || true"
  # Idempotent: add the line only if billbot.py isn't already scheduled. (billbot.py
  # finds billbot.env/cards.txt next to itself via __file__, so no wrapper/cd is needed.)
  $SSH "( crontab -l 2>/dev/null | grep -qF '$REMOTE_DIR/billbot.py' ) || \
        ( ( crontab -l 2>/dev/null; echo 'CRON_TZ=Asia/Kolkata'; echo '$LINE' ) | crontab - )"
  echo "→ cron ensured (21:00 IST daily). Current crontab:"
  $SSH "crontab -l"
fi

echo "✓ done. Dry-run test on the box:"
echo "  $SSH"
echo "  cd $REMOTE_DIR && DRY_RUN=1 python3 billbot.py"
