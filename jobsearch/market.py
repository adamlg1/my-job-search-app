from __future__ import annotations

import json
import re
from typing import Any

from jobsearch.ollama_client import OllamaClient, OllamaError


SYSTEM_PROMPT = """
You are a pragmatic career market strategist. Evaluate how employers are likely
to perceive a candidate from their resume and the roles in their opportunity
queue. Return strict JSON only. Do not include markdown. Be candid and useful.
Never invent experience that is not supported by the resume.
"""


def _truncate(text: str | None, limit: int) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "..."


def _words(text: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[a-zA-Z][a-zA-Z+#./-]{2,}", text)}


def _listify(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [line.strip(" -") for line in value.splitlines() if line.strip(" -")]
    return []


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _resume_evidence_items(resume_text: str, limit: int = 8) -> list[str]:
    text = resume_text.replace("\u2022", "\n").replace("\ufffd", "\n")
    text = re.sub(
        r"\s+(Collaborated|Migrated|Developed|Rebuilt|Administered|Designed|Integrated|Launched|Managed|Oversaw|Mentored|Instructed)\b",
        r"\n\1",
        text,
    )
    chunks = []
    for raw in re.split(r"[\r\n]+", text):
        item = re.sub(r"\s+", " ", raw).strip(" -")
        if len(item) < 45:
            continue
        if item.lower().startswith(("adam griffin", "experience ", "education ")):
            continue
        chunks.append(item[:320])
    return chunks[:limit]


def _first_matching_evidence(resume_text: str, needles: list[str], fallback: str) -> str:
    evidence = _resume_evidence_items(resume_text, 12)
    for item in evidence:
        item_lower = item.lower()
        if any(needle.lower() in item_lower for needle in needles):
            return item
    return evidence[0] if evidence else fallback


def _evidence_signal(item: str) -> str:
    lower = item.lower()
    if any(token in lower for token in ["hipaa", "incident approval", "react", "node.js"]):
        return "Can build internal software tied to compliance, workflow reliability, and operational accuracy."
    if any(token in lower for token in ["palo alto", "f5", "firewall", "sentinelone", "barracuda"]):
        return "Has hands-on infrastructure/security exposure in regulated or operational environments."
    if any(token in lower for token in ["python", "automation", "sftp", "script"]):
        return "Can automate operational work and remove manual/vendor dependency."
    if any(token in lower for token in ["github actions", "jest", "testing", "linting", "coverage"]):
        return "Understands quality gates and production-readiness habits."
    if any(token in lower for token in ["120+", "400+", "99%", "mentored"]):
        return "Has support volume, execution, and team-communication proof."
    return "Provides concrete evidence that can be positioned toward a clearer target lane."


def _evidence_supports(item: str) -> str:
    lower = item.lower()
    if any(token in lower for token in ["react", "node.js", "github actions", "jest", "hipaa"]):
        return "Software engineering, internal tools, or compliance workflow roles."
    if any(token in lower for token in ["palo alto", "f5", "firewall", "sentinelone", "barracuda"]):
        return "Security operations, infrastructure, systems, or defense-adjacent technical roles."
    if any(token in lower for token in ["python", "automation", "sftp", "data"]):
        return "Automation, backend operations, or data/process engineering roles."
    if any(token in lower for token in ["servicenow", "tickets", "device", "mentored"]):
        return "IT operations, support engineering, endpoint administration, or technical coordinator roles."
    return "General technical execution roles."


def resume_evidence_summary(resume_text: str, limit: int = 7) -> list[dict[str, str]]:
    return [
        {
            "experience": item,
            "market_signal": _evidence_signal(item),
            "supports": _evidence_supports(item),
        }
        for item in _resume_evidence_items(resume_text, limit)
    ]


def build_market_prompt(resume_text: str, jobs: list[dict[str, Any]], context_note: str = "") -> str:
    job_blocks = []
    for job in jobs[:22]:
        parts = [
            f"Title: {job.get('title') or ''}",
            f"Company: {job.get('company') or job.get('source_name') or ''}",
            f"Location: {job.get('location') or ''}",
            f"Fit score: {job.get('fit_score') if job.get('fit_score') is not None else 'not analyzed'}",
            f"Description: {_truncate(str(job.get('description') or ''), 650)}",
        ]
        job_blocks.append("\n".join(parts))

    return f"""
Candidate resume:
{_truncate(resume_text, 4200)}

Specific resume evidence extracted for citation:
{chr(10).join(f"- {item}" for item in _resume_evidence_items(resume_text, 10))}

Optional candidate context:
{_truncate(context_note, 1200)}

Current opportunity queue sample:
{_truncate(chr(10).join(job_blocks), 7000)}

Return this JSON shape:
{{
  "current_market_identity": "You are currently being presented as...",
  "experience_evidence": [
    {{
      "experience": "specific past role, project, bullet, tool, metric, or responsibility from the resume",
      "market_signal": "what that specific experience proves to employers",
      "supports": "role lane or buyer type this evidence supports"
    }}
  ],
  "best_fit_roles": [
    {{
      "role_family": "role family",
      "why_fit": "why the current resume is a credible fit, citing specific past experience",
      "evidence": "specific resume evidence supporting this lane",
      "confidence": "high" | "medium" | "low"
    }}
  ],
  "stretch_roles": [
    {{
      "role_family": "role family",
      "why_stretch": "why this is plausible but not yet fully proven",
      "gap_to_close": "specific gap to close"
    }}
  ],
  "poor_fit_roles": [
    {{
      "role_family": "role family",
      "why_not_fit": "why this would be a weak use of effort right now"
    }}
  ],
  "commodity_strength": "weak" | "moderate" | "strong",
  "commodity_read": "whether the candidate currently looks weak, average, or strong as a market commodity, and why",
  "summary": "3-5 sentences on the candidate's market position.",
  "employer_view": ["how employers are likely to pattern-match the candidate", "another perception"],
  "market_commodity_position": "where the candidate is common/replaceable vs differentiated in the market",
  "commoditized_signals": ["resume signal that may make the candidate look generic"],
  "value_levers": [
    {{
      "move": "specific move that would raise market value",
      "why_it_raises_value": "why employers would value it",
      "evidence_to_add": "truthful proof to add to resume/portfolio",
      "time_horizon": "short" | "medium" | "long"
    }}
  ],
  "resume_narratives": [
    {{
      "name": "narrative name",
      "target_roles": ["role family"],
      "story": "truthful positioning story this resume could tell",
      "resume_changes": ["specific resume change"],
      "risk": "what could make this narrative weak"
    }}
  ],
  "best_next_move": "one concrete next move"
}}
"""


def heuristic_market_report(resume_text: str, jobs: list[dict[str, Any]], reason: str | None = None) -> dict[str, Any]:
    resume_words = _words(resume_text)
    job_titles = [str(job.get("title") or "") for job in jobs]
    job_blob = " ".join(
        " ".join(
            str(job.get(key) or "")
            for key in ("title", "company", "source_name", "location", "description")
        )
        for job in jobs[:30]
    )
    job_words = _words(job_blob)

    skill_signals = [
        skill
        for skill in [
            "python",
            "fastapi",
            "sql",
            "testing",
            "data",
            "analysis",
            "javascript",
            "react",
            "aws",
            "security",
            "automation",
            "leadership",
        ]
        if skill in resume_words
    ]
    overlap = sorted((resume_words & job_words) - {"and", "the", "with", "for", "from"})[:12]
    common_targets = ", ".join(job_titles[:4]) if job_titles else "your selected roles"
    return {
        "current_market_identity": (
            f"You are currently presenting as a {', '.join(skill_signals[:3]) or 'general technical'} candidate "
            "whose strongest market story needs to be made more explicit through outcomes and ownership."
        ),
        "experience_evidence": resume_evidence_summary(resume_text),
        "best_fit_roles": [
            {
                "role_family": "Backend, internal tools, or software engineering roles",
                "why_fit": "The current resume shows working software delivery inside real organizations, not only classroom projects.",
                "evidence": _first_matching_evidence(
                    resume_text,
                    ["HIPAA-compliant incident approval platform", "React", "Node.js", "GitHub Actions", "Jest"],
                    f"Visible signals include {', '.join(skill_signals[:5]) or 'technical project work'}.",
                ),
                "confidence": "medium",
            },
            {
                "role_family": "Infrastructure automation or security operations roles",
                "why_fit": "The resume shows regulated-environment infrastructure work plus automation that reduced operational toil.",
                "evidence": _first_matching_evidence(
                    resume_text,
                    ["Palo Alto", "F5", "decommissioning", "SentinelOne", "Barracuda", "SFTP"],
                    "This lane strengthens if the resume shows specific systems, automation, and production support.",
                ),
                "confidence": "medium" if {"data", "analysis", "sql"} & set(skill_signals) else "low",
            },
        ],
        "stretch_roles": [
            {
                "role_family": "Senior engineering or platform ownership roles",
                "why_stretch": "These roles may be plausible if you can prove scope, production ownership, and technical judgment.",
                "gap_to_close": "Add evidence of architecture decisions, operational responsibility, mentoring, or scale.",
            },
            {
                "role_family": "Defense or security-adjacent technical roles",
                "why_stretch": "The queue may contain these roles, but the resume needs domain-specific proof to avoid looking generic.",
                "gap_to_close": "Show clearance eligibility, compliance, systems, security, hardware, or mission-domain exposure if truthful.",
            },
        ],
        "poor_fit_roles": [
            {
                "role_family": "Roles requiring deep unmanaged specialization not shown in the resume",
                "why_not_fit": "If the resume lacks direct evidence, these applications will likely be read as speculative.",
            }
        ],
        "commodity_strength": "moderate",
        "commodity_read": (
            "You look like a moderate commodity right now: employable if matched to the right lane, but not yet sharply "
            "differentiated unless the resume proves outcomes, scope, and a clear target identity."
        ),
        "summary": (
            f"Your resume currently signals strongest around {', '.join(skill_signals[:5]) or 'general execution'} "
            f"against a queue led by {common_targets}. Treat this as a baseline read of what the current materials signal, "
            "then use the lanes below to decide what to emphasize or stop pursuing."
        ),
        "employer_view": [
            "Employers are likely to first bucket you by the clearest repeated tools, role titles, and outcomes in the resume.",
            "If the resume does not show scope, impact, or ownership quickly, you may be read as a capable but interchangeable applicant.",
        ],
        "market_commodity_position": (
            "Your commodity risk is highest where the resume lists tools without business impact, scale, domain depth, "
            "or proof that you owned outcomes end to end."
        ),
        "commoditized_signals": [
            "Tool lists without measurable outcomes.",
            "Project descriptions that do not show scale, users, money, time saved, risk reduced, or decision ownership.",
        ],
        "value_levers": [
            {
                "move": "Quantify the strongest resume bullets.",
                "why_it_raises_value": "Employers pay more for evidence of outcomes, not just familiarity with tools.",
                "evidence_to_add": "Add metrics such as latency improved, hours saved, users supported, revenue protected, or defects reduced.",
                "time_horizon": "short",
            },
            {
                "move": "Build one portfolio artifact that matches the role family you want most.",
                "why_it_raises_value": "A concrete artifact reduces hiring uncertainty and gives interviewers something specific to discuss.",
                "evidence_to_add": "Link a polished project, write-up, architecture note, or case study.",
                "time_horizon": "medium",
            },
        ],
        "resume_narratives": [
            {
                "name": "Backend builder",
                "target_roles": ["Backend Engineer", "Software Engineer", "Platform Engineer"],
                "story": "Position the resume around reliable systems, APIs, data flows, testing, and maintainable delivery.",
                "resume_changes": [
                    "Lead the summary with backend ownership and the strongest technical stack.",
                    "Move API/database/testing achievements above less relevant experience.",
                ],
                "risk": "Weak if bullets do not show production use, scale, or measurable outcomes.",
            },
            {
                "name": "Analytical operator",
                "target_roles": ["Data Analyst", "Business Analyst", "Operations Analyst"],
                "story": "Position the resume around turning messy data/processes into decisions and measurable execution.",
                "resume_changes": [
                    "Emphasize SQL, reporting, automation, stakeholder communication, and business decisions supported.",
                    "Add examples where analysis changed an action or saved time.",
                ],
                "risk": "Weak if analysis work sounds like ad hoc reporting without decision impact.",
            },
        ],
        "best_next_move": "Pick one target narrative, then rewrite the top third of the resume so that narrative is obvious in 10 seconds.",
        "market_status": "heuristic",
        "market_error": reason,
        "market_json": json.dumps({"fallback_reason": reason, "overlap": overlap}),
    }


def normalize_market_report(payload: dict[str, Any]) -> dict[str, Any]:
    def role_lanes(value: Any, fields: list[str], limit: int = 5) -> list[dict[str, str]]:
        lanes = []
        for item in _dict_list(value)[:limit]:
            lane = {field: str(item.get(field) or "").strip() for field in fields}
            if any(lane.values()):
                lanes.append(lane)
        return lanes

    experience_evidence = []
    for item in _dict_list(payload.get("experience_evidence"))[:10]:
        evidence = {
            "experience": str(item.get("experience") or "").strip(),
            "market_signal": str(item.get("market_signal") or "").strip(),
            "supports": str(item.get("supports") or "").strip(),
        }
        if any(evidence.values()):
            experience_evidence.append(evidence)

    narratives = []
    for item in _dict_list(payload.get("resume_narratives"))[:5]:
        narratives.append(
            {
                "name": str(item.get("name") or "Narrative").strip(),
                "target_roles": _listify(item.get("target_roles"))[:6],
                "story": str(item.get("story") or "").strip(),
                "resume_changes": _listify(item.get("resume_changes"))[:8],
                "risk": str(item.get("risk") or "").strip(),
            }
        )

    value_levers = []
    for item in _dict_list(payload.get("value_levers"))[:7]:
        horizon = str(item.get("time_horizon") or "").lower()
        if horizon not in {"short", "medium", "long"}:
            horizon = "medium"
        value_levers.append(
            {
                "move": str(item.get("move") or "").strip(),
                "why_it_raises_value": str(item.get("why_it_raises_value") or "").strip(),
                "evidence_to_add": str(item.get("evidence_to_add") or "").strip(),
                "time_horizon": horizon,
            }
        )

    commodity_strength = str(payload.get("commodity_strength") or "").lower()
    if commodity_strength not in {"weak", "moderate", "strong"}:
        commodity_strength = "moderate"

    return {
        "current_market_identity": str(payload.get("current_market_identity") or "").strip(),
        "experience_evidence": experience_evidence,
        "best_fit_roles": role_lanes(
            payload.get("best_fit_roles"),
            ["role_family", "why_fit", "evidence", "confidence"],
        ),
        "stretch_roles": role_lanes(
            payload.get("stretch_roles"),
            ["role_family", "why_stretch", "gap_to_close"],
        ),
        "poor_fit_roles": role_lanes(
            payload.get("poor_fit_roles"),
            ["role_family", "why_not_fit"],
        ),
        "commodity_strength": commodity_strength,
        "commodity_read": str(payload.get("commodity_read") or "").strip(),
        "summary": str(payload.get("summary") or "No market summary returned.").strip(),
        "employer_view": _listify(payload.get("employer_view"))[:8],
        "market_commodity_position": str(payload.get("market_commodity_position") or "").strip(),
        "commoditized_signals": _listify(payload.get("commoditized_signals"))[:8],
        "value_levers": value_levers,
        "resume_narratives": narratives,
        "best_next_move": str(payload.get("best_next_move") or "").strip(),
        "market_status": "analyzed",
        "market_error": None,
    }


def analyze_market_position(
    resume_text: str,
    jobs: list[dict[str, Any]],
    context_note: str,
    base_url: str,
    model: str,
) -> dict[str, Any]:
    if not resume_text.strip():
        return heuristic_market_report(resume_text, jobs, "Upload a readable resume before generating a market report.")

    client = OllamaClient(base_url)
    try:
        payload = client.generate_json(
            model=model,
            system=SYSTEM_PROMPT,
            prompt=build_market_prompt(resume_text, jobs, context_note),
            timeout=180,
            num_ctx=8192,
            num_predict=1400,
        )
        normalized = normalize_market_report(payload)
        normalized["market_json"] = json.dumps(payload)
        return normalized
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        return heuristic_market_report(resume_text, jobs, str(exc))
