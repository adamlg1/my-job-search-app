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

        from jobsearch.main import _upsert_job, app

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

    print("smoke ok")


if __name__ == "__main__":
    main()
