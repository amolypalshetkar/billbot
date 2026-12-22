#!/usr/bin/env python3
"""Credit-card bill reminder. Reads email, emails you a daily digest (or pings Telegram).

Run once per day from cron on the VPS:
    0 9 * * *  cd /path && /usr/bin/python3 billbot.py >> billbot.log 2>&1

Each run finds recent bill emails (the last WINDOW_DAYS, default 45 -- wide enough to
always catch each card's latest statement, which arrives in the PRIOR calendar month),
opens each card's password-protected statement PDF to read the amount + due date
(passwords come from cards.txt), and sends ONE digest. A card's current bill reappears
every day until next cycle's statement replaces it -- the daily reminder, with no state
to store because IMAP is the source of truth. Reading PDFs uses a hybrid: pypdf for most,
pypdfium2 (Chrome's PDFium) for fonts pypdf can't read; pypdf's AES needs cryptography.
Install:  pip install "pypdf[crypto]" "pypdfium2>=5".

Cards live in cards.txt (one line per card: "bank | last-4 | PDF password | sender
email"); each entry's email/keyword is the sender filter. Login + notify live in env:
    MAIL_PROVIDER    gmail (default) | yahoo | zoho | zoho.in | rediffmailpro
                     -- fills IMAP_HOST + SMTP_HOST for you (needs an app password)
    IMAP_HOST        override the host (wins over MAIL_PROVIDER); default imap.gmail.com
    IMAP_USER        mailbox login
    IMAP_PASS        mailbox password / Gmail app password
    IMAP_FOLDER      default INBOX
    BILL_FROM        comma-separated sender substrings (fallback if cards.txt empty)
    BILL_SUBJECT     comma-separated subject keywords
                     default: statement,e-statement,bill is due,bill is overdue
    BILL_CARDS       comma-separated last-4s to restrict the digest to (optional)
    NOTIFY           email (default) | telegram | console (print to stdout, send nothing)
    NOTIFY_EMAIL     where to mail the digest (default: IMAP_USER, i.e. yourself)
    NOTIFY_CC        extra recipients, comma-separated (optional)
    SMTP_HOST/PORT   default smtp.gmail.com / 465 (only if NOTIFY=email, non-Gmail)
    TELEGRAM_TOKEN   bot token        (only if NOTIFY=telegram)
    TELEGRAM_CHAT_ID chat id to message (only if NOTIFY=telegram)
    WINDOW_DAYS      how many days back to scan for statements (default 45)
    DRY_RUN          if set, print instead of sending (no creds needed to test)
"""
import email
import email.utils
import html
import imaplib
import json
import logging
import os
import re
import smtplib
import sys
from email.message import EmailMessage

logging.getLogger("pypdf").setLevel(logging.ERROR)  # mute "fontTools is required" noise
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

# billbot.env + cards.txt live next to this script, so cron/Windows find them
# regardless of CWD. billbot.env = Gmail login + notify; cards.txt = per-card table.
ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "billbot.env")
CARDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cards.txt")

# ponytail: regex heuristics, bank formats vary. Add per-sender parsers only for
# cards whose emails these miss -- the subject is always shown as a fallback.
AMOUNT_RE = re.compile(r"(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
# Preferred: a labeled total, with or without a currency symbol. Picks the first
# labeled total in the body -- "Total Due" normally precedes "Minimum Due".
# ponytail: first-match wins; order labels total-before-minimum if a bank reverses them.
LABELED_AMOUNT_RE = re.compile(
    r"(?:total amount due|total amount payable|total due|total outstanding|amount payable|amount due)"
    r"\s*[:\-]?\s*(?:₹|Rs\.?|INR)?\s*([\d,]+(?:\.\d{1,2})?)", re.I)
# "ending 1234", "ending in 1234", "XX1234", "****1234", "card no xx1234"
CARD_RE = re.compile(r"(?:ending(?:\s*(?:in|with))?|x{2,}|\*{2,})[\s:#-]*(\d{4})\b", re.I)
# Due dates are NOT parsed from statements -- they come from the owner-verified "due day"
# in cards.txt (fixed per card, so reliable every cycle). See due_from_day / render.


def strip_html(s):
    # ponytail: regex tag strip, good enough for amount/date extraction, not
    # rendering. Use html.parser if a body ever needs real structure.
    # Drop <style>/<script> blocks first: their CSS/JS text isn't content and leaks
    # numbers (e.g. "max-width:1500px") into amount parsing. Then strip tags, and
    # unescape AFTER so &#8377; -> ₹, &amp; -> & become parseable.
    # security: cap first -- a hostile body with many unterminated <style> tags could
    # make the lazy backreference regex go quadratic; a statement's amount is near the
    # top, so 200 KB is ample and bounds the worst case to well under a second.
    s = s[:200_000]
    s = re.sub(r"<(style|script)\b[^>]*>.*?</\1>", " ", s, flags=re.I | re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def has_attachment(msg):
    for part in msg.walk():
        if part.get_filename() or part.get_content_disposition() == "attachment":
            return True
    return False


def body_text(msg):
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            return _decode(part)
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            return strip_html(_decode(part))
    return ""


def _decode(part):
    raw = part.get_payload(decode=True) or b""
    return raw.decode(part.get_content_charset() or "utf-8", "replace")


def parse_amount(text):
    m = LABELED_AMOUNT_RE.search(text) or AMOUNT_RE.search(text)
    return m.group(1).replace(",", "") if m else None


def parse_labeled_amount(text):
    # Only a *labeled* total (e.g. "Total Amount Due: Rs X"). Use on the email body,
    # where a bare "Rs 1,500" is often junk (rewards, a fee, a cover-note number).
    m = LABELED_AMOUNT_RE.search(text)
    return m.group(1).replace(",", "") if m else None


def pick_amount(body_labeled, body_any, pa, pdf_labeled, pdf_plain):
    # Choose the bill total from the candidates. The statement PDF is authoritative, but
    # no single reader wins for every bank: a *labeled* total ("Total Amount Due N") is
    # right when label+value are adjacent (AU, Axis); parse_statement's box is right when
    # they're on separate rows (SBI, HDFC). Rules, in order:
    #  1. a labeled total in the email body is trustworthy (Federal, IndusInd).
    #  2. an UNLABELED body number that conflicts with the PDF's labeled total is junk ->
    #     take the PDF's labeled total (Axis: body "1500" vs PDF "8813.65").
    #  3. otherwise: body number (AU), then the layout box (SBI/HDFC), then any PDF amount.
    if body_labeled:
        return body_labeled
    if body_any and pdf_labeled and body_any != pdf_labeled:
        return pdf_labeled
    return body_any or pa or pdf_labeled or pdf_plain


def parse_card(text):
    m = CARD_RE.search(text)
    return m.group(1) if m else None


def parse_statement(text):
    """Pull the Total Amount Due from a layout-extracted statement PDF, where the value
    sits in a column next to (or a row below) its label. Returns the amount string or None.
    ponytail: positional heuristic calibrated to HDFC + SBI summary boxes. When a new
    bank's layout misses, peek the PDF text (scratchpad) and add a case -- don't guess."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        low = ln.strip().lower()
        if "total amount due" in low:
            # HDFC: "...TOTAL AMOUNT DUE" is the rightmost header -> value is the last
            # number on the next populated row. SBI: label then value on its own line.
            rightmost = low.endswith("total amount due")
            for nxt in lines[i + 1:i + 7]:
                nums = re.findall(r"[\d,]+\.\d{2}", nxt)
                if nums:
                    return (nums[-1] if rightmost else nums[0]).replace(",", "")
    return None


def due_from_day(day_str, ref):
    # Resolve the owner-verified due *day-of-month* (cards.txt) to a date: the first
    # occurrence of that day on/after `ref` (the statement's arrival date). That's this
    # bill's real due date -- it may fall before today, which render flags as overdue.
    # A fixed day stays correct every cycle (a stored full date would go stale).
    try:
        day = int(str(day_str).strip())
    except (ValueError, TypeError):
        return None
    if not 1 <= day <= 31:
        return None
    from calendar import monthrange
    y, m = ref.year, ref.month
    if day < ref.day:                         # ref month's day already passed -> next month
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, min(day, monthrange(y, m)[1]))


def match(subject, sender, from_kw):
    # Keep only true statement/bill subjects -- NOT "credit card" or "due" alone,
    # which match every transaction alert, OTP and promo. from_kw is the bank/sender
    # keyword list from cards.txt (empty = don't filter by sender).
    subj_kw = [k.strip().lower() for k in os.environ.get(
        "BILL_SUBJECT", "statement,e-statement,bill is due,bill is overdue").split(",")]
    # NB: not bare "cashback" -- that would drop the "Cashback SBI Card" statement.
    # "offer"/"deals" already catch cashback *promos*.
    excl = [k.strip().lower() for k in os.environ.get(
        "BILL_EXCLUDE", "otp,transaction alert,reversed,deals,apply for,easy emi,"
        "limits,offer,bank statement from").split(",") if k.strip()]
    s, f = subject.lower(), sender.lower()
    if from_kw and not any(k in f for k in from_kw):
        return False
    if any(k in s for k in excl):
        return False
    # Trust a statement-dedicated mailbox: a sender whose local part contains "statement"
    # (e.g. cc.statements@axis.bank.in, Emailstatements.cards@hdfcbank.bank.in) sends
    # statements, not promos -- accept it even when the subject has no bill keyword (some
    # banks title statements oddly). A mixed mailbox like scapiacards@ or noreply@ does
    # NOT qualify, so its promos/alerts still need a subject keyword. Excludes still apply.
    if any(t in f for t in from_kw if "@" in t and "statement" in t.split("@")[0]):
        return True
    return any(k in s for k in subj_kw)


def pdf_attachment(msg):
    for part in msg.walk():
        if part.get_content_type() == "application/pdf" or \
           (part.get_filename() or "").lower().endswith(".pdf"):
            data = part.get_payload(decode=True)
            if data:
                return data
    return None


def have_pdf_engine():
    from importlib.util import find_spec
    return bool(find_spec("pypdf") or find_spec("pypdfium2"))


def pdf_text(pdf_bytes, passwords):
    # Decrypt a password-protected statement PDF and return its text. Hybrid engine:
    # pypdf first (pure Python + layout mode; AES needs cryptography), then pypdfium2
    # (Chrome's PDFium) for PDFs pypdf can't read -- e.g. Axis's "Too many character
    # widths" font bug. ponytail: text PDFs only; a scanned/image statement yields
    # nothing -> "check email". The two engines have complementary blind spots.
    return _pypdf_text(pdf_bytes, passwords) or _pdfium_text(pdf_bytes, passwords)


def _pypdf_text(pdf_bytes, passwords):
    import io
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        r = PdfReader(io.BytesIO(pdf_bytes))
        if r.is_encrypted and not any(_try_decrypt(r, pw) for pw in list(passwords) + [""]):
            return ""  # no password worked
        t = "\n".join(_page_text(p) for p in r.pages)
        return t if t.strip() else ""
    except Exception:
        return ""


def _page_text(page):
    # Prefer layout mode (keeps each summary value near its label); fall back to plain
    # extraction when layout errors (some fonts trip pypdf's "Too many character widths").
    for kwargs in ({"extraction_mode": "layout"}, {}):
        try:
            t = page.extract_text(**kwargs)
            if t and t.strip():
                return t
        except Exception:
            continue
    return ""


def _try_decrypt(reader, pw):
    try:
        return bool(reader.decrypt(pw))
    except Exception:
        return False


def _pdfium_text(pdf_bytes, passwords):
    # Fallback: Chrome's PDFium via pypdfium2. Reads fonts pypdf chokes on and decrypts
    # AES itself (no cryptography package). Puts label + value on one line, so a labeled
    # "Total Amount Due 8813.65" is caught by parse_amount directly.
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return ""
    for pw in list(passwords) + [None]:
        try:
            doc = pdfium.PdfDocument(pdf_bytes, password=pw or None)
        except Exception:
            continue
        try:
            t = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
            return t if t.strip() else ""
        except Exception:
            return ""
    return ""


def _parse_cards(lines):
    # cards.txt: one line per card  ->  bank | card last-4 | PDF password | sender email
    # (sender email is optional; when given it's matched exactly against the From line.)
    cards = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            continue
        cards.append({"from": parts[0].lower(), "card": parts[1],
                      "pwd": parts[2] if len(parts) > 2 else "",
                      "email": parts[3].lower() if len(parts) > 3 else "",
                      "due_day": parts[4] if len(parts) > 4 else ""})
    return cards


def card_token(c):
    # The sender substring to match this card: its exact email if given, else the
    # bank keyword. Also the password/card lookup key for a matched message.
    return c["email"] or c["from"]


def pick_card(text, bank_entries):
    # Which card this statement is for. Statements mask the number and reveal a tail of
    # 2-4 digits (SBI shows only "XX90"), so match that tail against this bank's known
    # last-4s from cards.txt. Falls back to a lone card, then any 4-digit tail parsed.
    known = [e["card"] for e in bank_entries if e["card"]]
    tails = set(re.findall(
        r"(?:ending(?:\s*(?:in|with))?|x{2,}|\*{2,})[\s:#-]*(\d{2,4})\b", text, re.I))
    hits = {k for k in known for t in tails if k.endswith(t)}
    if len(hits) == 1:
        return next(iter(hits))
    present = {k for k in known if k in text}        # full last-4 printed somewhere
    if len(present) == 1:
        return next(iter(present))
    if len(set(known)) == 1:
        return known[0]
    full = {t for t in tails if len(t) == 4}          # not in cards.txt: use a plain last-4
    return next(iter(full)) if len(full) == 1 else None


def load_cards(path=CARDS_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            return _parse_cards(f.read().splitlines())
    except FileNotFoundError:
        return []


# Email providers billbot works with out of the box: basic-auth IMAP + implicit-SSL
# SMTP (port 465), same as Gmail. Set MAIL_PROVIDER to one of these names and the
# hosts are filled in; or set IMAP_HOST/SMTP_HOST yourself (those win). Each needs an
# app password with 2FA on. NOT here: Outlook/Microsoft 365 (OAuth2 only, unsupported)
# and FREE Zoho / FREE Rediffmail (no IMAP — paid tiers only). (imap_host, smtp_host)
PROVIDERS = {
    "gmail":         ("imap.gmail.com",         "smtp.gmail.com"),
    "yahoo":         ("imap.mail.yahoo.com",    "smtp.mail.yahoo.com"),
    "zoho":          ("imap.zoho.com",          "smtp.zoho.com"),      # paid plan; enable IMAP first
    "zoho.in":       ("imap.zoho.in",           "smtp.zoho.in"),       # Zoho India data centre
    "rediffmailpro": ("imap.rediffmailpro.com", "smtp.rediffmailpro.com"),  # paid Rediffmail Pro
}


def imap_host():
    # Explicit IMAP_HOST wins; else the MAIL_PROVIDER preset; else Gmail.
    p = PROVIDERS.get(os.environ.get("MAIL_PROVIDER", "").strip().lower())
    return os.environ.get("IMAP_HOST") or (p[0] if p else "imap.gmail.com")


def smtp_host():
    p = PROVIDERS.get(os.environ.get("MAIL_PROVIDER", "").strip().lower())
    return os.environ.get("SMTP_HOST") or (p[1] if p else "smtp.gmail.com")


def fetch_bills(cards):
    M = imaplib.IMAP4_SSL(imap_host())
    try:
        M.login(os.environ["IMAP_USER"], os.environ["IMAP_PASS"])
    except imaplib.IMAP4.error:
        raise SystemExit(
            "Gmail login failed (invalid credentials). Use a 16-character Gmail App "
            "Password — not your normal password — with 2-Step Verification on; see "
            "SETUP.md. Fix IMAP_PASS in billbot.env, or delete billbot.env to redo setup.")
    M.select(os.environ.get("IMAP_FOLDER", "INBOX"))
    # Rolling lookback (not the calendar month): a statement arrives ~2-3 weeks before
    # its due date, usually in the PRIOR calendar month, so anchoring to day-1 showed
    # "no bill" on/after the 1st until the next statement landed. WINDOW_DAYS is sized to
    # always contain each card's most recent statement (cycles are ~30 days apart); dedup
    # keeps the newest per card, so this cycle's bill carries forward until the next one.
    # `or "45"`: an unset GitHub Actions secret arrives as "" (not missing), so .get's
    # default wouldn't fire and int("") would blow up -- same trap as NOTIFY_EMAIL.
    since_dt = datetime.now() - timedelta(days=int(os.environ.get("WINDOW_DAYS") or "45"))
    _, data = M.search(None, "SINCE", since_dt.strftime("%d-%b-%Y"))
    ids = data[0].split()
    only_cards = {c.strip() for c in os.environ.get("BILL_CARDS", "").split(",") if c.strip()}
    # Sender filter = the bank keywords from cards.txt (BILL_FROM env is a fallback).
    from_kw = [card_token(c) for c in cards] or \
        [k.strip().lower() for k in os.environ.get("BILL_FROM", "").split(",") if k.strip()]
    bills = []
    # Pass 1: cheap header-only fetch for ALL recent mail, filter by sender/subject.
    # (Fetching every full body first is what made this crawl on a busy inbox.)
    if not ids:
        M.logout()
        return bills
    _, hdrs = M.fetch(b",".join(ids), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
    want = []
    for num, part in zip(ids, (p for p in hdrs if isinstance(p, tuple))):
        h = email.message_from_bytes(part[1])
        subject = _hdr(h.get("Subject", ""))
        sender = h.get("From", "")
        if match(subject, sender, from_kw):
            want.append((num, subject, sender, h.get("Date")))
    use_pdf = have_pdf_engine()
    # Pass 2: full body (and PDF statement) only for the handful that matched.
    for num, subject, sender, date in want:
        _, msgdata = M.fetch(num, "(RFC822)")
        msg = email.message_from_bytes(msgdata[0][1])
        dt = email.utils.parsedate_to_datetime(date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        text = subject + "\n" + body_text(msg)
        body_labeled, body_any = parse_labeled_amount(text), parse_amount(text)
        sl = sender.lower()
        bank_entries = [c for c in cards if card_token(c) in sl]
        pdf = pdf_attachment(msg)
        # Password "skip" marks a PDF whose summary is an image (e.g. HSBC) -- unreadable
        # by any engine, and its T&C text is full of illustration numbers. Don't parse it,
        # so the digest honestly says "check email" instead of a worked-example amount.
        skip_pdf = any(c["pwd"].lower() == "skip" for c in bank_entries)
        pwds = [c["pwd"] for c in bank_entries if c["pwd"] and c["pwd"].lower() != "skip"]
        ptxt = pdf_text(pdf, pwds) if (pdf and use_pdf and not skip_pdf) else ""
        if ptxt.strip():
            pa = parse_statement(ptxt)
            amount = pick_amount(body_labeled, body_any, pa, parse_labeled_amount(ptxt), parse_amount(ptxt))
            text += "\n" + ptxt              # also lets parse_card read the last-4
        elif pdf:
            # PDF attached but unreadable (scanned/no text): trust a labeled body total,
            # else "check email" (don't trust a bare body number, e.g. Axis junk).
            amount = body_labeled
        else:
            amount = body_labeled or body_any   # no PDF: the body is all we have
        # Due date comes ONLY from the owner-verified due day in cards.txt -- reliable every
        # cycle, never a misread. Computed from the STATEMENT's arrival date (not today) so
        # it's this bill's real due date, which render marks "(overdue)" once today passes it.
        dd = next((c["due_day"] for c in bank_entries if c.get("due_day")), "")
        due = due_from_day(dd, dt.date())
        card = pick_card(text, bank_entries)
        if only_cards and card not in only_cards:
            continue
        if DEBUG:
            _debug_dump(subject, sender, pdf, pwds, ptxt, body_labeled, body_any, amount, card, dd, due)
        bills.append({
            "subject": subject,
            "date": dt.date(),
            "amount": amount,
            "due": due,
            "card": card,
            "attach": bool(pdf) or has_attachment(msg),
        })
    M.logout()
    return bills


DEBUG = False
DEBUG_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "billbot-debug.log")
DEBUG_AUTHOR = "amolypalshetkar@gmail.com"


DEBUG_BANNER = (
    "# billbot debug log — safe to share with %s\n"
    "# PRIVACY: this file does NOT contain your PDF passwords, card numbers, or due\n"
    "# dates. Only which PDF reader worked and the statement's TOTAL/AMOUNT lines are\n"
    "# logged (they're what the amount parser needs). Any 10+ digit run is redacted.\n\n"
    % DEBUG_AUTHOR)


def _redact(s):
    # Belt-and-suspenders: blank any long digit run (card/account numbers), never an amount
    # (rupee amounts carry commas/decimals and don't reach 10 straight digits).
    return re.sub(r"\d{10,}", "[redacted]", s)


def _debug_dump(subject, sender, pdf, pwds, ptxt, body_labeled, body_any, amount, card, dd, due):
    # --debug: log what each reader saw for ONE statement, so a bank whose amount comes out
    # wrong/blank can be diagnosed. Logs NO passwords, NO card numbers, NO due dates — only
    # which engine read the PDF and the total/amount lines that drive pick_amount. The owner
    # reviews this file, then emails it to DEBUG_AUTHOR for a fix.
    pypdf_ok = bool(_pypdf_text(pdf, pwds).strip()) if pdf else None
    pdfium_ok = bool(_pdfium_text(pdf, pwds).strip()) if pdf else None
    rd = lambda ok: "ok" if ok else ("FAILED" if ok is not None else "n/a")
    # amount lines only — due-date lines are deliberately excluded so no due date is shared.
    keys = ("total", "amount due", "amount payable", "min amount", "minimum", "payable")
    snip = [_redact(ln.strip()) for ln in ptxt.splitlines()
            if ln.strip() and any(k in ln.lower() for k in keys)][:15]
    out = [
        "=== %s ===" % bank_label(subject),
        "subject : %s" % subject,
        "from    : %s" % sender,
        "pdf     : %s   text chars: %d" % ("yes" if pdf else "no", len(ptxt)),
        "readers : pypdf=%s   pdfium=%s" % (rd(pypdf_ok), rd(pdfium_ok)),
        "amounts : body-labeled=%r body-any=%r pdf-box=%r pdf-labeled=%r pdf-plain=%r"
        % (body_labeled, body_any, parse_statement(ptxt) if ptxt.strip() else None,
           parse_labeled_amount(ptxt), parse_amount(ptxt)),
        "picked  : %r" % amount,
        "card    : %s   due day configured: %s" % (
            "matched" if card else "not matched", "yes" if dd else "no"),
        "pdf total/amount lines:",
    ]
    out += ["    " + s for s in snip] or ["    (no matching lines / PDF unreadable)"]
    block = "\n".join(out) + "\n"
    print(block)
    with open(DEBUG_LOG, "a", encoding="utf-8") as f:
        f.write(block + "\n")


def _hdr(raw):
    s = str(email.header.make_header(email.header.decode_header(raw)))
    return " ".join(s.split())  # collapse folded-header newlines/extra spaces


def dedup(bills):
    # Identity = card last-4, so 2 SBI / 2 Axis cards stay separate lines, each
    # with its own number + amount. Banks send several emails per statement
    # (7-day / 2-day / overdue reminders + the statement itself); keep the richest.
    # A cardless statement ("Monthly Statement", no last-4) is merged into its
    # carded sibling when the due date or amount matches -- otherwise it stands alone.
    # ponytail: merge key is due-date/amount; two cards sharing both in one month
    # could merge, which a monthly cycle makes unlikely.
    rank = lambda b: (b["due"] is not None, b["amount"] is not None, b["date"])
    carded = {}
    for b in bills:
        c = b.get("card")
        if c and (c not in carded or rank(b) > rank(carded[c])):
            carded[c] = b
    cardless = []
    for b in bills:
        if b.get("card"):
            continue
        sib = next((cb for cb in carded.values()
                    if (b["due"] and b["due"] == cb["due"]) or
                       (b["amount"] and b["amount"] == cb["amount"])), None)
        if sib:
            sib["amount"] = sib["amount"] or b["amount"]
            sib["due"] = sib["due"] or b["due"]
            sib["attach"] = sib.get("attach") or b.get("attach")
        else:
            cardless.append(b)
    return cardless + list(carded.values())


# Longest/most-specific keyword first so "tata neu" beats "hdfc", "amazon" beats "icici".
BANKS = [("tata neu", "HDFC TataNeu"), ("amazon pay icici", "Amazon ICICI"),
         ("state bank", "SBI"), ("edge csb", "Jupiter Edge"), ("indusind", "IndusInd"),
         ("sbi", "SBI"), ("axis", "Axis"), ("hdfc", "HDFC"), ("icici", "ICICI"),
         ("hsbc", "HSBC"), ("au small", "AU"), ("au bank", "AU"), ("kosmo", "AU"),
         ("catholic syrian", "CSB"), ("federal", "Federal"), ("scapia", "Scapia"),
         ("jupiter", "Jupiter"), ("idfc", "IDFC")]


def bank_label(subject):
    t = subject.lower()
    return next((lab for kw, lab in BANKS if kw in t), "Card")


def fmt_amount(a):
    try:
        v = float(a)
        return "₹%s" % (format(int(v), ",") if v == int(v) else format(v, ",.2f"))
    except ValueError:
        return "₹" + a


def render(bills, today, cards=(), as_html=False):
    bills = dedup(bills)
    rows = []
    for b in sorted(bills, key=lambda b: b["due"] or b["date"]):
        name = bank_label(b["subject"])
        if b.get("card"):
            name += " ••" + b["card"]
        amt = fmt_amount(b["amount"]) if b["amount"] else (
            "check email" if b.get("attach") else "amount?")
        if b["due"]:
            d = (b["due"] - today).days
            status = ("due today" if d == 0 else
                      "due " + b["due"].strftime("%d %b") + (" (overdue)" if d < 0 else ""))
        else:
            status = "⚠ add due day in cards.txt"   # nudge: no verified due day for this card
        rows.append((name, amt, status))
    total = sum(float(b["amount"]) for b in bills if b["amount"])
    # cards.txt cards with no statement this month -> tell the owner it was checked.
    seen = {b.get("card") for b in bills}
    for c in cards:
        if c["card"] and c["card"] not in seen:
            lab = bank_label(c["from"])
            lab = lab if lab != "Card" else c["from"].title()
            rows.append(("%s ••%s" % (lab, c["card"]), "no recent bill", ""))
    if not rows:
        return None
    month = today.strftime("%B %Y")
    if as_html:
        return _html_digest(rows, month, total)
    head = ["💳 *Credit Card Bills — %s*" % month]
    if total:
        head.append("Total due: %s" % fmt_amount(total))
    head.append("")
    # column-align: pad names left, amounts right, so the " · " separators line up in a console
    nw = max((len(n) for n, _, _ in rows), default=0)
    aw = max((len(a) for _, a, _ in rows), default=0)
    lines = head + ["• " + " · ".join([name.ljust(nw), amt.rjust(aw)] + ([status] if status else []))
                    for name, amt, status in rows]
    lines += ["", COFFEE_LINE]
    return "\n".join(lines)


COFFEE_LINE = "☕ Zero missed due dates, zero ₹500+ late fees. If billbot saved some money, kindly consider buying my wife a coffee — UPI: billbot@upi"


def _qr_bytes():
    # Read the UPI QR (qr.jpeg next to the script). None if the file was removed.
    # Embedded in email as a cid: inline part (Gmail strips data: image URIs).
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr.jpeg"), "rb") as f:
            return f.read()
    except OSError:
        return None


def _html_digest(rows, month, total):
    # ponytail: inline styles + a table, the only thing email clients render reliably.
    tr = []
    for name, amt, status in rows:
        color = ("#c0392b" if status == "overdue" else
                 "#b9770e" if status == "due today" else "#5d6b80")
        badge = ('<span style="color:%s;font-weight:600;white-space:nowrap">%s</span>'
                 % (color, html.escape(status))) if status else ""
        tr.append(
            '<tr>'
            '<td style="padding:11px 0;border-bottom:1px solid #eceef1;font-size:15px">%s</td>'
            '<td style="padding:11px 0;border-bottom:1px solid #eceef1;font-size:15px;'
            'text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums">%s</td>'
            '<td style="padding:11px 0 11px 16px;border-bottom:1px solid #eceef1;'
            'font-size:14px;text-align:right">%s</td></tr>'
            % (html.escape(name), html.escape(amt), badge))
    subtitle = ("Total due: " + fmt_amount(total)) if total else "Your card statements this month"
    qr_img = ('<img src="cid:billbotqr" width="150" height="150" alt="UPI QR billbot@upi" '
              'style="border-radius:8px;margin-top:6px">') if _qr_bytes() else ""
    return (
        '<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;'
        'max-width:520px;margin:0 auto;color:#1a2230;padding:8px 4px">'
        '<h2 style="font-size:20px;margin:0 0 2px">💳 Credit Card Bills — %s</h2>'
        '<p style="margin:0 0 16px;color:#5d6b80;font-size:13px;font-weight:600">%s</p>'
        '<table style="width:100%%;border-collapse:collapse">%s</table>'
        '<div style="margin:22px 0 0;padding-top:14px;border-top:1px solid #eceef1;text-align:center">'
        '<p style="margin:0 0 2px;color:#1a2230;font-size:13px">☕ Zero missed due dates, zero ₹500+ late fees. If billbot saved some money, kindly consider buying my wife a coffee</p>'
        '<p style="margin:0;color:#5d6b80;font-size:13px">UPI: <b>billbot@upi</b></p>%s'
        '<p style="margin:10px 0 0;color:#9aa8bc;font-size:12px">via billbot</p></div></div>'
        % (html.escape(month), html.escape(subtitle), "".join(tr), qr_img))


DIGEST_SUBJECT = "💳 Card bills — %s"  # no BILL_SUBJECT keyword, so it won't self-parse


def send(text, html_body=None):
    print(text)                         # always echo the digest to stdout so cron records it in billbot.log
    if os.environ.get("DRY_RUN"):
        return
    notify = os.environ.get("NOTIFY", "email").strip().lower()
    if notify == "telegram":
        send_telegram(text)
    elif notify == "console":
        pass                            # already printed; send nothing
    else:
        send_email(text, html_body)


def send_email(text, html_body=None):
    # Reuses the IMAP Gmail login -- the same app password works for SMTP. Sends
    # to yourself by default, so email needs no extra setup beyond IMAP_USER/PASS.
    # ponytail: Gmail SMTP hard-defaulted; set SMTP_HOST/PORT for another provider.
    msg = EmailMessage()
    # Subject avoids every BILL_SUBJECT keyword and the sender (you) isn't in
    # BILL_FROM, so next run won't re-ingest this digest as a bill.
    msg["Subject"] = DIGEST_SUBJECT % datetime.now().strftime("%d %b")
    msg["From"] = os.environ["IMAP_USER"]
    # `or` not .get(default): the GitHub workflow injects an unset NOTIFY_EMAIL
    # secret as "" (present but empty), which .get() keeps -> empty To. Treat
    # empty as unset and send to yourself.
    msg["To"] = os.environ.get("NOTIFY_EMAIL") or os.environ["IMAP_USER"]
    if os.environ.get("NOTIFY_CC"):  # comma-separated extra recipients
        msg["Cc"] = os.environ["NOTIFY_CC"]
    msg.set_content(text.replace("*", ""))  # plain-text fallback (strip TG markdown)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
        qr = _qr_bytes()
        if qr:  # inline the UPI QR via Content-ID (Gmail blocks data: image URIs)
            msg.get_payload()[1].add_related(qr, "image", "jpeg", cid="<billbotqr>")
    with smtplib.SMTP_SSL(smtp_host(), int(os.environ.get("SMTP_PORT", "465")), timeout=30) as s:
        s.login(os.environ["IMAP_USER"], os.environ["IMAP_PASS"])
        s.send_message(msg)


def send_telegram(text):
    url = "https://api.telegram.org/bot%s/sendMessage" % os.environ["TELEGRAM_TOKEN"]
    body = urllib.parse.urlencode({
        "chat_id": os.environ["TELEGRAM_CHAT_ID"],
        "text": text,
        "parse_mode": "Markdown",
    }).encode()
    with urllib.request.urlopen(url, body, timeout=30) as r:
        resp = json.load(r)
    if not resp.get("ok"):
        raise SystemExit("telegram error: %s" % resp)


def _parse_env(lines):
    # ponytail: tiny line parser, not full dotenv -- no multiline, no $VAR expansion.
    # Handles `export K=V`, quotes, and a trailing ` # comment` on unquoted values.
    out = {}
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:]
        if "=" not in s:
            continue
        k, v = s.split("=", 1)
        k, v = k.strip(), v.strip()
        if v[:1] in ("'", '"'):
            v = v[1:].split(v[0], 1)[0]          # quoted: take up to the matching quote
        else:
            v = v.split(" #", 1)[0].strip()       # unquoted: drop any trailing comment
        out[k] = v
    return out


def load_env(path=ENV_PATH):
    # Read billbot.env ourselves, so running is just `python3 billbot.py` -- no
    # `set -a; . ./billbot.env` and no bash, identical on Windows. Real environment
    # variables (cron, GitHub Actions) win, so we only fill what isn't already set.
    try:
        with open(path, encoding="utf-8") as f:
            data = _parse_env(f.read().splitlines())
    except FileNotFoundError:
        return False
    for k, v in data.items():
        os.environ.setdefault(k, v)
    return True


def first_run_setup(path=ENV_PATH):
    # Only the Gmail login is asked (with a verify+retry loop). Everything else --
    # your cards and PDF passwords -- goes in cards.txt, which you edit by hand.
    import getpass
    import shutil
    print("First run — let's set up billbot. (Ctrl-C to cancel.)")
    print("You need a Gmail App Password first; see SETUP.md.\n")
    while True:  # verify the login before saving, so a bad paste is caught now
        user = input("Gmail address: ").strip()
        pw = getpass.getpass("Gmail App Password (hidden): ").replace(" ", "").strip()
        try:
            M = imaplib.IMAP4_SSL(imap_host())
            M.login(user, pw)
            M.logout()
            print("  ✓ login works.\n")
            break
        except imaplib.IMAP4.error:
            print("  ✗ login failed — recheck the address and the 16-char App Password "
                  "(2-Step Verification must be on). Try again, or Ctrl-C to quit.\n")
        except OSError as e:
            print("  ! couldn't reach Gmail (%s). Saving anyway; fix later if needed.\n" % e)
            break
    with open(path, "w", encoding="utf-8") as f:
        f.write("# billbot login. Keep private; never commit this file.\n"
                "IMAP_USER=%s\nIMAP_PASS=%s\n" % (user, pw))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass  # Windows has no POSIX perms; fine
    # Hand them a cards.txt to edit (seed from the example, else a tiny starter).
    if not os.path.exists(CARDS_PATH):
        try:
            shutil.copyfile(os.path.join(os.path.dirname(CARDS_PATH), "cards.txt.example"), CARDS_PATH)
        except OSError:
            with open(CARDS_PATH, "w", encoding="utf-8") as f:
                f.write(CARDS_STARTER)
        try:
            os.chmod(CARDS_PATH, 0o600)
        except OSError:
            pass
    print("✓ Saved your Gmail login to %s" % path)
    print("\nNEXT: open this file and add your cards, one per line —")
    print("   %s" % CARDS_PATH)
    print("   format:  bank | card last-4 | PDF password | sender email")
    print("Then run again:  python3 billbot.py\n")


CARDS_STARTER = (
    "# cards.txt — one line per card:  bank | card last-4 | PDF password | sender email\n"
    "# Lines starting with # are ignored. Keep this file private (chmod 600).\n"
    "# See cards.txt.example for a ready-made line per Indian bank.\n"
    "#\n"
    "# hdfcbank | 0429 | yourPdfPassword | Emailstatements.cards@hdfcbank.bank.in\n")


def main():
    global DEBUG
    DEBUG = "--debug" in sys.argv
    if DEBUG:
        with open(DEBUG_LOG, "w", encoding="utf-8") as f:   # fresh log each debug run
            f.write(DEBUG_BANNER)
        print("DEBUG: logging which PDF reader works + the total/amount lines to %s\n" % DEBUG_LOG)
    load_env()
    if not os.environ.get("IMAP_USER"):
        if sys.stdin.isatty():
            first_run_setup()
            return  # stop here: edit cards.txt, then run again
        raise SystemExit(
            "No config found. Run `python3 billbot.py` once in a terminal to set up, "
            "or set IMAP_USER/IMAP_PASS in the environment (cron/GitHub Actions).")
    # Gmail shows App Passwords grouped as "abcd efgh ijkl mnop"; the spaces are
    # display-only and make login fail, so drop them wherever the value came from.
    if os.environ.get("IMAP_PASS"):
        os.environ["IMAP_PASS"] = os.environ["IMAP_PASS"].replace(" ", "")
    cards = load_cards()
    if not cards and not os.environ.get("BILL_FROM"):
        print("Note: no cards in %s yet — add them (bank | last-4 | PDF password | sender email) "
              "for amounts from PDF statements." % CARDS_PATH)
    if cards and any(c["pwd"] for c in cards) and not have_pdf_engine():
        print('Note: PDF passwords set but no PDF engine installed — run: pip install "pypdf[crypto]" "pypdfium2>=5"')
    today = datetime.now().date()
    bills = fetch_bills(cards)
    msg = render(bills, today, cards=cards)
    if msg:
        send(msg, html_body=render(bills, today, cards=cards, as_html=True))
    print("[%s] %s" % (today, "sent" if msg else "no bills"))
    if DEBUG:
        print("\nDEBUG log written to %s\n"
              "It contains NO passwords, card numbers, or due dates — only which PDF reader\n"
              "worked and the statement's total/amount lines. Review it, then email it to %s\n"
              "and say which bank is wrong — I'll use it to fix the parser." % (DEBUG_LOG, DEBUG_AUTHOR))


if __name__ == "__main__":
    main()
