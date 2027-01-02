# Lineproof

Understand a code project without reading code first, and check the real lines behind every answer.

There are two ways to use it:

| | For | Languages |
| --- | --- | --- |
| **The page** (`lineproof.py`) | Learning a public GitHub project, with a tour in Hinglish or English | Python |
| **The search tool** (`lineproof`) | Searching a folder on your computer, from the terminal or an AI assistant (MCP) | Python, TypeScript, JavaScript |

Both use only Python's standard library and git. Repository code is read, never run.

# The page

![Start page of Lineproof: what the project does, six steps with symbols, ready questions and its files](docs/page.png)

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

Each step of a tour can name a symbol with `icon`. The available ones are the `<symbol>` drawings in `web/index.html`.

A project without a guide still gets search, checked code and its README introduction.

## Limits of the page

- Python files only, up to 500 KB each and 2,000 per repository.
- Public GitHub repositories only.
- New projects do not get simple explanations automatically. That would need an AI service.
- Explanations are not checked automatically; only the code is.
- Search matches words plus a short list of similar ones. It does not understand meaning.
- "Lines match GitHub" means the code shown is real. It does not mean the result answers your question.
- There is no live AI chat.

# The search tool

```
pip install .

lineproof search "login token kaise verify hota hai" --repo path/to/project
lineproof index path/to/project      # save the line numbers as they are today
lineproof verify --repo path/to/project   # later: what moved, changed or went missing?
```

A search prints `file:start-end`, the first line of the code, and a GitHub link. If the code does not cover the question, it says "Not enough evidence in repository."

- **Exact lines.** Python is read with its own `ast` module. TypeScript and JavaScript use a small scanner that ignores braces inside strings, comments and regular expressions.
- **Honest links.** You get a GitHub link only when the file is unchanged since a commit that is on GitHub. Otherwise the link would open different lines.
- **Private files stay out.** Files in `.gitignore` are not indexed.

## Use it from an AI assistant

`lineproof serve-mcp` is an MCP server. Add it to your client's settings:

```json
{
  "mcpServers": {
    "lineproof": {
      "command": "lineproof",
      "args": ["serve-mcp", "--repo", "C:/path/to/your/project"]
    }
  }
}
```

| Tool | What it does |
| --- | --- |
| `search_code` | Finds code and returns exact citations, or abstains. It reads your latest edits |
| `get_symbol_lines` | Reads lines of an indexed file |
| `verify_citations` | Checks the citations given so far for code that moved, changed or went missing |
| `index_repository` | Switches to another folder |

## Limits of the search tool

- It matches words, a short list of similar words, and spelling. It does not understand meaning.
- The confidence number is the share of your question found in the code. It is not the chance of being right.
- Only top-level TypeScript and JavaScript declarations and class members get a name. Other code is searchable as plain sections of up to 40 lines.
- Files over 500 KB are skipped, and `lineproof index` lists them.

# Tests

```
python -m unittest discover -s tests
node --test tests/search.test.mjs
```

Built with AI assistance (Claude Code).

The page's font is Schibsted Grotesk, under the SIL Open Font License (`web/fonts/LICENSE.txt`).
