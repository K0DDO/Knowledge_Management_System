const $ = (sel) => document.querySelector(sel);

function setStatus(el, text, isError = false) {
  el.textContent = text || "";
  el.style.color = isError ? "#8a4b16" : "";
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === name);
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${name}`);
  });
  if (name === "documents") loadDocuments();
  if (name === "history") loadHistory();
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = null;
  const text = await res.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string"
      ? detail
      : Array.isArray(detail)
        ? detail.map((d) => d.msg || JSON.stringify(d)).join("; ")
        : res.statusText;
    throw new Error(message || `HTTP ${res.status}`);
  }
  return data;
}

function shortId(id) {
  return id ? `${id.slice(0, 8)}…` : "";
}

/** ISO → "12.12.26 17:59" in Moscow time */
function formatDateMsk(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const parts = new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(date);
  const get = (type) => parts.find((p) => p.type === type)?.value || "";
  return `${get("day")}.${get("month")}.${get("year")} ${get("hour")}:${get("minute")}`;
}

const docTitles = new Map();

async function refreshDocTitles() {
  const docs = await api("/kb/documents");
  docTitles.clear();
  docs.forEach((d) => docTitles.set(d.id, d.title));
  return docs;
}

function renderAnswer(el, text) {
  el.innerHTML = escapeHtml(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

function renderSources(listEl, sources, onOpen) {
  if (!sources?.length) {
    listEl.innerHTML = `<li class="muted">Источников нет</li>`;
    return;
  }
  listEl.innerHTML = sources
    .map(
      (s) => `
    <li>
      <a href="#" data-open-doc="${escapeHtml(s.document_id)}" title="${escapeHtml(s.document_id)}">${escapeHtml(docTitles.get(s.document_id) || `Документ ${shortId(s.document_id)}`)}</a>
      <blockquote>${escapeHtml(s.quote)}</blockquote>
    </li>`
    )
    .join("");
  listEl.querySelectorAll("[data-open-doc]").forEach((a) => {
    a.addEventListener("click", async (ev) => {
      ev.preventDefault();
      onOpen?.();
      await openDocument(a.dataset.openDoc);
    });
  });
}

async function loadDocuments() {
  const tbody = $("#docs-tbody");
  tbody.innerHTML = `<tr><td colspan="4" class="muted">Загрузка…</td></tr>`;
  try {
    const docs = await refreshDocTitles();
    if (!docs.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="muted">Документов пока нет</td></tr>`;
      return;
    }
    tbody.innerHTML = docs
      .map(
        (d) => `
      <tr>
        <td class="col-title" title="${escapeHtml(d.title)}">${escapeHtml(d.title)}</td>
        <td class="col-date">${escapeHtml(formatDateMsk(d.created_at))}</td>
        <td class="col-id mono" title="${escapeHtml(d.id)}">${escapeHtml(shortId(d.id))}</td>
        <td class="col-action"><button type="button" class="btn ghost" data-open-doc="${escapeHtml(d.id)}">Открыть</button></td>
      </tr>`
      )
      .join("");
    tbody.querySelectorAll("[data-open-doc]").forEach((btn) => {
      btn.addEventListener("click", () => openDocument(btn.dataset.openDoc));
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function openDocument(id) {
  const doc = await api(`/kb/documents/${id}`);
  $("#doc-dialog-title").textContent = doc.title;
  $("#doc-dialog-id").textContent = doc.id;
  const lines = doc.text.split(/\r?\n/);
  const preview = lines.slice(0, 40).join("\n");
  $("#doc-dialog-text").textContent =
    lines.length > 40 ? `${preview}\n\n… (показаны первые 40 строк)` : preview;
  $("#doc-dialog").showModal();
}

$("#doc-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const status = $("#doc-form-status");
  const btn = e.target.querySelector('button[type="submit"]');
  const title = $("#doc-title").value.trim();
  const text = $("#doc-text").value.trim();
  btn.disabled = true;
  setStatus(status, "Сохраняем и индексируем…");
  try {
    const res = await api("/kb/documents", {
      method: "POST",
      body: JSON.stringify({ title, text }),
    });
    setStatus(status, `Готово: ${res.document_id}`);
    $("#doc-form").reset();
    await loadDocuments();
  } catch (err) {
    setStatus(status, err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#refresh-docs").addEventListener("click", loadDocuments);

$("#ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const status = $("#ask-status");
  const btn = e.target.querySelector('button[type="submit"]');
  const question = $("#ask-question").value.trim();
  const result = $("#ask-result");
  btn.disabled = true;
  result.classList.add("hidden");
  setStatus(status, "Ищем фрагменты и формируем ответ…");
  try {
    const data = await api("/kb/ask", {
      method: "POST",
      body: JSON.stringify({ question }),
    });
    if (data.sources.some((s) => !docTitles.has(s.document_id))) await refreshDocTitles();
    renderAnswer($("#ask-answer"), data.answer);
    const badge = $("#ask-badge");
    if (data.needs_review) {
      badge.textContent = "требует проверки";
      badge.className = "badge warn";
    } else {
      badge.textContent = "источники найдены";
      badge.className = "badge ok";
    }
    renderSources($("#ask-sources"), data.sources);
    result.classList.remove("hidden");
    setStatus(status, "");
  } catch (err) {
    setStatus(status, err.message, true);
  } finally {
    btn.disabled = false;
  }
});

async function loadHistory() {
  const tbody = $("#history-tbody");
  const onlyReview = $("#filter-review").checked;
  const qs = new URLSearchParams({ limit: "100" });
  if (onlyReview) qs.set("needs_review", "true");
  tbody.innerHTML = `<tr><td colspan="4" class="muted">Загрузка…</td></tr>`;
  try {
    const rows = await api(`/kb/qa?${qs.toString()}`);
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="muted">История пуста</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map(
        (r) => `
      <tr>
        <td class="col-date">${escapeHtml(formatDateMsk(r.created_at))}</td>
        <td class="col-title" title="${escapeHtml(r.question)}">${escapeHtml(r.question)}</td>
        <td class="col-review">${r.needs_review ? '<span class="badge warn">да</span>' : '<span class="badge ok">нет</span>'}</td>
        <td class="col-action"><button type="button" class="btn ghost" data-open-qa="${escapeHtml(r.id)}">Открыть</button></td>
      </tr>`
      )
      .join("");
    tbody.querySelectorAll("[data-open-qa]").forEach((btn) => {
      btn.addEventListener("click", () => openQa(btn.dataset.openQa));
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function openQa(id) {
  const row = await api(`/kb/qa/${id}`);
  if (row.sources.some((s) => !docTitles.has(s.document_id))) await refreshDocTitles();
  $("#qa-dialog-question").textContent = row.question;
  renderAnswer($("#qa-dialog-answer"), row.answer);
  $("#qa-dialog-review").textContent = row.needs_review ? "да" : "нет";
  $("#qa-dialog-error").textContent = row.error || "—";
  renderSources($("#qa-dialog-sources"), row.sources, () => $("#qa-dialog").close());
  $("#qa-dialog").showModal();
}

$("#filter-review").addEventListener("change", () => {
  const onlyReview = $("#filter-review").checked;
  const qs = onlyReview ? "&needs_review=true" : "";
  $("#export-qa-json").href = `/kb/export/qa?fmt=json&limit=100${qs}`;
  $("#export-qa-csv").href = `/kb/export/qa?fmt=csv&limit=100${qs}`;
  loadHistory();
});

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

loadDocuments();
