import json
import tempfile
import unittest
from pathlib import Path

from lineproof_mcp.git_utils import build_github_permalink, compute_blob_sha
from lineproof_mcp.indexer import index_repository, load_index, save_index, verify_index
from lineproof_mcp.mcp_server import LineproofMCPServer
from lineproof_mcp.search import HybridCodeSearch


class LineproofMCPTests(unittest.TestCase):
    def _create_sample_repo(self, root: Path) -> None:
        (root / "auth.py").write_text(
            '"""Authentication helpers."""\n\n'
            "def verify_login_token(token: str) -> bool:\n"
            '    """Validate an incoming login bearer token."""\n'
            '    return token.startswith("tok_")\n\n'
            "class SessionStore:\n"
            "    def save_session(self, user_id: str) -> None:\n"
            '        """Persist a session record."""\n'
            "        pass\n",
            encoding="utf-8",
        )
        (root / "errors.ts").write_text(
            "// Handles API errors and timeout recovery.\n"
            "export function handleApiError(code: number): string {\n"
            '  if (code === 429) {\n'
            '    return "rate_limited";\n'
            "  }\n"
            '  return "internal_error";\n'
            "}\n\n"
            "export interface ErrorPayload {\n"
            "  message: string;\n"
            "  code: number;\n"
            "}\n",
            encoding="utf-8",
        )

    def test_indexes_python_and_typescript_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)
            idx = index_repository(root)
            names = {s.name for s in idx.symbols}
            self.assertIn("verify_login_token", names)
            self.assertIn("SessionStore.save_session", names)
            self.assertIn("handleApiError", names)
            self.assertIn("ErrorPayload", names)
            self.assertEqual(len(idx.symbols[0].blob_sha), 40)

    def test_hinglish_search_and_abstention(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)
            idx = index_repository(root)
            engine = HybridCodeSearch(idx)

            hit = engine.search("login token kaise verify hota hai", k=3, threshold=0.30)
            self.assertFalse(hit["abstained"])
            self.assertEqual(hit["results"][0]["name"], "verify_login_token")

            ts_hit = engine.search("api galti sambhal", k=3, threshold=0.25)
            self.assertFalse(ts_hit["abstained"])
            self.assertEqual(ts_hit["results"][0]["name"], "handleApiError")

            miss = engine.search("masala dosa batter recipe", k=3, threshold=0.35)
            self.assertTrue(miss["abstained"])
            self.assertEqual(miss["results"], [])

    def test_drift_verification_detects_edit_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)
            idx = index_repository(root)
            index_file = root / ".lineproof" / "index.json"
            save_index(idx, index_file)
            loaded = load_index(index_file)

            ok_report = verify_index(loaded, repo_root=root)
            self.assertTrue(ok_report["ok"])

            # Mutate the cited function line to trigger drift.
            (root / "auth.py").write_text(
                'def verify_login_token(token: str) -> bool:\n    return len(token) > 10\n',
                encoding="utf-8",
            )
            (root / "errors.ts").unlink()
            drift_report = verify_index(loaded, repo_root=root)
            self.assertFalse(drift_report["ok"])
            self.assertGreaterEqual(drift_report["drifted"], 1)
            self.assertGreaterEqual(drift_report["missing"], 1)

    def test_mcp_jsonrpc_lifecycle_and_path_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_repo(root)
            server = LineproofMCPServer()

            init_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "lineproof-mcp")

            tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
            self.assertEqual(
                tool_names,
                ["index_repository", "search_code", "verify_citations", "get_symbol_lines"],
            )

            # Index via tools/call
            idx_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "index_repository", "arguments": {"repo_path": str(root)}},
                }
            )
            self.assertFalse(idx_resp["result"]["isError"])
            data = json.loads(idx_resp["result"]["content"][0]["text"])
            self.assertEqual(data["languages"]["python"], 3)
            self.assertEqual(data["languages"]["typescript"], 2)

            # Read exact line range + blob SHA
            lines_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "get_symbol_lines",
                        "arguments": {"path": "auth.py", "start_line": 3, "end_line": 5},
                    },
                }
            )
            payload = json.loads(lines_resp["result"]["content"][0]["text"])
            self.assertIn("verify_login_token", payload["content"])
            self.assertEqual(payload["blob_sha"], compute_blob_sha((root / "auth.py").read_bytes()))

            # Path traversal must be blocked
            bad_resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "get_symbol_lines",
                        "arguments": {"path": "../secret.txt", "start_line": 1, "end_line": 1},
                    },
                }
            )
            self.assertTrue(bad_resp["result"]["isError"])

    def test_permalink_builder(self) -> None:
        url = build_github_permalink("https://github.com/BNBEK-1/lineproof", "abc123", "auth.py", 3, 7)
        self.assertEqual(url, "https://github.com/BNBEK-1/lineproof/blob/abc123/auth.py#L3-L7")
        self.assertIsNone(build_github_permalink("https://github.com/BNBEK-1/lineproof", "worktree", "auth.py", 1, 2))


if __name__ == "__main__":
    unittest.main()
