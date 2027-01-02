import { buildSearch } from "./search.js";
import { notesFor, reason, TEXT } from "./text.js";

const $ = (id) => document.getElementById(id);
const make = (tag, className, ...content) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...content); // strings become text nodes, so repository text stays inert
  return node;
};
const button = (className, content, action) => {
  const node = make("button", className, ...[content].flat());
  node.type = "button";
  node.addEventListener("click", action);
  return node;
};

const SVG = "http://www.w3.org/2000/svg";
const icon = (name) => { // the drawings are in index.html
  const svg = document.createElementNS(SVG, "svg"), use = document.createElementNS(SVG, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
};

let catalog, index, guide, notes, search;
let lang = remembered("lang") ?? (/^hi|-IN$/i.test(navigator.language) ? "hi" : "en");
let codeOpen = false, shownFile = null, current = null;
const checks = new Map();

function remembered(key) { try { return localStorage.getItem(`lineproof-${key}`); } catch { return null; } }
function remember(key, value) { try { localStorage.setItem(`lineproof-${key}`, value); } catch { /* private mode */ } }

// ---------- address: every screen has its own link, so Back works ----------

const state = () => new URLSearchParams(location.hash.slice(1));

function go(changes, replace = false) {
  const next = new URLSearchParams({ repo: index.repo, ...changes });
  if (`#${next}` === location.hash) return show();
  history[replace ? "replaceState" : "pushState"](null, "", `#${next}`);
  return show();
}

async function show() {
  const link = state();
  const row = catalog.find((r) => r.repo === link.get("repo")) ?? catalog[0];
  if (index?.repo !== row.repo) await load(row);
  $("repo").value = row.repo;
  if (document.activeElement !== $("query")) $("query").value = link.get("q") ?? "";
  $("problem").hidden = true;

  const step = link.has("tour") ? guide?.tour[Number(link.get("tour")) - 1] : null;
  const question = link.has("ask") ? guide?.questions[Number(link.get("ask")) - 1] : null;
  const lesson = step ?? question;
  const lessonId = lesson ? index.chunks.findIndex((c) => c.sha === lesson.section) : -1;
  const listing = lessonId < 0 && (link.has("q") || link.has("part") || link.has("all"));

  $("home").hidden = lessonId >= 0 || listing;
  $("list").hidden = !listing;
  $("reader").hidden = !$("home").hidden;
  document.querySelector("main").classList.toggle("split", listing);
  document.querySelector("main").classList.toggle("reading", link.has("part"));

  if (lessonId >= 0) showLesson(lesson, lessonId, step ? Number(link.get("tour")) : 0);
  else if (listing) showList(link);
  else showHome();
}

// ---------- start page ----------

function showHome() {
  const t = TEXT[lang];
  const home = $("home");
  const about = guide?.about[lang] ?? (index.about || t.noAbout);
  const actions = make("div", "actions");
  if (guide) actions.append(button("primary", [t.startTour, icon("next")], () => go({ tour: 1 })));
  actions.append(button(guide ? "plain-button" : "primary", t.seeAll, () => go({ all: 1 })));

  const intro = make("div", "",
    make("h1", "", guide ? guide.headline[lang] : index.repo.split("/")[1]),
    make("p", "about", ...(guide ? [] : [make("span", "kicker", t.noGuide)]), make("span", "", about)),
    actions,
  );
  home.replaceChildren(make("div", "hero", intro, $("picture").content.cloneNode(true)));
  if (guide) {
    const steps = make("ol", "steps", ...guide.tour.map((s, i) =>
      make("li", "", button("", [icon(s.icon ?? index.chunks.find((c) => c.sha === s.section).kind), make("span", "", make("b", "", `${i + 1}. `), s.title[lang])], () => go({ tour: i + 1 })))));
    const asks = make("ol", "asks", ...guide.questions.map((q, i) =>
      make("li", "", button("", [q.title[lang], icon("next")], () => go({ ask: i + 1 })))));
    const parts = make("ul", "parts");
    index.files.forEach((f, number) => {
      if (!guide.files[f.path]) return;
      const first = index.chunks.findIndex((c) => c.file === number);
      parts.append(make("li", "", button("", [icon("file"), make("span", "", make("code", "", f.path), guide.files[f.path][lang])], () => go({ all: 1, part: first }))));
    });
    home.append(
      make("section", "flow", make("h2", "", t.how), steps),
      make("div", "columns", make("section", "", make("h2", "", t.ask), asks), make("section", "", make("h2", "", t.parts), parts)),
      make("p", "know", icon("know"), make("span", "", make("b", "", `${t.know}: `), guide.limits[lang])),
    );
  } else {
    home.append(make("p", "kicker", t.facts(index.files.length, index.chunks.length)));
  }
  home.scrollTop = 0;
  current = null;
}

// ---------- list and search ----------

function codeName(chunk) {
  if (!chunk.name) return TEXT[lang][chunk.kind === "text" ? "plainText" : "topLevel"];
  const name = chunk.parent ? `${chunk.parent}.${chunk.name}` : chunk.name;
  return chunk.kind === "class" ? `class ${name}` : `${name}()`;
}

function resultItem(id, why) {
  const chunk = index.chunks[id], note = notes[id];
  const range = chunk.start === chunk.end ? chunk.start : `${chunk.start}-${chunk.end}`;
  const place = why ? `${index.files[chunk.file].path}:${range}` : `${TEXT[lang].lines} ${range}`;
  const node = button("result", [
    icon(chunk.kind),
    make("span", "name", note?.title[lang] ?? codeName(chunk)),
    make("span", "where", note ? `${codeName(chunk)}, ${place}` : place),
    ...(why || (!note && chunk.doc) ? [make("span", "why", why || chunk.doc)] : []),
  ], () => go({ ...keepList(), part: id }));
  node.dataset.id = id;
  return make("li", "", node);
}

const keepList = () => (state().get("q") ? { q: state().get("q") } : { all: 1 });

let listed = "";
function showList(link) {
  const t = TEXT[lang], query = (link.get("q") ?? "").trim(), list = $("results");
  let best = null;
  const key = JSON.stringify([index.repo, lang, query]);
  if (query) {
    const { results, missing, weak } = search(query);
    const absent = missing.length ? ` ${t.missing(missing.join(", "))}` : "";
    if (key !== listed) {
      $("status").textContent = !results.length ? `${t.none}${absent} ${t.tryOther}` : `${weak ? t.weak : t.matches(results.length)}${absent}`;
      list.replaceChildren(...results.map((hit) => resultItem(hit.id, reason(hit, lang))));
    }
    best = results[0]?.id ?? null;
  } else if (key !== listed) {
    $("status").textContent = t.sections(index.chunks.length);
    list.replaceChildren();
    index.files.forEach((file, number) => {
      const about = guide?.files[file.path]?.[lang];
      list.append(make("li", "file", icon("file"), make("code", "", file.path), ...(about ? [make("span", "", about)] : [])));
      index.chunks.forEach((chunk, id) => { if (chunk.file === number) list.append(resultItem(id)); });
    });
  }
  if (key !== listed) $("list").scrollTop = 0;
  listed = key;

  const wanted = link.has("part") ? Number(link.get("part")) : best;
  document.querySelectorAll(".result").forEach((b) => b.setAttribute("aria-current", String(Number(b.dataset.id) === wanted)));
  if (wanted === null || !index.chunks[wanted]) {
    $("lesson").replaceChildren(make("p", "empty", query ? t.noCode : t.pick));
    $("source").hidden = true;
    current = null;
    return;
  }
  const note = notes[wanted], chunk = index.chunks[wanted];
  $("lesson").replaceChildren(
    button("leave", [icon("back"), t.results], () => go(keepList())),
    make("p", "kicker", icon(chunk.kind), make("code", "", note ? codeName(chunk) : index.files[chunk.file].path)),
    make("h1", "", note?.title[lang] ?? codeName(chunk)),
    ...(note ? [make("p", "say", note.text[lang]), make("p", "small", t.byAi)] : chunk.doc ? [make("p", "say", chunk.doc)] : []),
  );
  showSource(wanted, !note);
}

// ---------- tour steps and answers ----------

function showLesson(lesson, id, step) {
  const t = TEXT[lang], total = guide.tour.length;
  const parts = [button("leave", [icon("back"), t.home], () => go({}))];
  if (step) {
    const bar = make("div", "progress", ...guide.tour.map((_, i) => make("i", i < step ? "done" : "")));
    bar.setAttribute("aria-hidden", "true");
    parts.push(bar);
  }
  parts.push(make("p", "kicker", icon(step ? lesson.icon ?? index.chunks[id].kind : "ask"), step ? t.step(step, total) : t.answer), make("h1", "", lesson.title[lang]),
    make("p", "say", lesson.text[lang]));
  if (step) {
    parts.push(make("div", "turn",
      ...(step > 1 ? [button("plain-button", t.back, () => go({ tour: step - 1 }))] : []),
      button("primary", step < total ? t.next : t.finish, () => go(step < total ? { tour: step + 1 } : {}))));
  }
  parts.push(make("p", "small", t.byAi));
  $("lesson").replaceChildren(...parts);
  showSource(id, false);
}

// ---------- source code ----------

const TOKEN = /("""|''')|(#.*)|([rbfu]{0,2}"(?:\\.|[^"\\])*"|[rbfu]{0,2}'(?:\\.|[^'\\])*')|\b(False|None|True|and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield)\b/gi;

function paint(lines) {
  let quote = null; // set while inside a triple-quoted string
  return lines.map((text) => {
    const parts = document.createDocumentFragment();
    let at = 0;
    const push = (end, kind) => {
      if (end > at) parts.append(kind ? make("span", kind, text.slice(at, end)) : text.slice(at, end));
      at = end;
    };
    while (at < text.length) {
      if (quote) {
        const end = text.indexOf(quote, at);
        push(end < 0 ? text.length : end + 3, "s");
        if (end >= 0) quote = null;
        continue;
      }
      TOKEN.lastIndex = at;
      const match = TOKEN.exec(text);
      if (!match) { push(text.length); break; }
      push(match.index);
      if (match[1]) {
        const end = text.indexOf(match[1], at + 3);
        if (end < 0) quote = match[1];
        push(end < 0 ? text.length : end + 3, "s");
      } else {
        const keyword = match[4] && /^(False|None|True|[a-z]+)$/.test(match[4]);
        push(at + match[0].length, match[2] ? "c" : match[3] ? "s" : keyword ? "k" : "");
      }
    }
    return parts;
  });
}

function showSource(id, alwaysOpen) {
  const chunk = index.chunks[id], file = index.files[chunk.file];
  const changed = current !== id;
  current = id;
  $("source").hidden = false;
  $("toggle").hidden = alwaysOpen;
  $("path").textContent = `${file.path}:${chunk.start}-${chunk.end}`;
  $("github").href = `${index.url}/blob/${index.commit}/${encodePath(file.path)}#L${chunk.start}-L${chunk.end}`;
  if (shownFile !== file) {
    $("code").replaceChildren(make("div", "lines", ...paint(file.lines).map((content, i) =>
      make("div", "line", make("span", "number", String(i + 1)), make("span", "", content)))));
    shownFile = file;
  }
  [...$("code").firstChild.children].forEach((row, i) =>
    row.classList.toggle("cited", i + 1 >= chunk.start && i + 1 <= chunk.end));
  if (changed) $("reader").scrollTop = 0;
  revealCode(alwaysOpen || codeOpen);
  showCheck(file, chunk);
}

function revealCode(open) {
  $("code").hidden = !open;
  $("path").hidden = !open;
  $("toggle").replaceChildren(icon("code"), TEXT[lang][open ? "hideCode" : "showCode"]);
  $("toggle").setAttribute("aria-expanded", String(open));
  if (open && current !== null) {
    $("code").scrollTo({ top: $("code").firstChild.children[index.chunks[current].start - 1].offsetTop - 50, left: 0 });
  }
}

const encodePath = (path) => path.split("/").map(encodeURIComponent).join("/");

// ---------- checking against GitHub ----------

// Download the file at the pinned commit and compute git's own hash for it.
async function matchesGitHub(repo, file) {
  const url = `https://raw.githubusercontent.com/${repo.repo}/${repo.commit}/${encodePath(file.path)}`;
  const response = await fetch(url);
  if (response.status === 404) return false;
  if (!response.ok) throw new Error(`GitHub replied ${response.status}`);
  const bytes = new Uint8Array(await response.arrayBuffer());
  const head = new TextEncoder().encode(`blob ${bytes.length}\0`);
  const blob = new Uint8Array(head.length + bytes.length);
  blob.set(head);
  blob.set(bytes, head.length);
  return (await hex("SHA-1", blob)) === file.blob;
}

async function hex(kind, bytes) {
  const hash = new Uint8Array(await crypto.subtle.digest(kind, bytes));
  return [...hash].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function showCheck(file, chunk) {
  const set = (result, tone = "") => { $("check").replaceChildren(icon(result), TEXT[lang][result]); $("check").className = tone; };
  const id = current, repo = index;
  set("checking");
  let result;
  try {
    const key = `${repo.repo}@${repo.commit}:${file.path}`;
    if (!checks.has(key)) checks.set(key, matchesGitHub(repo, file).catch((e) => { checks.delete(key); throw e; }));
    const shown = new TextEncoder().encode(file.lines.slice(chunk.start - 1, chunk.end).join("\n"));
    const [same, hash] = await Promise.all([checks.get(key), hex("SHA-256", shown)]);
    result = same && hash === chunk.sha ? "good" : "bad";
  } catch {
    result = "offline";
  }
  if (id === current && repo === index) set(result, result === "offline" ? "" : result);
}

// ---------- loading ----------

async function json(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`Could not load ${path}`);
  return response.json();
}

async function load(row) {
  const [data, words] = await Promise.all([
    json(`data/${row.file}`), row.guide ? json(`guides/${row.file}`).catch(() => null) : null]);
  index = data;
  notes = notesFor(index, words);
  // If the code moved on, keep only the parts of the guide that still describe it.
  const known = new Set(index.chunks.map((c) => c.sha));
  const fresh = words && [...words.tour, ...words.questions].every((entry) => known.has(entry.section));
  guide = fresh ? words : null;
  search = buildSearch(index, notes);
  shownFile = current = null;
  listed = "";
}

function setLanguage(next) {
  lang = next;
  remember("lang", lang);
  document.documentElement.lang = lang === "hi" ? "hi-Latn" : "en";
  document.querySelectorAll("[data-text]").forEach((node) => { node.textContent = TEXT[lang][node.dataset.text]; });
  document.querySelectorAll("[data-lang]").forEach((node) => node.setAttribute("aria-pressed", String(node.dataset.lang === lang)));
  $("query").placeholder = TEXT[lang].placeholder;
}

function fail(error) {
  ["home", "list", "reader"].forEach((id) => { $(id).hidden = true; });
  $("problem").textContent = error.message;
  $("problem").hidden = false;
}

async function start() {
  setLanguage(lang);
  catalog = await json("data/catalog.json");
  if (!catalog.length) throw new Error("No projects yet. Run: python lineproof.py index <GitHub URL>");
  catalog.forEach((row) => $("repo").append(new Option(row.repo.split("/")[1], row.repo)));
  await show();

  let timer;
  const run = () => {
    clearTimeout(timer);
    const q = $("query").value.trim();
    go(q ? { q } : {}, state().has("q")); // typing updates one history entry instead of adding many
  };
  $("query").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 150); });
  $("search").addEventListener("submit", (event) => { event.preventDefault(); run(); $("query").blur(); });
  $("logo").addEventListener("click", (event) => { event.preventDefault(); $("query").value = ""; go({}); });
  $("toggle").addEventListener("click", () => { codeOpen = !codeOpen; revealCode(codeOpen); });
  $("repo").addEventListener("change", () => {
    history.pushState(null, "", `#${new URLSearchParams({ repo: $("repo").value })}`);
    show().catch(fail);
  });
  document.querySelectorAll("[data-lang]").forEach((node) => node.addEventListener("click", () => {
    setLanguage(node.dataset.lang);
    show().catch(fail);
  }));
  window.addEventListener("popstate", () => { $("query").blur(); show().catch(fail); });
}

start().catch(fail);
