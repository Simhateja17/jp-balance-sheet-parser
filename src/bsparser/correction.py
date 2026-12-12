"""Correction notices (訂正): find the 訂正前 / 訂正後 balance sheet tables and diff them."""
import re
import unicodedata
from typing import Optional

# A marker is a whole line: an opening bracket, 訂正前 or 訂正後, a closing bracket.
_MARKER = re.compile(r"^[\[(<【〔《〈＜]訂正(前|後)[\])>】〕》〉＞]$")


def marker_kind(text: str) -> Optional[str]:
    """'before' for 訂正前, 'after' for 訂正後, None if the line is not a marker."""
    compact = unicodedata.normalize("NFKC", text or "").replace(" ", "")
    m = _MARKER.match(compact)
    if not m:
        return None
    return "before" if m.group(1) == "前" else "after"
