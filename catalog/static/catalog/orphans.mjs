import {catalogPage, matchingTitles} from "./catalog.mjs?v=orphan-search-20261224";

const rows = JSON.parse(document.getElementById("orphan-data").textContent);
const input = document.getElementById("orphan-query");
const list = document.getElementById("orphan-list");
const params = new URLSearchParams(window.location.search);
let page = Number(params.get("page") || 1);
input.value = params.get("q") || "";

function render(updateUrl = true) {
  const filtered = matchingTitles(rows, input.value);
  const result = catalogPage(filtered, page);
  page = result.page;
  list.replaceChildren();
  for (const row of result.rows) {
    const item = document.createElement("li");
    if (row.attach_url) {
      const link = document.createElement("a");
      link.href = row.attach_url;
      link.textContent = row.title;
      item.append(link);
    } else {
      item.textContent = row.title;
    }
    item.append(document.createTextNode(` — ${row.year} / ${row.folder}${row.missing ? " (missing)" : ""}`));
    list.append(item);
  }
  if (!result.rows.length) {
    const item = document.createElement("li");
    item.textContent = input.value.trim() ? "No matching orphan sources." : "No orphan sources.";
    list.append(item);
  }
  document.getElementById("orphan-summary").textContent =
    `${filtered.length} source${filtered.length === 1 ? "" : "s"}.`;
  document.getElementById("orphan-page").textContent = `Page ${page} of ${result.pages}`;
  document.getElementById("orphan-previous").disabled = page === 1;
  document.getElementById("orphan-next").disabled = page === result.pages;
  if (updateUrl) {
    const url = new URL(window.location.href);
    url.search = new URLSearchParams({q: input.value, page}).toString();
    window.history.replaceState(null, "", url);
  }
}

document.getElementById("orphan-search").addEventListener("submit", event => {
  event.preventDefault();
  page = 1;
  render();
});
input.addEventListener("input", () => { page = 1; render(); });
document.getElementById("orphan-clear").addEventListener("click", () => {
  input.value = "";
  page = 1;
  render();
  input.focus();
});
document.getElementById("orphan-previous").addEventListener("click", () => { page--; render(); });
document.getElementById("orphan-next").addEventListener("click", () => { page++; render(); });
render(false);
