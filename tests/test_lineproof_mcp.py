import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lineproof_mcp.cli import main
from lineproof_mcp.git_utils import compute_blob_sha
from lineproof_mcp.indexer import index_repository, load_index, save_index, verify_index
from lineproof_mcp.mcp_server import LineproofMCPServer
from lineproof_mcp.parsers import parse_source_file
from lineproof_mcp.search import HybridCodeSearch

AUTH = '''"""Authentication helpers."""


@cached
def verify_login_token(token: str) -> bool:
    """Validate an incoming login bearer token."""
    return token.startswith("tok_")


class SessionStore:
    def save_session(self, user_id: str) -> None:
        """Persist a session record."""
'''
ERRORS = '''// Handles API errors and timeout recovery.
export function handleApiError(code: number): string {
  return code === 429 ? "rate_limited" : "internal_error";
}

export interface ErrorPayload {
  message: string;
}
'''
TRICKY = r'''import x from "y";

// Loads a page.
export default async function load(url: string) {
  const text = "}{"; // } in a comment
  const brace = /[}/]"/g;
  return `a ${text ? `{${url}` : "}"} b
}`;
}

function multi(
  a: string,
  b = {},
): { ok: boolean } {
  return { ok: a === String(b) };
}

export const pick = <T extends { id: string }>(rows: T[]): T[] =>
  rows.filter((row) => /\}$/.test(row.id));

export class Store<T> {
  private rows: T[] = [];
  @log()
  add<K extends { a: 1 }>(row: T, key: K): void {
    if (key) { this.rows.push(row); }
  }
  clear = () => {
    this.rows = [];
  };
}

enum Color { Red }
const size = (1 + 2) * 3;
app.get("/health", (req, res) => {
  res.send("fine");
});
'''


def sections(text, name="a.ts", language="typescript"):
    return {item.name or item.kind: (item.start_line, item.end_line)
            for item in parse_source_file(name, text.encode(), language)}


class SectionTests(unittest.TestCase):
    def test_typescript_ranges_survive_braces_in_strings_and_types(self):
        self.assertEqual(sections(TRICKY), {
            "load": (4, 9), "multi": (11, 16), "pick": (18, 19),
            "Store": (21, 30), "Store.add": (24, 26), "Store.clear": (27, 29),
            "Color": (32, 32), "size": (33, 33), "top-level": (34, 36),
        })

    def test_unmatched_quote_in_jsx_is_text(self):
        text = "const A = () => (\n  <p>Don't {x}</p>\n);\nfunction b() {\n  return 1;\n}\n"
        self.assertEqual(sections(text, "a.jsx", "javascript"), {"A": (1, 3), "b": (4, 6)})

    def test_comment_above_becomes_the_description(self):
        item = next(i for i in parse_source_file("a.ts", TRICKY.encode(), "typescript") if i.name == "load")
        self.assertEqual(item.doc, "Loads a page.")

    def test_python_lines_are_counted_like_python_and_github(self):
        text = 'x = "a\x0cb\u2028c"\n\n\ndef after():\n    return 1\n'
        item = next(i for i in parse_source_file("a.py", text.encode(), "python") if i.name == "after")
        self.assertEqual((item.start_line, item.source), (4, "def after():\n    return 1"))

    def test_broken_python_stays_searchable(self):
        self.assertEqual([i.kind for i in parse_source_file("a.py", b"def broken(:\n  pass\n", "python")], ["text"])

    def test_windows_line_endings_give_the_same_ranges(self):
        self.assertEqual(sections(TRICKY.replace("\n", "\r\n")), sections(TRICKY))


class RepositoryTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "repo"
        self.root.mkdir()
        self.write("auth.py", AUTH)
        self.write("errors.ts", ERRORS)

    def write(self, name, text):
        (self.root / name).write_bytes(text.encode())

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=self.root, check=True, capture_output=True)

    def commit_and_push(self):
        remote = self.root.parent / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", str(remote))
        self.git("add", ".")
        self.git("commit", "-qm", "x")
        self.git("push", "-q", "origin", "HEAD:main")
        self.git("fetch", "-q", "origin")
        self.git("remote", "set-url", "origin", "git@github.com:owner/repo.git")


class IndexTests(RepositoryTestCase):
    def links(self):
        return {item.path: item.permalink for item in index_repository(self.root).symbols}

    def test_links_are_given_only_for_code_that_is_on_github(self):
        self.assertEqual(set(self.links().values()), {None})
        self.commit_and_push()
        commit = index_repository(self.root).commit_sha
        self.assertEqual(self.links()["errors.ts"], f"https://github.com/owner/repo/blob/{commit}/errors.ts#L6-L8")
        self.write("errors.ts", "// edited\n" + ERRORS)
        self.assertIsNone(self.links()["errors.ts"])
        self.assertIsNotNone(self.links()["auth.py"])
        self.git("commit", "-qam", "not pushed")
        self.assertEqual(set(self.links().values()), {None})

    def test_ignored_files_are_left_out(self):
        self.git("init", "-q")
        self.write(".gitignore", "private.py\n")
        self.write("private.py", "def secret(): pass\n")
        self.assertEqual({i.path for i in index_repository(self.root).symbols}, {"auth.py", "errors.ts"})

    def test_skipped_files_are_reported(self):
        (self.root / "bad.ts").write_bytes(b"const x = '\xff';")
        self.assertEqual(index_repository(self.root).skipped, [{"path": "bad.ts", "reason": "unknown text encoding"}])

    def test_verify_tells_moved_changed_and_missing_apart(self):
        saved = load_index(save_index(index_repository(self.root), self.root / ".lineproof" / "index.json"))
        self.assertTrue(verify_index(saved)["ok"])
        self.write("auth.py", "# a new first line\n" + AUTH.replace("tok_", "key_"))
        (self.root / "errors.ts").unlink()
        report = verify_index(saved)
        status = {issue["id"]: issue["status"] for issue in report["issues"]}
        self.assertEqual(status["auth.py:SessionStore.save_session:11"], "moved")
        self.assertEqual(status["auth.py:verify_login_token:4"], "drifted")
        self.assertEqual(status["errors.ts:handleApiError:2"], "missing")
        self.assertFalse(report["ok"])


class SearchTests(RepositoryTestCase):
    def first(self, query):
        reply = HybridCodeSearch(index_repository(self.root)).search(query)
        return reply["results"][0]["name"] if reply["results"] else None

    def test_english_hinglish_and_hindi(self):
        for query in ("login token kaise verify hota hai", "where is the token validated", "verify_login_token"):
            self.assertEqual(self.first(query), "verify_login_token", query)
        for query in ("api galti sambhal", "गलती handle", "how are errors handled"):
            self.assertEqual(self.first(query), "handleApiError", query)

    def test_abstains_when_the_code_does_not_cover_the_question(self):
        for query in ("masala dosa batter recipe", "payment gateway refund", "token rotation kubernetes cluster", "!!!"):
            self.assertIsNone(self.first(query), query)

    def test_empty_repository(self):
        for name in ("auth.py", "errors.ts"):
            (self.root / name).unlink()
        self.assertIsNone(self.first("token"))


class ServerTests(RepositoryTestCase):
    def setUp(self):
        super().setUp()
        self.server = LineproofMCPServer(self.root)

    def call(self, name, **arguments):
        reply = self.server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": name, "arguments": arguments}})["result"]
        return reply["isError"], json.loads(reply["content"][0]["text"])

    def test_search_follows_edits_and_old_citations_are_reported(self):
        self.assertEqual(self.call("search_code", query="verify login token")[1]["results"][0]["line_range"], "auth.py:4-7")
        self.write("auth.py", "# moved down\n" + AUTH)
        self.assertEqual(self.call("verify_citations")[1]["moved"], 1)
        self.assertEqual(self.call("search_code", query="verify login token")[1]["results"][0]["line_range"], "auth.py:5-8")

    def test_reads_exact_lines_of_indexed_files_only(self):
        failed, reply = self.call("get_symbol_lines", path="auth.py", start_line=5, end_line=5)
        self.assertFalse(failed)
        self.assertEqual(reply["content"], "def verify_login_token(token: str) -> bool:")
        self.assertEqual(reply["blob_sha"], compute_blob_sha(AUTH.encode()))
        self.write(".env", "KEY=1")
        (self.root.parent / "outside.py").write_text("x = 1")
        for path in (".env", "../outside.py", str(self.root / "auth.py")):
            self.assertTrue(self.call("get_symbol_lines", path=path, start_line=1, end_line=1)[0], path)

    def test_bad_requests_get_an_answer(self):
        for arguments in ({}, {"query": ""}, {"query": "x", "k": None}, {"query": "x", "k": "5"}, {"query": "x", "threshold": 7}):
            self.assertTrue(self.call("search_code", **arguments)[0], arguments)
        self.assertTrue(self.call("index_repository", repo_path="/no/such/folder")[0])
        self.assertTrue(self.call("nothing")[0])
        for message in (1, [], {"id": 1}, {"id": 1, "method": "nope"}, {"id": 1, "method": "ping", "params": [1]}):
            self.assertIn("error", self.server.handle_message(message), message)
        self.assertIsNone(self.server.handle_message({"method": "notifications/initialized"}))

    def test_protocol_version(self):
        for asked, given in (("2024-11-05", "2024-11-05"), ("2099-01-01", "2025-06-18")):
            reply = self.server.handle_message({"id": 1, "method": "initialize", "params": {"protocolVersion": asked}})
            self.assertEqual(reply["result"]["protocolVersion"], given)

    def test_real_process_speaks_utf8(self):
        lines = ["not json", json.dumps({"id": 1, "method": "tools/call", "params": {
            "name": "search_code", "arguments": {"query": "गलती"}}}, ensure_ascii=False)]
        done = subprocess.run([sys.executable, "-m", "lineproof_mcp.cli", "serve-mcp", "--repo", str(self.root)],
                              input="\n".join(lines).encode(), capture_output=True, timeout=60,
                              cwd=Path(__file__).resolve().parents[1])
        broken, found = map(json.loads, done.stdout.decode().splitlines())
        self.assertEqual(broken["error"]["code"], -32700)
        self.assertIn("handleApiError", found["result"]["content"][0]["text"])


class CommandTests(RepositoryTestCase):
    def run_command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_index_search_and_verify(self):
        repo = str(self.root)
        self.assertEqual(self.run_command("index", repo)[0], 0)
        self.assertIn("auth.py:4-7", self.run_command("search", "login token", "--repo", repo)[1])
        self.assertEqual(self.run_command("verify", "--repo", repo)[0], 0)
        self.write("auth.py", AUTH.replace("tok_", "key_"))
        self.assertEqual(self.run_command("verify", "--repo", repo)[0], 1)

    def test_problems_are_explained_without_a_traceback(self):
        code, _, err = self.run_command("verify", "--repo", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("No index at", err)
        self.assertIn("not found", self.run_command("index", str(self.root / "nope"))[2])


if __name__ == "__main__":
    unittest.main()
