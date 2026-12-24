import assert from "node:assert/strict";
import test from "node:test";
import {catalogPage, filteredSongs, frequencyRows} from "../static/catalog/catalog.mjs";

const rows = [
  {id: 1, title: "Alpha", sources: 2, rehearsals: 1, years: {"2023": 1}},
  {id: 2, title: "Beta", sources: 10, rehearsals: 4, years: {"2022": 2, "2023": 2}},
  {id: 3, title: "Gamma", sources: 2, rehearsals: 0, years: {}},
];

test("sorts numeric counts in both directions without mutating loaded data", () => {
  assert.deepEqual(filteredSongs(rows, "", "-sources").map(row => row.id), [2, 1, 3]);
  assert.deepEqual(filteredSongs(rows, "", "sources").map(row => row.id), [1, 3, 2]);
  assert.deepEqual(rows.map(row => row.id), [1, 2, 3]);
});

test("search and paging operate on the whole dataset and clamp a vanished page", () => {
  assert.deepEqual(filteredSongs(rows, "  BETA ").map(row => row.id), [2]);
  assert.deepEqual(catalogPage(filteredSongs(rows, "beta"), 2, 1), {rows: [rows[1]], page: 1, pages: 1});
  assert.deepEqual(catalogPage(rows, 2, 2), {rows: [rows[2]], page: 2, pages: 2});
  assert.deepEqual(catalogPage([], 100), {rows: [], page: 1, pages: 1});
});

test("frequency ranks all songs including zero-rehearsal songs without truncation", () => {
  const many = Array.from({length: 35}, (_, id) => ({
    id, title: `Song ${id}`, sources: id, rehearsals: id, years: {},
  }));
  assert.deepEqual(frequencyRows(rows).map(row => row.id), [2, 1, 3]);
  assert.equal(frequencyRows(many).length, 35);
  assert.equal(frequencyRows(many).at(-1).rehearsals, 0);
});

test("frequency search filters all ranks and retains zero-rehearsal songs", () => {
  assert.deepEqual(frequencyRows(rows, "  GAMMA ").map(row => row.id), [3]);
  assert.deepEqual(frequencyRows(rows, "a").map(row => row.id), [2, 1, 3]);
  assert.deepEqual(frequencyRows(rows, "unmatched"), []);
});

test("read-only catalog renders links and search without requesting candidate data", async () => {
  const node = () => ({
    children: [], listeners: {}, dataset: {}, value: "",
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    addEventListener(name, callback) { this.listeners[name] = callback; },
    setAttribute() {},
  });
  const ids = [
    "catalog", "catalog-table", "song-search", "catalog-summary", "catalog-page",
    "catalog-previous", "catalog-next", "catalog-search", "clear-search", "catalog-data",
  ];
  const nodes = Object.fromEntries(ids.map(id => [id, node()]));
  const body = node();
  nodes["catalog-table"].querySelector = () => body;
  nodes["catalog-table"].querySelectorAll = () => [];
  nodes["catalog-data"].textContent = JSON.stringify([
    {...rows[0], song_url: "/songs/1/"},
  ]);
  const previous = {document: globalThis.document, window: globalThis.window, fetch: globalThis.fetch};
  let fetchCalls = 0;
  globalThis.document = {
    getElementById: id => nodes[id] ?? null,
    createElement: () => node(),
  };
  globalThis.window = {
    location: {search: "", href: "http://example.test/songs/"},
    history: {replaceState() {}},
  };
  globalThis.fetch = () => { fetchCalls++; throw new Error("Unexpected candidate request"); };
  try {
    await import("../static/catalog/catalog.mjs?readonly-test");
    assert.equal(body.children[0].children.length, 4);
    assert.equal(body.children[0].children[0].children[0].href, "/songs/1/");
    assert.equal(fetchCalls, 0);
    nodes["song-search"].value = "missing";
    nodes["song-search"].listeners.input();
    assert.equal(body.children[0].children[0].textContent, "No matching songs.");
    assert.equal(body.children[0].children[0].colSpan, 4);
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  }
});
