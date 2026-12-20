const container = document.getElementById("ballot-cards");
const cards = [...document.querySelectorAll(".ballot-card")];
const hideRated = document.getElementById("hide-rated");
const notice = document.getElementById("ballot-notice");
const lockButton = document.getElementById("lock-ballot");
const bulkForm = document.getElementById("bulk-vote-form");
const canVote = container.dataset.canVote === "true";
const pending = new Set();
const failures = new Set(cards.filter(card => card.dataset.state === "error"));
const hideTimers = new WeakMap();
let remaining = Number(container.dataset.remaining);
let total = Number(container.dataset.total);
let queue = Promise.resolve();

function showNotice(message) {
  notice.textContent = message;
  notice.hidden = !message;
}

function updateActions() {
  if (lockButton) {
    lockButton.disabled = pending.size > 0 || failures.size > 0 || remaining > 0 || total === 0;
  }
  if (bulkForm) bulkForm.hidden = remaining === 0;
}

function updateProgress(data) {
  total = data.total;
  remaining = data.remaining;
  document.getElementById("ballot-progress-text").textContent =
    `${data.rated} of ${data.total} rated; ${data.remaining} remaining.`;
  const progress = document.getElementById("ballot-progress");
  progress.setAttribute("aria-valuenow", data.percent);
  const bar = progress.querySelector(".progress-bar");
  bar.style.width = `${data.percent}%`;
  bar.textContent = `${data.percent}%`;
}

function updateVisibility() {
  for (const card of cards) {
    card.hidden = hideRated.checked && card.dataset.state === "saved";
  }
  updateHiddenNotice();
}

function updateHiddenNotice() {
  const count = cards.filter(card => card.hidden).length;
  const hiddenNotice = document.getElementById("hidden-votes-notice");
  hiddenNotice.textContent = `${count} saved card${count === 1 ? "" : "s"} hidden. Uncheck Hide saved votes in these results to show them.`;
  hiddenNotice.hidden = count === 0;
}

async function saveVote(card, body, selected) {
  const fieldset = card.querySelector("fieldset");
  const message = card.querySelector(".vote-message");
  const check = card.querySelector(".vote-check");
  const retry = card.querySelector(".vote-retry");
  const reload = card.querySelector(".vote-reload");
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(card.querySelector("form").action, {
      method: "POST",
      body,
      headers: {Accept: "application/json"},
      credentials: "same-origin",
      signal: controller.signal,
    });
    if (response.redirected) throw new Error("Your session may have expired. Reload and sign in again.");
    const type = response.headers.get("content-type") || "";
    if (!type.includes("application/json")) throw new Error("The server could not save this vote. Please retry.");
    let data;
    try {
      data = await response.json();
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      throw new Error("The server returned an invalid response. Please retry.");
    }
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("The server returned an invalid response. Please retry.");
    }
    if (!response.ok) throw new Error(data.error || "The server could not save this vote. Please retry.");
    if (String(data.rating) !== selected || data.song_id !== Number(body.get("song_id"))
        || !Number.isInteger(data.rated) || !Number.isInteger(data.total)
        || !Number.isInteger(data.remaining) || !Number.isFinite(data.percent)
        || data.rated < 0 || data.remaining < 0 || data.rated + data.remaining !== data.total
        || data.percent < 0 || data.percent > 100) {
      throw new Error("The server returned an invalid response. Please retry.");
    }
    card.dataset.state = "saved";
    check.hidden = false;
    message.classList.remove("text-danger", "text-body-secondary");
    message.classList.add("text-success");
    message.textContent = "Vote saved.";
    retry.hidden = true;
    reload.hidden = true;
    failures.delete(card);
    updateProgress(data);
    hideTimers.set(card, setTimeout(() => {
      if (hideRated.checked && card.dataset.state === "saved") {
        card.hidden = true;
        updateHiddenNotice();
      }
    }, 1200));
  } catch (error) {
    card.dataset.state = "error";
    check.hidden = true;
    message.classList.remove("text-success", "text-body-secondary");
    message.classList.add("text-danger");
    message.textContent = error.name === "AbortError"
      ? "The save timed out. Retry or reload to check the saved vote."
      : error instanceof TypeError
        ? "Could not reach the server. Retry or reload to check the saved vote."
        : error.message;
    retry.hidden = false;
    reload.hidden = false;
    failures.add(card);
  } finally {
    clearTimeout(timeout);
    pending.delete(card);
    fieldset.disabled = !canVote;
    updateActions();
  }
}

function queueVote(card) {
  const form = card.querySelector("form");
  const selected = form.querySelector('input[name="rating"]:checked');
  if (!selected || pending.has(card)) return;
  clearTimeout(hideTimers.get(card));
  const body = new FormData(form);
  pending.add(card);
  failures.delete(card);
  card.dataset.state = "pending";
  card.querySelector(".vote-check").hidden = true;
  const message = card.querySelector(".vote-message");
  message.classList.remove("text-danger", "text-success");
  message.classList.add("text-body-secondary");
  message.textContent = "Saving...";
  card.querySelector(".vote-retry").hidden = true;
  card.querySelector(".vote-reload").hidden = true;
  card.querySelector("fieldset").disabled = true;
  updateActions();
  showNotice("");
  queue = queue.then(() => saveVote(card, body, selected.value));
}

for (const card of cards) {
  const form = card.querySelector("form");
  form.querySelector("fieldset").disabled = !canVote;
  form.addEventListener("change", () => queueVote(card));
  form.querySelector(".vote-retry").addEventListener("click", () => queueVote(card));
}

hideRated.disabled = false;
hideRated.addEventListener("change", updateVisibility);
updateVisibility();
updateActions();
document.getElementById("ballot-loading").hidden = true;

for (const form of document.querySelectorAll("[data-leaves-ballot]")) {
  form.addEventListener("submit", event => {
    if (pending.size || failures.size) {
      event.preventDefault();
      showNotice("Wait for votes to finish saving, or retry or reload any failed vote before continuing.");
    }
  });
}

window.addEventListener("beforeunload", event => {
  if (pending.size || failures.size) event.preventDefault();
});
