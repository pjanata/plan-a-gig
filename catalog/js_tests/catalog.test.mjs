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
  assert.deepEqual(filteredSongs(rows, "", "-rehearsals").map(row => row.id), [2, 1, 3]);
  assert.deepEqual(filteredSongs(rows, "", "rehearsals").map(row => row.id), [3, 1, 2]);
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

test("frequency chart omits x-axis tick labels while retaining gridlines and song totals", async () => {
  const node = (tagName = "") => ({
    tagName, children: [], attributes: {}, listeners: {}, style: {}, value: "",
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    addEventListener(name, callback) { this.listeners[name] = callback; },
    setAttribute(name, value) { this.attributes[name] = value; },
  });
  const ids = [
    "catalog-data", "frequency-svg", "frequency-legend", "frequency-tooltip",
    "frequency-count", "frequency-empty", "frequency-query", "frequency-search", "frequency-clear",
  ];
  const nodes = Object.fromEntries(ids.map(id => [id, node()]));
  nodes["catalog-data"].textContent = JSON.stringify(rows);
  const previous = {document: globalThis.document, window: globalThis.window};
  globalThis.document = {
    getElementById: id => nodes[id] ?? null,
    createElement: name => node(name),
    createElementNS: (_namespace, name) => node(name),
    createTextNode: text => ({textContent: text}),
  };
  globalThis.window = {
    location: {search: "", href: "http://example.test/frequency/"},
    history: {replaceState() {}},
  };
  try {
    await import("../static/catalog/catalog.mjs?frequency-test");
    const svg = nodes["frequency-svg"];
    assert.equal(svg.children.filter(child => child.tagName === "line").length, 5);
    assert.deepEqual(svg.children.filter(child => child.tagName === "text").map(child => child.textContent), [4, 1, 0]);
    nodes["frequency-query"].value = "alpha";
    nodes["frequency-query"].listeners.input();
    assert.equal(svg.children.filter(child => child.tagName === "line").length, 5);
    assert.deepEqual(svg.children.filter(child => child.tagName === "text").map(child => child.textContent), [1]);
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  }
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

test("orphan search covers every page and preserves safe attach links and missing indicators", async () => {
  const node = () => ({
    children: [], listeners: {}, value: "", textContent: "", disabled: false,
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    addEventListener(name, callback) { this.listeners[name] = callback; },
    focus() { this.focused = true; },
  });
  const ids = [
    "orphan-data", "orphan-query", "orphan-list", "orphan-summary", "orphan-page",
    "orphan-previous", "orphan-next", "orphan-search", "orphan-clear",
  ];
  const nodes = Object.fromEntries(ids.map(id => [id, node()]));
  nodes["orphan-data"].textContent = JSON.stringify(Array.from({length: 205}, (_, id) => ({
    id, title: id === 204 ? "Late <match>.mp3" : `Track ${id}`, year: "2023",
    folder: "Session & rehearsal", missing: id === 204, attach_url: `/orphans/${id}/`,
  })));
  const previous = {document: globalThis.document, window: globalThis.window};
  let url;
  globalThis.document = {
    getElementById: id => nodes[id] ?? null,
    createElement: () => node(),
    createTextNode: text => ({textContent: text}),
  };
  globalThis.window = {
    location: {search: "", href: "http://example.test/orphans/"},
    history: {replaceState(_state, _title, value) { url = value; }},
  };
  try {
    await import("../static/catalog/orphans.mjs?test");
    assert.equal(nodes["orphan-list"].children.length, 100);
    assert.equal(nodes["orphan-page"].textContent, "Page 1 of 3");
    nodes["orphan-next"].listeners.click();
    assert.equal(nodes["orphan-page"].textContent, "Page 2 of 3");
    nodes["orphan-query"].value = "  <MATCH>  ";
    nodes["orphan-query"].listeners.input();
    assert.equal(nodes["orphan-list"].children.length, 1);
    const item = nodes["orphan-list"].children[0];
    assert.equal(item.children[0].href, "/orphans/204/");
    assert.equal(item.children[0].textContent, "Late <match>.mp3");
    assert.equal(item.children[1].textContent, " — 2023 / Session & rehearsal (missing)");
    assert.equal(nodes["orphan-summary"].textContent, "1 source.");
    assert.equal(nodes["orphan-page"].textContent, "Page 1 of 1");
    assert.equal(url.searchParams.get("q"), "  <MATCH>  ");
    nodes["orphan-query"].value = "absent";
    nodes["orphan-query"].listeners.input();
    assert.equal(nodes["orphan-list"].children[0].textContent, "No matching orphan sources.");
    nodes["orphan-clear"].listeners.click();
    assert.equal(nodes["orphan-list"].children.length, 100);
    assert.equal(nodes["orphan-summary"].textContent, "205 sources.");
    assert.equal(nodes["orphan-query"].focused, true);
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  }
});
