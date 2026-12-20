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
