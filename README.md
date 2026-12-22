# billbot

A Credit-card bill reminder. Reads your email for card statements,
opens each card's **password-protected statement PDF** to get the amount, and
emails you a daily digest (or pings Telegram) while the bill is still in scope.
Due dates come from `cards.txt`. Runs unattended on a VPS via cron — Python
stdlib plus two small PDF libraries (`pypdf` + `pypdfium2`).

## How it works

Each daily run: IMAP-searches this month's mail, keeps the statements from the
banks you listed in `cards.txt`, **decrypts each card's PDF** (with the password
you gave) to read the Total Amount Due, and sends one summary — emailed to you
by default, or to Telegram if you set `NOTIFY=telegram`. The due date comes from
each card's verified due day in `cards.txt`. A bill reappears every day for as
long as it stays in scope — no database, because IMAP is the source of truth.

## Sample run

What a daily digest looks like (example cards — your own numbers, amounts and
due dates come from your statements):

```
💳 Credit Card Bills — November 2026
Total due: ₹66,363.65

• SBI ••6090  ·            ₹15,200 · due 25 Nov (overdue)
• Axis ••7193 ·          ₹8,813.65 · due 30 Nov
• HDFC ••4821 ·            ₹42,350 · due 02 Dec
• HSBC ••3344 ·        check email · due 08 Dec
• IDFC ••9274 · no recent bill

```

Reading it:
- **overdue** — the due day in `cards.txt` has already passed for this cycle.
- **`check email`** — the statement is an image-only summary (e.g. HSBC, marked
  with the `skip` password), so billbot won't guess the amount — it tells you to
  open the mail yourself. It never shows a number it isn't sure of.
- **`no recent bill`** — a card in `cards.txt` whose latest statement isn't in the
  scan window (default last 45 days), so you know it was checked, not missed.

The e-mailed version is the same list as a tidy table with your UPI QR in the
footer; Telegram gets the text above.

## Files

- **`billbot.py`** — the whole thing: config, setup, and sending.
- **`test_billbot.py`** — dev self-check (`python3 test_billbot.py`); not needed
  to use billbot.
- **`qr.jpeg`** — UPI QR shown in the email footer.
- **`cards.txt.example`** — template for your cards
  (`bank | last-4 | PDF password | sender email | due day`).
- **`billbot.env.example`** — your Gmail login + notify settings (the script
  writes `billbot.env` for you).
- **`.github/workflows/billbot.yml`** — run it daily on GitHub Actions (see
  `deployment/`).
- **`deploy.sh`** — push + schedule on a VPS (`./deploy.sh --cron`).
- **`deployment/`** — always-on guides: GitHub Actions, VPS, Raspberry Pi.
- **`SETUP.md`** — basic setup for Linux / macOS / Windows.
- **`AGENTS.md`** — hand this to any AI assistant (Claude / ChatGPT / Codex) with
  "read AGENTS.md" and it can set up, use, or safely modify billbot for you.

## Quick start

You need Python 3 (already on Linux/macOS;
[python.org](https://www.python.org/downloads/) on Windows) and two packages.
Clone or download, then:

```bash
pip install "pypdf[crypto]" "pypdfium2>=5"   # read password-protected PDFs
python3 billbot.py        # first run asks for your Gmail address + App Password
                          # (verifies login), writes billbot.env, creates cards.txt
```

Then **edit `cards.txt`** — one line per card:
`bank | card last-4 | PDF password | sender email | due day` (see
`cards.txt.example` for a ready-made line per Indian bank). Run `python3
billbot.py` again and it sends your digest. On Windows it's just `python
billbot.py`. See **SETUP.md** for the Gmail App Password.

To send on a schedule, add one cron line (Linux/macOS)…

```bash
0 9 * * * /path/to/billbot.py >> /path/to/billbot.log 2>&1   # 9am daily
```

…or use **Task Scheduler** on Windows. The full step-by-step (all three OSes) is
in **[SETUP.md](SETUP.md)**.

## Deployment (always-on)

To get the digest daily without leaving your PC on, see
**[deployment/](deployment/)**:
- **[GitHub Actions](deployment/github-actions.md)** — free, no server (fork +
  secrets).
- **[VPS](deployment/vps.md)** — `./deploy.sh --cron` to a free-tier Linux box.
- **[Raspberry Pi](deployment/raspberry-pi.md)** — a cheap always-on box at
  home.

## Config

Two private files, both gitignored and `chmod 600`:

- **`billbot.env`** — your Gmail login + how to notify. Only `IMAP_USER` and
  `IMAP_PASS` (App Password) are required; the digest is **emailed to yourself**
  by default. For Telegram instead, set `NOTIFY=telegram` + `TELEGRAM_TOKEN` +
  `TELEGRAM_CHAT_ID`. Optional: `MAIL_PROVIDER` (see below), `NOTIFY_EMAIL`,
  `NOTIFY_CC` (comma-separated extra recipients Cc'd on the email digest),
  `BILL_CARDS`, `BILL_FROM`, `WINDOW_DAYS`, `IMAP_HOST`, `IMAP_FOLDER`, `DRY_RUN`.
  See `billbot.env.example`.
- **`cards.txt`** — your cards, one per line:
  `bank | card last-4 | PDF password | sender email | due day`. The sender email
  (or bank keyword) filters which mail is scanned; the due day is the only
  source of due dates. See `cards.txt.example`.

## Supported email providers

billbot reads your mailbox over IMAP and (for email digests) sends over SMTP, with
an **app password** — so any provider that allows app-password IMAP works. Set
`MAIL_PROVIDER` in `billbot.env` and the hosts are filled in for you:

| Provider | `MAIL_PROVIDER` | Works? | Notes |
|---|---|:---:|---|
| **Gmail** | `gmail` (default) | ✅ | App Password + 2-Step Verification. |
| **Yahoo Mail** | `yahoo` | ✅ | Generate an app password in Yahoo Account Security. |
| **Zoho Mail** | `zoho` / `zoho.in` | ✅ | **Paid plans only** (free Zoho has no IMAP). Enable IMAP in settings; use `zoho.in` for India. |
| **Rediffmail Pro** | `rediffmailpro` | ✅ | **Paid** Rediffmail Pro (free Rediffmail is POP-only — not supported). |
| **Outlook / Hotmail / Microsoft 365** | — | ❌ | Microsoft requires OAuth2; basic auth / app passwords were disabled. |

Not on the list? Any app-password IMAP host works — set `IMAP_HOST` / `SMTP_HOST`
directly (they override `MAIL_PROVIDER`). On Outlook or a free Zoho/Rediff account,
the simplest fix is to **auto-forward** your statement emails into a Gmail account
and point billbot there.

## A bank isn't working? Run `--debug`

If one bank's amount comes out blank or wrong, run:

```bash
python3 billbot.py --debug
```

This writes **`billbot-debug.log`** next to the script, recording — for each
statement it found — which PDF reader worked (`pypdf` / `pypdfium2`) or failed,
the amount each parser extracted, which one was picked, and the statement's
**total/amount lines only**.

**Your privacy:** the debug log contains **no PDF passwords, no card numbers,
and no due dates** — only which reader worked and the amount lines the parser
needs. Any long digit run (account/card numbers) is auto-redacted. Review the
file yourself, then email it to **amolypalshetkar@gmail.com** and say which bank
is wrong — that's enough to fix the parser and send you a solution.

## Security

Secrets live only in `billbot.env` and `cards.txt` (gitignored, `chmod 600`) —
never in the repo. The Gmail App Password is mail-scoped and revocable; the
script is read-only on your mailbox. PDF passwords never leave your machine.

## License

[MIT](LICENSE) — do anything, no warranty. The PDF readers it uses are
permissive too (`pypdf` BSD-3-Clause; `pypdfium2` Apache-2.0 / BSD-3-Clause).

---

Made with ❤️ with Claude.