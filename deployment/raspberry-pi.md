# Deploy on a Raspberry Pi

A Pi is a cheap always-on box — treat it like the VPS/Linux setup.

## Steps
1. On Raspberry Pi OS (Lite is fine), install Python + git:
   ```bash
   sudo apt update && sudo apt install -y python3-pip git
   ```
2. Get the code + deps (pypdfium2 ships ARM wheels, so nothing compiles):
   ```bash
   git clone <repo-url> ~/billbot && cd ~/billbot
   pip install --user "pypdf[crypto]" "pypdfium2>=5"
   ```
3. First run + add your cards (same flow as [../SETUP.md](../SETUP.md)):
   ```bash
   python3 billbot.py        # sets up billbot.env, creates cards.txt
   nano cards.txt            # add your cards
   DRY_RUN=1 python3 billbot.py
   ```
4. Schedule it with cron:
   ```bash
   crontab -e
   # add:
   0 9 * * * /home/pi/billbot/billbot.py >> /home/pi/billbot/billbot.log 2>&1
   ```

## Notes
- Keep the Pi powered and online — it only needs ~30 seconds of network a day.
- If a wheel is missing on 32-bit Pi OS, switch to **64-bit Raspberry Pi OS**
  (full wheel support).
