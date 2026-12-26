"""Contract tests for the dashboard files. Run: python3 -m unittest tests.test_cloud_static"""
import json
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
FORBIDDEN = re.compile(
    r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|createContextualFragment|srcdoc|eval"
    r"|document\s*\.\s*write(?:ln)?|new\s+Function)\b"
    r"|\bFunction\s*\("
    r"|\bsetAttribute\s*\(\s*[\"'`](?:style\b|on)")
IMPORTS = re.compile(r"\bimport\s+([^\"'`;()]+?)\s*from\s*[\"'`]([^\"'`]+)[\"'`]")
EXPORTS = re.compile(
    r"(?m)^export\s+(?:async\s+)?(?:function\b\s*\*?|class|const|let|var)\s*([\w$]+)")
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
            if name in ("style", "srcdoc") or name.startswith("on"):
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


def exported(text):
    """The names that the text of a module exports."""
    names = set(EXPORTS.findall(text))
    for group in re.findall(r"(?m)^export\s*\{([^}]*)\}", text):
        names.update(part.split()[-1] for part in group.split(",") if part.strip())
    if re.search(r"(?m)^export\s+default\b", text):
        names.add("default")
    return names


def imported(text):
    """(module, name) for each name that the text of a module takes from another one."""
    found = []
    for clause, module in IMPORTS.findall(text):
        group = re.search(r"\{([^}]*)\}", clause)
        if group:
            found += [(module, part.split()[0]) for part in group.group(1).split(",")
                      if part.strip()]
            clause = clause.replace(group.group(0), "")
        space = re.search(r"\*\s*as\s+([\w$]+)", clause)
        if space:  # the names used as members, such as api.get
            found += [(module, name) for name in re.findall(
                r"(?<![\w$./])%s\.([\w$]+)" % re.escape(space.group(1)), text)]
            clause = clause.replace(space.group(0), "")
        if clause.strip(" ,\n"):
            found.append((module, "default"))
    return found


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
        for path in files(".html"):
            with self.subTest(file=os.path.relpath(path, WEB)):
                self.assertEqual(Page(read(path)).inline, [])
        for text in ("<style>", "<script>f()</script>", "<p style='x'>", "<p onclick='f()'>",
                     "<iframe srcdoc='x'>", "<a href='javascript:f()'>"):
            with self.subTest(text=text):
                self.assertTrue(Page(text).inline)

    def test_no_forbidden_names(self):
        for path in files(".js"):
            with self.subTest(file=os.path.relpath(path, WEB)):
                self.assertIsNone(FORBIDDEN.search(read(path)))
        for text in ("a.innerHTML = b", "a.outerHTML = b", "document.write(b)", "eval(b)",
                     "a.insertAdjacentHTML(b, c)", "a.createContextualFragment(b)",
                     "a.srcdoc = b", "new Function(b)", 'a.setAttribute("style", b)',
                     "a.setAttribute('onclick', b)"):
            with self.subTest(text=text):
                self.assertIsNotNone(FORBIDDEN.search(text))
        self.assertIsNone(FORBIDDEN.search('b(function () { a.setAttribute("role", "on"); })'))

    def test_imported_names_are_exported(self):
        self.assertEqual(
            imported('import d, { a, b as c } from "./x.js";\nimport * as y from "./y.js";\ny.e();'),
            [("./x.js", "a"), ("./x.js", "b"), ("./x.js", "default"), ("./y.js", "e")])
        for path in files(".js"):
            for module, name in imported(read(path)):
                with self.subTest(file=os.path.relpath(path, WEB), module=module, name=name):
                    self.assertIn(name, exported(read(
                        os.path.join(os.path.dirname(path), module))))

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

    @unittest.skipUnless(NODE, "node is not on the path")
    def test_null_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copyfile(os.path.join(WEB, "format.js"), os.path.join(folder, "format.mjs"))
            check = os.path.join(folder, "check.mjs")
            with open(check, "w", encoding="utf-8") as file:
                file.write('import { value, age } from "./format.mjs";\n'
                           'console.log(JSON.stringify([value(null, 1, "%"), value(null), '
                           'age(null), value(0, 1, "%")]));\n')
            done = subprocess.run([NODE, check], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(json.loads(done.stdout), ["unknown", "unknown", "unknown", "0.0 %"])


if __name__ == "__main__":
    unittest.main()
