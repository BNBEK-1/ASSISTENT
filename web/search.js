// BM25 search over code sections, with exact-name boosts and plain reasons for each result.
const STOP = new Set(("a an and are as at be by can code do does file files find for from function get how i in is it me " +
  "of on or project show that the this to used uses using what when where which who why with work works " +
  "kya kaise kahan kyun kab kaun ye yeh wo hai hain ho hota hoti hote ka ki ke ko se mein me par aur karta karti karte karo kar kiya aata aati aate jata jati jate milta milti milte pata na nahi to ya theek kaam " +
  "its if we know isn t s there about happen happens come comes " +
  "क्या कैसे कहाँ है हैं होता होती का की के को से में").split(" "));
// Everyday words, English and Hinglish, that code usually spells differently.
const SIMILAR = [
  "login signin auth authenticate password", "delete remove hatana mitana", "download fetch laana", "save store write rakhna",
  "error exception fail galti", "start run main shuru chalana", "show display render dikhana", "search find retrieve dhoondhna khojna",
  "check verify validate jaanch", "result verdict faisla nateeja", "test evaluate score parakhna", "load read padhna", "create make build banana",
  "settings config options",
].map((group) => group.split(" "));
const WEIGHTS = { name: 4, also: 3, parent: 2, path: 2, doc: 2, plain: 1.5, body: 1 };
const SIMILAR_WEIGHT = 0.5;
const K1 = 1.2, B = 0.75;

// "evaluates", "evaluated" and "evaluate" should meet at the same stem.
export function stem(word) {
  if (word.length < 5) return word.replace(/([^s])s$/, "$1").replace(/(..)e$/, "$1");
  if (/h(ta|ti|te|na|ne|ni)$/.test(word)) return word.slice(0, -2); // Hinglish verbs: dhoondhna, dhoondhta
  return word.replace(/(ations?|ings?|ed|es|s)$/, "").replace(/(at)?e$/, "").replace(/at$/, "");
}

export function words(text) {
  return (text.match(/[\p{L}\p{M}\p{N}_]+/gu) ?? []).flatMap((token) =>
    token.replace(/([\p{Ll}\p{N}])(\p{Lu})/gu, "$1_$2").toLowerCase().split("_").filter(Boolean));
}

const similarTo = new Map();
for (const group of SIMILAR) {
  for (const word of group) similarTo.set(stem(word), group.filter((other) => other !== word).map((w) => [stem(w), w]));
}

// notes[id] may hold { plain, also }: a simple explanation and extra search words for a section.
export function buildSearch(index, notes = []) {
  const postings = new Map();
  const lengths = [];
  index.chunks.forEach((chunk, id) => {
    const file = index.files[chunk.file];
    const fields = {
      name: chunk.name, parent: chunk.parent, path: file.path, doc: chunk.doc,
      plain: notes[id]?.plain ?? "", also: notes[id]?.also ?? "",
      body: file.lines.slice(chunk.start - 1, chunk.end).join("\n"),
    };
    const counts = new Map();
    let length = 0;
    for (const [field, text] of Object.entries(fields)) {
      for (const word of words(text)) {
        const key = stem(word);
        const entry = counts.get(key) ?? { tf: 0, fields: new Set() };
        entry.tf += WEIGHTS[field];
        entry.fields.add(field);
        counts.set(key, entry);
        length += WEIGHTS[field];
      }
    }
    lengths.push(length);
    for (const [key, entry] of counts) {
      if (!postings.has(key)) postings.set(key, new Map());
      postings.get(key).set(id, entry);
    }
  });
  const average = lengths.reduce((a, b) => a + b, 0) / (lengths.length || 1) || 1;

  return function search(query, limit = 20) {
    const all = [...new Set(words(query))];
    const useful = all.filter((word) => !STOP.has(word));
    const terms = new Map((useful.length ? useful : all).map((word) => [stem(word), word]));
    const identifiers = new Set((query.match(/[\p{L}\p{M}\p{N}_]+/gu) ?? []).map((t) => t.toLowerCase()));
    const hits = new Map();
    const missing = [];
    for (const [key, word] of terms) {
      const options = [[key, "", 1], ...(similarTo.get(key) ?? []).map(([k, w]) => [k, w, SIMILAR_WEIGHT])];
      const best = new Map(); // each section keeps its strongest way of matching this word
      for (const [option, via, weight] of options) {
        const found = postings.get(option);
        if (!found) continue;
        const idf = Math.log(1 + (lengths.length - found.size + 0.5) / (found.size + 0.5));
        for (const [id, { tf, fields }] of found) {
          const named = fields.has("name");
          // The place that defines something beats places that mention it.
          const score = weight * idf * ((tf * (K1 + 1)) / (tf + K1 * (1 - B + B * lengths[id] / average)) + (named ? 1 : 0));
          if (score > (best.get(id)?.score ?? 0)) best.set(id, { score, word, via, named });
        }
      }
      if (!best.size) missing.push(word);
      for (const [id, match] of best) {
        const hit = hits.get(id) ?? { id, score: 0, matched: [] };
        hit.score += match.score;
        hit.matched.push(match);
        hits.set(id, hit);
      }
    }
    for (const hit of hits.values()) {
      const name = index.chunks[hit.id].name.toLowerCase();
      // Common words such as "get" only count as a name when they are the whole query.
      hit.exact = Boolean(name) && identifiers.has(name) && (!STOP.has(name) || identifiers.size === 1);
      hit.coverage = hit.matched.length / terms.size;
      hit.score = hit.score * (0.5 + 0.5 * hit.coverage) + (hit.exact ? 10 : 0);
    }
    const results = [...hits.values()]
      .sort((a, b) => b.score - a.score || a.id - b.id).slice(0, limit);
    const best = results.reduce((most, r) => Math.max(most, r.exact ? 1 : r.coverage), 0);
    return { results, missing, weak: results.length > 0 && best <= 0.5 };
  };
}
