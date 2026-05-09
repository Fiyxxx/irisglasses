import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any
from urllib import error, request

import ai

EXA_SEARCH_URL = "https://api.exa.ai/search"

# In-memory cache: cache_key → final profile dict
_cache: dict[str, dict] = {}


def _cache_key(name: str, context: str) -> str:
    normalized = name.lower().strip()
    ctx = context.lower().strip()[:80] if context else ""
    return f"{normalized}|{ctx}"


def search_linkedin_candidates(name: str, context: str = "") -> list[dict[str, Any]]:
    """Phase 1: Fast Exa search. Returns raw ranked candidates."""
    exa_key = os.getenv("EXA_API_KEY")
    if not exa_key:
        return []
    return _search_linkedin_profiles(exa_key, name, context)


def quick_profile_from_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """Build a partial display profile from raw Exa candidate data (no AI call)."""
    title = candidate.get("title", "")
    highlights = candidate.get("highlights", [])
    summary = highlights[0] if highlights else ""
    return {
        "confidence": "low",
        "linkedin_url": candidate.get("url", ""),
        "headline": title,
        "role": "",
        "company": "",
        "location": "",
        "summary": summary[:200] if summary else "",
        "talk_suggestions": _fallback_talk_suggestions(title),
        "provider": "exa",
        "updated_at": datetime.now().isoformat(),
    }


def extract_profile_from_candidates(
    name: str, candidates: list[dict[str, Any]], context: str = ""
) -> dict[str, Any]:
    """Phase 2: OpenAI refinement. Returns final profile dict."""
    if not candidates:
        return {
            "status": "not_found",
            "reason": "no_linkedin_candidates",
            "updated_at": datetime.now().isoformat(),
        }

    ck = _cache_key(name, context)
    if ck in _cache:
        return _cache[ck]

    profile = ai.extract_linkedin_profile(name, candidates, context)
    if not _is_usable_profile(profile):
        profile = _fallback_profile(candidates[0])

    profile["status"] = "found"
    profile["provider"] = "exa"
    profile["context"] = context
    profile["updated_at"] = datetime.now().isoformat()
    profile["source_urls"] = _source_urls(profile, candidates)
    _cache[ck] = profile
    return profile


def enrich_person_from_linkedin(name: str, context: str = "") -> dict[str, Any]:
    """Single-shot enrichment (kept for compatibility). Prefer two-phase API."""
    try:
        candidates = search_linkedin_candidates(name, context)
    except Exception as exc:
        return {
            "status": "error",
            "reason": str(exc),
            "updated_at": datetime.now().isoformat(),
        }
    return extract_profile_from_candidates(name, candidates, context)


def _search_linkedin_profiles(
    exa_key: str, name: str, context: str = ""
) -> list[dict[str, Any]]:
    # Two queries: broad auto + context-aware (or fallback to linkedin.com/in)
    context_query = _build_people_query(name, context)
    base_query = f'"{name}" LinkedIn profile'

    if context_query != base_query:
        queries = [
            (base_query, None, "auto"),
            (context_query, "people", "fast"),
        ]
    else:
        queries = [
            (base_query, None, "auto"),
            (f'linkedin.com/in "{name}"', None, "auto"),
        ]

    candidates_by_url: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(queries)) as executor:
        futures = [
            executor.submit(_run_exa_search, exa_key, query, category, search_type)
            for query, category, search_type in queries
        ]
        for future in as_completed(futures):
            for candidate in future.result():
                candidates_by_url.setdefault(candidate["url"], candidate)

    return _rank_candidates(list(candidates_by_url.values()), name, context)


def _run_exa_search(
    exa_key: str, query: str, category: str | None = None, search_type: str = "fast"
) -> list[dict[str, Any]]:
    body = {
        "query": query,
        "type": search_type,
        "includeDomains": ["linkedin.com"],
        "numResults": 8,
        "contents": {"highlights": True},
    }
    if category:
        body["category"] = category
    req = request.Request(
        EXA_SEARCH_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": exa_key,
            "Accept": "application/json",
            "User-Agent": "iris-app/0.1",
        },
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=8) as res:
            data = json.loads(res.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if exc.code in {401, 403}:
            raise RuntimeError(
                f"Exa auth failed with {exc.code}. Check EXA_API_KEY has Search API access: {detail}"
            ) from exc
        raise RuntimeError(f"Exa search failed with {exc.code}: {detail}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"Exa search failed: {exc.reason}") from exc

    results = data.get("results", [])
    return [
        _candidate_from_result(r)
        for r in results
        if _is_linkedin_profile(r.get("url", ""))
    ]


def _build_people_query(name: str, context: str = "") -> str:
    context_terms = _clean_context(name, context)
    if context_terms:
        return f'"{name}" LinkedIn profile {context_terms}'
    return f'"{name}" LinkedIn profile'


def _clean_context(name: str, context: str = "") -> str:
    if not context:
        return ""

    cleaned = context
    for phrase in ["my name is", "i am", "i'm", "hi", "hello"]:
        cleaned = cleaned.replace(phrase, " ")
        cleaned = cleaned.replace(phrase.title(), " ")
    for part in name.split():
        cleaned = cleaned.replace(part, " ")
        cleaned = cleaned.replace(part.lower(), " ")
        cleaned = cleaned.replace(part.upper(), " ")

    words = []
    stop_words = {
        "and", "but", "the", "a", "an", "is", "am", "are", "to", "of",
        "on", "for", "with", "profile", "linkedin", "person",
    }
    for raw in cleaned.replace(",", " ").replace(".", " ").split():
        word = raw.strip("\"'()[]{}")
        if len(word) < 2:
            continue
        if word.lower() in stop_words:
            continue
        words.append(word)
        if len(words) >= 8:
            break
    return " ".join(words)


def _candidate_from_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": result.get("title") or "",
        "url": result.get("url") or "",
        "author": result.get("author") or "",
        "highlights": result.get("highlights") or [],
    }


def _rank_candidates(
    candidates: list[dict[str, Any]], name: str, context: str = ""
) -> list[dict[str, Any]]:
    context_terms = _clean_context(name, context).split()
    return sorted(
        candidates,
        key=lambda c: _candidate_score(c, name.split(), context_terms),
        reverse=True,
    )


def _candidate_score(
    candidate: dict[str, Any], name_terms: list[str], context_terms: list[str]
) -> int:
    haystack = " ".join([
        candidate.get("title", ""),
        candidate.get("url", ""),
        candidate.get("author", ""),
        " ".join(candidate.get("highlights", [])),
    ]).lower()

    score = 0
    normalized_name = " ".join(name_terms).lower()
    if normalized_name and normalized_name in haystack:
        score += 20
    for term in name_terms:
        if term.lower() in haystack:
            score += 8
    for term in context_terms:
        if term.lower() in haystack:
            score += 2
    return score


def _is_linkedin_profile(url: str) -> bool:
    return "linkedin.com/in/" in url


def _is_usable_profile(profile: dict[str, Any] | None) -> bool:
    if not profile:
        return False
    return bool(profile.get("linkedin_url"))


def _fallback_profile(candidate: dict[str, Any]) -> dict[str, Any]:
    title = candidate.get("title", "")
    return {
        "confidence": "low",
        "linkedin_url": candidate.get("url", ""),
        "headline": title,
        "role": "",
        "company": "",
        "location": "",
        "summary": "Best available LinkedIn candidate from search results.",
        "talk_suggestions": _fallback_talk_suggestions(title),
    }


def _fallback_talk_suggestions(title: str) -> list[str]:
    if not title:
        return ["Ask what they are working on now", "Ask how they know the user"]
    return [
        f"Ask about {title.split(' - ')[0]}",
        "Ask what they are focused on recently",
    ]


def _source_urls(profile: dict[str, Any], candidates: list[dict[str, Any]]) -> list[str]:
    urls = []
    if profile.get("linkedin_url"):
        urls.append(profile["linkedin_url"])
    for candidate in candidates:
        url = candidate.get("url")
        if url and url not in urls:
            urls.append(url)
    return urls[:3]
