from __future__ import annotations

import json
import re
from typing import Any


DEFAULT_MIN_SCORE = 45

STRONG_TITLE_PHRASES: dict[str, int] = {
    "software engineer": 50,
    "software developer": 48,
    "backend engineer": 50,
    "back end engineer": 50,
    "frontend engineer": 44,
    "front end engineer": 44,
    "full stack": 48,
    "application developer": 44,
    "applications developer": 44,
    "web developer": 40,
    "platform engineer": 46,
    "devops": 44,
    "cloud engineer": 42,
    "site reliability": 42,
    "systems engineer": 38,
    "system engineer": 38,
    "systems administrator": 36,
    "system administrator": 36,
    "network engineer": 38,
    "network administrator": 34,
    "security engineer": 46,
    "security analyst": 42,
    "cybersecurity": 42,
    "cyber security": 42,
    "soc analyst": 40,
    "information security": 42,
    "data engineer": 44,
    "data analyst": 38,
    "business intelligence": 36,
    "analytics engineer": 40,
    "database administrator": 34,
    "qa engineer": 34,
    "quality assurance engineer": 34,
    "test engineer": 34,
    "automation engineer": 36,
    "support engineer": 34,
    "technical support": 30,
    "it support": 30,
    "desktop support": 28,
    "help desk": 28,
    "service desk": 28,
    "business systems analyst": 38,
}

GENERIC_TITLE_TERMS: dict[str, int] = {
    "developer": 24,
    "programmer": 24,
    "engineer": 12,
    "analyst": 10,
    "administrator": 10,
    "technician": 8,
    "specialist": 4,
}

TECH_BODY_TERMS: dict[str, int] = {
    "python": 7,
    "javascript": 6,
    "typescript": 6,
    "react": 7,
    "node": 6,
    "node.js": 6,
    "fastapi": 7,
    "api": 4,
    "apis": 4,
    "sql": 6,
    "database": 5,
    "postgres": 6,
    "sqlite": 5,
    "testing": 5,
    "jest": 5,
    "github actions": 5,
    "ci/cd": 5,
    "automation": 6,
    "script": 4,
    "scripting": 4,
    "data": 4,
    "analytics": 5,
    "dashboard": 4,
    "security": 6,
    "cyber": 6,
    "firewall": 6,
    "palo alto": 7,
    "f5": 6,
    "sentinelone": 6,
    "barracuda": 5,
    "network": 5,
    "server": 5,
    "windows server": 6,
    "cloud": 5,
    "aws": 5,
    "azure": 5,
    "docker": 5,
    "kubernetes": 5,
    "servicenow": 5,
    "endpoint": 5,
    "infrastructure": 5,
    "linux": 5,
}

RESUME_DOMAIN_TERMS: dict[str, set[str]] = {
    "software": {"python", "javascript", "typescript", "react", "node", "fastapi", "api", "sql", "testing", "jest"},
    "security": {"security", "firewall", "palo alto", "f5", "sentinelone", "barracuda", "network"},
    "systems": {"server", "windows server", "infrastructure", "servicenow", "endpoint", "help desk", "tickets"},
    "data": {"data", "analysis", "analytics", "sql", "database", "dashboard"},
}

NON_ADJACENT_TITLE_PHRASES: dict[str, int] = {
    "adjunct": 42,
    "faculty": 40,
    "professor": 44,
    "teacher": 32,
    "instructor": 24,
    "academic advisor": 34,
    "advisor": 26,
    "counselor": 36,
    "registrar": 36,
    "librarian": 32,
    "assistant coach": 34,
    "coach": 30,
    "nurse": 48,
    "therapist": 44,
    "medical assistant": 44,
    "clinician": 44,
    "pharmacy": 40,
    "dental": 40,
    "custodian": 46,
    "groundskeeper": 42,
    "maintenance": 38,
    "food service": 42,
    "cook": 42,
    "barista": 42,
    "driver": 38,
    "warehouse": 36,
    "police officer": 44,
    "dispatcher": 36,
    "account executive": 34,
    "sales representative": 36,
    "customer success": 30,
    "marketing": 30,
    "recruiter": 34,
    "human resources": 36,
    "executive assistant": 38,
    "administrative assistant": 38,
    "office assistant": 36,
    "coordinator": 24,
    "mechanical engineer": 26,
    "civil engineer": 34,
    "structural engineer": 34,
    "manufacturing engineer": 26,
    "industrial engineer": 26,
    "electrical engineer": 22,
    "design engineering": 22,
}

NON_ADJACENT_CATEGORY_TERMS = {
    "category: faculty",
    "category: healthcare",
    "category: nursing",
    "category: custodial",
    "category: food",
    "category: athletics",
    "category: public safety",
    "department: athletics",
    "department: custodial",
}

STOP_WORDS = {
    "and",
    "the",
    "for",
    "with",
    "from",
    "that",
    "this",
    "role",
    "job",
    "work",
    "team",
    "will",
    "you",
    "your",
}


def _normalize(text: str | None) -> str:
    return re.sub(r"\s+", " ", str(text or "").lower()).strip()


def _words(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-zA-Z][a-zA-Z+#./-]{2,}", text.lower())
        if word not in STOP_WORDS
    }


def _matching_terms(text: str, weighted_terms: dict[str, int]) -> list[tuple[str, int]]:
    return [(term, weight) for term, weight in weighted_terms.items() if term in text]


def _resume_domains(resume_text: str) -> set[str]:
    resume_lower = _normalize(resume_text)
    domains = set()
    for domain, terms in RESUME_DOMAIN_TERMS.items():
        if any(term in resume_lower for term in terms):
            domains.add(domain)
    return domains


def _domain_boost(domains: set[str], text: str) -> tuple[int, list[str]]:
    boost = 0
    reasons: list[str] = []
    domain_job_terms = {
        "software": ["software", "developer", "api", "react", "node", "python", "full stack", "backend", "frontend"],
        "security": ["security", "cyber", "firewall", "network", "soc", "palo alto", "f5"],
        "systems": ["systems", "server", "infrastructure", "endpoint", "service desk", "help desk", "support"],
        "data": ["data", "analytics", "sql", "database", "business intelligence", "reporting"],
    }
    for domain in sorted(domains):
        if any(term in text for term in domain_job_terms[domain]):
            boost += 8
            reasons.append(domain)
    return min(boost, 20), reasons


def _clamp_score(score: int) -> int:
    return max(0, min(100, score))


def _label(score: int, min_score: int) -> str:
    if score >= 72:
        return "strong"
    if score >= min_score:
        return "adjacent"
    if score >= 30:
        return "weak"
    return "non-adjacent"


def assess_job_relevance(
    resume_text: str,
    job: dict[str, Any],
    min_score: int = DEFAULT_MIN_SCORE,
) -> dict[str, Any]:
    title = _normalize(job.get("title"))
    description = _normalize(job.get("description"))
    company = _normalize(job.get("company") or job.get("source_name"))
    text = " ".join(part for part in [title, company, description] if part)

    score = 12
    positive_matches: list[str] = []
    negative_matches: list[str] = []

    for term, weight in _matching_terms(title, STRONG_TITLE_PHRASES):
        score += weight
        positive_matches.append(term)

    title_words = _words(title)
    for term, weight in GENERIC_TITLE_TERMS.items():
        if term in title_words:
            score += weight
            positive_matches.append(term)

    body_boost = 0
    resume_lower = _normalize(resume_text)
    for term, weight in _matching_terms(text, TECH_BODY_TERMS):
        term_weight = weight + (3 if term in resume_lower else 0)
        body_boost += term_weight
        positive_matches.append(term)
    score += min(body_boost, 34)

    overlap = _words(resume_text) & _words(text)
    resume_overlap = sorted(overlap & set(TECH_BODY_TERMS.keys()))
    score += min(len(resume_overlap) * 3, 15)

    domain_boost, domains = _domain_boost(_resume_domains(resume_text), text)
    score += domain_boost
    positive_matches.extend(f"{domain} background" for domain in domains)

    if "intern" in title and positive_matches:
        score += 5
        positive_matches.append("technical internship")

    for term, penalty in _matching_terms(title, NON_ADJACENT_TITLE_PHRASES):
        score -= penalty
        negative_matches.append(term)

    if not positive_matches:
        for term in NON_ADJACENT_CATEGORY_TERMS:
            if term in description:
                score -= 24
                negative_matches.append(term)

    if "sales engineer" in title or "solutions engineer" in title:
        score += 20
        positive_matches.append("technical customer-facing engineering")

    score = _clamp_score(score)
    min_score = max(0, min(100, int(min_score or DEFAULT_MIN_SCORE)))
    label = _label(score, min_score)
    should_filter = score < min_score

    if should_filter:
        if negative_matches:
            reason = (
                "Filtered because the title or category looks outside your software, systems, security, "
                f"or data lanes: {', '.join(dict.fromkeys(negative_matches[:4]))}."
            )
        else:
            reason = (
                "Filtered because it does not show enough software, systems, security, data, automation, "
                "or technical-support evidence to be adjacent to the current resume."
            )
    else:
        reason = (
            "Kept because it matches resume-adjacent signals: "
            f"{', '.join(dict.fromkeys(positive_matches[:6]))}."
        )

    return {
        "relevance_score": score,
        "relevance_label": label,
        "relevance_reason": reason,
        "should_filter": should_filter,
        "relevance_json": json.dumps(
            {
                "positive_matches": list(dict.fromkeys(positive_matches))[:12],
                "negative_matches": list(dict.fromkeys(negative_matches))[:8],
                "resume_overlap": resume_overlap[:12],
            }
        ),
    }
