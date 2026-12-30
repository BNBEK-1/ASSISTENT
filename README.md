# Lineproof

Understand a Python project without reading code first, and check the real lines behind every explanation.

- **Start page:** what the project does, in Hinglish or English.
- **Tour:** how it works, one step at a time.
- **Ready questions** and a search that understands some Hinglish and everyday words.
- **Real code:** every explanation opens the exact lines, which the page compares with GitHub.

## Use it

Needs Python 3.10+ and git. There is nothing to install.

```
python lineproof.py serve
python lineproof.py index https://github.com/owner/repo
python lineproof.py verify
```

- `serve` opens the search page at http://127.0.0.1:8321
- `index` adds a public repository; reload the page to see it
- `verify` downloads each indexed commit again and re-checks every line range

## How it works

1. **Index.** Git fetches one commit without checking files out. Python's `ast` module finds each function, method, class and block of top-level code, with its start and end line.
2. **Check.** Every line range is compared with the commit before the index is saved. If one is wrong, nothing is saved.
3. **Search.** The browser ranks sections with BM25, a keyword ranking formula. Names count more than text inside the code. Each result says why it matched.
4. **Re-check.** When you open a result, the browser compares the file's git hash with GitHub.

## Simple explanations

Explanations live in `web/guides/`, one file per project. AI wrote the ones for the demo project after reading its code. Each is tied to a hash of the code it describes, so it disappears if that code changes.

A project without a guide still gets search, checked code and its README introduction.

Repository code is only read. It is never run or imported.

## Limits

- Python files only, up to 500 KB each and 2,000 per repository.
- Public GitHub repositories only.
- New projects do not get simple explanations automatically. That would need an AI service.
- Explanations are not checked automatically; only the code is.
- Search matches words plus a short list of similar ones. It does not understand meaning.
- "Lines match GitHub" means the code shown is real. It does not mean the result answers your question.
- There is no live AI chat.

## Tests

```
python -m unittest discover -s tests
node --test tests/search.test.mjs
```

Built with AI assistance (Claude Code).
