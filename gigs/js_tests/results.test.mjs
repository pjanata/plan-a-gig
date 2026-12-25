import assert from "node:assert/strict";
import test from "node:test";
import {matchingTitles} from "../../catalog/static/catalog/catalog.mjs";
import {initializeResultsSearch} from "../static/gigs/results.mjs";

test("results search filters all ranked and unranked songs without changing their order", () => {
  const node = () => ({
    listeners: {}, value: "", hidden: false,
    addEventListener(name, callback) { this.listeners[name] = callback; },
    focus() { this.focused = true; },
  });
  const ids = ["results-query", "results-summary", "results-no-match", "results-search", "results-clear"];
  const nodes = Object.fromEntries(ids.map(id => [id, node()]));
  const rows = Array.from({length: 205}, (_, index) => ({
    dataset: {title: index === 204 ? "Late <match>" : `Song ${index}`},
    hidden: false, rank: index === 204 ? null : index + 1,
  }));
  const previous = {document: globalThis.document, window: globalThis.window};
  let url;
  globalThis.document = {
    getElementById: id => nodes[id],
    querySelectorAll: () => rows,
  };
  globalThis.window = {
    location: {search: "?q=  %3CMATCH%3E  ", href: "http://example.test/results/?q=match"},
    history: {replaceState(_state, _title, value) { url = value; }},
  };
  try {
    initializeResultsSearch(matchingTitles);
    assert.equal(rows.filter(row => !row.hidden).length, 1);
    assert.equal(rows[204].hidden, false);
    assert.equal(rows[204].rank, null);
    assert.equal(nodes["results-summary"].textContent, "1 song.");
    nodes["results-query"].value = "song 12";
    nodes["results-query"].listeners.input();
    assert.deepEqual(rows.filter(row => !row.hidden).map(row => row.rank), [
      13, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130,
    ]);
    assert.equal(url.searchParams.get("q"), "song 12");
    nodes["results-query"].value = "no match";
    nodes["results-query"].listeners.input();
    assert.equal(nodes["results-no-match"].hidden, false);
    assert.equal(nodes["results-summary"].textContent, "0 songs.");
    nodes["results-clear"].listeners.click();
    assert.equal(rows.filter(row => !row.hidden).length, 205);
    assert.equal(nodes["results-no-match"].hidden, true);
    assert.equal(nodes["results-query"].focused, true);
    assert.equal(url.searchParams.has("q"), false);
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  }
});
