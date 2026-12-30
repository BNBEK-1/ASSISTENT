// All interface wording, in Hinglish (hi) and English (en).
export const TEXT = {
  hi: {
    searchLabel: "Project mein dhoondho", placeholder: "Kuch bhi poochho, jaise: faisla kaise hota hai", repository: "Project",
    startTour: "2 minute mein samjho", seeAll: "Saare hisse dekho", how: "Ye kaise chalta hai", ask: "Ye pooch sakte ho",
    parts: "Project ke hisse", know: "Dhyan rakho", showCode: "Asli code dikhao", hideCode: "Code chhupao",
    back: "Peeche", next: "Aage", finish: "Khatam", home: "Shuruaat par jao", results: "List par wapas",
    step: (n, all) => `Step ${n} / ${all}`, answer: "Jawab",
    sections: (n) => `Is project ke ${n} hisse. Kisi par bhi dabao.`,
    matches: (n) => `${n} jagah mila, sabse kaam ka upar.`,
    none: "Kuch nahi mila.", weak: "Pakka match nahi mila. Shayad ye baat is project mein nahi hai.",
    missing: (w) => `Ye shabd project mein nahi hain: ${w}.`, tryOther: "Koi aur shabd likhkar dekho.",
    pick: "List mein se koi hissa chuno.", noCode: "Is search ke liye dikhane ko kuch nahi hai.",
    checking: "GitHub se mila rahe hain…", good: "Code asli hai, GitHub se mila liya",
    bad: "Ye code GitHub se match nahi karta. Index dobara banao.", offline: "GitHub tak nahi pahunch paye, isliye abhi jaancha nahi gaya.",
    github: "GitHub par kholo", byAi: "Ye explanation AI ne code padhkar likhi hai. Jaanch sirf code ki hoti hai, explanation ki nahi.",
    noGuide: "Is project ki aasan explanation abhi nahi likhi gayi hai. Neeche ka parichay iske README se hai.",
    noAbout: "Is project ke README mein koi parichay nahi mila.",
    facts: (f, s) => `${f} Python files, ${s} hisse`, topLevel: "File ka baaki code", plainText: "Text", lines: "lines",
    exact: "Naam bilkul same hai", nameHas: "naam mein hai:", mentions: "yahan likha hai:", similar: (a, b) => `${a} (${b} jaisa)`,
  },
  en: {
    searchLabel: "Search this project", placeholder: "Ask anything, like: how does it decide", repository: "Project",
    startTour: "Understand it in 2 minutes", seeAll: "See every part", how: "How it works", ask: "You can ask",
    parts: "What it is made of", know: "Keep in mind", showCode: "Show the real code", hideCode: "Hide code",
    back: "Back", next: "Next", finish: "Finish", home: "Back to start", results: "Back to list",
    step: (n, all) => `Step ${n} of ${all}`, answer: "Answer",
    sections: (n) => `This project has ${n} parts. Pick any one.`,
    matches: (n) => `Found in ${n} ${n === 1 ? "place" : "places"}, best first.`,
    none: "Nothing found.", weak: "No strong match. This project may not cover that.",
    missing: (w) => `Not in this project: ${w}.`, tryOther: "Try a different word.",
    pick: "Choose a part from the list.", noCode: "Nothing to show for this search.",
    checking: "Checking against GitHub…", good: "Real code, matches GitHub",
    bad: "This code does not match GitHub. Rebuild the index.", offline: "Could not reach GitHub, so this is not checked right now.",
    github: "Open on GitHub", byAi: "AI wrote this explanation after reading the code. Only the code is checked, not the explanation.",
    noGuide: "Nobody has written a simple explanation for this project yet. The introduction below is from its README.",
    noAbout: "This project's README has no introduction.",
    facts: (f, s) => `${f} Python files, ${s} parts`, topLevel: "Top-level code", plainText: "Plain text", lines: "lines",
    exact: "Exact name match", nameHas: "name has", mentions: "mentions", similar: (a, b) => `${a} (similar to ${b})`,
  },
};

// Match explanations to sections by content hash, so changed code never keeps an old explanation.
export function notesFor(index, guide) {
  const byHash = new Map((guide?.sections ?? []).map((entry) => [entry.sha, entry]));
  return index.chunks.map((chunk) => {
    const entry = byHash.get(chunk.sha);
    // Questions written for the start page also lead search to the section that answers them.
    const asked = (guide?.questions ?? []).filter((q) => q.section === chunk.sha)
      .flatMap((q) => [q.title.hi, q.title.en]);
    return entry && {
      ...entry, also: [entry.also, ...asked].join(" "), plain: [entry.title.hi, entry.title.en, entry.text.hi, entry.text.en].join(" "),
    };
  });
}

export function reason(hit, lang) {
  const t = TEXT[lang];
  if (hit.exact) return t.exact;
  const show = (matches) => matches.map((m) => (m.via ? t.similar(m.via, m.word) : m.word)).join(", ");
  const named = hit.matched.filter((m) => m.named), rest = hit.matched.filter((m) => !m.named);
  const parts = [named.length && [t.nameHas, show(named)], rest.length && [t.mentions, show(rest)]].filter(Boolean);
  return parts.map((part) => part.join(" ")).join("; ")
    .replace(/^./u, (c) => c.toUpperCase());
}
