from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    project_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(project_root))

    with TemporaryDirectory() as tmpdir:
        os.environ["JOBSEARCH_DB"] = os.path.join(tmpdir, "jobsearch.sqlite3")

        from fastapi.testclient import TestClient
        from bs4 import BeautifulSoup

        from jobsearch.main import _upsert_job, app
        from jobsearch.relevance import assess_job_relevance, estimate_resume_experience_years
        from jobsearch.scraper import _jobs_from_greenhouse, _jobs_from_lever, _jobs_from_links

        lever_jobs = _jobs_from_lever(
            BeautifulSoup(
                """
                <div class="posting">
                  <div class="posting-apply"><a href="https://jobs.lever.co/acme/1">Apply</a></div>
                  <a class="posting-title" href="https://jobs.lever.co/acme/1">
                    <h5 data-qa="posting-name">Backend Engineer</h5>
                    <span class="location">Lehi, UT, US</span>
                  </a>
                </div>
                """,
                "html.parser",
            ),
            "https://jobs.lever.co/acme",
            "Acme",
        )
        assert lever_jobs[0]["title"] == "Backend Engineer"
        assert lever_jobs[0]["location"] == "Lehi, UT, US"

        greenhouse_jobs = _jobs_from_greenhouse(
            BeautifulSoup(
                """
                <tr class="job-post">
                  <td><a href="/jobs/123">
                    <p class="body body--medium">Data Analyst</p>
                    <p class="body body__secondary body--metadata">Remote, US</p>
                  </a></td>
                </tr>
                """,
                "html.parser",
            ),
            "https://job-boards.greenhouse.io/acme",
            "Acme",
        )
        assert greenhouse_jobs[0]["title"] == "Data Analyst"
        assert greenhouse_jobs[0]["location"] == "Remote, US"

        generic_jobs = _jobs_from_links(
            BeautifulSoup(
                """
                <a href="/careers/uvu">Utah Valley University Careers</a>
                <a href="/search-jobs">All Jobs</a>
                <a href="/careers/uvu/applications/submitted">Applications</a>
                <a href="/careers/uvu/inbox">Inbox</a>
                <a href="/careers/uvu/profilesettings">Profile</a>
                <a href="/careers/uvu/applications/accountsettings">Account</a>
                <a href="/careers/uvu/privacypolicy">Privacy Policy</a>
                <a href="/careers/uvu/termsofuse">Terms Of Use</a>
                <a href="/careers/uvu/accessibilitystatement">Accessibility Statement</a>
                <a href="/careers/uvu/jobInterestCards/categories">Email Job Alerts</a>
                <a href="/careers/uvu/helpandsupport/applicationguide">Help & Support</a>
                <a href="/en/job/lehi/backend-engineer/123">Backend Engineer Engineering Lehi, UT</a>
                """,
                "html.parser",
            ),
            "https://careers.example.com",
            "Example",
        )
        assert len(generic_jobs) == 1
        assert generic_jobs[0]["title"].startswith("Backend Engineer")

        good_relevance = assess_job_relevance(
            "Python backend engineer with React, SQL, testing, and security experience.",
            {
                "title": "Software Engineer",
                "description": "Build Python APIs with React, SQL, testing, and security workflows.",
            },
        )
        assert good_relevance["relevance_score"] >= 45
        assert good_relevance["should_filter"] is False

        bad_relevance = assess_job_relevance(
            "Python backend engineer with React, SQL, testing, and security experience.",
            {
                "title": "Adjunct Faculty - English",
                "description": "Teach composition courses and advise students.",
            },
        )
        assert bad_relevance["relevance_score"] < 45
        assert bad_relevance["should_filter"] is True

        junior_resume = "Experience Software Developer Jan 2024 - Dec 2025 Built Python APIs with React and SQL."
        assert estimate_resume_experience_years(junior_resume) < 5
        senior_blocked = assess_job_relevance(
            junior_resume,
            {
                "title": "Senior Software Engineer",
                "description": "Build Python APIs with React, SQL, testing, and security workflows.",
            },
        )
        assert senior_blocked["should_filter"] is True
        assert "seniority-gated" in senior_blocked["relevance_reason"]

        experienced_resume = "Experience Software Engineer Jan 2017 - Dec 2023 Built Python APIs with React and SQL."
        assert estimate_resume_experience_years(experienced_resume) > 5
        senior_allowed = assess_job_relevance(
            experienced_resume,
            {
                "title": "Senior Software Engineer",
                "description": "Build Python APIs with React, SQL, testing, and security workflows.",
            },
        )
        assert senior_allowed["should_filter"] is False

        with TestClient(app) as client:
            settings = client.get("/api/settings")
            assert settings.status_code == 200

            client.put(
                "/api/settings",
                json={
                    "ollama_base_url": "http://127.0.0.1:9",
                    "ollama_model": "llama3.1",
                },
            )

            resume_text = "Python backend engineer with FastAPI, SQL, testing, and data analysis experience."
            resume_payload = {
                "filename": "resume.txt",
                "content_type": "text/plain",
                "content_base64": base64.b64encode(resume_text.encode("utf-8")).decode("ascii"),
            }
            resume = client.post("/api/resume", json=resume_payload)
            assert resume.status_code == 200
            assert resume.json()["text_length"] > 20

            source = client.post(
                "/api/sources",
                json={"name": "Example Careers", "url": "https://example.com/careers"},
            )
            assert source.status_code == 200

            job_id, created = _upsert_job(
                source.json(),
                {
                    "title": "Backend Engineer",
                    "company": "Example",
                    "location": "Remote",
                    "url": "https://example.com/jobs/backend-engineer",
                    "description": "Build Python APIs with FastAPI, SQL, testing, and data workflows.",
                },
            )
            assert created is True

            analysis = client.post(f"/api/jobs/{job_id}/analyze")
            assert analysis.status_code == 200
            analyzed_job = analysis.json()
            assert analyzed_job["analysis_status"] in {"heuristic", "analyzed"}
            assert isinstance(analyzed_job["resume_tips"], list)

            latest_market = client.get("/api/market-report/latest")
            assert latest_market.status_code == 200
            assert latest_market.json() is None

            market = client.post(
                "/api/market-report/generate",
                json={"context_note": "Target Utah software, data, and defense-adjacent roles."},
            )
            assert market.status_code == 200
            market_payload = market.json()
            assert market_payload["market_status"] in {"heuristic", "analyzed"}
            assert market_payload["current_market_identity"]
            assert isinstance(market_payload["experience_evidence"], list)
            assert market_payload["experience_evidence"]
            assert not market_payload["summary"].startswith("This is a heuristic market read")
            assert "Expecting ',' delimiter" not in market_payload["summary"]
            assert market_payload["commodity_strength"] in {"weak", "moderate", "strong"}
            assert isinstance(market_payload["best_fit_roles"], list)
            assert isinstance(market_payload["stretch_roles"], list)
            assert isinstance(market_payload["poor_fit_roles"], list)
            assert isinstance(market_payload["employer_view"], list)
            assert isinstance(market_payload["value_levers"], list)
            assert isinstance(market_payload["resume_narratives"], list)

            latest_market = client.get("/api/market-report/latest")
            assert latest_market.status_code == 200
            assert latest_market.json()["id"] == market_payload["id"]

            interview = client.post(
                f"/api/jobs/{job_id}/interviews/start",
                json={"question_count": 4},
            )
            assert interview.status_code == 200
            interview_payload = interview.json()
            assert interview_payload["question_count"] == 4

            answers = {
                str(question["id"]): (
                    "I would connect my Python API work, SQL experience, and testing habits to the "
                    "backend responsibilities. A strong example is building a service, validating it "
                    "with automated tests, and explaining the tradeoffs clearly."
                )
                for question in interview_payload["questions"]
            }
            saved = client.patch(
                f"/api/interviews/{interview_payload['id']}/answers",
                json={"answers": answers},
            )
            assert saved.status_code == 200
            assert saved.json()["answer_count"] == 4

            completed = client.post(
                f"/api/interviews/{interview_payload['id']}/complete",
                json={"answers": answers},
            )
            assert completed.status_code == 200
            completed_payload = completed.json()
            assert completed_payload["status"] == "completed"
            assert completed_payload["decision"] in {"move_forward", "hold", "reject"}
            assert isinstance(completed_payload["feedback"].get("answer_feedback"), list)

            jobs = client.get("/api/jobs")
            assert jobs.status_code == 200
            assert len(jobs.json()) == 1

            filtered_id, filtered_created = _upsert_job(
                source.json(),
                {
                    "title": "Adjunct Faculty - English",
                    "company": "Example",
                    "location": "Orem",
                    "url": "https://example.com/jobs/adjunct-faculty",
                    "description": "Teach first-year composition courses and advise students.",
                },
            )
            assert filtered_created is True
            filtered_job = client.get(f"/api/jobs/{filtered_id}")
            assert filtered_job.status_code == 200
            assert filtered_job.json()["status"] == "filtered"
            assert filtered_job.json()["relevance_score"] < 45

            active_jobs = client.get("/api/jobs?status=all")
            assert active_jobs.status_code == 200
            assert len(active_jobs.json()) == 1

            filtered_jobs = client.get("/api/jobs?status=filtered")
            assert filtered_jobs.status_code == 200
            assert len(filtered_jobs.json()) == 1

            refiltered = client.post("/api/jobs/refilter/run")
            assert refiltered.status_code == 200
            assert refiltered.json()["reviewed"] >= 1

            archived_id, archived_created = _upsert_job(
                source.json(),
                {
                    "title": "Archived Role",
                    "company": "Example",
                    "location": "Remote",
                    "url": "https://example.com/jobs/archived-role",
                    "description": "A role that should leave the active opportunity queue.",
                },
            )
            assert archived_created is True

            archived = client.patch(f"/api/jobs/{archived_id}/status", json={"status": "archived"})
            assert archived.status_code == 200
            assert archived.json()["status"] == "archived"

            active_jobs = client.get("/api/jobs?status=all")
            assert active_jobs.status_code == 200
            assert len(active_jobs.json()) == 1

            archived_jobs = client.get("/api/jobs?status=archived")
            assert archived_jobs.status_code == 200
            assert len(archived_jobs.json()) == 1

            skipped = client.post("/api/jobs/analyze-new?limit=5")
            assert skipped.status_code == 200
            assert all(job["id"] != archived_id for job in skipped.json()["jobs"])

            metrics = client.get("/api/metrics")
            assert metrics.status_code == 200
            assert metrics.json()["total_jobs"] == 1

    print("smoke ok")


if __name__ == "__main__":
    main()
