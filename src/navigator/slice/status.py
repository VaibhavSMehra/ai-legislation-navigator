"""A bill's status, read from its latest action in the graph (federal and state wording alike).

  law      enacted: "Became Public Law", "Chaptered by Secretary of State", "Approved by the
           Governor", "Signed by Governor", "Effective on 1/1/26", "Act No. 12", "Session Law",
           "Pub. Ch.", "Public Act", "is now Act 827" (Arkansas), "Chapter Number Assigned"
           (Montana); also a veto overridden and a partial veto (the rest is law)
  vetoed   "Vetoed by Governor", "Veto sustained", "Consideration of Governor's veto stricken"
  failed   "Died in committee", "Failed to pass", "Postponed indefinitely", "Withdrawn by sponsor",
           returned or filed "pursuant to Joint Rule" (California's end-of-session deadlines),
           "No further action" and "Joint Standing Rule" (Nevada's)
  pending  everything else: still moving, or carried over

The order matters: a partial veto of an enacted bill is law, not vetoed; "Assigned" isn't "signed".
effective_date() reads the date a law takes effect when the action states it ("Effective on 1/1/26").
"""

from __future__ import annotations

import re
from datetime import date

from navigator.slice import timeframe as T

LAW = re.compile(r"passed over veto|veto overrid|override of veto|partial veto|became public law|\bpub\.?\s*ch\b|"
                 r"public act|\bchaptered\b|approved by (?:the )?governor|\bsigned by (?:the )?governor|"
                 r"\bgovernor signed|session law|\bact no\b|\bis now act \d+|chapter number assigned|\beffective\b|"
                 r"filed with (?:the )?secretary of state|"
                 r"\bchapter \d+, \(\d{4} laws\)", re.I)
VETOED = re.compile(r"\bveto", re.I)
FAILED = re.compile(r"\bdied\b|\bfailed\b|postponed indefinitely|indefinitely postponed|withdrawn by|"
                    r"pursuant to (?:senate |assembly |house )?joint (?:standing )?rule|no further action|\bdefeated\b|"
                    r"laid on the table", re.I)
LABEL = {"law": "law", "pending": "pending", "vetoed": "vetoed", "failed": "failed"}

EFFECTIVE = re.compile(rf"effective(?: on| date(?:\(s\))?| date,|:)?\s*({T.DATE_TEXT}|\d{{4}}-\d{{1,2}}-\d{{1,2}}|"
                       r"\d{1,2}-\d{1,2}-\d{2,4})", re.I)


def bill_status(latest_action: str) -> str:
    a = latest_action or ""
    if LAW.search(a):
        return "law"
    if VETOED.search(a):
        return "vetoed"
    if FAILED.search(a):
        return "failed"
    return "pending"


def effective_date(latest_action: str, today: date | None = None) -> date | None:
    """The date the action says the law takes effect, if it says one."""
    m = EFFECTIVE.search(latest_action or "")
    if not m:
        return None
    text = m[1]
    if mm := re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{2,4})", text):  # "1-1-2026"
        text = f"{mm[1]}/{mm[2]}/{mm[3]}"
    try:
        # A two-digit year is this century; an explicit date is taken as written, not moved to the past.
        if mm := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", text):
            y = int(mm[3]) + (2000 if len(mm[3]) == 2 else 0)
            return date(y, int(mm[1]), int(mm[2]))
        return T._parse_date(text, today or date.today())
    except ValueError:
        return None
