#!/usr/bin/env python3
"""billbot self-check -- parser/dedup/env tests. Dev-only; users never need this file.
Run after any logic change:  python3 test_billbot.py
"""
from datetime import date, datetime, timedelta
import billbot
from billbot import *          # noqa: F401,F403  (parse_amount, render, ... )
from billbot import _parse_cards, _parse_env

REF = date(2026, 11, 24)        # a fixed "today" so tests are deterministic


def demo():
    """Self-check for the fragile parsing. Run: python3 test_billbot.py"""
    body = ("Dear customer, your HDFC Credit Card ending 1234 statement is ready. "
            "Total Amount Due: Rs. 12,345.67. Due Date: 05-Dec-2026. Pay on time.")
    assert parse_amount(body) == "12345.67", parse_amount(body)
    assert parse_amount("Total Amount Due 9,999.00 by due date") == "9999.00"  # labeled, no symbol
    assert parse_amount(strip_html("<td>Total Due: &#8377; 799.00 DR</td>")) == "799.00"  # entity ₹
    assert parse_card(body) == "1234", parse_card(body)
    assert parse_card("card ending in 5678 thanks") == "5678"
    assert parse_card("statement for XX9012") == "9012"
    assert parse_card("account ****3456") == "3456"
    assert parse_card("no card here") is None
    assert parse_card("your HDFC Bank card XXXX-0429 statement") == "0429"
    # match() takes the bank/sender keyword list (from cards.txt); [] = no sender filter
    assert match("Your credit card statement", "alerts@hdfcbank.net", [])
    assert match("Your HDFC Bank card bill is due in 7 days", "alerts@hdfcbank.net", [])
    assert match("Your statement", "alerts@hdfcbank.net", ["hdfc"])          # sender keyword hits
    assert not match("Your statement", "alerts@sbicard.com", ["hdfc"])       # sender keyword misses
    # a dedicated statement address is trusted even without a subject keyword...
    axis = ["cc.statements@axis.bank.in"]
    assert match("Your Axis Rewards Credit Card ending XX99 - November 2026", "cc.statements@axis.bank.in", axis)
    assert not match("OTP for your transaction", "cc.statements@axis.bank.in", axis)  # excludes still apply
    assert not match("Your rewards summary", "promo@axisbank.com", ["@axisbank.com"])  # bare @domain still needs a keyword
    # a specific address that is NOT statement-dedicated (scapiacards@, noreply@) is not trusted
    assert not match("Your transaction was successful", "scapiacards@federalbank.co.in",
                     ["scapiacards@federalbank.co.in"])
    assert not match("ICICI Bank Statement from Oct 01 to Oct 31", "icici@icicibank.com", [])  # account stmt
    assert not match("Lunch plans", "friend@gmail.com", [])
    assert not match("Credit Card Transaction Alert", "alerts@aubank.in", [])   # alert, not bill
    assert not match("Your HSBC Credit Card OTP", "hsbc@hsbc.co.in", [])        # OTP noise
    assert not match("Festive Deals on your Credit Card", "promo@hsbc.co.in", [])
    assert not match("Statement credit cashback offer", "promo@icici.com", [])  # excluded by "offer"
    assert match("Your CASHBACK SBI Card Monthly Statement -Nov 2026", "statements@sbicard.com", [])  # card named "Cashback"
    assert not match("Lower your credit card bill with EasyEMI", "promo@hsbc.co.in", [])
    assert parse_amount("no money here") is None
    # parse_labeled_amount: only a labeled total (body use); a bare amount is ignored
    assert parse_labeled_amount("Total Amount Due: Rs. 12,345.67") == "12345.67"
    assert parse_labeled_amount("Pay Rs 1,500 now and earn rewards") is None
    # pick_amount: real per-bank cases (body_labeled, body_any, parse_statement, pdf_labeled, pdf_plain)
    assert pick_amount("9248.60", "9248.60", None, None, None) == "9248.60"     # Federal: labeled body
    assert pick_amount(None, "1500", "25000.00", "8813.65", "8813.65") == "8813.65"  # Axis: body junk -> PDF labeled
    assert pick_amount(None, "5861.86", "761.80", "5861.86", "5861.86") == "5861.86"  # AU: body agrees w/ PDF
    assert pick_amount(None, None, "29089.00", "100", "100") == "29089.00"      # SBI: layout box, not junk labeled
    assert pick_amount(None, None, None, None, "3000") == "3000"                # Jupiter: plain PDF amount
    # cards.txt parser: bank | last-4 | password (password optional); bad/empty lines dropped
    cc = _parse_cards(["# c", "HDFC | 0429 | Pass@1 | stmt@hdfcbank.bank.in | 15",
                       "sbi|6090|pw2", "scapia | 1234 |  | @scapia.ai", "nopipe", "| |"])
    assert len(cc) == 3, cc
    assert cc[0] == {"from": "hdfc", "card": "0429", "pwd": "Pass@1", "email": "stmt@hdfcbank.bank.in", "due_day": "15"}, cc
    assert cc[1]["due_day"] == "" and cc[1]["from"] == "sbi", cc
    # blank password but email present -> no PDF decrypt; amount/due read from the email
    assert cc[2] == {"from": "scapia", "card": "1234", "pwd": "", "email": "@scapia.ai", "due_day": ""}, cc
    assert card_token(cc[0]) == "stmt@hdfcbank.bank.in" and card_token(cc[2]) == "@scapia.ai", cc
    # due_from_day: the owner-verified due day -> first occurrence on/after the statement date
    assert due_from_day("7", date(2026, 11, 26)) == date(2026, 12, 7)     # 7th passed -> next month
    assert due_from_day("28", date(2026, 11, 26)) == date(2026, 11, 28)   # upcoming this month
    assert due_from_day("20", date(2026, 11, 5)) == date(2026, 11, 20)    # statement 5th, due 20th same month
    assert due_from_day("", date(2026, 11, 26)) is None and due_from_day("99", date(2026, 11, 26)) is None
    # parse_statement: layout-extracted summary boxes (real HDFC + SBI shapes; ₹ -> C / `)
    hdfc_pdf = ("PREVIOUS STATEMENT DUES  PAYMENTS/CREDITS  PURCHASES/DEBIT  TOTAL AMOUNT DUE\n"
                "\n"
                "C369.00  C369.00  C725.00  C0.00  C725.00\n"
                "some note line\n"
                "TOTAL CREDIT LIMIT  MINIMUM DUE  DUE DATE\n"
                "\n"
                "C11,26,000  C11,25,275  C4,50,400  C200.00  21 Nov, 2026\n")
    assert parse_statement(hdfc_pdf) == "725.00", parse_statement(hdfc_pdf)
    sbi_pdf = ("*Total Amount Due  ( ` )\n"
               "\n"
               "29,089.00\n"
               "some note line\n"
               "Available Credit Limit  ( ` )  Available Cash Limit  ( ` )  Payment Due Date\n"
               "6,59,242.20  2,10,000.00  25 Nov 2026\n")
    assert parse_statement(sbi_pdf) == "29089.00", parse_statement(sbi_pdf)
    # pick_card: match the revealed tail (SBI shows only "XX90") to a known last-4
    two_sbi = [{"card": "6090"}, {"card": "9017"}]
    assert pick_card("Credit Card Number XXXX XXXX XXXX XX90", two_sbi) == "6090"  # 2-digit tail
    assert pick_card("card XX17 statement", two_sbi) == "9017"                     # 2-digit tail
    assert pick_card("your card ending with 6090", two_sbi) == "6090"             # full ending
    assert pick_card("no number at all", two_sbi) is None                         # ambiguous -> none
    assert pick_card("no number at all", [{"card": "0429"}]) == "0429"            # lone card
    assert pick_card("card ending 5678 here", []) == "5678"                       # not in cards.txt
    # dedup: 3 reminder emails for one card -> one line, keeps due+amount, newest
    d25, d28, d21 = (datetime(2026, 11, n).date() for n in (25, 28, 21))
    dd = dedup([
        {"subject": "due in 7 days", "date": ref_minus(5), "amount": None, "due": None, "card": "0429"},
        {"subject": "due today", "date": ref_minus(1), "amount": "725", "due": d21, "card": "0429"},
        {"subject": "ICICI statement", "date": ref_minus(3), "amount": "0.00", "due": None, "card": None},
    ])
    assert len(dd) == 2, dd
    kept = next(b for b in dd if b["card"] == "0429")
    assert kept["amount"] == "725" and kept["subject"] == "due today", kept
    # two SBI cards: carded reminders stay separate; cardless statements merge by due
    two = dedup([
        {"subject": "SBI Monthly Statement", "date": ref_minus(5), "amount": None, "due": d25, "card": None},
        {"subject": "SBI bill due", "date": ref_minus(1), "amount": "11669", "due": d25, "card": "9017"},
        {"subject": "SBI Monthly Statement", "date": ref_minus(5), "amount": None, "due": d28, "card": None},
        {"subject": "SBI bill due", "date": ref_minus(1), "amount": "5000", "due": d28, "card": "3344"},
    ])
    assert len(two) == 2 and {b["card"] for b in two} == {"9017", "3344"}, two
    assert all(b["amount"] for b in two), two  # each kept its own amount
    assert strip_html("<b>Rs. 10</b>").strip() == "Rs. 10"
    # <style>/<script> text must not leak numbers into amount parsing
    assert "1500" not in strip_html("<style>a{max-width:1500px}</style><p>Hi</p>"), "style leaked"
    assert len(strip_html("a" * 400000)) <= 200000, "body not capped"   # security: bounded input
    assert parse_amount(strip_html("<style>b{width:999px}</style>Total Due Rs. 50")) == "50"
    out = render([{"subject": "HDFC Bank statement", "date": ref_minus(2),
                   "amount": "12345.67", "due": datetime(2026, 12, 5).date(),
                   "card": "1234"}],
                 datetime(2026, 11, 24).date())
    assert "HDFC ••1234" in out and "₹12,345.67" in out and "due 05 Dec" in out, out
    # a past due date shows the date with "(overdue)"
    od = render([{"subject": "HDFC stmt", "date": ref_minus(9), "amount": "100",
                  "due": datetime(2026, 11, 20).date(), "card": "1234"}],
                datetime(2026, 11, 27).date())
    assert "due 20 Nov (overdue)" in od, od
    # a cards.txt card with no statement this month is reported as "no bill this month"
    nb = render([{"subject": "SBI statement", "date": ref_minus(1), "amount": "100",
                  "due": None, "card": "6090"}], datetime(2026, 11, 24).date(),
                cards=[{"from": "sbicard", "card": "6090"}, {"from": "idfcfirstbank", "card": "9274"}])
    assert "IDFC ••9274 · no bill this month" in nb, nb
    assert "no bill this month" not in nb.split("6090")[0], nb  # 6090 has a bill, not reported
    html_out = render([{"subject": "HDFC Bank statement", "date": ref_minus(2),
                        "amount": "12345.67", "due": datetime(2026, 12, 5).date(),
                        "card": "1234"}], datetime(2026, 11, 24).date(), as_html=True)
    assert "<table" in html_out and "HDFC ••1234" in html_out and "₹12,345.67" in html_out, html_out
    assert fmt_amount("11669") == "₹11,669" and fmt_amount("799.00") == "₹799", fmt_amount("799.00")
    # the email digest must not be re-ingested as a bill on the next run
    assert not match(DIGEST_SUBJECT % "25 Nov", "me@gmail.com", []), DIGEST_SUBJECT
    # env-file parser: export prefix, quotes, '=' in value, trailing comment
    e = _parse_env(["# a comment", "export IMAP_PASS=abcd   # the app password",
                    'export TELEGRAM_TOKEN="123:AA_b"', "NOTIFY_EMAIL='a=b,c=d'",
                    "BILL_FROM=hdfc,sbi", "blank line below", ""])
    assert e["IMAP_PASS"] == "abcd" and e["TELEGRAM_TOKEN"] == "123:AA_b", e
    assert e["NOTIFY_EMAIL"] == "a=b,c=d" and e["BILL_FROM"] == "hdfc,sbi", e  # '=' in value kept
    assert bank_label("Your Tata Neu Infinity HDFC card") == "HDFC TataNeu"
    assert bank_label("Amazon Pay ICICI Bank statement") == "Amazon ICICI"
    # no amount + attachment -> "check email"; no attachment -> "amount?"
    oa = render([{"subject": "ICICI stmt", "date": ref_minus(1), "amount": None,
                  "due": None, "card": "6003", "attach": True}], ref_minus(0))
    assert "check email" in oa, oa
    on = render([{"subject": "Tata Neu stmt", "date": ref_minus(1), "amount": None,
                  "due": None, "card": None, "attach": False}], ref_minus(0))
    # MAIL_PROVIDER preset resolves hosts; explicit IMAP_HOST/SMTP_HOST override it
    import billbot, os
    for k in ("MAIL_PROVIDER", "IMAP_HOST", "SMTP_HOST"):
        os.environ.pop(k, None)
    assert billbot.imap_host() == "imap.gmail.com" and billbot.smtp_host() == "smtp.gmail.com"
    os.environ["MAIL_PROVIDER"] = "yahoo"
    assert billbot.imap_host() == "imap.mail.yahoo.com" and billbot.smtp_host() == "smtp.mail.yahoo.com"
    os.environ["MAIL_PROVIDER"] = "nope"            # unknown -> safe Gmail fallback
    assert billbot.imap_host() == "imap.gmail.com"
    os.environ["MAIL_PROVIDER"] = "zoho"
    os.environ["IMAP_HOST"] = "imap.custom.example"  # explicit host wins over preset
    assert billbot.imap_host() == "imap.custom.example" and billbot.smtp_host() == "smtp.zoho.com"
    for k in ("MAIL_PROVIDER", "IMAP_HOST", "SMTP_HOST"):
        os.environ.pop(k, None)
    # --debug dump: must log the amount lines but leak NO password / card number / due date
    import billbot, os
    assert billbot._redact("acct 4521998812341234 Total 8,813.65") == "acct [redacted] Total 8,813.65"
    ptxt = "Total Amount Due for 4521998812341234 is 8,813.65\nCard Number 4521998812341234\nDue Date 05 Dec 2026"
    billbot._debug_dump("Axis Bank statement", "alerts@axisbank.com", b"%PDF", ["secretpwd"],
                        ptxt, None, "1500", "8813.65", "1234", "15", datetime(2026, 12, 15).date())
    log = open(billbot.DEBUG_LOG, encoding="utf-8").read()
    os.remove(billbot.DEBUG_LOG)
    assert "8,813.65" in log, log                      # the amount line IS shared (needed to fix parser)
    assert "secretpwd" not in log, "password leaked"
    assert "4521998812341234" not in log, "card number leaked"
    assert "05 Dec" not in log, "due date leaked"      # due-date lines excluded from the snippet
    print("ok")


def ref_minus(n):   # n days before the fixed reference date (NOT the real today -- keeps tests deterministic)
    return REF - timedelta(days=n)


if __name__ == "__main__":
    demo()
