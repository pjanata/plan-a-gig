export function initializeResultsSearch(matchingTitles) {
  const rows = [...document.querySelectorAll(".results-song")]
    .map(element => ({title: element.dataset.title, element}));
  const input = document.getElementById("results-query");
  input.value = new URLSearchParams(window.location.search).get("q") || "";

  function render(updateUrl = true) {
    const matches = new Set(matchingTitles(rows, input.value));
    for (const row of rows) row.element.hidden = !matches.has(row);
    document.getElementById("results-summary").textContent =
      `${matches.size} song${matches.size === 1 ? "" : "s"}.`;
    document.getElementById("results-no-match").hidden = !rows.length || matches.size > 0;
    if (updateUrl) {
      const url = new URL(window.location.href);
      if (input.value) url.searchParams.set("q", input.value);
      else url.searchParams.delete("q");
      window.history.replaceState(null, "", url);
    }
  }

  document.getElementById("results-search").addEventListener("submit", event => {
    event.preventDefault();
    render();
  });
  input.addEventListener("input", () => render());
  document.getElementById("results-clear").addEventListener("click", () => {
    input.value = "";
    render();
    input.focus();
  });
  render(false);
}
