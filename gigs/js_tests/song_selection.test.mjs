import assert from "node:assert/strict";
import test from "node:test";
import {catalogPage, filteredSongs} from "../../catalog/static/catalog/catalog.mjs";
import {selectionSummary, setMatchingSelection} from "../../catalog/static/catalog/gig_selection.mjs";

test("select all covers all search matches across pages without changing other songs", () => {
  const rows = Array.from({length: 205}, (_, id) => ({
    id, title: id < 150 ? `Match ${id}` : `Other ${id}`, sources: 0, rehearsals: 0,
  }));
  const selected = new Set([200]);
  const matches = filteredSongs(rows, "match");
  assert.equal(catalogPage(matches, 1).rows.length, 100);
  setMatchingSelection(selected, matches, true);
  assert.equal(selected.size, 151);
  assert.equal(selected.has(149), true);
  assert.deepEqual(selectionSummary(selected, matches), {count: 150, all: true, some: false});
  setMatchingSelection(selected, matches, false);
  assert.deepEqual([...selected], [200]);
});

test("partial and empty matches produce appropriate selection state", () => {
  const rows = [{id: 1}, {id: 2}];
  assert.deepEqual(selectionSummary(new Set([1]), rows), {count: 1, all: false, some: true});
  assert.deepEqual(selectionSummary(new Set([1]), []), {count: 0, all: false, some: false});
});
