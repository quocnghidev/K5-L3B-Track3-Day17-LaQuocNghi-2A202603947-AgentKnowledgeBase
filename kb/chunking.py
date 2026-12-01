"""Part 2a — Chunking.

Two strategies so you can *measure* the difference in the benchmark:

  fixed    - sliding window of N characters (the naive baseline, provided)
  heading  - one chunk per markdown section, prefixed with a breadcrumb
             "Page title > H2 > H3" so a chunk still makes sense out of context (you write it)

Every chunk is a dict:
    {"id": "graph-nexus-features-pdf-export#3", "slug": ..., "title": ..., "section": ...,
     "breadcrumb": "PDF Export > Dependencies", "text": "PDF Export > Dependencies\n\nNone. ..."}
"""
from __future__ import annotations

import re

from .crawl import load_pages

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^```")


def fixed_chunks(page: dict, size: int = 1200, overlap: int = 200) -> list[dict]:
    """Naive baseline: cut the page body every `size` characters with `overlap`."""
    body = page["markdown"]
    out, start, i = [], 0, 0
    while start < len(body):
        text = body[start:start + size]
        out.append(_chunk(page, i, page["title"], text))
        i += 1
        start += size - overlap
    return out


def heading_chunks(page: dict, max_chars: int = 2000) -> list[dict]:
    """One chunk per section, text prefixed with its breadcrumb.

    Rules:
      * A heading line (`## Foo`) starts a new section. Lines inside ``` code fences are
        never headings (code comments often start with '#').
      * The breadcrumb is the page title followed by the *current* H2/H3/... path, e.g.
        "Combos > Arrangements > Lens". The H1 is the page title, do not repeat it.
      * Skip sections whose body (without the breadcrumb) is empty.
      * If a section is longer than `max_chars`, split it on blank lines into pieces of at
        most ~max_chars, each piece keeping the same breadcrumb.
      * Chunk text = breadcrumb + "\\n\\n" + body. Use _chunk() to build the dict.
    """
    title = page["title"]
    lines = page["markdown"].splitlines()
    path: list[tuple[int, str]] = []
    body: list[str] = []
    out: list[dict] = []
    idx = 0
    in_code = False

    def breadcrumb() -> str:
        return " > ".join([title] + [t for _, t in path])

    def flush() -> None:
        nonlocal idx, body
        text = "\n".join(body).strip()
        body = []
        if not text:
            return
        crumb = breadcrumb()
        # Split long sections on blank lines, keeping the same breadcrumb.
        if len(text) <= max_chars:
            out.append(_chunk(page, idx, crumb, f"{crumb}\n\n{text}"))
            idx += 1
            return
        paras = re.split(r"\n\s*\n", text)
        piece: list[str] = []
        size = 0
        for para in paras:
            add = len(para) + (2 if piece else 0)
            if piece and size + add > max_chars:
                chunk_body = "\n\n".join(piece)
                out.append(_chunk(page, idx, crumb, f"{crumb}\n\n{chunk_body}"))
                idx += 1
                piece, size = [para], len(para)
            else:
                piece.append(para)
                size += add
        if piece:
            chunk_body = "\n\n".join(piece)
            out.append(_chunk(page, idx, crumb, f"{crumb}\n\n{chunk_body}"))
            idx += 1

    for line in lines:
        if _FENCE.match(line):
            in_code = not in_code
            body.append(line)
            continue
        m = None if in_code else _HEADING.match(line)
        if m:
            level, text = len(m.group(1)), m.group(2).strip()
            flush()
            if level == 1:
                path = []
            else:
                path = [(lv, t) for lv, t in path if lv < level]
                path.append((level, text))
            continue
        body.append(line)
    flush()
    return out


def _chunk(page: dict, i: int, breadcrumb: str, text: str) -> dict:
    return {"id": f"{page['slug']}#{i}", "slug": page["slug"], "title": page["title"],
            "section": page.get("section", ""), "breadcrumb": breadcrumb, "text": text}


def build_chunks(strategy: str = "heading", pages: list[dict] | None = None) -> list[dict]:
    pages = pages if pages is not None else load_pages()
    fn = heading_chunks if strategy == "heading" else fixed_chunks
    return [c for p in pages for c in fn(p)]


if __name__ == "__main__":
    for strategy in ("fixed", "heading"):
        chunks = build_chunks(strategy)
        sizes = sorted(len(c["text"]) for c in chunks)
        print(f"{strategy:8s} {len(chunks):5d} chunks, median {sizes[len(sizes) // 2]} chars, max {sizes[-1]}")
    sample = [c for c in build_chunks("heading") if c["slug"].endswith("pdf-export")][:3]
    for c in sample:
        print("\n---", c["id"], "|", c["breadcrumb"], "\n", c["text"][:300])
