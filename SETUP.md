# Basic setup — Linux / macOS / Windows

Billbot runs anywhere Python 3 runs; the setup is identical on all three OSes —
only the scheduling step differs. For always-on options (GitHub Actions, a
VPS, a Raspberry Pi) see [`deployment/`](deployment/).

## 1. Prerequisites
- **Python 3.8+** — already on Linux/macOS; on Windows install from
  [python.org](https://www.python.org/downloads/) and tick
  *“Add Python to PATH”*.
- A **Gmail App Password** (requires 2-Step Verification): open
  **https://myaccount.google.com/apppasswords**, name it `billbot`, click
  *Create*, copy the 16 characters. (Not in the browser? Advanced Protection is
  on, or it's a Workspace account with app passwords disabled.)

## 2. Get the code + install the PDF readers
```bash
git clone <repo-url> billbot && cd billbot
pip install "pypdf[crypto]" "pypdfium2>=5"
```
Windows: use `py -m pip install "pypdf[crypto]" "pypdfium2>=5"` if `pip` isn't
found.

## 3. First run — it sets itself up
```bash
python3 billbot.py        # Windows: python billbot.py
```
It asks for your Gmail address + App Password (verifying the login on the spot),
writes `billbot.env`, and creates `cards.txt`. By default the digest is
**emailed to you** — no Telegram, no extra config.

## 4. Add your cards
Open **`cards.txt`** and add one line per card (see `cards.txt.example` for a
ready line per Indian bank):
```
bank | card last-4 | PDF password | sender email | due day
hdfcbank | 0429 | yourPdfPassword | Emailstatements.cards@hdfcbank.bank.in | 15
```
- **due day** — verify it once from a real statement (the day the bill is due).
  A fixed day stays correct every month.
- Image-only statements (e.g. **HSBC**): set the PDF password to `skip` → the
  digest shows `check email` instead of a wrong number.

Preview without sending, then send for real:
```bash
DRY_RUN=1 python3 billbot.py     # prints what it WOULD send
python3 billbot.py               # sends; check your inbox
```

## 5. Schedule it (daily)
- **Linux / macOS** — `crontab -e`, then add (absolute paths):
  ```
  0 9 * * * /full/path/to/billbot.py >> /full/path/to/billbot.log 2>&1
  ```
- **Windows** — Task Scheduler → *Create Basic Task* → Daily → *Start a
  program*: program `python`, arguments `C:\path\to\billbot.py`. The PC must be
  on at that time (otherwise use a VPS/Pi/GitHub Actions — see `deployment/`).

## Optional: Telegram instead of email
In `billbot.env`: `NOTIFY=telegram`, `TELEGRAM_TOKEN` (from **@BotFather** —
message the bot once first), `TELEGRAM_CHAT_ID` (the `"chat":{"id":…}` from
`https://api.telegram.org/bot<TOKEN>/getUpdates`).

## Maintenance
- Revoke access anytime: delete the app password at the apppasswords URL
  (mail-scoped, reversible).
- Logs: `tail -f billbot.log`.
