"""Numbers as reports write them, for the checks that a number an LLM writes is in its source.

Reports group thousands with a comma ("1,564,810"), but many also with a space, a thin or
no-break space, or an apostrophe ("76 824 313", Nestlé; "1'564'810", Swiss style). A check that
reads only commas sees "76", "824" and "313" and then misses 76,824,313 in a source that holds
it. `grouped()` gives such numbers whole; the checks add them to what the source writes (never
to what is checked, so a number is never taken as written that is not).
"""

from __future__ import annotations

import re

# Groups of three digits after one to three, joined by a space-like mark or an apostrophe.
GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u2009\u202f'’]\d{3})+(?:\.\d+)?(?!\d)")
SEPARATORS = re.compile(r"[ \u00a0\u2009\u202f'’]")


def grouped(text: str) -> list[str]:
    """The numbers `text` writes with spaces or apostrophes between thousands, without them:
    "76 824 313 GJ" -> ["76824313"]."""
    return [SEPARATORS.sub("", m.group(0)) for m in GROUPED.finditer(text)]
