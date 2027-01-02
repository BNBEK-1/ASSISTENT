import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildSearch, stem, words } from "../web/search.js";
import { notesFor, reason, TEXT } from "../web/text.js";

const index = JSON.parse(readFileSync(new URL("../web/data/BNBEK-1__scifact-claim-checker.json", import.meta.url)));
const guide = JSON.parse(readFileSync(new URL("../web/guides/BNBEK-1__scifact-claim-checker.json", import.meta.url)));
const search = buildSearch(index);
const guided = buildSearch(index, notesFor(index, guide));
const top = (query, n = 3) => search(query, n).results.map((r) => index.chunks[r.id].name);

test("splits identifiers", () => {
  assert.deepEqual(words("ClaimChecker._get_label_ids"), ["claim", "checker", "get", "label", "ids"]);
  assert.equal(stem("evaluates"), stem("evaluation"));
  assert.equal(stem("tuned"), stem("tune"));
  assert.equal(stem("retrieval") === stem("claims"), false);
});

test("exact name comes first", () => {
  for (const name of ["tune_threshold", "ClaimChecker", "verdict_for_scores", "_tokens"]) {
    assert.equal(top(name)[0], name);
  }
});

test("plain questions put the right function first", () => {
  const cases = {
    "where is the dataset loaded": "load_dataset",
    "how does it retrieve abstracts": "retrieve",
    "how is the threshold tuned": "tune_threshold",
    "how is a verdict decided from scores": "verdict_for_scores",
    "what is the expected label for a claim": "expected_label",
  };
  for (const [query, name] of Object.entries(cases)) {
    assert.equal(top(query)[0], name, `${query} -> ${top(query)}`);
  }
});

test("admits when nothing matches", () => {
  const { results, missing } = search("kubernetes websocket");
  assert.equal(results.length, 0);
  assert.deepEqual(missing, ["kubernetes", "websocket"]);
  assert.equal(search("").results.length, 0);
});

test("flags weak matches", () => {
  assert.equal(search("oauth password claim login").weak, true);
  assert.equal(search("tune_threshold").weak, false);
});

test("explains results", () => {
  assert.equal(reason(search("tune_threshold").results[0], "en"), "Exact name match");
  assert.match(reason(search("dataset loaded").results[0], "en"), /^Name has/);
  assert.match(reason(search("fetch").results[0], "en"), /download \(similar to fetch\)/i);
});

test("understands Hinglish, Hindi and everyday words", () => {
  const cases = {
    "faisla kaise hota hai": "verdict_for_scores", "फैसला": "verdict_for_scores",
    "data kahan se aata hai": "load_dataset", "papers kaise dhoondhta hai": "retrieve",
    "tune_threshold": "tune_threshold", "where is the dataset loaded": "load_dataset",
    "how is the threshold tuned": "tune_threshold",
  };
  for (const [query, name] of Object.entries(cases)) {
    const names = guided(query, 3).results.map((r) => index.chunks[r.id].name);
    assert.equal(names[0], name, `${query} -> ${names}`);
  }
});

test("questions shown on the start page also work in search", () => {
  for (const { title, section } of guide.questions) {
    for (const query of [title.hi, title.en]) {
      const { results, weak } = guided(query, 3);
      const found = results.map((r) => index.chunks[r.id]);
      assert.ok(found.some((c) => c.sha === section), `${query} -> ${found.map((c) => c.name)}`);
      assert.equal(weak, false, `${query} -> weak`);
    }
  }
});

test("every guide entry belongs to current code and has both languages", () => {
  const known = new Set(index.chunks.map((c) => c.sha));
  assert.equal(guide.sections.length, index.chunks.length);
  assert.deepEqual(Object.keys(guide.files).sort(), index.files.map((f) => f.path).sort());
  for (const entry of guide.sections) assert.ok(known.has(entry.sha));
  for (const entry of [...guide.tour, ...guide.questions]) assert.ok(known.has(entry.section));
  for (const entry of [...guide.sections, ...guide.tour, ...guide.questions]) {
    for (const lang of ["hi", "en"]) assert.ok(entry.title[lang] && entry.text[lang]);
  }
  assert.deepEqual(Object.keys(TEXT.hi).sort(), Object.keys(TEXT.en).sort());
});

test("drops explanations when the code has changed", () => {
  const changed = structuredClone(index);
  changed.chunks[0].sha = "different";
  assert.equal(notesFor(changed, guide)[0], undefined);
});

test("every symbol the page asks for is drawn in index.html", () => {
  const page = readFileSync(new URL("../web/index.html", import.meta.url), "utf8");
  const drawn = new Set([...page.matchAll(/<symbol id="i-([\w-]+)"/g)].map((match) => match[1]));
  const script = readFileSync(new URL("../web/app.js", import.meta.url), "utf8");
  const used = [...[...script.matchAll(/icon\("([\w-]+)"\)/g)].map((match) => match[1]), ...guide.tour.map((step) => step.icon),
    ...["top-level", "text", "function", "method", "class"], ...["checking", "good", "bad", "offline"]];
  assert.deepEqual(used.filter((name) => !drawn.has(name)), []);
});
