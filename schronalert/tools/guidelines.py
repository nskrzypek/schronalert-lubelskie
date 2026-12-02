"""Retrieval tool over official civil-protection guidance (RAG)."""

from __future__ import annotations

import functools
import json

from pydantic import ValidationError

from ..config import DATA_DIR
from ..memory.vector_store import Document, InMemoryVectorIndex
from ..schemas import GuidelineSearchInput
from ._common import tool_error, validation_error


@functools.lru_cache(maxsize=1)
def _index() -> InMemoryVectorIndex:
    with open(DATA_DIR / "guidelines_kb.json", encoding="utf-8") as fh:
        rows = json.load(fh)
    idx = InMemoryVectorIndex()
    idx.add([Document(id=r["id"], text=r["text"], metadata={"title": r["title"], "source": r["source"]}) for r in rows])
    return idx


def search_civil_protection_guidelines(query: str, top_k: int = 3) -> dict:
    """Searches the official Polish civil-protection guidance (Poradnik Bezpieczeństwa) knowledge base.

    Use for preparedness questions not covered by other tools: the two-wall
    rule, power outages, evacuation, floods, fire, chemical hazards, carbon
    monoxide, family plans, people with disabilities, pets, Alert RCB / RSO.

    Args:
        query: Natural-language question in Polish or English.
        top_k: Number of passages to return, 1-5 (default 3).

    Returns:
        JSON with `status="ok"` and ranked passages (id, title, text, source,
        relevance score), or a guided error if nothing relevant was found.
    """
    try:
        inp = GuidelineSearchInput(query=query, top_k=top_k)
    except ValidationError as exc:
        return validation_error(exc, "Rephrase the question in a few words and retry.")
    hits = _index().search(inp.query, top_k=inp.top_k)
    if not hits:
        return tool_error(
            "NO_RELEVANT_GUIDANCE",
            "No relevant passage in the civil-protection knowledge base.",
            "Answer only within civil-protection scope and refer the user to "
            "https://www.gov.pl/web/poradnikbezpieczenstwa; do not invent guidance.",
        )
    return {
        "status": "ok",
        "passages": [
            {"id": h.document.id, "title": h.document.metadata["title"], "text": h.document.text,
             "source": h.document.metadata["source"], "score": round(h.score, 3)}
            for h in hits
        ],
    }
