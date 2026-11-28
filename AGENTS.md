# AGENTS.md

A guide for AI assistants (Claude, ChatGPT, Codex, Cursor, …) helping you set up,
use, or modify **billbot**. Point your assistant at this file — "read AGENTS.md" —
and it has everything it needs. No secrets live here; it is safe to share.

## What billbot is

One Python file (`billbot.py`) that emails you a daily credit-card bill reminder.
Each run it:
1. reads your mailbox over IMAP (Gmail by default; also Yahoo, paid Zoho, or
   Rediffmail Pro via `MAIL_PROVIDER`) and keeps this month's statement emails
   from the banks you listed in `cards.txt`,
2. opens each card's **password-protected statement PDF** to read the amount,
3. sends one digest — emailed to you by default, or to Telegram
   (`NOTIFY=telegram`), or printed to the console (`NOTIFY=console`).

Due dates are **not** read from PDFs — they come from the verified due day in
`cards.txt`. Stdlib only, except two PDF readers (`pypdf`, `pypdfium2`).

## Set it up (first time)

```bash
pip install "pypdf[crypto]" "pypdfium2>=5"   # read password-protected PDFs
python3 billbot.py                            # asks for Gmail + App Password, writes billbot.env
```

Then edit **`cards.txt`**, one line per card:
`bank | card last-4 | PDF password | sender email | due day`
(see `cards.txt.example` for a ready line per Indian bank). Run `python3
billbot.py` again to send your first digest. Full walkthrough: **SETUP.md**.
You need a Gmail **App Password** (not your login password) with 2-Step
Verification on — plain login is blocked.

## Everyday tasks

| You want to… | Do this |
|---|---|
| Add / change a card | Edit `cards.txt` (one line per card, `\|`-separated). |
| Use a non-Gmail mailbox | In `billbot.env`: `MAIL_PROVIDER=yahoo` \| `zoho` \| `zoho.in` \| `rediffmailpro` (app password each). Outlook/M365 unsupported (OAuth2 only); free Zoho/Rediff have no IMAP. |
| Send to Telegram instead of email | In `billbot.env`: `NOTIFY=telegram` + `TELEGRAM_TOKEN` + `TELEGRAM_CHAT_ID`. |
| Test without sending | `DRY_RUN=1 python3 billbot.py` (prints the digest, sends nothing). |
| A bank's amount is blank/wrong | `python3 billbot.py --debug` → review `billbot-debug.log`, email it to the author (see README). |
| Run it daily | One cron line, or GitHub Actions / a VPS — see `deployment/`. |
| Change notify/filter defaults | `billbot.env` (see `billbot.env.example` for every option). |

## Files

- `billbot.py` — the whole program (config, setup, fetch, parse, send).
- `test_billbot.py` — self-check: `python3 test_billbot.py`. **Run after any logic change.**
- `cards.txt` / `billbot.env` — **your private config** (gitignored, `chmod 600`).
  Templates: `cards.txt.example`, `billbot.env.example`.
- `qr.jpeg` — UPI QR shown in the email footer.
- `deploy.sh`, `deployment/` — run it always-on (VPS / GitHub Actions / Raspberry Pi).
- `README.md`, `SETUP.md` — user docs.

## Rules for an assistant editing this repo

- **Never create, edit, or overwrite `billbot.env` or `cards.txt`.** They hold
  live secrets (Gmail App Password, PDF passwords). Propose the change and let the
  owner apply it. (`billbot.py`'s own first-run setup writing them is fine.)
- **Trust over coverage.** Never show a bill amount the parser isn't sure of —
  prefer `check email`. No OCR, no guessing on money. A confident-but-wrong number
  is worse than none.
- **Due dates come only from `cards.txt`** (`due_from_day`), never parsed from the
  PDF. Don't add date-parsing back.
- **Untrusted input = email bodies + PDFs.** Keep the guards: `strip_html` caps
  body size, `pdf_text` wraps parsing in try/except, keep `pypdfium2>=5`.
- **Calibrate parser/filter changes against a real statement**, then re-run
  `DRY_RUN=1 python3 billbot.py` to confirm no bank regresses. Amount extraction is
  bank-format-specific (`pick_amount` picks which source to trust per layout).
- Keep it one file, stdlib + the two PDF libs, ARM-friendly. Add a check to
  `test_billbot.py` for any new parser/branch.

## How the pipeline works (for parser changes)

`fetch_bills` → `dedup` → `render`, one pass:
1. **IMAP fetch, header-first** — search this month, fetch headers for all, filter
   by sender/subject, pull full bodies only for matches (speed on a busy inbox).
2. **Filter** (`match`) — sender must contain a bank keyword from `cards.txt`;
   subject must contain a statement keyword and no excluded one (skips OTPs, alerts,
   promos, bank-account statements).
3. **Open the PDF** (`pdf_text`) — pypdf first, then pypdfium2 for PDFs pypdf
   can't read; each tries the card's passwords then `""`.
4. **Pick the amount** (`pick_amount`) — a labeled body total wins; else defer to
   the PDF's labeled total; else body → layout box → any PDF amount.
5. **Dedup** to one line per card (last-4 is the identity).
6. **Render** — `• <bank> ••<card> · <amount> · <due-status>`.
