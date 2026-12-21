"""Chunking helper for live clinical-note ingestion."""
import re


def chunk_text(text, max_chars=900):
    """Split a note into paragraph/sentence chunks capped at ``max_chars``.

    Handles Windows newlines, blank-line paragraphs, markdown/soap single-line
    sections and bulleted medication lists without assuming one synthetic
    template.
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    if not paragraphs:
        paragraphs = [raw]
    chunks = []
    for para in paragraphs:
        if len(para) <= max_chars:
            chunks.append(para)
            continue
        # Break long blocks at line boundaries first, then sentence boundaries,
        # so headings/bullets are not cut in the middle of a word.
        units = []
        for line in para.split("\n"):
            line = line.strip()
            if not line:
                continue
            if len(line) <= max_chars:
                units.append(line)
            else:
                units.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", line)
                             if s.strip())
        buf = ""
        for unit in units:
            if not buf:
                buf = unit
            elif len(buf) + 1 + len(unit) <= max_chars:
                buf = buf + " " + unit
            else:
                chunks.append(buf)
                buf = unit
        if buf:
            chunks.append(buf)
    out = []
    for c in chunks:
        c = " ".join(c.split())
        while len(c) > max_chars:
            out.append(c[:max_chars].strip())
            c = c[max_chars:].strip()
        if c:
            out.append(c)
    return out