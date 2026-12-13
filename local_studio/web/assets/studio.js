(() => {
  "use strict";

  const API = "/api/v1";
  const byId = (id) => document.getElementById(id);
  let readinessSnapshot = null;
  let previewSnapshot = null;
  let selectedContextMode = "original";

  async function api(path, options = {}) {
    const response = await fetch(`${API}${path}`, {
      ...options,
      credentials: "same-origin",
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    const raw = await response.text();
    let body;
    try {
      body = raw ? JSON.parse(raw) : {};
    } catch (_error) {
      body = { error: "The local API returned an invalid response." };
    }
    if (!response.ok) {
      const error = new Error(body.error || body.reason || `Request failed (${response.status}).`);
      error.status = response.status;
      error.body = body;
      throw error;
    }
    return body;
  }

  function setActivity(message, isError = false) {
    const node = byId("activity");
    node.className = `activity-message${isError ? " error" : ""}`;
    node.textContent = message;
  }

  function setConnection(online, label) {
    const node = byId("connection-status");
    node.textContent = label;
    node.style.color = online ? "#34755b" : "#b7463c";
  }

  function renderCatalog(items) {
    const catalog = byId("catalog");
    catalog.replaceChildren();
    if (!Array.isArray(items) || items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "loading-state";
      empty.textContent = "No local tasks or templates were found.";
      catalog.append(empty);
      byId("catalog-count").textContent = "0 assets";
      byId("inventory-value").textContent = "0";
      byId("inventory-note").textContent = "No tasks or templates found";
      return;
    }

    const tasks = items.filter((item) => item.kind === "task");
    const templates = items.filter((item) => item.kind === "template");
    byId("catalog-count").textContent = `${items.length} assets`;
    byId("inventory-value").textContent = `${tasks.length} tasks · ${templates.length} templates`;
    byId("inventory-note").textContent = "Read from the local Studio workspace";

    items.forEach((item) => {
      const card = document.createElement("article");
      card.className = "asset-card";
      const icon = document.createElement("span");
      icon.className = "asset-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = item.kind === "task" ? "↗" : "⌘";
      const copy = document.createElement("div");
      copy.className = "asset-copy";
      const title = document.createElement("div");
      title.className = "asset-title";
      const name = document.createElement("span");
      name.textContent = item.name || item.slug || "Unnamed asset";
      const kind = document.createElement("small");
      kind.className = "asset-kind";
      kind.textContent = item.kind || "asset";
      title.append(name, kind);
      const description = document.createElement("div");
      description.className = "asset-description";
      description.textContent = item.description || item.path || "Local AlphaEvolve task";
      copy.append(title, description);
      const meta = document.createElement("div");
      meta.className = "asset-meta";
      const metric = document.createElement("strong");
      metric.textContent = item.metric && item.metric !== "—" ? item.metric : "Task scaffold";
      const budget = document.createElement("span");
      budget.textContent = item.budget ? `${item.budget} calls configured` : "local asset";
      meta.append(metric, budget);
      card.append(icon, copy, meta);
      if (item.kind === "task" && item.slug) {
        const validate = document.createElement("button");
        validate.type = "button";
        validate.className = "asset-validate";
        validate.dataset.validate = item.slug;
        validate.textContent = "Validate";
        validate.setAttribute("aria-label", `Statically validate ${item.name || item.slug}`);
        card.append(validate);
      }
      catalog.append(card);
    });
  }

  function renderReadiness(data) {
    readinessSnapshot = data;
    const allowed = Boolean(data && data.executionAllowed);
    byId("gate-value").textContent = allowed ? "Ready" : "Blocked";
    const openGates = (Array.isArray(data && data.gates) ? data.gates : []).filter((gate) => !gate.passed);
    byId("gate-note").textContent = allowed
      ? "Terminal execution still needs explicit consent"
      : openGates.length
        ? `Open: ${openGates.map((gate) => gate.label).join(" · ")}`
        : "Readiness could not be confirmed";
    const pill = byId("readiness-pill");
    pill.textContent = allowed ? "READY" : "BLOCKED";
    pill.className = `status-pill ${allowed ? "status-ready" : "status-blocked"}`;

    const list = byId("readiness-gates");
    list.replaceChildren();
    const gates = Array.isArray(data && data.gates) ? data.gates : [];
    if (!gates.length) {
      const row = document.createElement("div");
      row.className = "gate-item";
      row.textContent = "Readiness details are unavailable; execution fails closed.";
      list.append(row);
      return;
    }
    gates.forEach((gate) => {
      const row = document.createElement("div");
      row.className = "gate-item";
      const status = document.createElement("span");
      status.className = `gate-status${gate.passed ? " ready" : ""}`;
      status.textContent = gate.passed ? "✓" : "!";
      const copy = document.createElement("div");
      const label = document.createElement("strong");
      label.textContent = gate.label || gate.id || "Readiness check";
      const detail = document.createElement("p");
      detail.textContent = gate.detail || gate.status || "No additional detail.";
      copy.append(label, detail);
      row.append(status, copy);
      list.append(row);
    });
  }

  async function refreshWorkspace() {
    try {
      const [status, readiness, catalog] = await Promise.all([
        api("/status"),
        api("/readiness"),
        api("/catalog"),
      ]);
      renderReadiness(readiness);
      renderCatalog(catalog);
      setConnection(true, "Local service connected");
      if (!status.apiKeyAcceptedByRestApi) {
        setActivity("Connected to the local AlphaEvolve Studio API. This browser session has no API-key field and made no provider call.");
      }
    } catch (error) {
      setConnection(false, "Local service unavailable");
      byId("catalog").replaceChildren();
      const message = document.createElement("div");
      message.className = "loading-state";
      message.textContent = "Could not load the local workspace. Start it with ./run_local_studio.sh.";
      byId("catalog").append(message);
      byId("readiness-gates").replaceChildren();
      const blocked = document.createElement("div");
      blocked.className = "gate-item";
      blocked.textContent = "Readiness could not be verified. Candidate execution remains blocked.";
      byId("readiness-gates").append(blocked);
      byId("gate-value").textContent = "Unknown · blocked";
      byId("gate-note").textContent = "Fail-closed when the local API is unavailable";
      setActivity(error.message, true);
    }
  }

  function currentPreviewPayload() {
    return {
      objective: byId("objective").value,
      taskContract: byId("task-contract").value,
      protectedCode: byId("program").value,
      evaluator: byId("evaluator").value,
      context: byId("context").value,
    };
  }

  function selectedContext() {
    if (!previewSnapshot) return byId("context").value;
    return selectedContextMode === "compacted"
      ? previewSnapshot.compactedContext
      : previewSnapshot.originalContext;
  }

  function invalidatePreview() {
    if (!previewSnapshot) return;
    previewSnapshot = null;
    selectedContextMode = "original";
    byId("preview-state").textContent = "Inputs changed · preview again";
    byId("preview-state").className = "preview-state";
    byId("request-value").textContent = "Preview again";
    byId("request-value").style.fontSize = "19px";
    byId("selected-context-label").textContent = "Original context will be used until refreshed";
    byId("selected-context").value = "";
    byId("download-context").disabled = true;
    document.querySelectorAll('input[name="context-choice"]').forEach((input) => {
      input.disabled = true;
      input.checked = input.value === "original";
    });
  }

  document.querySelectorAll("#request-form textarea").forEach((field) => {
    field.addEventListener("input", invalidatePreview);
  });

  function updateSelectedContext() {
    if (!previewSnapshot) return;
    const isCompacted = selectedContextMode === "compacted";
    byId("selected-context-label").textContent = isCompacted
      ? "Compacted context preview · opt-in"
      : "Original context preview · fallback";
    byId("selected-context").value = selectedContext();
    byId("download-context").disabled = false;
    document.querySelectorAll('input[name="context-choice"]').forEach((input) => {
      input.checked = input.value === selectedContextMode;
    });
  }

  function renderPreview(data) {
    previewSnapshot = data;
    selectedContextMode = "original";
    const metrics = data.metrics || {};
    byId("tokens-before").textContent = Number(metrics.estimatedTokensBefore || 0).toLocaleString();
    byId("tokens-after").textContent = Number(metrics.estimatedTokensAfter || 0).toLocaleString();
    const saving = Number(metrics.estimatedReductionPercent || 0);
    byId("savings-value").textContent = `${saving.toFixed(1)}%`;
    byId("savings-meter").style.width = `${Math.max(0, Math.min(100, saving))}%`;
    byId("request-value").textContent = `${Number(metrics.estimatedTokensAfter || 0).toLocaleString()} est. tokens`;
    byId("request-value").style.fontSize = "19px";
    const duplicateCount = Number(metrics.duplicateBlocksRemoved || 0);
    byId("removed-count").textContent = `${duplicateCount} removed`;
    byId("preview-state").textContent = duplicateCount ? "Preview ready" : "No duplicates found";
    byId("preview-state").className = "preview-state active";
    byId("estimate-caveat").textContent = `${metrics.estimator || "Heuristic estimate."} ${metrics.scopeNote || ""}`;
    document.querySelectorAll('input[name="context-choice"]').forEach((input) => {
      input.disabled = false;
    });
    updateSelectedContext();

    const removed = byId("removed-blocks");
    removed.replaceChildren();
    const blocks = Array.isArray(data.removedBlocks) ? data.removedBlocks : [];
    if (blocks.length === 0) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "No exact duplicate paragraphs were removed. The compacted context is identical to the original.";
      removed.append(empty);
    } else {
      blocks.forEach((block) => {
        const item = document.createElement("li");
        item.textContent = block;
        removed.append(item);
      });
    }
    setActivity(
      `Request preview complete. Estimated supplied-field size: ${metrics.estimatedTokensBefore} → ${metrics.estimatedTokensAfter} tokens. ${duplicateCount} exact duplicate context block(s) identified. Protected fields unchanged: ${data.protectedFieldsUnchanged ? "yes" : "no"}. No provider call was made.`
    );
  }

  byId("request-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter;
    if (button) button.disabled = true;
    byId("preview-state").textContent = "Analyzing locally…";
    try {
      const result = await api("/requests/preview", {
        method: "POST",
        body: JSON.stringify(currentPreviewPayload()),
      });
      renderPreview(result);
    } catch (error) {
      byId("preview-state").textContent = "Preview failed";
      setActivity(error.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  });

  document.querySelectorAll('input[name="context-choice"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (!input.checked || !previewSnapshot) return;
      selectedContextMode = input.value;
      updateSelectedContext();
    });
  });

  byId("download-context").addEventListener("click", () => {
    if (!previewSnapshot) return;
    const selected = selectedContext();
    const suffix = selectedContextMode === "compacted" ? "compact" : "original";
    const blob = new Blob([selected], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `request_context-${suffix}.txt`;
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    setActivity(`Downloaded ${link.download}. The original fallback remains available; place the chosen file in your task workspace and pass it to the terminal runner explicitly.`);
  });

  byId("reset-preview").addEventListener("click", () => {
    previewSnapshot = null;
    selectedContextMode = "original";
    byId("tokens-before").textContent = "—";
    byId("tokens-after").textContent = "—";
    byId("savings-value").textContent = "0%";
    byId("savings-meter").style.width = "0";
    byId("request-value").textContent = "Not estimated";
    byId("request-value").style.fontSize = "22px";
    byId("preview-state").textContent = "Awaiting preview";
    byId("preview-state").className = "preview-state";
    byId("selected-context-label").textContent = "Original context preview";
    byId("selected-context").value = "";
    byId("download-context").disabled = true;
    byId("removed-blocks").replaceChildren();
    const item = document.createElement("li");
    item.className = "muted";
    item.textContent = "Nothing removed yet.";
    byId("removed-blocks").append(item);
    document.querySelectorAll('input[name="context-choice"]').forEach((input) => {
      input.disabled = true;
      input.checked = input.value === "original";
    });
  });

  byId("create-task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = byId("create-task-message");
    const submit = event.submitter;
    if (submit) submit.disabled = true;
    message.className = "inline-message";
    message.textContent = "Creating local scaffold…";
    try {
      const result = await api("/tasks", {
        method: "POST",
        body: JSON.stringify({
          name: byId("new-task-name").value.trim(),
          template: byId("new-task-template").value,
        }),
      });
      message.textContent = `Created ${result.path}. Edit it locally, then run static validation.`;
      setActivity(`Task scaffold created: ${result.path}. No candidate code was executed.`);
      byId("create-task-form").reset();
      await refreshCatalogOnly();
    } catch (error) {
      message.className = "inline-message error";
      message.textContent = error.message;
      setActivity(error.message, true);
    } finally {
      if (submit) submit.disabled = false;
    }
  });

  async function refreshCatalogOnly() {
    try {
      renderCatalog(await api("/catalog"));
    } catch (error) {
      setActivity(error.message, true);
    }
  }

  byId("catalog").addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-validate]");
    if (!button) return;
    button.disabled = true;
    button.textContent = "Checking…";
    try {
      const result = await api("/tasks/validate", {
        method: "POST",
        body: JSON.stringify({ name: button.dataset.validate }),
      });
      const rows = Array.isArray(result) ? result : [];
      const valid = rows.length > 0 && rows.every((row) => row.ok);
      const messages = rows.flatMap((row) => (row.errors || []).map((item) => `${row.path}: ${item}`));
      setActivity(valid
        ? `Static validation passed for ${button.dataset.validate}. Task code was parsed, not executed.`
        : `Static validation reported issues for ${button.dataset.validate}:\n${messages.join("\n") || "Review the returned validation details."}`,
      !valid);
    } catch (error) {
      setActivity(error.message, true);
    } finally {
      button.disabled = false;
      button.textContent = "Validate";
    }
  });

  byId("refresh-catalog").addEventListener("click", refreshWorkspace);

  byId("evaluation-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const taskName = byId("evaluation-name").value.trim();
    const program = byId("program").value;
    const taskContract = byId("task-contract").value;
    const evaluator = byId("evaluator").value;
    if (!taskName || !program.trim() || !taskContract.trim() || !evaluator.trim()) {
      setActivity("Add a task name, task contract, program, and evaluator before checking the evaluation gate. Nothing has been submitted.", true);
      return;
    }
    try {
      await api("/evaluations", {
        method: "POST",
        body: JSON.stringify({
          taskName,
          objective: byId("objective").value,
          taskContract,
          program,
          evaluator,
          context: selectedContext(),
        }),
      });
      setActivity("Evaluation request returned without execution. No request was stored, no candidate code ran, no candidate result was produced, and no provider/API call was made.");
    } catch (error) {
      if (error.status === 423) {
        const gates = error.body && error.body.readiness && error.body.readiness.gates || [];
        const blockers = gates.filter((gate) => !gate.passed).map((gate) => `${gate.label}: ${gate.detail}`);
        setActivity(`Candidate evaluation is blocked. The task request was not stored or executed.\n${blockers.join("\n") || error.message}\n\nNo API key was accepted and no provider call was made.`, true);
      } else {
        setActivity(error.message, true);
      }
    }
  });

  byId("clear-activity").addEventListener("click", () => {
    const node = byId("activity");
    node.className = "activity-empty";
    node.textContent = "Ready. Previews and scaffolding stay on this machine; model execution is disabled here.";
  });

  refreshWorkspace();
})();
