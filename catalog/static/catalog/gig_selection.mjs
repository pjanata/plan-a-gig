import {catalogPage, filteredSongs} from "./catalog.mjs";

export function setMatchingSelection(selected, rows, checked) {
  for (const row of rows) {
    if (checked) selected.add(row.id);
    else selected.delete(row.id);
  }
}

export function selectionSummary(selected, rows) {
  const count = rows.filter(row => selected.has(row.id)).length;
  return {count, all: rows.length > 0 && count === rows.length, some: count > 0 && count < rows.length};
}

function initialize() {
  const data = document.getElementById("gig-catalog-data");
  if (!data) return;
  const rows = JSON.parse(data.textContent);
  const selected = new Set(rows.filter(row => row.selected).map(row => row.id));
  const form = document.getElementById("gig-songs-form");
  const body = document.querySelector("#gig-song-table tbody");
  const search = document.getElementById("gig-song-search");
  const all = document.getElementById("gig-select-all");
  const summary = document.getElementById("gig-song-summary");
  let sort = "title";
  let page = 1;
  let dirty = false;

  const updateSelectionState = filtered => {
    const state = selectionSummary(selected, filtered);
    all.checked = state.all;
    all.indeterminate = state.some;
    all.disabled = filtered.length === 0;
    summary.textContent = `${selected.size} of ${rows.length} selected; ${filtered.length} matching search.`;
  };

  const render = () => {
    const filtered = filteredSongs(rows, search.value, sort);
    const result = catalogPage(filtered, page);
    page = result.page;
    body.replaceChildren();
    for (const row of result.rows) {
      const tr = document.createElement("tr");
      const selectCell = document.createElement("td");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = selected.has(row.id);
      checkbox.setAttribute("aria-label", `Select ${row.title} (ID ${row.id})`);
      checkbox.addEventListener("change", () => {
        setMatchingSelection(selected, [row], checkbox.checked);
        dirty = true;
        updateSelectionState(filtered);
      });
      selectCell.append(checkbox);
      tr.append(selectCell);
      const titleCell = document.createElement("td");
      const link = document.createElement("a");
      link.href = row.song_url;
      link.textContent = row.title;
      titleCell.append(link);
      tr.append(titleCell);
      for (const value of [row.id, row.sources, row.rehearsals]) {
        const cell = document.createElement("td");
        cell.textContent = value;
        tr.append(cell);
      }
      body.append(tr);
    }
    if (!result.rows.length) {
      const tr = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.textContent = search.value.trim() ? "No matching songs." : "No songs yet.";
      tr.append(cell);
      body.append(tr);
    }
    updateSelectionState(filtered);
    document.getElementById("gig-song-page").textContent = `Page ${page} of ${result.pages}`;
    document.getElementById("gig-song-previous").disabled = page === 1;
    document.getElementById("gig-song-next").disabled = page === result.pages;
    document.querySelectorAll("#gig-song-table [data-sort-column]").forEach(header => {
      header.setAttribute("aria-sort", sort.replace("-", "") === header.dataset.sortColumn
        ? (sort.startsWith("-") ? "descending" : "ascending") : "none");
    });
  };

  form.addEventListener("submit", () => {
    const inputs = document.getElementById("gig-selected-inputs");
    inputs.replaceChildren();
    for (const id of selected) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "songs";
      input.value = String(id);
      inputs.append(input);
    }
    dirty = false;
  });
  window.addEventListener("beforeunload", event => {
    if (dirty) event.preventDefault();
  });
  all.addEventListener("change", () => {
    setMatchingSelection(selected, filteredSongs(rows, search.value, sort), all.checked);
    dirty = true;
    render();
  });
  search.addEventListener("input", () => { page = 1; render(); });
  search.addEventListener("keydown", event => {
    if (event.key === "Enter") event.preventDefault();
  });
  document.getElementById("gig-clear-search").addEventListener("click", () => {
    search.value = "";
    page = 1;
    render();
    search.focus();
  });
  document.getElementById("gig-song-previous").addEventListener("click", () => { page--; render(); });
  document.getElementById("gig-song-next").addEventListener("click", () => { page++; render(); });
  document.querySelectorAll("#gig-song-table [data-sort]").forEach(button => {
    button.addEventListener("click", () => {
      const key = button.dataset.sort;
      sort = sort === key ? `-${key}` : sort === `-${key}` ? key : key === "title" ? key : `-${key}`;
      page = 1;
      render();
    });
  });
  document.getElementById("gig-search-controls").hidden = false;
  document.getElementById("gig-select-all-label").hidden = false;
  document.getElementById("gig-selection-heading").hidden = true;
  document.getElementById("gig-song-pagination").hidden = false;
  render();
}

if (typeof document !== "undefined") initialize();
