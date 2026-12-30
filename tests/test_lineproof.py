import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lineproof as lp

SAMPLE = '''"""Module doc."""
import os

LIMIT = 3


@cache
@retry(times=2)
def load(path):
    """Load a file."""
    def inner():
        return 1
    return inner()


class Store(Base):
    """Keeps things."""
    size = 1

    @property
    def total(self):
        return self.size

    class Meta:
        x = 1


async def run(): pass
'''


class Chunks(unittest.TestCase):
    def test_exact_ranges(self):
        chunks, warning = lp.find_chunks(SAMPLE.split("\n"))
        self.assertIsNone(warning)
        got = [(c["kind"], c["parent"], c["name"], c["start"], c["def"], c["end"]) for c in chunks]
        self.assertEqual(got, [
            ("top-level", "", "", 1, 1, 4),
            ("function", "", "load", 7, 9, 13),
            ("class", "", "Store", 16, 16, 18),
            ("method", "Store", "total", 20, 21, 22),
            ("class", "Store", "Meta", 24, 24, 25),
            ("function", "", "run", 28, 28, 28),
        ])

    def test_broken_file_falls_back(self):
        chunks, warning = lp.find_chunks(["def ("] + ["x"] * 49)
        self.assertIn("SyntaxError", warning)
        self.assertEqual([(c["start"], c["end"]) for c in chunks], [(1, 40), (41, 50)])

    def test_line_counting(self):
        # Form feed and U+2028 are not line breaks for Python or GitHub.
        raw = "a = 1\r\n\x0cb = '\u2028'\ndef f(): pass\n".encode()
        lines = lp.decode_lines(raw)
        self.assertEqual(len(lines), 4)
        self.assertEqual(lp.find_chunks(lines)[0][-1]["start"], 3)


class Urls(unittest.TestCase):
    def test_accepts(self):
        for url in ("https://github.com/a/b", "https://github.com/a/b.git", "https://github.com/a/b/"):
            self.assertEqual(lp.parse_github_url(url), ("a", "b"))

    def test_rejects(self):
        for url in ("http://github.com/a/b", "https://evil.com/a/b", "https://github.com@evil.com/a/b",
                    "https://github.com/a/..", "--upload-pack=x", "file:///etc", "https://github.com/a/b/c"):
            with self.assertRaises(lp.LineproofError, msg=url):
                lp.parse_github_url(url)


class Checking(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.repo = Path(self.folder.name)
        (self.repo / "a.py").write_bytes(SAMPLE.encode())
        (self.repo / "big.py").write_bytes(b"#" * (lp.MAX_FILE_BYTES + 1))
        (self.repo / "bad.py").write_bytes(b"x = '\xff'\n")
        (self.repo / "README.md").write_text(
            "# Title\n\n![pic](x.svg)\n\n*A caption that is long enough to look like a paragraph.*\n\n"
            "A **small** tool that [stores](http://x) things for people who need it.\n")
        (self.repo / "secret.env").write_text("KEY=1")
        run = lambda *a: subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)
        run("init", "-q")
        run("add", ".")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
        self.commit = lp.git("rev-parse", "HEAD", cwd=self.repo).decode().strip()
        self.index = lp.build_index(self.repo, self.commit, "a/b", "https://github.com/a/b")

    def tearDown(self):
        self.folder.cleanup()

    def test_good_index_passes(self):
        self.assertEqual(lp.check_index(self.index, self.repo), [])
        self.assertEqual([f["path"] for f in self.index["files"]], ["a.py"])
        self.assertEqual({s["path"] for s in self.index["skipped"]}, {"big.py", "bad.py"})

    def test_reads_introduction(self):
        self.assertEqual(self.index["about"], "A small tool that stores things for people who need it.")

    def test_detects_shifted_lines(self):
        self.index["chunks"][1]["start"] += 1
        self.assertTrue(lp.check_index(self.index, self.repo))

    def test_detects_range_outside_file(self):
        self.index["chunks"][-1]["end"] = 999
        self.assertIn("outside", lp.check_index(self.index, self.repo)[0])

    def test_detects_changed_text(self):
        self.index["files"][0]["lines"][3] = "LIMIT = 4"
        self.assertIn("differs", lp.check_index(self.index, self.repo)[0])

    def test_detects_invented_file_and_name(self):
        self.index["chunks"][1]["name"] = "made_up"
        self.assertIn("made_up", lp.check_index(self.index, self.repo)[0])
        self.index["files"][0]["path"] = "ghost.py"
        self.assertIn("ghost.py", lp.check_index(self.index, self.repo)[0])


if __name__ == "__main__":
    unittest.main()
