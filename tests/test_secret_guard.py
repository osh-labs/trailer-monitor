"""Run: python3 -m unittest discover tests

Fake secrets are assembled at run time so this file passes the scanner.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import secret_guard as sg  # noqa: E402

PW = "pass" + "word"
FAKE = "hunter" + "2hunter"
QFAKE = chr(34) + FAKE + chr(34)
GH = "gh" + "p_" + "a1B2" * 9


class Lines(unittest.TestCase):
    def test_detects(self):
        cases = [
            (GH, ""), ("AK" + "IA" + "ABCDEFGH12345678", ""),
            ("-----BEGIN RSA " + "PRIVATE KEY-----", ""),
            (f'const char* WIFI_{PW.upper()} = {QFAKE};', "a.h"),
            (f'const char wifi_{PW}[] = {QFAKE};', "a.h"),
            (f'constexpr char wifi{PW.title()}[] = {QFAKE};', "a.h"),
            (f'#define WIFI_PASS {QFAKE}', "a.h"),
            (f'#define MQTT_TOKEN F({QFAKE})', "a.h"),
            (f'{{"{PW}": {QFAKE}}}', "a.json"),
            (f'WiFi.begin("ssid", {QFAKE});', "a.ino"),
            (f"mqtt_{PW}: {FAKE}", "a.yml"), (f"API_KEY={FAKE}", "deploy.env"),
            ("mqtt:/" + f"/bob:{FAKE}@broker", ""), ("mosquitto" + f"_sub -u bob -P {FAKE}", ""),
            ("host = 52.1" + ".2.3", ""), ("someone@" + "gmail.com", ""),
            ("IMEI: 35693803" + "5643809", ""),
        ]
        for line, path in cases:
            with self.subTest(line=line):
                self.assertTrue(sg.scan_line(line, path))

    def test_ignores(self):
        for line, path in [
            (f'#define WIFI_PASS "YOUR_WIFI_{PW.upper()}"', "a.h"), (f"{PW}=${{MQTT_PW}}", "a.env"),
            (f"{PW} = readPreference(key);", "a.cpp"), ("server 192.168.4.1", ""),
            ("noreply@anthropic.com", ""), ("bypass = \"on\"", "a.cpp"),
            ("v1.2.3", ""), ("git clone git@github.com:o/r.git", ""),
        ]:
            with self.subTest(line=line):
                self.assertEqual(sg.scan_line(line, path), [])

    def test_commands(self):
        for cmd in ["git commit --no-verify -m x", "git commit -nm x", 'git commit -m "x" -n',
                    "git push --no-verify", "git -c core.hooksPath=/dev/null commit -m x",
                    "git config --unset core.hooksPath", f"gh api x -f body={GH}"]:
            with self.subTest(cmd=cmd):
                self.assertTrue(sg.check_command(cmd))
        for cmd in ["git add -A && git commit -m 'use -n flag'", "git push -u origin b", "ls -n",
                    "git config core.hooksPath .githooks", "git log -n 5"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(sg.check_command(cmd))


class RealGit(unittest.TestCase):
    """Exercise the installed hooks in throwaway repositories."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = os.path.join(self.tmp, "r")
        self.git("init", "-q", "--bare", os.path.join(self.tmp, "remote.git"), cwd=self.tmp)
        self.git("init", "-q", self.repo, cwd=self.tmp)
        for d in ("scripts", ".githooks"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(self.repo, d),
                            ignore=shutil.ignore_patterns("__pycache__"))
        for k, v in [("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                     ("core.hooksPath", ".githooks")]:
            self.git("config", k, v)
        self.git("remote", "add", "origin", os.path.join(self.tmp, "remote.git"))
        self.assertEqual(self.commit("ok.txt", "hello").returncode, 0)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, capture_output=True, text=True)

    def commit(self, name, text, *flags, msg="m"):
        with open(os.path.join(self.repo, name), "w") as fh:
            fh.write(text)
        self.git("add", "-A", "-f")
        return self.git("commit", *flags, "-m", msg)

    def test_commit_blocked_and_redacted(self):
        r = self.commit("my file.h", f'x\n#define WIFI_PASS {QFAKE}\n')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("my file.h:2", r.stderr)
        self.assertNotIn(FAKE, r.stderr)

    def test_blocked_file_and_message(self):
        self.assertNotEqual(self.commit("firmware.bin", "x").returncode, 0)
        self.git("rm", "-q", "--cached", "firmware.bin")
        os.remove(os.path.join(self.repo, "firmware.bin"))
        self.assertNotEqual(self.commit("a.txt", "fine", msg=GH).returncode, 0)

    def test_push_catches_secret_later_deleted(self):
        self.assertEqual(self.git("push", "origin", "HEAD:refs/heads/main").returncode, 0)
        self.commit("a.txt", GH, "--no-verify")
        self.commit("a.txt", "clean")
        r = self.git("push", "origin", "HEAD:refs/heads/main")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("a.txt:1", r.stderr)

    def test_removing_a_secret_is_allowed(self):
        self.commit("a.txt", GH, "--no-verify")
        self.assertEqual(self.commit("a.txt", "clean").returncode, 0)

    def test_content_cannot_pose_as_diff_header(self):
        r = self.commit("a.txt", "++ b/ok\n@@ -1 +1 @@\n" + GH + "\n")
        self.assertIn("a.txt:3", r.stderr)


if __name__ == "__main__":
    unittest.main()
