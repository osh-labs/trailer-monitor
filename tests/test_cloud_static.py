"""Contract tests for the dashboard files. Run: python3 -m unittest tests.test_cloud_static"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser

import cloud

WEB = os.path.join(os.path.dirname(os.path.abspath(cloud.__file__)), "web")
VIEWS = ["now", "trends", "alarms", "health", "reports", "settings"]
NODE = shutil.which("node")

OUTSIDE = re.compile(
    r"https?://"
    r"|//(?:[\w-]+(?:\.[\w-]+)+|localhost\b|\[)"  # a host after two slashes
    r"|[\"'`(=]\s*//\w", re.IGNORECASE)           # a quoted address without a scheme
FORBIDDEN = re.compile(r"\b(?:innerHTML|outerHTML|document\s*\.\s*write(?:ln)?|eval)\b")
JS_NAMES = re.compile(
    r"\b(?:from|import)\s*\(?\s*[\"'`]([^\"'`]+)[\"'`]"
    r"|[\"'`]([^\"'`\s]*[\w}]\.(?:js|css|html|json|svg|png|ico|woff2|webmanifest))[\"'`]")
CSS_NAMES = re.compile(r"url\(\s*[\"']?([^\"')]+)|@import\s+[\"']([^\"']+)")


def files(*endings):
    """Paths of the files under cloud/web with one of these endings, or of all."""
    found = [os.path.join(folder, name) for folder, _, names in os.walk(WEB) for name in names]
    return sorted(p for p in found if not endings or p.endswith(endings))


def read(path):
    with open(path, encoding="utf-8") as file:
        return file.read()


class Page(HTMLParser):
    """Collects the file names of an HTML text, and everything that is inline."""

    def __init__(self, text):
        super().__init__()
        self.names, self.inline, self._script = [], [], False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self._script = tag == "script"
        if tag == "style" or (tag == "script" and not attrs.get("src")):
            self.inline.append("<%s>" % tag)
        for name, value in attrs.items():
            if name == "style" or name.startswith("on"):
                self.inline.append("%s of <%s>" % (name, tag))
            elif name in ("src", "href") and value and not value.startswith("#"):
                self.names.append(value)
                if value.lower().startswith("javascript:"):
                    self.inline.append(value)

    def handle_endtag(self, tag):
        self._script = False

    def handle_data(self, data):
        if self._script and data.strip():
            self.inline.append("script text")


def names_in(path):
    """The local files that a file names. A name with a ${...} part is not known here."""
    text = read(path)
    if path.endswith(".html"):
        return Page(text).names
    pattern = JS_NAMES if path.endswith(".js") else CSS_NAMES
    found = [a or b for a, b in pattern.findall(text)]
    return [n for n in found if "${" not in n and not n.startswith("data:")]


class StaticTest(unittest.TestCase):
    def test_named_files_exist(self):
        for path in files(".html", ".css", ".js"):
            for name in names_in(path):
                name = re.split("[?#]", name)[0]
                base = WEB if name.startswith("/") else os.path.dirname(path)
                with self.subTest(file=os.path.relpath(path, WEB), name=name):
                    self.assertTrue(os.path.isfile(os.path.join(base, name.lstrip("/"))))

    def test_names_are_found(self):
        self.assertEqual(names_in(os.path.join(WEB, "index.html")), ["style.css", "app.js"])
        self.assertEqual(names_in(os.path.join(WEB, "app.js")), ["./api.js", "./format.js"])

    def test_no_outside_address(self):
        for path in files():
            with open(path, "rb") as file:
                text = file.read().decode("utf-8", "replace")
            with self.subTest(file=os.path.relpath(path, WEB)):
                self.assertIsNone(OUTSIDE.search(text))

    def test_nothing_inline(self):
        self.assertEqual(Page(read(os.path.join(WEB, "index.html"))).inline, [])

    def test_no_forbidden_names(self):
        for path in files(".js"):
            with self.subTest(file=os.path.relpath(path, WEB)):
                self.assertIsNone(FORBIDDEN.search(read(path)))

    def test_views(self):
        listed = re.search(r"\bVIEWS = \[(.*?)\]", read(os.path.join(WEB, "app.js")), re.S)
        names = re.findall(r'"(\w+)"', listed.group(1))
        self.assertEqual(names, VIEWS)
        present = [n for n in names if os.path.isfile(os.path.join(WEB, "views", n + ".js"))]
        self.assertLessEqual({"now", "alarms", "health"}, set(present))
        for name in present:
            text = read(os.path.join(WEB, "views", name + ".js"))
            for function in ("mount", "unmount"):
                with self.subTest(view=name, function=function):
                    self.assertRegex(text, r"(?m)^export (?:async )?function %s\(" % function)

    @unittest.skipUnless(NODE, "node is not on the path")
    def test_syntax(self):
        with tempfile.TemporaryDirectory() as folder:
            # The ending .mjs makes every version of node read the file as a module.
            copy = os.path.join(folder, "copy.mjs")
            for path in files(".js"):
                shutil.copyfile(path, copy)
                done = subprocess.run([NODE, "--check", copy], stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, universal_newlines=True)
                with self.subTest(file=os.path.relpath(path, WEB)):
                    self.assertEqual(done.returncode, 0, done.stdout)


if __name__ == "__main__":
    unittest.main()
