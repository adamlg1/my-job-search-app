const state = {
  settings: null,
  resume: null,
  sources: [],
  jobs: [],
  metrics: null,
  ollama: null,
  marketReport: null,
  selectedJobId: null,
  statusFilter: "all",
  interviewsByJob: {},
  interviewLoadingJobId: null,
};

const $ = (selector) => document.querySelector(selector);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  if (!response.ok) {
    let message = response.statusText;
    try {
      const payload = await response.json();
      message = payload.detail || message;
    } catch {
      // Keep the status text.
    }
    throw new Error(message);
  }
  if (response.status === 204) {
    return null;
  }
  return response.json();
}

function showToast(message, duration = 3200) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => toast.classList.remove("visible"), duration);
}

function setBusy(button, busy, label) {
  if (!button) return;
  button.disabled = busy;
  if (busy && label) {
    button.dataset.idleHtml = button.innerHTML;
    button.textContent = label;
  }
  if (!busy && button.dataset.idleHtml) {
    button.innerHTML = button.dataset.idleHtml;
    delete button.dataset.idleHtml;
  }
}

function scoreText(value) {
  if (value === null || value === undefined) return "--";
  return `${value}%`;
}

function compactDate(value) {
  if (!value) return "Never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  const chunks = [];
  for (let index = 0; index < bytes.length; index += chunkSize) {
    const chunk = bytes.subarray(index, index + chunkSize);
    chunks.push(String.fromCharCode.apply(null, chunk));
  }
  return btoa(chunks.join(""));
}

async function refreshAll() {
  const [settings, resume, sources, metrics, ollama, marketReport] = await Promise.all([
    api("/api/settings"),
    api("/api/resume/latest"),
    api("/api/sources"),
    api("/api/metrics"),
    api("/api/ollama"),
    api("/api/market-report/latest"),
  ]);
  state.settings = settings;
  state.resume = resume;
  state.sources = sources;
  state.metrics = metrics;
  state.ollama = ollama;
  state.marketReport = marketReport;
  await refreshJobs();
  renderAll();
  await loadSelectedInterview();
}

async function refreshJobs() {
  const status = encodeURIComponent(state.statusFilter);
  state.jobs = await api(`/api/jobs?status=${status}&limit=200`);
  if (!state.selectedJobId && state.jobs.length) {
    state.selectedJobId = state.jobs[0].id;
  }
  if (state.selectedJobId && !state.jobs.some((job) => job.id === state.selectedJobId)) {
    state.selectedJobId = state.jobs[0]?.id || null;
  }
}

function renderAll() {
  renderMetrics();
  renderResume();
  renderSources();
  renderSettings();
  renderOllama();
  renderMarketReport();
  renderJobs();
  renderJobDetail();
}

function renderMetrics() {
  const metrics = state.metrics || {};
  $("#metricTotal").textContent = metrics.total_jobs || 0;
  $("#metricHigh").textContent = metrics.high_priority || 0;
  $("#metricAverage").textContent = `${metrics.average_fit || 0}%`;
  $("#metricApplied").textContent = metrics.applied || 0;
}

function renderResume() {
  const container = $("#resumeState");
  if (!state.resume) {
    container.className = "resume-state empty-state";
    container.textContent = "No resume loaded.";
    return;
  }

  const warnings = state.resume.warnings || [];
  container.className = "resume-state";
  container.innerHTML = `
    <div>
      <div class="resume-name">${escapeHtml(state.resume.filename)}</div>
      <div class="small-muted">${state.resume.text_length || 0} characters extracted - ${compactDate(state.resume.uploaded_at)}</div>
    </div>
    ${
      warnings.length
        ? `<ul class="warning-list">${warnings.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`
        : `<div class="tag-row"><span class="tag high">Ready for analysis</span></div>`
    }
  `;
}

function renderSources() {
  const container = $("#sourceList");
  if (!state.sources.length) {
    container.innerHTML = `<div class="empty-state">No sources yet.</div>`;
    return;
  }

  container.innerHTML = state.sources
    .map(
      (source) => `
        <div class="source-row" data-source-id="${source.id}">
          <div>
            <strong>${escapeHtml(source.name)}</strong>
            <span title="${escapeHtml(source.url)}">${escapeHtml(source.url)}</span>
            <span>${source.enabled ? "Enabled" : "Paused"} - Last scrape: ${compactDate(source.last_scraped_at)}</span>
          </div>
          <div class="source-actions">
            <button class="icon-button toggle-source" type="button" title="${source.enabled ? "Pause source" : "Enable source"}">${source.enabled ? "P" : "E"}</button>
            <button class="icon-button delete-source" type="button" title="Delete source">X</button>
          </div>
        </div>
      `,
    )
    .join("");
}

function renderSettings() {
  if (!state.settings) return;
  $("#ollamaBaseUrl").value = state.settings.ollama_base_url || "http://localhost:11434";
  $("#ollamaModel").value = state.settings.ollama_model || "llama3.1";
  $("#scheduleEnabled").checked = Boolean(state.settings.schedule_enabled);
  $("#autoAnalyze").checked = Boolean(state.settings.auto_analyze);
  const hour = String(state.settings.schedule_hour ?? 8).padStart(2, "0");
  const minute = String(state.settings.schedule_minute ?? 0).padStart(2, "0");
  $("#scheduleTime").value = `${hour}:${minute}`;
}

function renderOllama() {
  const dot = $("#ollamaDot");
  const stateText = $("#ollamaState");
  const meta = $("#ollamaMeta");
  if (!state.ollama) return;

  dot.className = `status-dot ${state.ollama.ok ? "" : "error"}`;
  stateText.textContent = state.ollama.ok ? "Ollama online" : "Ollama offline";
  const modelNames = (state.ollama.models || []).map((model) => model.name).filter(Boolean);
  meta.textContent = state.ollama.ok
    ? `Using ${state.ollama.configured_model}. ${modelNames.length} local model${modelNames.length === 1 ? "" : "s"} found.`
    : `${state.ollama.base_url}. ${state.ollama.error || "No response."}`;
}

function jobTags(job) {
  const priority = job.priority || "pending";
  const status = job.status || "new";
  const analysis = job.analysis_status || "pending";
  const relevanceLabel = job.relevance_label || "unscored";
  const relevanceClass =
    relevanceLabel === "strong" ? "high" : relevanceLabel === "adjacent" ? "medium" : relevanceLabel === "unscored" ? "" : "low";
  const relevanceScore = job.relevance_score === null || job.relevance_score === undefined ? "--" : job.relevance_score;
  return `
    <span class="tag ${priority}">${escapeHtml(priority)}</span>
    <span class="tag">${escapeHtml(status)}</span>
    <span class="tag">${escapeHtml(analysis)}</span>
    <span class="tag ${relevanceClass}">focus ${escapeHtml(relevanceScore)}</span>
  `;
}

function renderJobs() {
  const container = $("#jobList");
  document.querySelectorAll(".filter-tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.status === state.statusFilter);
  });

  if (!state.jobs.length) {
    container.innerHTML = `<div class="detail-empty">No jobs in this view.</div>`;
    return;
  }

  container.innerHTML = state.jobs
    .map((job) => {
      const selected = job.id === state.selectedJobId ? "selected" : "";
      const fit = job.fit_score ?? 0;
      const isHidden = job.status === "archived" || job.status === "filtered";
      const nextStatus = isHidden ? "new" : "archived";
      const actionLabel = isHidden ? "Restore" : "Dismiss";
      return `
        <article class="job-card ${selected}" data-job-id="${job.id}">
          <button class="job-card-main" type="button" data-select-job>
            <div class="job-card-top">
              <div>
                <h3 class="job-title">${escapeHtml(job.title)}</h3>
                <p class="job-meta">${escapeHtml(job.company || "Unknown company")} ${job.location ? `- ${escapeHtml(job.location)}` : ""}</p>
              </div>
              <div class="score" style="--score: ${fit}">${job.fit_score === null || job.fit_score === undefined ? "--" : fit}</div>
            </div>
          </button>
          <div class="job-card-footer">
            <div class="tag-row">${jobTags(job)}</div>
            <button class="secondary-button compact queue-action ${isHidden ? "restore-action" : "dismiss-action"}" type="button" data-job-status-action="${nextStatus}">
              ${actionLabel}
            </button>
          </div>
        </article>
      `;
    })
    .join("");
}

function selectedJob() {
  return state.jobs.find((job) => job.id === state.selectedJobId) || null;
}

async function updateJobStatus(jobId, nextStatus) {
  const previousSelectedId = state.selectedJobId;
  const updated = await api(`/api/jobs/${jobId}/status`, {
    method: "PATCH",
    body: JSON.stringify({ status: nextStatus }),
  });
  state.metrics = await api("/api/metrics");
  await refreshJobs();
  renderMetrics();
  renderJobs();
  renderJobDetail();
  if (state.selectedJobId && state.selectedJobId !== previousSelectedId) {
    await loadSelectedInterview();
  }
  return updated;
}

function renderList(items, emptyText) {
  if (!items || !items.length) {
    return `<p class="small-muted">${escapeHtml(emptyText)}</p>`;
  }
  return `<ul>${items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`;
}

function renderValueLevers(levers) {
  if (!levers || !levers.length) {
    return `<p class="small-muted">No value levers generated yet.</p>`;
  }
  return `
    <div class="market-card-grid">
      ${levers
        .map(
          (lever) => `
            <article class="market-card">
              <div class="section-title-row">
                <h3>${escapeHtml(lever.move || "Value move")}</h3>
                <span class="tag medium">${escapeHtml(lever.time_horizon || "medium")}</span>
              </div>
              <p>${escapeHtml(lever.why_it_raises_value || "")}</p>
              <div class="listen-for">
                <span>${escapeHtml(lever.evidence_to_add || "Add truthful evidence that proves this move.")}</span>
              </div>
            </article>
          `,
        )
        .join("")}
    </div>
  `;
}

function renderNarratives(narratives) {
  if (!narratives || !narratives.length) {
    return `<p class="small-muted">No resume narratives generated yet.</p>`;
  }
  return `
    <div class="narrative-grid">
      ${narratives
        .map(
          (narrative) => `
            <article class="narrative-card">
              <div>
                <h3>${escapeHtml(narrative.name || "Resume narrative")}</h3>
                <div class="tag-row">
                  ${(narrative.target_roles || []).map((role) => `<span class="tag">${escapeHtml(role)}</span>`).join("")}
                </div>
              </div>
              <p>${escapeHtml(narrative.story || "")}</p>
              <div class="analysis-section">
                <h3>Resume changes</h3>
                ${renderList(narrative.resume_changes, "No changes listed.")}
              </div>
              <div class="analysis-section">
                <h3>Risk</h3>
                <p>${escapeHtml(narrative.risk || "No risk noted.")}</p>
              </div>
            </article>
          `,
        )
        .join("")}
    </div>
  `;
}

function renderRoleLanes(items, emptyText, kind) {
  if (!items || !items.length) {
    return `<p class="small-muted">${escapeHtml(emptyText)}</p>`;
  }
  return `
    <div class="lane-list">
      ${items
        .map((item) => {
          const title = item.role_family || "Role lane";
          const body = item.why_fit || item.why_stretch || item.why_not_fit || "";
          const support = item.evidence || item.gap_to_close || "";
          return `
            <article class="lane-card ${kind}">
              <h3>${escapeHtml(title)}</h3>
              <p>${escapeHtml(body)}</p>
              ${
                support
                  ? `<div class="listen-for"><span>${escapeHtml(support)}</span></div>`
                  : ""
              }
              ${
                item.confidence
                  ? `<span class="tag ${item.confidence === "high" ? "high" : "medium"}">${escapeHtml(item.confidence)} confidence</span>`
                  : ""
              }
            </article>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderExperienceEvidence(items) {
  if (!items || !items.length) {
    return `<p class="small-muted">Generate a new report to pull specific resume evidence into the market read.</p>`;
  }
  return `
    <div class="experience-evidence-grid">
      ${items
        .map(
          (item) => `
            <article class="evidence-card">
              <p>${escapeHtml(item.experience || "")}</p>
              <div class="listen-for">
                <span>${escapeHtml(item.market_signal || "No market signal returned.")}</span>
                <span>${escapeHtml(item.supports || "No role support returned.")}</span>
              </div>
            </article>
          `,
        )
        .join("")}
    </div>
  `;
}

function renderMarketReport() {
  const container = $("#marketReportState");
  if (!container) return;
  const report = state.marketReport;
  if (!report) {
    container.innerHTML = `<div class="detail-empty compact-empty">No market report yet.</div>`;
    return;
  }

  const status = report.market_status || "analyzed";
  const commodityStrength = ["weak", "moderate", "strong"].includes(report.commodity_strength)
    ? report.commodity_strength
    : "moderate";
  container.innerHTML = `
    <div class="market-report-header">
      <div>
        <div class="tag-row">
          <span class="tag ${status === "heuristic" ? "medium" : "high"}">${escapeHtml(status)}</span>
          <span class="tag">${escapeHtml(compactDate(report.created_at))}</span>
        </div>
        <h3>Market read</h3>
        <p>${escapeHtml(report.summary || "No summary returned.")}</p>
      </div>
    </div>

    <div class="market-baseline-grid">
      <article class="market-card baseline-card">
        <span>Current market identity</span>
        <p>${escapeHtml(report.current_market_identity || "Generate a new report to get an explicit current-position read.")}</p>
      </article>
      <article class="market-card baseline-card commodity-${commodityStrength}">
        <span>Commodity strength</span>
        <strong>${escapeHtml(commodityStrength)}</strong>
        <p>${escapeHtml(report.commodity_read || "Generate a new report to get a commodity-strength read.")}</p>
      </article>
    </div>

    <div class="analysis-section">
      <h3>Specific resume evidence</h3>
      ${renderExperienceEvidence(report.experience_evidence)}
    </div>

    <div class="role-lane-grid">
      <section class="analysis-section">
        <h3>Best fit now</h3>
        ${renderRoleLanes(report.best_fit_roles, "No best-fit lanes returned.", "best")}
      </section>
      <section class="analysis-section">
        <h3>Stretch fits</h3>
        ${renderRoleLanes(report.stretch_roles, "No stretch lanes returned.", "stretch")}
      </section>
      <section class="analysis-section">
        <h3>Not a fit yet</h3>
        ${renderRoleLanes(report.poor_fit_roles, "No poor-fit lanes returned.", "poor")}
      </section>
    </div>

    <div class="market-two-column">
      <div class="analysis-section">
        <h3>Employer view</h3>
        ${renderList(report.employer_view, "No employer perceptions listed.")}
      </div>
      <div class="analysis-section">
        <h3>Commodity position</h3>
        <p>${escapeHtml(report.market_commodity_position || "No commodity read returned.")}</p>
      </div>
    </div>

    <div class="analysis-section">
      <h3>Commoditized signals</h3>
      ${renderList(report.commoditized_signals, "No commoditized signals listed.")}
    </div>

    <div class="analysis-section">
      <h3>Where value increases</h3>
      ${renderValueLevers(report.value_levers)}
    </div>

    <div class="analysis-section">
      <h3>Possible resume narratives</h3>
      ${renderNarratives(report.resume_narratives)}
    </div>

    <div class="analysis-section">
      <h3>Best next move</h3>
      <p>${escapeHtml(report.best_next_move || "No next move returned.")}</p>
    </div>
  `;
}

function renderJobDetail() {
  const container = $("#jobDetail");
  const job = selectedJob();
  if (!job) {
    container.innerHTML = `<div class="detail-empty">Select a role to review.</div>`;
    return;
  }

  const statusOptions = ["new", "reviewing", "tailor", "applied", "interviewing", "rejected", "filtered"];
  const isHidden = job.status === "archived" || job.status === "filtered";
  const archiveNextStatus = isHidden ? "new" : "archived";
  const archiveLabel = isHidden ? "Restore to queue" : "Dismiss";
  const relevanceScore = job.relevance_score === null || job.relevance_score === undefined ? "--" : `${job.relevance_score}%`;
  container.innerHTML = `
    <div class="detail-header">
      <div class="tag-row">${jobTags(job)}</div>
      <div>
        <h2>${escapeHtml(job.title)}</h2>
        <p class="job-meta">${escapeHtml(job.company || "Unknown company")} ${job.location ? `- ${escapeHtml(job.location)}` : ""}</p>
      </div>
      <div class="detail-actions">
        <button class="primary-button analyze-job" type="button">
          <span aria-hidden="true">A</span>
          Analyze
        </button>
        <a class="secondary-button" href="${escapeHtml(job.url)}" target="_blank" rel="noreferrer">
          <span aria-hidden="true">O</span>
          Open posting
        </a>
        <button class="secondary-button ${isHidden ? "" : "danger-button"}" type="button" data-job-status-action="${archiveNextStatus}">
          <span aria-hidden="true">${isHidden ? "R" : "X"}</span>
          ${archiveLabel}
        </button>
      </div>
    </div>

    <div class="insight-grid">
      <div class="insight">
        <span>Fit score</span>
        <strong>${scoreText(job.fit_score)}</strong>
      </div>
      <div class="insight">
        <span>Callback likelihood</span>
        <strong>${scoreText(job.callback_likelihood)}</strong>
      </div>
      <div class="insight">
        <span>Role relevance</span>
        <strong>${escapeHtml(relevanceScore)}</strong>
      </div>
    </div>

    <div class="analysis-section">
      <h3>Why apply</h3>
      <p>${escapeHtml(job.why_apply || "Run analysis to generate a role-specific recommendation.")}</p>
    </div>

    <div class="analysis-section">
      <h3>Resume moves</h3>
      ${renderList(job.resume_tips, "No tailoring suggestions yet.")}
    </div>

    <div class="analysis-section">
      <h3>Missing keywords</h3>
      <div class="tag-row">
        ${
          (job.missing_keywords || []).length
            ? job.missing_keywords.map((keyword) => `<span class="tag medium">${escapeHtml(keyword)}</span>`).join("")
            : `<span class="small-muted">No missing keywords identified yet.</span>`
        }
      </div>
    </div>

    <div class="analysis-section">
      <h3>Positioning</h3>
      <p>${escapeHtml(job.positioning || "No positioning angle yet.")}</p>
    </div>

    <div class="analysis-section">
      <h3>Focus filter</h3>
      <p>${escapeHtml(job.relevance_reason || "This role has not been scored by the focus filter yet.")}</p>
    </div>

    ${renderInterviewSection(job)}

    <div class="status-actions" data-job-id="${job.id}">
      ${statusOptions
        .map(
          (status) =>
            `<button class="status-button ${status === job.status ? "active" : ""}" type="button" data-next-status="${status}">${status}</button>`,
        )
        .join("")}
    </div>
  `;
}

async function loadSelectedInterview(showFailure = false) {
  const job = selectedJob();
  if (!job) return;
  state.interviewLoadingJobId = job.id;
  renderJobDetail();
  try {
    state.interviewsByJob[job.id] = await api(`/api/jobs/${job.id}/interviews/latest`);
  } catch (error) {
    if (showFailure) showToast(`Interview could not load: ${error.message}`);
    state.interviewsByJob[job.id] = null;
  } finally {
    if (state.selectedJobId === job.id) {
      state.interviewLoadingJobId = null;
      renderJobDetail();
    }
  }
}

function decisionLabel(decision) {
  const labels = {
    move_forward: "Move forward",
    hold: "Maybe / hold",
    reject: "Do not move forward",
  };
  return labels[decision] || "No decision";
}

function renderInterviewSection(job) {
  const interview = state.interviewsByJob[job.id];
  const isLoading = state.interviewLoadingJobId === job.id;
  if (isLoading && interview === undefined) {
    return `
      <div class="interview-panel">
        <div class="section-title-row">
          <h3>Mock interview</h3>
          <span class="tag">Loading</span>
        </div>
        <p class="small-muted">Loading interview practice for this role.</p>
      </div>
    `;
  }

  if (!interview) {
    return `
      <div class="interview-panel">
        <div class="section-title-row">
          <h3>Mock interview</h3>
          <span class="tag">Role-specific</span>
        </div>
        <p class="small-muted">Practice against questions generated from this job description and your resume, then get hiring-manager feedback after you finish.</p>
        <button class="primary-button start-interview" type="button">
          <span aria-hidden="true">I</span>
          Start mock interview
        </button>
      </div>
    `;
  }

  if (interview.status === "completed") {
    const feedback = interview.feedback || {};
    return `
      <div class="interview-panel completed">
        <div class="section-title-row">
          <h3>Mock interview</h3>
          <span class="decision-badge ${escapeHtml(interview.decision || "hold")}">${escapeHtml(decisionLabel(interview.decision))}</span>
        </div>
        <div class="insight-grid">
          <div class="insight">
            <span>Interview score</span>
            <strong>${scoreText(interview.overall_score)}</strong>
          </div>
          <div class="insight">
            <span>Feedback mode</span>
            <strong>${escapeHtml(interview.feedback_status || "done")}</strong>
          </div>
        </div>
        <div class="analysis-section">
          <h3>Hiring manager read</h3>
          <p>${escapeHtml(interview.summary || feedback.summary || "Feedback complete.")}</p>
        </div>
        <div class="feedback-columns">
          <div class="analysis-section">
            <h3>Strengths</h3>
            ${renderList(feedback.strengths, "No strengths listed.")}
          </div>
          <div class="analysis-section">
            <h3>Concerns</h3>
            ${renderList(feedback.concerns, "No concerns listed.")}
          </div>
        </div>
        <div class="analysis-section">
          <h3>Answer coaching</h3>
          ${renderAnswerFeedback(interview)}
        </div>
        <div class="analysis-section">
          <h3>Practice plan</h3>
          ${renderList(feedback.improvement_plan, "No practice plan returned.")}
        </div>
        <div class="detail-actions">
          <button class="secondary-button start-interview" type="button">
            <span aria-hidden="true">N</span>
            New mock interview
          </button>
        </div>
      </div>
    `;
  }

  return `
    <div class="interview-panel">
      <div class="section-title-row">
        <h3>Mock interview</h3>
        <span class="tag ${interview.generation_status === "generated" ? "high" : "medium"}">${escapeHtml(interview.generation_status || "ready")}</span>
      </div>
      <p class="small-muted">${escapeHtml(interview.interviewer_brief || "Answer each prompt, then finish to receive feedback after the full interview.")}</p>
      <div class="question-stack">
        ${(interview.questions || []).map((question) => renderQuestion(question, interview.answers || {})).join("")}
      </div>
      <div class="detail-actions">
        <button class="secondary-button save-interview" type="button">
          <span aria-hidden="true">S</span>
          Save answers
        </button>
        <button class="primary-button complete-interview" type="button">
          <span aria-hidden="true">F</span>
          Finish and score
        </button>
      </div>
    </div>
  `;
}

function renderQuestion(question, answers) {
  const id = String(question.id);
  return `
    <div class="question-card">
      <div class="question-head">
        <span class="tag">${escapeHtml(question.category || "question")}</span>
        <strong>Question ${escapeHtml(id)}</strong>
      </div>
      <p>${escapeHtml(question.question)}</p>
      <textarea data-answer-question-id="${escapeHtml(id)}" rows="5" placeholder="Type your answer here.">${escapeHtml(answers[id] || "")}</textarea>
      ${
        question.what_to_listen_for?.length
          ? `<div class="listen-for">${question.what_to_listen_for.map((item) => `<span>${escapeHtml(item)}</span>`).join("")}</div>`
          : ""
      }
    </div>
  `;
}

function renderAnswerFeedback(interview) {
  const feedback = interview.feedback || {};
  const answerFeedback = feedback.answer_feedback || [];
  if (!answerFeedback.length) {
    return `<p class="small-muted">No answer-level feedback returned.</p>`;
  }
  const questionsById = new Map((interview.questions || []).map((question) => [String(question.id), question]));
  return `
    <div class="answer-feedback-list">
      ${answerFeedback
        .map((item) => {
          const question = questionsById.get(String(item.question_id));
          return `
            <div class="answer-feedback">
              <div class="section-title-row">
                <strong>${escapeHtml(question?.question || `Question ${item.question_id}`)}</strong>
                <span class="tag">${scoreText(item.score)}</span>
              </div>
              <p><strong>Worked:</strong> ${escapeHtml(item.what_worked || "No note.")}</p>
              <p><strong>Improve:</strong> ${escapeHtml(item.improve || "No note.")}</p>
              <p><strong>Better angle:</strong> ${escapeHtml(item.sample_better_answer || "No sample returned.")}</p>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function collectInterviewAnswers() {
  const answers = {};
  document.querySelectorAll("[data-answer-question-id]").forEach((field) => {
    answers[field.dataset.answerQuestionId] = field.value;
  });
  return answers;
}

async function handleResumeUpload(file) {
  const buffer = await file.arrayBuffer();
  const payload = {
    filename: file.name,
    content_type: file.type || "application/octet-stream",
    content_base64: arrayBufferToBase64(buffer),
  };
  state.resume = await api("/api/resume", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  await refreshAll();
  showToast("Resume saved locally.");
}

function bindEvents() {
  $("#refreshButton").addEventListener("click", async () => {
    await refreshAll();
    showToast("Dashboard refreshed.");
  });

  $("#resumeButton").addEventListener("click", () => $("#resumeFile").click());
  $("#resumeFile").addEventListener("change", async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      await handleResumeUpload(file);
    } catch (error) {
      showToast(`Resume upload failed: ${error.message}`);
    } finally {
      event.target.value = "";
    }
  });

  $("#sourceForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = {
      name: $("#sourceName").value,
      url: $("#sourceUrl").value,
      enabled: true,
    };
    try {
      await api("/api/sources", { method: "POST", body: JSON.stringify(payload) });
      form.reset();
      state.sources = await api("/api/sources");
      renderSources();
      showToast("Source added.");
    } catch (error) {
      showToast(`Could not add source: ${error.message}`);
    }
  });

  $("#sourceList").addEventListener("click", async (event) => {
    const row = event.target.closest(".source-row");
    if (!row) return;
    const sourceId = row.dataset.sourceId;
    const source = state.sources.find((item) => String(item.id) === String(sourceId));
    try {
      if (event.target.closest(".delete-source")) {
        await api(`/api/sources/${sourceId}`, { method: "DELETE" });
        state.sources = await api("/api/sources");
        renderSources();
        showToast("Source removed.");
      }
      if (event.target.closest(".toggle-source") && source) {
        await api(`/api/sources/${sourceId}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !source.enabled }),
        });
        state.sources = await api("/api/sources");
        renderSources();
        showToast(source.enabled ? "Source paused." : "Source enabled.");
      }
    } catch (error) {
      showToast(`Source update failed: ${error.message}`);
    }
  });

  $("#settingsForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const [hour, minute] = $("#scheduleTime").value.split(":").map(Number);
    const payload = {
      ollama_base_url: $("#ollamaBaseUrl").value,
      ollama_model: $("#ollamaModel").value,
      schedule_enabled: $("#scheduleEnabled").checked,
      schedule_hour: hour,
      schedule_minute: minute,
      auto_analyze: $("#autoAnalyze").checked,
    };
    try {
      state.settings = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      state.ollama = await api("/api/ollama");
      renderSettings();
      renderOllama();
      showToast("Settings saved.");
    } catch (error) {
      showToast(`Settings failed: ${error.message}`);
    }
  });

  $("#marketForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("#marketGenerateButton");
    try {
      const startedAt = performance.now();
      setBusy(button, true, "Generating locally");
      showToast("Ollama is generating your market position report locally.", 9000);
      state.marketReport = await api("/api/market-report/generate", {
        method: "POST",
        body: JSON.stringify({ context_note: $("#marketContext").value }),
      });
      renderMarketReport();
      const elapsedSeconds = Math.max(1, Math.round((performance.now() - startedAt) / 1000));
      showToast(`Market report generated in ${elapsedSeconds}s.`, 6500);
    } catch (error) {
      showToast(`Market report failed: ${error.message}`);
    } finally {
      setBusy(button, false);
    }
  });

  $("#scrapeButton").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      setBusy(button, true, "Scraping");
      const result = await api("/api/scrape/run", {
        method: "POST",
        body: JSON.stringify({ analyze: false }),
      });
      state.metrics = await api("/api/metrics");
      state.sources = await api("/api/sources");
      await refreshJobs();
      renderMetrics();
      renderSources();
      renderJobs();
      renderJobDetail();
      const errorCount = Array.isArray(result.errors) ? result.errors.length : 0;
      const errorText = errorCount
        ? ` ${errorCount} source${errorCount === 1 ? "" : "s"} had errors.`
        : "";
      const filteredText = result.filtered_jobs
        ? ` ${result.filtered_jobs} filtered out as non-adjacent.`
        : "";
      showToast(`Scrape complete: ${result.new_jobs} new, ${result.updated_jobs} updated.${filteredText}${errorText}`);
    } catch (error) {
      showToast(`Scrape failed: ${error.message}`);
    } finally {
      setBusy(button, false);
    }
  });

  $("#analyzeNewButton").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      const startedAt = performance.now();
      setBusy(button, true, "Analyzing locally");
      showToast("Ollama is analyzing one job locally. This can take 1-2 minutes.", 8000);
      const result = await api("/api/jobs/analyze-new?limit=1", { method: "POST" });
      state.metrics = await api("/api/metrics");
      await refreshJobs();
      renderMetrics();
      renderJobs();
      renderJobDetail();
      const elapsedSeconds = Math.max(1, Math.round((performance.now() - startedAt) / 1000));
      const nextHint = result.count ? " Run again for the next pending job." : "";
      showToast(
        `Analyzed ${result.count} job${result.count === 1 ? "" : "s"} in ${elapsedSeconds}s.${nextHint}`,
        6500,
      );
    } catch (error) {
      showToast(`Analysis failed: ${error.message}`);
    } finally {
      setBusy(button, false);
    }
  });

  $("#refilterButton").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      setBusy(button, true, "Focusing");
      const result = await api("/api/jobs/refilter/run", { method: "POST" });
      state.metrics = await api("/api/metrics");
      await refreshJobs();
      renderMetrics();
      renderJobs();
      renderJobDetail();
      showToast(
        `Focus pass complete: ${result.filtered} filtered, ${result.restored} restored, ${result.kept} unchanged.`,
        6500,
      );
    } catch (error) {
      showToast(`Focus filter failed: ${error.message}`);
    } finally {
      setBusy(button, false);
    }
  });

  $("#jobList").addEventListener("click", async (event) => {
    const statusAction = event.target.closest("[data-job-status-action]");
    if (statusAction) {
      const card = statusAction.closest(".job-card");
      if (!card) return;
      const nextStatus = statusAction.dataset.jobStatusAction;
      try {
        setBusy(statusAction, true, nextStatus === "archived" ? "Dismissing" : "Restoring");
        await updateJobStatus(Number(card.dataset.jobId), nextStatus);
        showToast(nextStatus === "archived" ? "Job dismissed." : "Job restored.");
      } catch (error) {
        showToast(`Status failed: ${error.message}`);
      } finally {
        setBusy(statusAction, false);
      }
      return;
    }

    const selectButton = event.target.closest("[data-select-job]");
    if (!selectButton) return;
    const card = event.target.closest(".job-card");
    if (!card) return;
    state.selectedJobId = Number(card.dataset.jobId);
    renderJobs();
    renderJobDetail();
    loadSelectedInterview(true);
  });

  $("#jobDetail").addEventListener("click", async (event) => {
    const detailStatusAction = event.target.closest("[data-job-status-action]");
    if (detailStatusAction) {
      const job = selectedJob();
      if (!job) return;
      const nextStatus = detailStatusAction.dataset.jobStatusAction;
      try {
        setBusy(detailStatusAction, true, nextStatus === "archived" ? "Dismissing" : "Restoring");
        await updateJobStatus(job.id, nextStatus);
        showToast(nextStatus === "archived" ? "Job dismissed." : "Job restored.");
      } catch (error) {
        showToast(`Status failed: ${error.message}`);
      } finally {
        setBusy(detailStatusAction, false);
      }
      return;
    }

    const analyzeButton = event.target.closest(".analyze-job");
    if (analyzeButton) {
      const job = selectedJob();
      if (!job) return;
      try {
        const startedAt = performance.now();
        setBusy(analyzeButton, true, "Analyzing locally");
        showToast("Ollama is analyzing this job locally. This can take 1-2 minutes.", 8000);
        const updated = await api(`/api/jobs/${job.id}/analyze`, { method: "POST" });
        state.jobs = state.jobs.map((item) => (item.id === updated.id ? updated : item));
        renderJobs();
        renderJobDetail();
        const elapsedSeconds = Math.max(1, Math.round((performance.now() - startedAt) / 1000));
        showToast(`Job analysis updated in ${elapsedSeconds}s.`, 6500);
      } catch (error) {
        showToast(`Analysis failed: ${error.message}`);
      }
      return;
    }

    const startInterviewButton = event.target.closest(".start-interview");
    if (startInterviewButton) {
      const job = selectedJob();
      if (!job) return;
      try {
        setBusy(startInterviewButton, true, "Starting");
        const interview = await api(`/api/jobs/${job.id}/interviews/start`, {
          method: "POST",
          body: JSON.stringify({ question_count: 6 }),
        });
        state.interviewsByJob[job.id] = interview;
        state.jobs = state.jobs.map((item) =>
          item.id === job.id && item.status === "new" ? { ...item, status: "interviewing" } : item,
        );
        renderJobs();
        renderJobDetail();
        showToast("Mock interview ready.");
      } catch (error) {
        showToast(`Interview failed: ${error.message}`);
      }
      return;
    }

    const saveInterviewButton = event.target.closest(".save-interview");
    if (saveInterviewButton) {
      const job = selectedJob();
      const interview = job ? state.interviewsByJob[job.id] : null;
      if (!job || !interview) return;
      try {
        setBusy(saveInterviewButton, true, "Saving");
        state.interviewsByJob[job.id] = await api(`/api/interviews/${interview.id}/answers`, {
          method: "PATCH",
          body: JSON.stringify({ answers: collectInterviewAnswers() }),
        });
        renderJobDetail();
        showToast("Interview answers saved.");
      } catch (error) {
        showToast(`Save failed: ${error.message}`);
      }
      return;
    }

    const completeInterviewButton = event.target.closest(".complete-interview");
    if (completeInterviewButton) {
      const job = selectedJob();
      const interview = job ? state.interviewsByJob[job.id] : null;
      if (!job || !interview) return;
      try {
        setBusy(completeInterviewButton, true, "Scoring");
        state.interviewsByJob[job.id] = await api(`/api/interviews/${interview.id}/complete`, {
          method: "POST",
          body: JSON.stringify({ answers: collectInterviewAnswers() }),
        });
        renderJobDetail();
        showToast("Interview feedback complete.");
      } catch (error) {
        showToast(`Scoring failed: ${error.message}`);
      }
      return;
    }

    const statusButton = event.target.closest("[data-next-status]");
    if (statusButton) {
      const job = selectedJob();
      if (!job) return;
      try {
        setBusy(statusButton, true, "Saving");
        await updateJobStatus(job.id, statusButton.dataset.nextStatus);
        showToast("Status updated.");
      } catch (error) {
        showToast(`Status failed: ${error.message}`);
      } finally {
        setBusy(statusButton, false);
      }
    }
  });

  document.querySelectorAll(".filter-tab").forEach((button) => {
    button.addEventListener("click", async () => {
      state.statusFilter = button.dataset.status;
      await refreshJobs();
      renderJobs();
      renderJobDetail();
    });
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  try {
    await refreshAll();
  } catch (error) {
    showToast(`Dashboard could not load: ${error.message}`);
  }
});
