# Local Job Search Command Center

A local-first web dashboard for scraping job postings, comparing them against your resume, and using a local Ollama model to explain which roles are worth your time.

## What it does

- Stores your uploaded resume in a local SQLite database.
- Scrapes configured job-source URLs with `requests` and `BeautifulSoup`.
- Reads structured `JobPosting` JSON-LD when a career page provides it, with a link-based fallback for simpler pages.
- Applies a fast local focus filter so non-adjacent roles stay out of the active queue and land in a separate Filtered view.
- Uses your local Ollama instance for fit score, callback likelihood, resume tailoring tips, missing keywords, and an application positioning angle.
- Generates role-specific mock interview questions from a posting and your resume.
- Scores completed mock interviews with hiring-manager-style feedback, answer coaching, improvement drills, and a move-forward decision.
- Keeps you as the human in the loop. It helps you decide and tailor; it does not apply for you.
- Includes an internal daily scheduler for local recurring scraping.

## Run it locally

1. Start Ollama and pull a model:

   ```powershell
   ollama serve
   ollama pull llama3.1
   ```

2. Install Python dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

3. Start the dashboard:

   ```powershell
   python -m uvicorn jobsearch.main:app --host 127.0.0.1 --port 8000 --reload
   ```

4. Open `http://127.0.0.1:8000`.

## Notes

- The default Ollama URL is `http://localhost:11434`; you can change it in the dashboard.
- The default model is `llama3.1`; switch it to any model you have pulled locally.
- If Ollama is offline, the app saves jobs and uses a lightweight heuristic analysis so the UI remains useful.
- Mock interviews also fall back to local heuristic questions and feedback when Ollama is offline, but the best coaching comes from a running local model.
- PDF resume text extraction is optional. Install `pypdf` if you want stronger PDF support:

  ```powershell
  pip install pypdf
  ```

- Scraping should respect each site's rules. Company career pages and ATS pages with public job listings are usually the best first sources.
