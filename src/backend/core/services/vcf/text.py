"""Escaping, splitting and folding of vCard text."""

import re

import vobject
from vobject.base import VObjectError

_NAME_RE = re.compile(r"[A-Za-z0-9-]+")
_UNESCAPE_RE = re.compile(r"\\(.)", re.DOTALL)

FOLD_AT = 75  # octets, RFC 2426 section 2.6


def _unescape(raw):
    return _UNESCAPE_RE.sub(
        lambda match: "\n" if match.group(1) in "nN" else match.group(1), raw
    )


def _escape(text):
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return (
        text.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _split(raw, separator):
    """Split *raw* on unescaped *separator*, leaving escapes in place."""
    parts, current, index = [], [], 0
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            current.append(raw[index : index + 2])
            index += 2
            continue
        if char == separator:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    parts.append("".join(current))
    return parts


def _parts(raw, count):
    parts = _split(raw, ";")
    return (parts + [""] * count)[:count]


def _raw(line):
    """The unfolded text of a parsed content line, still encoded."""
    text = f"{line.group}.{line.name}" if line.group else line.name
    for key, values in line.params.items():
        rendered = [
            f'"{v}"' if any(c in v for c in ":;,") else v
            for v in values
            if '"' not in v
        ]
        text += f";{key}={','.join(rendered)}"
    for param in line.singletonparams:
        text += f";{param}"
    # A quoted-printable value arrives decoded and may span lines.
    value = re.sub(r"\r\n|\r|\n", r"\\n", line.value)
    return f"{text}:{value}"


def _fold(line):
    """Fold one content line at 75 octets without splitting a character."""
    if line.startswith("PHOTO"):
        # Apple Contacts misreads folded base64, as vobject also assumes.
        return line + "\r\n"
    chunks, current, size = [], [], 0
    for char in line:
        width = len(char.encode("utf-8"))
        limit = FOLD_AT if not chunks else FOLD_AT - 1
        if size + width > limit:
            chunks.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += width
    chunks.append("".join(current))
    return "\r\n ".join(chunks) + "\r\n"


def _line_from_text(name, text):
    """Parse a stored raw line back into a content line, or None."""
    if "\r" in text or "\n" in text:
        return None
    try:
        line = vobject.base.textLineToContentLine(text)
    except VObjectError:
        return None
    return line if line.name == name else None


def _remove_nul(line):
    """Remove the NUL characters from the value and the parameters of *line*.

    PostgreSQL cannot store a NUL character in a text or JSON column. The
    names in a line hold none: vobject does not parse a line with such a name.
    """
    line.value = line.value.replace("\0", "")
    line.params = {
        key: [value.replace("\0", "") for value in values]
        for key, values in line.params.items()
    }
