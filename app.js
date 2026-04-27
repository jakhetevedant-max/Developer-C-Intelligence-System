const form = document.querySelector("#auditForm");
const statusBox = document.querySelector("#statusBox");
const statusText = document.querySelector("#statusText");
const emptyState = document.querySelector("#emptyState");
const panels = {
  code: document.querySelector("#codePanel"),
  live: document.querySelector("#livePanel"),
  market: document.querySelector("#marketPanel"),
  roadmap: document.querySelector("#roadmapPanel"),
  resume: document.querySelector("#resumePanel"),
};

let currentAuditId = null;
let currentResult = null;
let pollTimer = null;

document.querySelectorAll(".tab").forEach((button) => {
  button.addEventListener("click", () => activateTab(button.dataset.tab));
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = readForm();
  if (!payload.githubUsername && payload.repositoryUrls.length === 0) {
    setStatus("failed", "Add a GitHub username or repository URL.");
    return;
  }
  setFormBusy(true);
  setStatus("running", "Starting audit");
  clearResults();
  try {
    const response = await fetch("/audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "Audit could not be started.");
    }
    const job = await response.json();
    currentAuditId = job.id;
    pollAudit(job.id);
  } catch (error) {
    setStatus("failed", error.message);
    setFormBusy(false);
  }
});

function readForm() {
  return {
    githubUsername: document.querySelector("#githubUsername").value.trim(),
    repositoryUrls: splitLines(document.querySelector("#repositoryUrls").value),
    liveUrls: splitLines(document.querySelector("#liveUrls").value),
    claimedLevel: document.querySelector("#claimedLevel").value,
    targetRole: document.querySelector("#targetRole").value,
    yearsExperience: Number(document.querySelector("#yearsExperience").value || 0),
    location: document.querySelector("#location").value.trim() || "remote",
    maxRepositories: Number(document.querySelector("#maxRepositories").value || 50),
  };
}

function splitLines(value) {
  return value
    .split(/\n|,/)
    .map((item) => item.trim())
    .filter(Boolean);
}

async function pollAudit(id) {
  window.clearTimeout(pollTimer);
  try {
    const response = await fetch(`/audit/${id}`);
    if (!response.ok) throw new Error("Audit status could not be fetched.");
    const job = await response.json();
    setStatus(job.status === "failed" ? "failed" : "running", `${job.progress || 0}% ${job.message || ""}`.trim());
    if (job.status === "complete") {
      currentResult = job.result;
      renderAudit(job.result);
      setStatus("", `Complete in ${job.result.elapsedSeconds}s`);
      setFormBusy(false);
      return;
    }
    if (job.status === "failed") {
      setStatus("failed", job.error || "Audit failed.");
      setFormBusy(false);
      return;
    }
    pollTimer = window.setTimeout(() => pollAudit(id), 1800);
  } catch (error) {
    setStatus("failed", error.message);
    setFormBusy(false);
  }
}

function setFormBusy(isBusy) {
  form.querySelectorAll("input, textarea, select, button").forEach((control) => {
    control.disabled = isBusy;
  });
}

function setStatus(state, text) {
  statusBox.classList.toggle("running", state === "running");
  statusBox.classList.toggle("failed", state === "failed");
  statusText.textContent = text;
}

function clearResults() {
  currentResult = null;
  emptyState.hidden = false;
  Object.values(panels).forEach((panel) => {
    panel.hidden = true;
    panel.innerHTML = "";
  });
  setText("#levelValue", "Running");
  setText("#claimedValue", "Claimed: pending");
  setText("#marketValue", "--");
  setText("#interviewValue", "Interview signal: --");
  setText("#criticalValue", "--");
  setText("#repoValue", "Repositories: --");
  setText("#scoreValue", "--");
  setText("#honestyValue", "Audit in progress");
}

function renderAudit(audit) {
  emptyState.hidden = true;
  Object.values(panels).forEach((panel) => {
    panel.hidden = false;
  });

  const summary = audit.summary;
  setText("#levelValue", title(summary.demonstratedLevel));
  setText("#claimedValue", `Claimed: ${summary.claimedLevel}`);
  setText("#marketValue", `${summary.percentile}th pct`);
  setText("#interviewValue", `Interview signal: ${summary.interviewSuccessRate}%`);
  setText("#criticalValue", summary.criticalIssueCount);
  setText("#repoValue", `Repositories: ${summary.repositoriesAnalyzed}`);
  setText("#scoreValue", `${summary.overallScore}/10`);
  setText("#honestyValue", summary.honestyGap.message);

  renderCode(audit);
  renderLive(audit);
  renderMarket(audit);
  renderRoadmap(audit);
  renderResume(audit.resumeRewrite);
  activateTab(document.querySelector(".tab.active")?.dataset.tab || "code");
}

function renderCode(audit) {
  const github = audit.github;
  panels.code.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>Code Analysis</h2>
        <p class="muted">${github.repositoriesAnalyzed} repositories analyzed from ${escapeHtml(github.profile.login || "provided repos")}</p>
      </div>
      <div class="tag-row">${renderWarnings(github.warnings)}</div>
    </div>
    <div class="score-grid">${Object.entries(github.skillScores).map(renderScoreTile).join("")}</div>
    <div class="split-grid">
      <div>
        <h3>Traceable Findings</h3>
        <div class="finding-list">${github.feedbackItems.slice(0, 18).map(renderFinding).join("") || emptyLine("No major findings detected in sampled files.")}</div>
      </div>
      <div>
        <h3>Repository Scores</h3>
        <div class="repo-list">${github.repositories.map(renderRepo).join("")}</div>
      </div>
    </div>
  `;
}

function renderScoreTile([key, value]) {
  return `
    <article class="score-tile">
      <span class="muted">${label(key)}</span>
      <strong>${value}/10</strong>
      <div class="bar" aria-hidden="true"><span style="width:${value * 10}%"></span></div>
    </article>
  `;
}

function renderFinding(item) {
  const location = item.file
    ? `${escapeHtml(item.file)}${item.line ? `:${item.line}` : ""}`
    : "repository-level";
  return `
    <article class="finding-row">
      <div class="tag-row">
        <span class="tag severity-${item.severity}">${item.severity}</span>
        <span class="tag">${escapeHtml(item.category)}</span>
        <span class="tag">${escapeHtml(item.project)}</span>
      </div>
      <h3>${escapeHtml(item.issue)}</h3>
      <p class="meta">${location}</p>
      <p>${escapeHtml(item.recommendation)}</p>
      <p class="muted">${escapeHtml(item.reviewerSignal)}</p>
    </article>
  `;
}

function renderRepo(repo) {
  const frameworks = (repo.frameworks || []).slice(0, 5).map((name) => `<span class="tag">${escapeHtml(name)}</span>`).join("");
  return `
    <article class="repo-row">
      <div>
        <h3><a href="${repo.url}" target="_blank" rel="noreferrer">${escapeHtml(repo.name)}</a></h3>
        <p class="muted">${escapeHtml(repo.primaryLanguage || "mixed")}</p>
      </div>
      <div class="tag-row">
        ${frameworks || '<span class="tag">No framework detected</span>'}
        <span class="tag">${repo.metrics.sourceFiles} source</span>
        <span class="tag">${repo.metrics.testFiles} tests</span>
      </div>
      <strong>${repo.overallScore}/10</strong>
    </article>
  `;
}

function renderLive(audit) {
  const live = audit.liveAudit;
  panels.live.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>Live App Audit</h2>
        <p class="muted">${live.urls.length ? `${live.urls.length} URL sample(s)` : "No live URL supplied"}</p>
      </div>
      <div class="tag-row">${renderWarnings(live.warnings)}</div>
    </div>
    <div class="score-grid">${Object.entries(live.averageScores || {}).filter(([, value]) => value).map(renderScoreTile).join("") || emptyLine("Provide a live URL to audit UI, accessibility, and performance.")}</div>
    <div class="finding-list">${live.urls.map(renderLiveUrl).join("")}</div>
  `;
}

function renderLiveUrl(item) {
  return `
    <article class="finding-row">
      <div class="tag-row">
        <span class="tag">${escapeHtml(item.mode)}</span>
        ${item.status ? `<span class="tag">HTTP ${item.status}</span>` : ""}
        ${item.elapsedMs ? `<span class="tag">${item.elapsedMs}ms</span>` : ""}
      </div>
      <h3><a href="${item.url}" target="_blank" rel="noreferrer">${escapeHtml(item.url)}</a></h3>
      <div class="score-grid">${Object.entries(item.scores || {}).map(renderScoreTile).join("")}</div>
      <div class="finding-list">${(item.findings || []).map((finding) => `<p class="notice">${escapeHtml(finding)}</p>`).join("") || emptyLine("No major live app findings.")}</div>
      ${item.warning ? `<p class="muted">${escapeHtml(item.warning)}</p>` : ""}
    </article>
  `;
}

function renderMarket(audit) {
  const market = audit.marketComparison;
  const roles = market.qualifiedRolesToday.map((role) => `
    <article class="company-row">
      <div class="tag-row">
        <span class="tag">${role.qualified ? "qualified" : "gap"}</span>
        <span class="tag">${role.confidence}/10 confidence</span>
      </div>
      <h3>${escapeHtml(role.title)}</h3>
      <p class="muted">${escapeHtml(role.why)}</p>
    </article>
  `).join("");
  panels.market.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>Job Market Fit</h2>
        <p class="muted">${title(market.demonstratedLevel)} for ${escapeHtml(market.targetRole)} in ${escapeHtml(market.location)}</p>
      </div>
      <div class="tag-row">${renderWarnings(market.warnings)}</div>
    </div>
    <div class="split-grid">
      <div>
        <h3>Roles Today</h3>
        <div class="company-list">${roles}</div>
      </div>
      <div>
        <h3>Realistic Company Targets</h3>
        <div class="company-list">${market.realisticCompanyTargets.map(renderCompany).join("")}</div>
      </div>
    </div>
    <div>
      <h3>Next Salary Bracket Gaps</h3>
      <div class="finding-list">${market.nextBracketGaps.map(renderGap).join("")}</div>
    </div>
  `;
}

function renderCompany(company) {
  return `
    <article class="company-row">
      <div class="tag-row">
        <span class="tag">${escapeHtml(company.fit)}</span>
        <span class="tag">${escapeHtml(company.roleType)}</span>
      </div>
      <h3>${escapeHtml(company.company)}</h3>
      <p class="muted">${escapeHtml(company.why)}</p>
    </article>
  `;
}

function renderGap(gap) {
  return `
    <article class="finding-row">
      <div class="tag-row">
        <span class="tag">${gap.currentScore}/10 now</span>
        <span class="tag">${gap.targetScore}/10 target</span>
      </div>
      <h3>${escapeHtml(gap.skill)}</h3>
      <p>${escapeHtml(gap.action)}</p>
    </article>
  `;
}

function renderRoadmap(audit) {
  const roadmap = audit.roadmap;
  panels.roadmap.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>90-Day Learning Roadmap</h2>
        <p class="muted">${escapeHtml(roadmap.strategy)}</p>
      </div>
    </div>
    <div class="split-grid">
      <div>
        <h3>Lead These</h3>
        <div class="company-list">${roadmap.projectsToLead.map((project) => `<article class="company-row"><h3>${escapeHtml(project.name)}</h3><p class="muted">${escapeHtml(project.evidence)}</p></article>`).join("") || emptyLine("No standout project yet.")}</div>
      </div>
      <div>
        <h3>Remove Or Repair</h3>
        <div class="company-list">${roadmap.projectsToRemoveOrRepair.map((project) => `<article class="company-row"><h3>${escapeHtml(project.name)}</h3><p class="muted">${escapeHtml(project.reason)}</p></article>`).join("") || emptyLine("No damaging project flagged.")}</div>
      </div>
    </div>
    <div class="week-list">${roadmap.weeks.map(renderWeek).join("")}</div>
  `;
}

function renderWeek(week) {
  return `
    <article class="week-row">
      <div class="tag-row">
        <span class="tag">Week ${week.week}</span>
        <span class="tag">${escapeHtml(week.phase)}</span>
        ${week.project ? `<span class="tag">${escapeHtml(week.project)}</span>` : ""}
      </div>
      <h3>${escapeHtml(week.focus)}</h3>
      <p>${escapeHtml(week.goal)}</p>
      <p class="muted">${escapeHtml(week.measurableMilestone)}</p>
    </article>
  `;
}

function renderResume(resume) {
  panels.resume.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>Rewritten Resume</h2>
        <p class="muted">${escapeHtml(resume.headline)}</p>
      </div>
      <button class="resume-action" id="refreshResume">Regenerate bullets</button>
    </div>
    <div>
      <h3>Evidence-Based Bullets</h3>
      <div class="bullet-list">${resume.bullets.map(renderBullet).join("") || emptyLine("No resume bullets generated yet.")}</div>
    </div>
    <div class="split-grid">
      <div>
        <h3>Claims To Avoid</h3>
        <div class="finding-list">${resume.claimsToAvoid.map((claim) => `<p class="notice">${escapeHtml(claim)}</p>`).join("") || emptyLine("No claim warnings.")}</div>
      </div>
      <div>
        <h3>Omit Or Repair</h3>
        <div class="finding-list">${resume.projectsToOmitOrRepair.map((item) => `<article class="finding-row"><h3>${escapeHtml(item.project)}</h3><p>${escapeHtml(item.resumeAction)}</p><p class="muted">${escapeHtml(item.reason)}</p></article>`).join("") || emptyLine("No projects flagged.")}</div>
      </div>
    </div>
  `;
  document.querySelector("#refreshResume")?.addEventListener("click", refreshResume);
}

function renderBullet(item) {
  return `
    <article class="bullet-row">
      <div class="tag-row"><span class="tag">${escapeHtml(item.project)}</span></div>
      <h3>${escapeHtml(item.bullet)}</h3>
      <p class="muted">${escapeHtml(item.evidence || "Generated from audit evidence.")}</p>
    </article>
  `;
}

async function refreshResume() {
  if (!currentAuditId) return;
  setStatus("running", "Regenerating resume bullets");
  try {
    const response = await fetch("/rewrite-resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ auditId: currentAuditId }),
    });
    if (!response.ok) throw new Error("Resume rewrite failed.");
    const resume = await response.json();
    if (currentResult) currentResult.resumeRewrite = resume;
    renderResume(resume);
    setStatus("", "Resume bullets refreshed");
  } catch (error) {
    setStatus("failed", error.message);
  }
}

function activateTab(name) {
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === name);
  });
  Object.entries(panels).forEach(([key, panel]) => {
    panel.classList.toggle("active", key === name);
  });
}

function renderWarnings(warnings = []) {
  return warnings.slice(0, 3).map((warning) => `<span class="tag">${escapeHtml(warning)}</span>`).join("");
}

function emptyLine(text) {
  return `<p class="muted">${escapeHtml(text)}</p>`;
}

function setText(selector, value) {
  document.querySelector(selector).textContent = value;
}

function label(key) {
  return {
    testCoverage: "Test coverage",
    codeSmells: "Code smells",
    interactionFeedback: "Interaction",
    animationSmoothness: "Animation",
  }[key] || title(key.replace(/([A-Z])/g, " $1"));
}

function title(value) {
  return String(value || "")
    .replace(/-/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}
