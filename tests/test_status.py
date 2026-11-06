"""Bill status from the latest action's wording (navigator.slice.status)."""

from datetime import date

import pytest

from navigator.slice import status as S


@pytest.mark.parametrize("action,expected", [
    ("Chaptered by Secretary of State. Chapter 858, Statutes of 2026.", "law"),
    ("Became Public Law No: 119-12.", "law"),
    ("Effective on 1/1/26", "law"),
    ("Approved by the Governor - Chapter 42", "law"),
    ("Signed by Governor", "law"),
    ("Act No. 112 of 2026", "law"),
    ("Comp. became Pub. Ch. 301", "law"),
    ("Failed to pass partial veto notwithstanding the objections of the Governor pursuant to Joint Rule 82", "law"),
    ("Item 4000-0051 passed over veto -see  Roll Call #78", "law"),
    ("Veto sustained.", "vetoed"),
    ("Consideration of Governor's veto stricken from file.", "vetoed"),
    ("Vetoed by the Governor", "vetoed"),
    ("Died In Committee", "failed"),
    ("Returned to Secretary of Senate pursuant to Joint Rule 56.", "failed"),
    ("From committee: Filed with the Chief Clerk pursuant to Joint Rule 56.", "failed"),
    ("Action Postponed Indefinitely", "failed"),
    ("Assigned to General Subcommittee of Senate Commerce and Labor Committee", "pending"),  # not "signed"
    ("Read twice and referred to the Committee on Commerce", "pending"),
    ("Carried over to 2026 Regular Session.", "pending"),
    ("", "pending"),
    ("Notification that HB1529 is now Act 827", "law"),          # Arkansas
    ("Chapter Number Assigned", "law"),                          # Montana
    ("(No further action taken.)", "failed"),                    # Nevada
    ("(Pursuant to Joint Standing Rule No. 14.3.1, no further action allowed.)", "failed"),
])
def test_status_from_the_latest_action(action, expected):
    assert S.bill_status(action) == expected


@pytest.mark.parametrize("action,expected", [
    ("Effective on 1/1/26", date(2026, 1, 1)),
    ("Effective date(s) 7/1/2026", date(2026, 7, 1)),
    ("Session Law Chapter 105 Effective: 7/1/2025", date(2025, 7, 1)),
    ("Chapter 12, (2026 Laws): Effective date April 1, 2026.", date(2026, 4, 1)),
    ("Effective Date 7-1-2026", date(2026, 7, 1)),
    ("Effective immediately", None),
    ("Chaptered by Secretary of State.", None),
])
def test_effective_dates_are_read_from_the_action(action, expected):
    assert S.effective_date(action, date(2026, 11, 4)) == expected
