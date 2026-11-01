"""Time windows in questions: "this week", "last month", "since October 1", "in the past 10 days".

parse_window(question, today) -> Window | None. Windows are inclusive date ranges, ending today at
the latest. Weeks start on Monday. A bare "recently" / "what's new" has no window of its own; the
answer uses DEFAULT_DAYS and says so (a stated default the user can change by naming a window).
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

DEFAULT_DAYS = 30
MONTHS = {m.lower(): k for k, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): k for k, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_UNITS = {"day": 1, "days": 1, "week": 7, "weeks": 7, "month": 30, "months": 30}
_NUM = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "twelve": 12, "thirty": 30}


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    label: str      # how the answer names it: "this week (Oct 26 - Nov 1, 2026)"
    matched: str    # the words in the question, removed before topic matching

    def contains(self, d: str | date | None) -> bool:
        if not d:
            return False
        if isinstance(d, str):
            try:
                d = date.fromisoformat(d[:10])
            except ValueError:
                return False
        return self.start <= d <= self.end

    def as_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "label": self.label}


def short(d: date) -> str:
    return f"{calendar.month_abbr[d.month]} {d.day}, {d.year}"


def _span(start: date, end: date) -> str:
    return short(start) if start == end else f"{short(start)} - {short(end)}"


def _window(start: date, end: date, today: date, name: str, matched: str) -> Window:
    end = min(end, today)
    if name.startswith("since"):
        return Window(start, end, name, matched)  # "since Oct 1, 2026" already says when
    if name == "between":
        return Window(start, end, f"between {short(start)} and {short(end)}", matched)
    return Window(start, end, f"{name} ({_span(start, end)})", matched)


def _parse_date(text: str, today: date) -> date | None:
    """"2026-10-01", "10/1/2026", "10/1", "October 1", "Oct 1, 2026", "1 October"."""
    t = text.strip().rstrip(".,")
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t):
        y = int(m[3]) + (2000 if m[3] and len(m[3]) == 2 else 0) if m[3] else today.year
        d = date(y, int(m[1]), int(m[2]))
        return d if m[3] or d <= today else date(y - 1, d.month, d.day)
    if m := re.fullmatch(rf"({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?", t, re.I):
        mon, day, y = MONTHS[m[1].lower()], int(m[2]), int(m[3]) if m[3] else today.year
    elif m := re.fullmatch(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})(?:,?\s+(\d{{4}}))?", t, re.I):
        mon, day, y = MONTHS[m[2].lower()], int(m[1]), int(m[3]) if m[3] else today.year
    else:
        return None
    d = date(y, mon, day)
    return d if m.lastindex == 3 and m[3] or d <= today else date(y - 1, mon, day)


DATE_TEXT = (rf"\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|(?:{_MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?"
             rf"(?:,?\s+\d{{4}})?|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH})(?:,?\s+\d{{4}})?")


def parse_window(question: str, today: date) -> Window | None:
    q = question
    if m := re.search(rf"\b(?:since|from|after)\s+({DATE_TEXT})(?:\s+(?:to|until|through)\s+({DATE_TEXT}))?", q, re.I):
        start = _parse_date(m[1], today)
        end = _parse_date(m[2], today) if m[2] else today
        if start:
            return _window(start, end or today, today, f"since {short(start)}" if not m[2] else "between", m[0])
    if m := re.search(r"\b(?:in|over|during)\s+the\s+(?:last|past)\s+(\d+|[a-z]+)\s+(days?|weeks?|months?)\b", q, re.I):
        n = int(m[1]) if m[1].isdigit() else _NUM.get(m[1].lower())
        if n:
            return _window(today - timedelta(days=n * _UNITS[m[2].lower()] - 1), today, today,
                           f"in the past {n} {m[2].lower()}", m[0])
    if m := re.search(r"\b(?:the\s+)?(?:past|last)\s+(\d+)\s+(days?|weeks?|months?)\b", q, re.I):
        n = int(m[1])
        return _window(today - timedelta(days=n * _UNITS[m[2].lower()] - 1), today, today, f"in the past {n} {m[2].lower()}", m[0])
    monday = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    prev_last = first - timedelta(days=1)
    fixed = [
        (r"\btoday\b", today, today, "today"),
        (r"\byesterday\b", today - timedelta(days=1), today - timedelta(days=1), "yesterday"),
        (r"\bthis\s+week\b", monday, today, "this week"),
        (r"\blast\s+week\b", monday - timedelta(days=7), monday - timedelta(days=1), "last week"),
        (r"\b(?:past|last)\s+(?:7\s+days|seven\s+days)\b|\bthe\s+past\s+week\b", today - timedelta(days=6), today, "in the past 7 days"),
        (r"\bthis\s+month\b", first, today, "this month"),
        (r"\blast\s+month\b", prev_last.replace(day=1), prev_last, "last month"),
        (r"\b(?:the\s+)?past\s+month\b", today - timedelta(days=29), today, "in the past 30 days"),
        (r"\bthis\s+year\b", today.replace(month=1, day=1), today, "this year"),
    ]
    for pat, s, e, name in fixed:
        if m := re.search(pat, q, re.I):
            return _window(s, e, today, name, m[0])
    if m := re.search(rf"\bin\s+({'|'.join(n for n in MONTHS if len(n) > 3 or n == 'may')})(?:\s+(\d{{4}}))?\b", q, re.I):
        mon = MONTHS[m[1].lower()]
        y = int(m[2]) if m[2] else (today.year if mon <= today.month else today.year - 1)
        last = calendar.monthrange(y, mon)[1]
        start, end = date(y, mon, 1), min(date(y, mon, last), today)
        return Window(start, end, f"in {calendar.month_name[mon]} {y}", m[0])  # the name already says when
    return None


def default_window(today: date, matched: str = "") -> Window:
    return _window(today - timedelta(days=DEFAULT_DAYS - 1), today, today, f"in the past {DEFAULT_DAYS} days", matched)
