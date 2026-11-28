# Deployment — always-on options

Basic single-machine setup is in [../SETUP.md](../SETUP.md). These guides make
billbot run **unattended**, so you get the digest every day without leaving your
own PC on.

Pick a host:

- **[GitHub Actions](github-actions.md)** — free, no server at all; runs in
  GitHub's cloud on a daily schedule.
- **[VPS](vps.md)** — a free-tier Linux box you control (e.g. Oracle
  Always-Free).
- **[Raspberry Pi](raspberry-pi.md)** — a cheap always-on box at home
  (one-time hardware).

All three run the same `billbot.py`; only the host and scheduler differ. Due
dates come from your `cards.txt` (verified once, correct every cycle), so
there's nothing to maintain after setup.
