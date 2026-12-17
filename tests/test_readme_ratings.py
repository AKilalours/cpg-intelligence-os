"""The outside tester's ratings in the README must stay exactly as he filed them in issue #50.

A changed rating is allowed only as a new, dated line that links the tester's own comment;
the original line below is never edited or removed.
"""
import re
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"
ISSUE_50 = "https://github.com/AKilalours/cpg-intelligence-os/issues/50"


def test_original_tester_ratings_are_unchanged():
    text = README.read_text(encoding="utf-8")
    assert (
        f"Usefulness 4 / 5, trust 3 / 5. Full report: [issue #50]({ISSUE_50})." in text
    ), "README summary line for issue #50 was changed; add a dated line instead of editing it"
    assert "> Usefulness: 4 / 5\n> Trust: 3 / 5" in text, "quoted ratings from issue #50 were changed"


def test_any_later_rating_is_dated_and_links_a_comment():
    lines = README.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if re.search(r"usefulness\s*:?\s*\d\s*/\s*5", line, re.I) and "issues/50)" not in line:
            if line.startswith(">"):
                continue  # quoted text of a filed report
            assert re.search(r"\d{4}-\d{2}-\d{2}", line), f"rating line without a date: {line}"
            assert re.search(r"issuecomment-\d+", line), f"rating line not linking the tester's comment: {line}"
