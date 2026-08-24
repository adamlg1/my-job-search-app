from __future__ import annotations

import json
import re
from typing import Any

from jobsearch.analysis import _clamp_score, _listify, _truncate, _words
from jobsearch.ollama_client import OllamaClient, OllamaError


INTERVIEW_SYSTEM_PROMPT = """
You are an experienced hiring manager running a realistic but fair mock interview.
Use the job posting and resume. Do not invent candidate experience.
Return strict JSON only. Do not include markdown.
"""


FEEDBACK_SYSTEM_PROMPT = """
You are an experienced hiring manager evaluating a completed mock interview.
Be candid and constructive. Decide whether this candidate would move forward based only on
the resume, job posting, questions, and candidate answers. Return strict JSON only.
"""


def _job_text(job: dict[str, Any]) -> str:
    return "\n".join(
        part
        for part in [
            f"Title: {job.get('title') or ''}",
            f"Company: {job.get('company') or ''}",
            f"Location: {job.get('location') or ''}",
            f"Description: {job.get('description') or ''}",
        ]
        if part.strip()
    )


def _default_questions(job: dict[str, Any], question_count: int, reason: str | None = None) -> dict[str, Any]:
    title = job.get("title") or "this role"
    questions = [
        {
            "id": 1,
            "category": "role fit",
            "question": f"Walk me through why your background is a strong fit for {title}.",
            "what_to_listen_for": [
                "Clear connection between past work and the job's core responsibilities.",
                "Specific evidence rather than general enthusiasm.",
            ],
        },
        {
            "id": 2,
            "category": "technical depth",
            "question": "Tell me about a project where you solved a difficult technical problem end to end.",
            "what_to_listen_for": [
                "Problem framing, tradeoffs, implementation detail, and measurable result.",
                "Ownership without overstating the candidate's role.",
            ],
        },
        {
            "id": 3,
            "category": "execution",
            "question": "Describe a time you had to learn a new tool, codebase, or domain quickly.",
            "what_to_listen_for": [
                "Learning strategy and how quickly the candidate became productive.",
                "Signals of curiosity, persistence, and judgment.",
            ],
        },
        {
            "id": 4,
            "category": "collaboration",
            "question": "Give an example of a disagreement or ambiguous requirement you had to work through.",
            "what_to_listen_for": [
                "Communication, listening, and decision-making under uncertainty.",
                "Ability to keep work moving without creating drama.",
            ],
        },
        {
            "id": 5,
            "category": "impact",
            "question": "Which accomplishment on your resume best predicts success in this job, and why?",
            "what_to_listen_for": [
                "Relevant accomplishment with credible scope and impact.",
                "Candidate can translate experience into employer value.",
            ],
        },
        {
            "id": 6,
            "category": "risk",
            "question": "What part of this role would be the biggest stretch for you, and how would you close that gap?",
            "what_to_listen_for": [
                "Self-awareness without self-sabotage.",
                "Practical plan to close skill or domain gaps.",
            ],
        },
        {
            "id": 7,
            "category": "scenario",
            "question": "Imagine you joined and inherited a messy, under-documented system. What would you do in your first two weeks?",
            "what_to_listen_for": [
                "Structured diagnosis, stakeholder alignment, and incremental improvement.",
                "Pragmatism over sweeping rewrites.",
            ],
        },
        {
            "id": 8,
            "category": "closing",
            "question": "What should I remember about you when comparing you with other candidates?",
            "what_to_listen_for": [
                "Concise positioning and memorable evidence.",
                "Confidence grounded in facts.",
            ],
        },
    ][:question_count]
    brief = "Offline question set generated locally."
    if reason:
        brief += f" Ollama note: {reason}"
    return {
        "interviewer_brief": brief,
        "questions": questions,
        "generation_status": "heuristic",
        "generation_error": reason,
    }


def _normalize_question_payload(payload: dict[str, Any], question_count: int) -> dict[str, Any]:
    raw_questions = payload.get("questions")
    if not isinstance(raw_questions, list):
        raw_questions = []

    questions: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_questions[:question_count], start=1):
        if not isinstance(raw, dict):
            continue
        question = str(raw.get("question") or "").strip()
        if not question:
            continue
        questions.append(
            {
                "id": int(raw.get("id") or index),
                "category": str(raw.get("category") or "role fit").strip(),
                "question": question,
                "what_to_listen_for": _listify(raw.get("what_to_listen_for"))[:4],
            }
        )

    if not questions:
        raise ValueError("No interview questions returned.")

    for index, question in enumerate(questions, start=1):
        question["id"] = index

    return {
        "interviewer_brief": str(payload.get("interviewer_brief") or "").strip(),
        "questions": questions,
        "generation_status": "generated",
        "generation_error": None,
    }


def build_question_prompt(resume_text: str, job: dict[str, Any], question_count: int) -> str:
    return f"""
Candidate resume:
{_truncate(resume_text, 6000)}

Job posting:
{_truncate(_job_text(job), 6000)}

Create {question_count} interview questions for this specific role.
Mix behavioral, technical, scenario, role-fit, risk, and closing questions.
Questions should help reveal whether the candidate can actually do this job.

Return this JSON shape:
{{
  "interviewer_brief": "short private summary of what the interviewer should probe",
  "questions": [
    {{
      "id": 1,
      "category": "technical | behavioral | scenario | role fit | risk | closing",
      "question": "one interview question",
      "what_to_listen_for": ["signal one", "signal two"]
    }}
  ]
}}
"""


def generate_interview(
    resume_text: str,
    job: dict[str, Any],
    base_url: str,
    model: str,
    question_count: int = 6,
) -> dict[str, Any]:
    question_count = max(3, min(question_count, 10))
    if not resume_text.strip():
        return _default_questions(job, question_count, "Upload a readable resume for more tailored questions.")

    client = OllamaClient(base_url)
    try:
        payload = client.generate_json(
            model=model,
            system=INTERVIEW_SYSTEM_PROMPT,
            prompt=build_question_prompt(resume_text, job, question_count),
        )
        return _normalize_question_payload(payload, question_count)
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        return _default_questions(job, question_count, str(exc))


def _answer_word_count(answers: dict[str, str]) -> int:
    return sum(len(re.findall(r"\w+", answer)) for answer in answers.values())


def _fallback_feedback(
    resume_text: str,
    job: dict[str, Any],
    questions: list[dict[str, Any]],
    answers: dict[str, str],
    reason: str | None = None,
) -> dict[str, Any]:
    answer_blob = " ".join(answers.values())
    job_words = {word for word in _words(_job_text(job)) if len(word) > 3}
    answer_words = _words(answer_blob)
    resume_words = _words(resume_text)
    overlap = len((answer_words | resume_words) & job_words) / max(len(job_words), 1)
    coverage = len([answer for answer in answers.values() if len(answer.strip()) >= 80]) / max(len(questions), 1)
    score = _clamp_score(35 + overlap * 65 + coverage * 25, 58)
    decision = "move_forward" if score >= 76 else "hold" if score >= 58 else "reject"

    answer_feedback: list[dict[str, Any]] = []
    for question in questions:
        key = str(question.get("id"))
        answer = answers.get(key, "")
        word_count = len(re.findall(r"\w+", answer))
        answer_feedback.append(
            {
                "question_id": question.get("id"),
                "score": _clamp_score(35 + min(word_count, 180) / 180 * 55, 50),
                "what_worked": "You gave a substantive answer." if word_count >= 80 else "You started answering the question.",
                "improve": "Add a concrete situation, your action, the tradeoff, and the result." if word_count < 120 else "Tighten the answer around measurable impact and role-specific keywords.",
                "sample_better_answer": "Use a concise STAR structure: situation, task, action, result, then connect the result to this role.",
            }
        )

    note = "Generated with local heuristics because Ollama was unavailable."
    if reason:
        note += f" Ollama note: {reason}"

    return {
        "decision": decision,
        "overall_score": score,
        "summary": (
            "The interview shows some relevant signal, but the strongest answers should be more specific, "
            "more quantified, and more explicitly tied to the job description."
        ),
        "strengths": [
            "You have resume and answer language that overlaps with the role.",
            "You completed enough of the interview to identify concrete practice areas.",
        ],
        "concerns": [
            "Several answers may need sharper evidence, numbers, and tradeoff detail.",
            "Role-specific keywords should be connected to actual projects or outcomes.",
        ],
        "answer_feedback": answer_feedback,
        "improvement_plan": [
            "Rewrite weak answers using STAR, then cut each to a crisp 60-90 second version.",
            "Prepare one proof story for each major responsibility in the posting.",
            "End answers by explicitly tying the example back to what the hiring manager needs.",
        ],
        "follow_up_drills": [
            "Practice a 90-second fit pitch for this exact role.",
            "Prepare a stretch-area answer that is honest and paired with a learning plan.",
        ],
        "hiring_manager_notes": note,
        "feedback_status": "heuristic",
        "feedback_error": reason,
    }


def _normalize_feedback_payload(payload: dict[str, Any]) -> dict[str, Any]:
    decision = str(payload.get("decision") or "").lower().strip().replace(" ", "_")
    if decision not in {"move_forward", "hold", "reject"}:
        decision = "hold"

    raw_answer_feedback = payload.get("answer_feedback")
    answer_feedback: list[dict[str, Any]] = []
    if isinstance(raw_answer_feedback, list):
        for item in raw_answer_feedback[:12]:
            if not isinstance(item, dict):
                continue
            answer_feedback.append(
                {
                    "question_id": item.get("question_id"),
                    "score": _clamp_score(item.get("score"), 60),
                    "what_worked": str(item.get("what_worked") or "").strip(),
                    "improve": str(item.get("improve") or "").strip(),
                    "sample_better_answer": str(item.get("sample_better_answer") or "").strip(),
                }
            )

    return {
        "decision": decision,
        "overall_score": _clamp_score(payload.get("overall_score"), 60),
        "summary": str(payload.get("summary") or "").strip(),
        "strengths": _listify(payload.get("strengths"))[:8],
        "concerns": _listify(payload.get("concerns"))[:8],
        "answer_feedback": answer_feedback,
        "improvement_plan": _listify(payload.get("improvement_plan"))[:8],
        "follow_up_drills": _listify(payload.get("follow_up_drills"))[:8],
        "hiring_manager_notes": str(payload.get("hiring_manager_notes") or "").strip(),
        "feedback_status": "completed",
        "feedback_error": None,
    }


def build_feedback_prompt(
    resume_text: str,
    job: dict[str, Any],
    questions: list[dict[str, Any]],
    answers: dict[str, str],
) -> str:
    transcript = []
    for question in questions:
        question_id = str(question.get("id"))
        transcript.append(
            {
                "question_id": question.get("id"),
                "category": question.get("category"),
                "question": question.get("question"),
                "answer": answers.get(question_id, ""),
            }
        )

    return f"""
Candidate resume:
{_truncate(resume_text, 5500)}

Job posting:
{_truncate(_job_text(job), 5500)}

Completed interview transcript:
{json.dumps(transcript, indent=2)}

Evaluate this candidate as a hiring manager for this specific role.
Be specific about weak answers, missing evidence, vague claims, and stronger answer angles.
Do not be falsely encouraging. Make a move-forward decision.

Return this JSON shape:
{{
  "decision": "move_forward" | "hold" | "reject",
  "overall_score": 0-100,
  "summary": "overall hiring-manager assessment",
  "strengths": ["specific interview strength"],
  "concerns": ["specific flaw or risk"],
  "answer_feedback": [
    {{
      "question_id": 1,
      "score": 0-100,
      "what_worked": "what was effective",
      "improve": "what was flawed and how to improve",
      "sample_better_answer": "concise answer structure or example angle, without inventing facts"
    }}
  ],
  "improvement_plan": ["practice step"],
  "follow_up_drills": ["targeted drill"],
  "hiring_manager_notes": "would you move forward and why"
}}
"""


def evaluate_interview(
    resume_text: str,
    job: dict[str, Any],
    questions: list[dict[str, Any]],
    answers: dict[str, str],
    base_url: str,
    model: str,
) -> dict[str, Any]:
    cleaned_answers = {str(key): str(value).strip() for key, value in answers.items() if str(value).strip()}
    if not cleaned_answers or _answer_word_count(cleaned_answers) < 20:
        return _fallback_feedback(
            resume_text,
            job,
            questions,
            cleaned_answers,
            "Add fuller answers before expecting a realistic hiring-manager decision.",
        )

    client = OllamaClient(base_url)
    try:
        payload = client.generate_json(
            model=model,
            system=FEEDBACK_SYSTEM_PROMPT,
            prompt=build_feedback_prompt(resume_text, job, questions, cleaned_answers),
        )
        normalized = _normalize_feedback_payload(payload)
        normalized["feedback_json"] = json.dumps(payload)
        return normalized
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        fallback = _fallback_feedback(resume_text, job, questions, cleaned_answers, str(exc))
        fallback["feedback_json"] = json.dumps(
            {key: value for key, value in fallback.items() if key != "feedback_json"}
        )
        return fallback
