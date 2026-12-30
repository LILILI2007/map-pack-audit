import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import map_pack_audit as tool


class Checks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.tgz"

    def write(self, rows):
        with tarfile.open(self.path, "w:gz") as archive:
            for name, body in rows:
                item = tarfile.TarInfo(name)
                item.size = len(body)
                archive.addfile(item, io.BytesIO(body))

    def check(self, sources, files=(), strict=False, **fields):
        raw = json.dumps(dict(version=3, sources=sources, **fields)).encode()
        self.write([("package/package.json", b"{}"), ("package/lib/a.d.mts.map", raw)]
                   + [("package/" + f, b"x") for f in files])
        return tool.audit(self.path, strict)

    def test_css_targets(self):
        for code in (b"/*# sourceMappingURL=a.css.map */", b".a{}/*# sourceMappingURL=a.css.map*/"):
            self.write([("package/package.json", b"{}"), ("package/lib/a.css", code),
                        ("package/a.js", b"//# sourceMappingURL=other.js.map")])
            self.assertEqual(tool.check_links(self.path, css=True)["issues"],
                             [dict(file="lib/a.css", reason="missing-map", target="lib/a.css.map")])

    def test_css_map(self):
        self.write([("package/package.json", b"{}"), ("package/b.js.map", b"bad"),
                    ("package/lib/a.css.map", b'{"version":3,"sources":["../src/a.scss"]}')])
        result = tool.audit(self.path, css=True)
        self.assertEqual(result["issues"], [dict(map="lib/a.css.map", index=0,
                                                 target="src/a.scss", reason="missing-source")])

    def test_css_inline(self):
        url = b"data:application/json;base64," + base64.b64encode(b'{"version":3,"sources":["a.scss"]}')
        self.write([("package/package.json", b"{}"), ("package/a.scss", b"x"),
                    ("package/a.css", b".a{}/*# sourceMappingURL=" + url + b" */")])
        self.assertEqual(tool.audit(self.path, inline_only=True, css=True)["packed"], 1)
        self.assertEqual(tool.check_links(self.path, css=True)["inline"], 1)

    def test_inline(self):
        data = dict(version=3, sources=["../a.ts", "b.ts", "c.ts"],
                    sourcesContent=[None, "fixture", ""])
        code = (b"//# sourceMappingURL=data:application/json;charset=UTF-8;base64," +
                base64.b64encode(json.dumps(data).encode()))
        self.write([("package/package.json", b"{}"), ("package/lib/demo.js", code),
                    ("package/a.ts", b"a"), ("package/lib/other.js.map", b"bad")])
        result = tool.audit(self.path, inline_only=True)
        self.assertEqual(result, dict(maps=1, embedded=2, packed=1, issues=[], ok=True))
        self.assertEqual(tool.audit(self.path, strict_empty=True, inline_only=True)["issues"],
                         [dict(map="lib/demo.js", index=2, reason="missing-source", target="lib/c.ts")])

    def test_inline_invalid(self):
        for url in (b"data:application/json;base64,!", b"data:text/plain;base64,YQ==",
                    b"data:application/json;base64,e30=", b"data:application/json,%7B%7D"):
            self.write([("package/package.json", b"{}"),
                        ("package/a.js", b"//# sourceMappingURL=" + url)])
            self.assertEqual(tool.audit(self.path, inline_only=True)["issues"],
                             [dict(map="a.js", reason="invalid-or-unsupported-map")])
            self.assertTrue(tool.check_links(self.path)["ok"])

    def test_inline_ignores_external(self):
        self.write([("package/package.json", b"{}"),
                    ("package/a.js", b"//# sourceMappingURL=a.js.map")])
        self.assertEqual(tool.audit(self.path, inline_only=True)["issues"], [dict(reason="no-maps")])

    def test_later_member(self):
        data = self.check(["../src/a.ts"], ["src/a.ts"])
        self.assertTrue(data["ok"])
        self.assertEqual(data["packed"], 1)

    def test_content_by_index(self):
        data = self.check(["a", "b", "c"], ["lib/b"], sourcesContent=["private", None])
        self.assertEqual(data["issues"], [dict(reason="missing-source", index=2,
                                             map="lib/a.d.mts.map", target="lib/c")])
        self.assertEqual((data["packed"], data["embedded"]), (1, 1))
        self.assertNotIn("private", str(data))

    def test_case(self):
        self.assertFalse(self.check(["a"], ["lib/A"])["ok"])

    def test_source_root(self):
        for root in ["../src", "../src/"]:
            self.assertTrue(self.check(["a%20b.ts"], ["src/a b.ts"], sourceRoot=root)["ok"])

    def test_empty_content(self):
        self.assertTrue(self.check(["a"], sourcesContent=[""])["ok"])
        self.assertFalse(self.check(["a"], strict=True, sourcesContent=[""])["ok"])
        self.assertTrue(self.check(["a"], ["lib/a"], True, sourcesContent=[""])["ok"])

    def test_outside(self):
        for path in ["../../a", "%2e%2e/../a"]:
            self.assertEqual(self.check([path])["issues"][0]["reason"], "outside-package")

    def test_nonlocal(self):
        for path in ["https://example.org/a?private", "/src/a", "C:\\x", "webpack://app"]:
            data = self.check([path])
            self.assertEqual(data["issues"][0]["reason"], "nonlocal-or-unsupported")
            self.assertNotIn(path, str(data))
            self.assertTrue(self.check([path], sourcesContent=["embedded"])["ok"])

    def test_null(self):
        self.assertEqual(self.check([None])["issues"][0]["reason"], "unnamed")
        self.assertTrue(self.check([None], sourcesContent=["text"])["ok"])

    def test_invalid_map(self):
        for fields in [dict(sections=[]), dict(sourceRoot=0), dict(sourcesContent=1),
                       dict(sourcesContent=[0]), dict(sourcesContent=[None, "a"])]:
            self.assertEqual(self.check(["a"], **fields)["issues"][0]["reason"],
                             "invalid-or-unsupported-map")

    def test_invalid_json(self):
        self.write([("package/package.json", b"{}"), ("package/index.cjs.map", b"{")])
        self.assertFalse(tool.audit(self.path)["ok"])

    def test_no_maps(self):
        self.write([("package/package.json", b"{}"), ("package/index.map", b"")])
        self.assertEqual(tool.audit(self.path)["issues"], [dict(reason="no-maps")])
        self.assertEqual(tool.check_links(self.path)["issues"], [dict(reason="no-code")])

    def links(self, raw):
        self.write([("package/package.json", b"{}"), ("package/lib/a.d.cts", raw),
                    ("package/data/a b.map", b"{}")])
        return tool.check_links(self.path)

    def test_final_comment(self):
        for marker in [b"//# ", b"//@"]:
            raw = b"x;\r\n  " + marker + b"sourceMappingURL=../data/a%20b.map\r\n\n"
            self.assertEqual(self.links(raw)["linked"], 1)

    def test_link_case(self):
        self.assertEqual(self.links(b"//# sourceMappingURL=../data/A%20b.map")["issues"],
                         [dict(file="lib/a.d.cts", reason="missing-map", target="data/A b.map")])

    def test_ignore_earlier_comment(self):
        data = self.links(b"//# sourceMappingURL=a.map\nexport {}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["linked"], 0)

    def test_inline(self):
        self.assertEqual(self.links(b"//# sourceMappingURL=data:application/json,{}")["inline"], 1)

    def test_remote_link(self):
        data = self.links(b"//# sourceMappingURL=https://example.org/private")
        self.assertFalse(data["ok"])
        self.assertNotIn("private", str(data))

    def test_invalid_link_encoding(self):
        self.assertEqual(self.links(b"//# sourceMappingURL=\xff")["issues"][0]["reason"],
                         "invalid-encoding")

    def test_layout(self):
        for name in ["x", "package/../x", "package/package.json", "package//x"]:
            self.write([("package/package.json", b"{}"), (name, b"")])
            with self.assertRaises(ValueError):
                tool.audit(self.path)

    def test_limit(self):
        with patch.object(tool, "LIMIT", 2), self.assertRaises(ValueError):
            self.check(["a"])

    def test_cli_bad_archive(self):
        self.path.write_bytes(b"garbage")
        p = subprocess.run([sys.executable, "-I", tool.__file__, self.path], capture_output=True)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(p.stdout)
        self.assertNotIn(b"Traceback", p.stderr)
