const titleOrder = (a, b) => a.title.localeCompare(b.title) || a.id - b.id;

export function matchingTitles(rows, query = "") {
  const text = query.trim().toLocaleLowerCase();
  return rows.filter(row => row.title.toLocaleLowerCase().includes(text));
}

export function filteredSongs(rows, query = "", sort = "title") {
  const filtered = matchingTitles(rows, query);
  const descending = sort.startsWith("-");
  const key = descending ? sort.slice(1) : sort;
  return filtered.sort((a, b) => {
    if (key === "title") return (descending ? -1 : 1) * titleOrder(a, b);
    return (descending ? -1 : 1) * (a[key] - b[key]) || titleOrder(a, b);
  });
}

export function catalogPage(rows, page, size = 100) {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const current = Math.min(pages, Math.max(1, Number.isInteger(page) ? page : 1));
  return {rows: rows.slice((current - 1) * size, current * size), page: current, pages};
}

export function frequencyRows(rows, query = "") {
  return filteredSongs(rows, query, "-rehearsals");
}

const svgElement = (name, attributes = {}, text) => {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
};

function renderFrequency(rows, query = "") {
  const svg = document.getElementById("frequency-svg");
  if (!svg) return;
  const selected = frequencyRows(rows, query);
  const legend = document.getElementById("frequency-legend");
  const tooltip = document.getElementById("frequency-tooltip");
  document.getElementById("frequency-count").textContent =
    `${selected.length} of ${rows.length} song${rows.length === 1 ? "" : "s"} shown.`;
  tooltip.hidden = true;
  svg.replaceChildren();
  legend.replaceChildren();
  const empty = document.getElementById("frequency-empty");
  empty.hidden = selected.length !== 0;
  empty.textContent = rows.length ? "No matching songs." : "No songs to display.";
  svg.style.display = selected.length ? "" : "none";
  if (!selected.length) return;

  const allYears = [...new Set(rows.flatMap(row => Object.keys(row.years)))].sort();
  const years = [...new Set(selected.flatMap(row => Object.keys(row.years)))].sort();
  const colors = new Map(allYears.map((year, index) => [
    year, year === "Unknown" ? "#6c757d" : `hsl(${(index * 137.508) % 360} 55% 42%)`,
  ]));
  for (const year of years) {
    const item = document.createElement("span");
    const swatch = document.createElement("span");
    swatch.className = "year-swatch";
    swatch.style.backgroundColor = colors.get(year);
    item.append(swatch, document.createTextNode(year));
    legend.append(item);
  }

  const width = 1000;
  const left = 270;
  const barWidth = 660;
  const maximum = Math.max(1, selected[0].rehearsals);
  const rowHeight = 22;
  const barHeight = 15;
  svg.setAttribute("viewBox", `0 0 ${width} ${selected.length * rowHeight + 50}`);
  for (let index = 0; index <= 4; index++) {
    const value = maximum * index / 4;
    const x = left + barWidth * index / 4;
    svg.append(svgElement("line", {x1: x, x2: x, y1: 25, y2: selected.length * rowHeight + 25, stroke: "#dee2e6"}));
    svg.append(svgElement("text", {x, y: 16, "text-anchor": "middle", "font-size": 12}, Number(value.toFixed(1))));
  }

  selected.forEach((row, index) => {
    const y = index * rowHeight + 30;
    const label = svgElement("text", {x: left - 10, y: y + 12, "text-anchor": "end", "font-size": 13},
      row.title.length > 34 ? row.title.slice(0, 31) + "..." : row.title);
    label.append(svgElement("title", {}, row.title));
    const link = svgElement("a", {href: row.song_url, "aria-label": row.title, class: "frequency-song-link"});
    link.append(label);
    svg.append(link);
    let offset = 0;
    for (const year of years) {
      const count = row.years[year] || 0;
      if (!count) continue;
      const segment = svgElement("rect", {
        x: left + offset / maximum * barWidth, y, width: count / maximum * barWidth,
        height: barHeight, fill: colors.get(year), tabindex: 0,
        "aria-describedby": "frequency-tooltip",
        "aria-label": `${row.title}: ${year}, ${count} rehearsals; total ${row.rehearsals}`,
      });
      const text = `${row.title} | ${year}: ${count} rehearsal${count === 1 ? "" : "s"} | Total: ${row.rehearsals}`;
      const showTooltip = event => {
        tooltip.textContent = text;
        tooltip.hidden = false;
        const box = segment.getBoundingClientRect();
        const x = event.clientX ?? box.left;
        const y = event.clientY ?? box.bottom;
        tooltip.style.left = `${Math.max(8, Math.min(x + 12, window.innerWidth - tooltip.offsetWidth - 8))}px`;
        tooltip.style.top = `${Math.max(8, Math.min(y + 12, window.innerHeight - tooltip.offsetHeight - 8))}px`;
      };
      segment.addEventListener("pointermove", showTooltip);
      segment.addEventListener("focusin", showTooltip);
      segment.addEventListener("pointerleave", () => {
        if (document.activeElement !== segment) tooltip.hidden = true;
      });
      segment.addEventListener("blur", () => { tooltip.hidden = true; });
      segment.addEventListener("keydown", event => {
        if (event.key === "Escape") tooltip.hidden = true;
      });
      svg.append(segment);
      offset += count;
    }
    svg.append(svgElement("text", {x: left + row.rehearsals / maximum * barWidth + 8, y: y + 12, "font-size": 13}, row.rehearsals));
  });
}

function initializeFrequency(rows) {
  const search = document.getElementById("frequency-query");
  const form = document.getElementById("frequency-search");
  search.value = new URLSearchParams(window.location.search).get("q") || "";
  const render = (updateUrl = true) => {
    renderFrequency(rows, search.value);
    if (updateUrl) {
      const url = new URL(window.location.href);
      if (search.value) url.searchParams.set("q", search.value);
      else url.searchParams.delete("q");
      window.history.replaceState(null, "", url);
    }
  };
  form.addEventListener("submit", event => { event.preventDefault(); render(); });
  search.addEventListener("input", () => render());
  document.getElementById("frequency-clear").addEventListener("click", () => {
    search.value = "";
    render();
    search.focus();
  });
  render(false);
}

function initializeCatalog(rows) {
  const section = document.getElementById("catalog");
  if (!section) {
    initializeFrequency(rows);
    return;
  }
  const table = document.getElementById("catalog-table");
  const showCandidates = Boolean(section.dataset.candidatesUrl);
  table.catalogData = rows;
  const body = table.querySelector("tbody");
  const input = document.getElementById("song-search");
  const params = new URLSearchParams(window.location.search);
  const allowedSorts = ["title", "-title", "sources", "-sources", "rehearsals", "-rehearsals"];
  let sort = allowedSorts.includes(params.get("sort")) ? params.get("sort") : "title";
  let page = Number(params.get("page") || 1);
  input.value = params.get("q") || "";
  let counts = null;
  let loading = false;

  const render = (updateUrl = true) => {
    const filtered = filteredSongs(table.catalogData, input.value, sort);
    const result = catalogPage(filtered, page);
    page = result.page;
    body.replaceChildren();
    for (const row of result.rows) {
      const tr = document.createElement("tr");
      const title = document.createElement("td");
      const link = document.createElement("a");
      link.href = showCandidates ? row.detail_url : row.song_url;
      link.textContent = row.title;
      title.append(link);
      tr.append(title);
      for (const value of [row.id, row.sources, row.rehearsals]) {
        const cell = document.createElement("td");
        cell.textContent = value;
        tr.append(cell);
      }
      if (showCandidates) {
        const cell = document.createElement("td");
        if (counts && counts[row.id]) {
          const link = document.createElement("a");
          link.href = row.candidates_url;
          link.className = "badge text-bg-warning";
          link.textContent = `${counts[row.id]} unattached candidate${counts[row.id] === 1 ? "" : "s"}`;
          cell.append(link);
        } else {
          cell.textContent = counts ? "0" : "Not loaded";
        }
        tr.append(cell);
      }
      body.append(tr);
    }
    if (!result.rows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = showCandidates ? 5 : 4;
      td.textContent = input.value.trim() ? "No matching songs." : "No songs yet.";
      tr.append(td);
      body.append(tr);
    }
    for (const header of table.querySelectorAll("[data-sort-column]")) {
      header.setAttribute("aria-sort", sort.replace("-", "") === header.dataset.sortColumn
        ? (sort.startsWith("-") ? "descending" : "ascending") : "none");
    }
    document.getElementById("catalog-summary").textContent = `${filtered.length} song${filtered.length === 1 ? "" : "s"}.`;
    document.getElementById("catalog-page").textContent = `Page ${page} of ${result.pages}`;
    document.getElementById("catalog-previous").disabled = page === 1;
    document.getElementById("catalog-next").disabled = page === result.pages;
    if (updateUrl) {
      const url = new URL(window.location.href);
      url.search = new URLSearchParams({q: input.value, sort, page}).toString();
      window.history.replaceState(null, "", url);
    }
  };
  table.querySelectorAll("[data-sort]").forEach(button => {
    button.addEventListener("click", () => {
      const key = button.dataset.sort;
      sort = sort === key ? `-${key}` : sort === `-${key}` ? key : key === "title" ? key : `-${key}`;
      page = 1;
      render();
    });
  });
  document.getElementById("catalog-search").addEventListener("submit", event => {
    event.preventDefault();
    page = 1;
    render();
  });
  input.addEventListener("input", () => { page = 1; render(); });
  document.getElementById("clear-search").addEventListener("click", () => { input.value = ""; page = 1; render(); });
  document.getElementById("catalog-previous").addEventListener("click", () => { page--; render(); });
  document.getElementById("catalog-next").addEventListener("click", () => { page++; render(); });

  const loadCandidates = async () => {
    if (loading) return;
    loading = true;
    const status = document.getElementById("candidate-status");
    const retry = document.getElementById("retry-candidates");
    retry.hidden = true;
    status.textContent = "Loading unattached candidate counts...";
    try {
      const response = await fetch(section.dataset.candidatesUrl, {headers: {Accept: "application/json"}, credentials: "same-origin"});
      if (!response.ok || response.redirected) throw new Error("Candidate request failed.");
      const data = await response.json();
      if (!data.counts || typeof data.counts !== "object" || Array.isArray(data.counts)
          || Object.values(data.counts).some(value => !Number.isInteger(value) || value < 0)) {
        throw new Error("Invalid candidate response.");
      }
      counts = data.counts;
      status.textContent = "Candidate counts (matches above 70%) loaded. Sorting and search use this data without another request.";
      render(false);
    } catch {
      status.textContent = "Could not load candidate counts. Sorting, search, and rehearsal counts remain available; retry to load candidates.";
      retry.hidden = false;
    } finally {
      loading = false;
    }
  };
  render(false);
  if (showCandidates) {
    document.getElementById("retry-candidates").addEventListener("click", loadCandidates);
    loadCandidates();
  }
}

if (typeof document !== "undefined") {
  const data = document.getElementById("catalog-data");
  if (data) initializeCatalog(JSON.parse(data.textContent));
}
