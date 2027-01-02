"""A picture inside an answer, for a chat.

An answer places a picture of its task as a Markdown image, `![Sales by month](charts/sales.png)` (UHP Files §2.1). A page
draws it there. A chat message is text, so what it says is the picture's description and the file's name.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

# code is matched first and kept as written: a picture named inside it is an example, not a picture
_CODE_OR_PICTURE = re.compile(
    r"(?P<code>```.*?(?:```|\Z)|`[^`\n]+`)"
    r"|!\[(?P<alt>[^\]\n]*)\]\([ \t]{0,8}(?:<(?P<held>[^>\n]+)>|(?P<src>[^\s)]+))(?:[ \t]{1,8}(?:\"[^\"\n]*\"|'[^'\n]*'))?[ \t]{0,8}\)", re.S)


def as_words(text: str) -> str:
    """The answer with each picture of the task as words; one at a web address as a link to it."""
    def said(m: re.Match) -> str:
        if m.group("code"):
            return m.group("code")
        alt, src = m.group("alt").strip(), (m.group("held") or m.group("src")).strip()
        if re.match(r"https?://", src, re.I):
            return f"[{alt or 'picture'}]({src})"
        name = "" if re.match(r"data:", src, re.I) else unquote(src).split("/")[-1]
        return f"{alt} ({name})" if alt and name and alt != name else alt or name or "picture"
    return _CODE_OR_PICTURE.sub(said, text or "")
