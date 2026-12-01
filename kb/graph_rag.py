"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""
from __future__ import annotations

import argparse
import re
from collections import deque
from functools import lru_cache

from . import llm
from .flat_rag import generate
from .graph_build import canon, load
from .retriever import get_retriever, tokenize

SKIP_RELATIONS = {"IN_SECTION", "NEXT", "MEMBER_OF"}   # structural: they connect everything to everything
HUB_DEGREE = 40                                        # do not expand *through* nodes busier than this
MAX_FACTS = 40
MAX_PAGES = 6


@lru_cache(maxsize=1)
def graph():
    return load()


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


# --------------------------------------------------------------------------- seeds
def seeds(question: str, g=None, k_pages: int = 3) -> list[str]:
    """Return seed node ids for the question, most specific first, no duplicates:
      1. every Symbol / Entity node whose canonical label occurs in the question
         (match whole words; for single-word labels require length >= 4 to avoid noise),
      2. the pages of the top-`k_pages` BM25 chunks for the question ("page:<slug>").
    """
    g = g or graph()
    qcanon = canon(question)
    candidates = []
    for n, d in g.nodes(data=True):
        if d.get("type") not in ("Symbol", "Feature", "Method", "Option", "Event", "Library",
                                 "Mode", "Component", "Value", "Object"):
            # Also accept Entity nodes created as ent:*
            if not str(n).startswith("ent:"):
                continue
        label = canon(d.get("label", ""))
        if not label:
            continue
        if " " not in label and len(label) < 4:
            continue
        candidates.append((len(label), label, n))
    candidates.sort(reverse=True)

    found: list[str] = []
    seen: set[str] = set()
    for _, label, n in candidates:
        # whole-word / phrase match against canonicalized question
        pat = r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])"
        if re.search(pat, qcanon) and n not in seen:
            found.append(n)
            seen.add(n)

    for hit in get_retriever().search(question, k_pages):
        pid = f"page:{hit['slug']}"
        if pid in g and pid not in seen:
            found.append(pid)
            seen.add(pid)
    return found


# --------------------------------------------------------------------------- expand
def expand(g, start: list[str], hops: int = 2) -> tuple[set[str], list[tuple]]:
    """Breadth-first walk from the seeds over edges in BOTH directions (g.out_edges and
    g.in_edges), up to `hops` steps. Ignore edges whose relation is in SKIP_RELATIONS.
    A node with total degree > HUB_DEGREE may be reached but is not expanded further
    (seeds are always expanded). Returns (visited nodes, list of traversed edges as
    (u, v, data) tuples, each edge once)."""
    start_set = set(start)
    visited: set[str] = set(start_set)
    edge_list: list[tuple] = []
    seen_edges: set[tuple] = set()
    q = deque((n, 0) for n in start)

    while q:
        node, dist = q.popleft()
        if dist >= hops:
            continue
        if node not in start_set and g.degree(node) > HUB_DEGREE:
            continue
        neighbors = list(g.out_edges(node, data=True, keys=True)) + list(g.in_edges(node, data=True, keys=True))
        for u, v, key, d in neighbors:
            if d.get("relation") in SKIP_RELATIONS:
                continue
            edge_id = (u, v, key)
            if edge_id not in seen_edges:
                seen_edges.add(edge_id)
                edge_list.append((u, v, d))
            nxt = v if u == node else u
            if nxt not in visited:
                visited.add(nxt)
                q.append((nxt, dist + 1))
    return visited, edge_list


# --------------------------------------------------------------------------- textualize
def _edge_score(d: dict, question_tokens: set[str], g, u, v) -> float:
    """Prefer semantic (llm) edges and edges whose endpoints share words with the question."""
    words = set(tokenize(_label(g, u) + " " + _label(g, v)))
    return {"llm": 3.0, "derived": 1.0}.get(d.get("layer"), 0.5) + len(words & question_tokens)


def textualize(g, question: str, nodes: set[str], edges: list[tuple]) -> tuple[str, list[str]]:
    """Turn the subgraph into LLM context. Returns (context text, page slugs used).

    * Facts: keep llm-layer and RELATED/LINKS_TO/MENTIONS edges, rank them with _edge_score,
      keep the top MAX_FACTS, one line each:
          Chart.layout -[REQUIRES]-> chart.load   [graph-nexus-api-chart-layout] "evidence..."
      (llm edges carry an evidence quote; other edges just the source slug).
    * Passages: for the reached pages (page:<slug> nodes), rank them by how many kept facts
      cite them, keep MAX_PAGES, and add the best BM25 chunk *from that page* for the question.
      Format passages as "[slug] text" so generate() can cite them.
    """
    qtoks = set(tokenize(question))
    keep_rel = {"RELATED", "LINKS_TO", "MENTIONS"}
    scored = []
    for u, v, d in edges:
        if d.get("layer") == "llm" or d.get("relation") in keep_rel:
            scored.append((_edge_score(d, qtoks, g, u, v), u, v, d))
    scored.sort(reverse=True, key=lambda x: x[0])
    scored = scored[:MAX_FACTS]

    fact_lines = []
    page_counts: dict[str, int] = {}
    for _, u, v, d in scored:
        src = d.get("source", "")
        evid = d.get("evidence")
        line = f"{_label(g, u)} -[{d.get('relation')}]-> {_label(g, v)}   [{src}]"
        if evid:
            line += f' "{evid}"'
        fact_lines.append(line)
        if src and src != "derived" and src != "api" and src != "similar":
            page_counts[src] = page_counts.get(src, 0) + 1
        for n in (u, v):
            if str(n).startswith("page:"):
                slug = str(n)[5:]
                page_counts[slug] = page_counts.get(slug, 0) + 1

    # Prefer pages reached in the subgraph even if not cited by kept facts.
    for n in nodes:
        if str(n).startswith("page:"):
            page_counts.setdefault(str(n)[5:], 0)

    top_pages = [slug for slug, _ in sorted(page_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_PAGES]]
    passages = []
    retriever = get_retriever()
    for slug in top_pages:
        page_hits = [c for c in retriever.search(question, 12) if c["slug"] == slug]
        if not page_hits:
            # fall back to any chunk from that page via direct scan
            page_hits = [c for c in retriever.chunks if c["slug"] == slug][:1]
        if page_hits:
            passages.append(f"[{slug}] {page_hits[0]['text']}")

    context = "Facts:\n" + "\n".join(fact_lines) + "\n\nPassages:\n" + "\n\n".join(passages)
    return context, top_pages


# --------------------------------------------------------------------------- answer
def answer(question: str, hops: int = 2, hybrid: bool = False) -> dict:
    """GraphRAG answer. hybrid=True also appends the flat-RAG top-4 chunks (graph + text)."""
    g = graph()
    start = seeds(question, g)
    nodes, edges = expand(g, start, hops)
    context, pages = textualize(g, question, nodes, edges)
    if hybrid:
        extra = [c for c in get_retriever().search(question, 4) if c["slug"] not in pages]
        context += "\n\n" + "\n\n".join(f"[{c['slug']}] {c['text']}" for c in extra)
        pages += list(dict.fromkeys(c["slug"] for c in extra))
    return {"answer": generate(question, context), "pages": pages, "seeds": start[:10],
            "subgraph": {"nodes": len(nodes), "edges": len(edges)},
            "context_tokens": llm.approx_tokens(context)}


def related(entity: str, g=None) -> list[str]:
    """Every semantic (llm-layer) edge touching an entity, for exploration in class."""
    g = g or graph()
    key = canon(entity)
    nodes = [n for n, d in g.nodes(data=True) if canon(d.get("label", "")) == key]
    out = []
    for n in nodes:
        for u, v, d in list(g.out_edges(n, data=True)) + list(g.in_edges(n, data=True)):
            if d.get("layer") == "llm":
                out.append(f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}  [{d['source']}]")
    return sorted(set(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--related")
    ap.add_argument("--hybrid", action="store_true")
    args = ap.parse_args()
    if args.related:
        print("\n".join(related(args.related)) or "(no semantic edges: did you build with the LLM layer?)")
    else:
        q = " ".join(args.question) or "Can I use the 3D view together with map mode?"
        out = answer(q, hybrid=args.hybrid)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]))
        print("seeds:", out["seeds"], "| subgraph:", out["subgraph"])
