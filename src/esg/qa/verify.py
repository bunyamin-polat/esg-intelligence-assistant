"""The numbers an answer writes that its sources do not (T184).

Code checks every answer, over one report (the chain) or several (the query graph), against the
text the model was given: the reports' header, the facts and passages, and the question. A
number that none of them writes is not found; the answer is kept and marked with it, so the app
says which numbers it could not find rather than showing every answer as checked.
"""

from __future__ import annotations

import re

from esg.numbers import grouped

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def plain_numbers(text: str) -> list[str]:
    return [n.rstrip(",").replace(",", "") for n in NUMBER.findall(text)]


def unsupported(answer: str, source: str, question: str) -> list[str]:
    """The numbers of the answer that neither the source text nor the question write."""
    known = set(plain_numbers(source)) | set(plain_numbers(question)) | set(grouped(source))
    known |= {n.rstrip("0").rstrip(".") for n in known if "." in n}
    out = []
    for n in plain_numbers(answer):
        bare = n.rstrip("0").rstrip(".") if "." in n else n
        if n not in known and bare not in known:
            out.append(n)
    return list(dict.fromkeys(out))
