from __future__ import annotations

import json
import re
from typing import Any

from jobsearch.ollama_client import OllamaClient, OllamaError


SKILL_KEYWORDS = [
    "python",
    "javascript",
    "typescript",
    "react",
    "node",
    "fastapi",
    "flask",
    "django",
    "sql",
    "postgres",
    "sqlite",
    "aws",
    "azure",
    "gcp",
    "docker",
    "kubernetes",
    "terraform",
    "ci/cd",
    "machine learning",
    "data analysis",
    "apis",
    "rest",
    "graphql",
    "security",
    "testing",
    "leadership",
    "communication",
]


SYSTEM_PROMPT = """
You are a pragmatic job search advisor. Compare a candidate resume to a job posting.
Return strict JSON only. Do not include markdown.
Be candid, useful, and specific. Never invent experience that is not in the resume.
"""


def _truncate(text: str | None, limit: int) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "..."


def _words(text: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[a-zA-Z][a-zA-Z+#./-]{1,}", text)}


def _clamp_score(value: Any, default: int) -> int:
    try:
        numeric = int(round(float(value)))
    except (TypeError, ValueError):
        numeric = default
    return max(0, min(100, numeric))


def _listify(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [line.strip(" -") for line in value.splitlines() if line.strip(" -")]
    return []


def build_prompt(resume_text: str, job: dict[str, Any]) -> str:
    job_text = "\n".join(
        part
        for part in [
            f"Title: {job.get('title') or ''}",
            f"Company: {job.get('company') or ''}",
            f"Location: {job.get('location') or ''}",
            f"Description: {job.get('description') or ''}",
        ]
        if part.strip()
    )
    return f"""
Candidate resume:
{_truncate(resume_text, 6500)}

Job posting:
{_truncate(job_text, 6500)}

Return this JSON shape:
{{
  "fit_score": 0-100,
  "callback_likelihood": 0-100,
  "priority": "high" | "medium" | "low",
  "why_apply": "2-4 sentences explaining why the candidate should or should not apply.",
  "resume_tips": ["specific truthful resume tailoring suggestion", "another suggestion"],
  "missing_keywords": ["keyword from the job that is absent or weak in the resume"],
  "positioning": "one concise positioning angle for the application"
}}
"""


def heuristic_analysis(resume_text: str, job: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
    job_blob = " ".join(
        str(job.get(key) or "")
        for key in ("title", "company", "location", "description")
    )
    resume_words = _words(resume_text)
    job_words = _words(job_blob)
    overlap = resume_words & job_words
    meaningful_job_words = {word for word in job_words if len(word) > 3}
    overlap_ratio = len(overlap) / max(len(meaningful_job_words), 1)

    job_lower = job_blob.lower()
    resume_lower = resume_text.lower()
    missing_keywords = [
        keyword
        for keyword in SKILL_KEYWORDS
        if keyword in job_lower and keyword not in resume_lower
    ][:8]

    fit_score = _clamp_score(38 + (overlap_ratio * 95) - (len(missing_keywords) * 3), 55)
    callback_likelihood = _clamp_score(fit_score - 14, 40)
    priority = "high" if fit_score >= 78 else "medium" if fit_score >= 58 else "low"

    tips = [
        "Mirror the job title language in the resume summary if it truthfully reflects your target role.",
        "Move the strongest matching projects or bullet points closer to the top of the resume.",
    ]
    if missing_keywords:
        tips.append(f"Add truthful evidence for these job keywords where applicable: {', '.join(missing_keywords[:5])}.")

    why = (
        "This role has visible overlap with your resume language, but the score is heuristic because "
        "Ollama was not available for a deeper read."
    )
    if reason:
        why += f" Local analysis note: {reason}"

    return {
        "fit_score": fit_score,
        "callback_likelihood": callback_likelihood,
        "priority": priority,
        "why_apply": why,
        "resume_tips": tips,
        "missing_keywords": missing_keywords,
        "positioning": "Lead with the closest evidence from your projects, tools, and outcomes.",
        "analysis_status": "heuristic",
        "analysis_error": reason,
    }


def normalize_analysis(payload: dict[str, Any]) -> dict[str, Any]:
    fit_score = _clamp_score(payload.get("fit_score"), 50)
    callback_likelihood = _clamp_score(payload.get("callback_likelihood"), max(0, fit_score - 15))
    priority = str(payload.get("priority") or "").lower()
    if priority not in {"high", "medium", "low"}:
        priority = "high" if fit_score >= 78 else "medium" if fit_score >= 58 else "low"

    return {
        "fit_score": fit_score,
        "callback_likelihood": callback_likelihood,
        "priority": priority,
        "why_apply": str(payload.get("why_apply") or "No explanation returned.").strip(),
        "resume_tips": _listify(payload.get("resume_tips"))[:8],
        "missing_keywords": _listify(payload.get("missing_keywords"))[:12],
        "positioning": str(payload.get("positioning") or "").strip(),
        "analysis_status": "analyzed",
        "analysis_error": None,
    }


def analyze_with_ollama(
    resume_text: str,
    job: dict[str, Any],
    base_url: str,
    model: str,
) -> dict[str, Any]:
    if not resume_text.strip():
        return heuristic_analysis(resume_text, job, "Upload a readable resume before using Ollama analysis.")

    client = OllamaClient(base_url)
    try:
        payload = client.generate_json(model=model, system=SYSTEM_PROMPT, prompt=build_prompt(resume_text, job))
        normalized = normalize_analysis(payload)
        normalized["analysis_json"] = json.dumps(payload)
        return normalized
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        fallback = heuristic_analysis(resume_text, job, str(exc))
        fallback["analysis_json"] = json.dumps({"fallback_reason": str(exc)})
        return fallback

