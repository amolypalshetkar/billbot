# Deploy on a VPS (Linux, cron)

Any always-on Linux box works — e.g. an **Oracle Cloud Always-Free** instance
(ARM or x86).

## 1. One-time: push the code + schedule it
From your laptop (point the vars at your box, or edit the defaults in
`deploy.sh`):
```bash
SSH_KEY=~/.ssh/your_key.pem  VPS=user@host  REMOTE_DIR=~/billbot  ./deploy.sh --cron
```
`deploy.sh`:
- rsyncs the code (and `qr.jpeg`) — **never** your secrets,
- installs `pypdf[crypto]` + `pypdfium2` on the box,
- seeds `billbot.env` / `cards.txt` from the examples on first deploy,
- with `--cron`, schedules `0 9 * * *` IST, calling `billbot.py` directly (it
  self-locates `billbot.env`/`cards.txt` next to itself — no wrapper needed).

## 2. On the box: fill in your secrets
```bash
ssh -i ~/.ssh/your_key.pem user@host
cd ~/billbot
nano billbot.env     # IMAP_USER, IMAP_PASS       (chmod 600 already set)
nano cards.txt       # your cards — see cards.txt.example
DRY_RUN=1 python3 billbot.py      # preview; sends nothing
```
Secrets are never rsynced — you fill them on the box once, then redeploy code
freely with `./deploy.sh`.

## Notes
- Needs Python 3 + pip: `sudo apt install -y python3-pip` on Ubuntu.
- ARM boxes (Oracle Ampere): both PDF libs ship aarch64 wheels, so `pip install`
  just works.
- Logs: `tail -f ~/billbot/billbot.log`.
