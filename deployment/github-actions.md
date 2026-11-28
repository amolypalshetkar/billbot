# Deploy on GitHub Actions (free, no server)

Run billbot in GitHub's cloud on a daily schedule — nothing to host, nothing to
keep powered on.

## Steps
1. **Fork** this repo to your own GitHub account.
2. In your fork: **Settings → Secrets and variables → Actions → New repository
   secret.** Add:
   - `IMAP_USER` — your Gmail address
   - `IMAP_PASS` — your Gmail App Password
   - `CARDS` — paste your whole `cards.txt` content (one
     `bank | last-4 | PDF password | sender email | due day` line per card)
   - *Telegram instead of email?* also add `NOTIFY` = `telegram`,
     `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`.
3. Open the **Actions** tab → enable workflows (forks start with them off) →
   pick the *billbot* workflow → **Run workflow** to test immediately.

The workflow (`.github/workflows/billbot.yml`) installs the PDF engines, writes
`cards.txt` from the `CARDS` secret, and runs daily — `cron: "30 3 * * *"` (UTC)
= **09:00 IST**; edit that line to change the time.

## Caveats
- Scheduled runs are **best-effort** — they can lag up to ~an hour.
- GitHub **auto-disables** scheduled workflows after **60 days with no commits**
  (it emails you; one commit or a manual run re-arms it).
- Minutes are free for public repos; a ~30-second daily job is negligible on a
  private fork too.
