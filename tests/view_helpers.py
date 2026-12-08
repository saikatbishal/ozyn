"""Small helpers for tests that read the agent's element list."""

import re


def ref_of(view, pattern):
    for line in view.elements:
        if re.search(pattern, line):
            return int(re.match(r"\[(\d+)\]", line).group(1))
    raise AssertionError(f"no element matching {pattern!r} in:\n" + "\n".join(view.elements))
