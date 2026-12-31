"""2026-12-31 workflow 來源修復＋Muse 報告 relay 回歸測試。

事故：workflow 只傳 DISCORD_WEBHOOK_REPORT，POST/PERF secret 建了也傳不進去，
盤後/績效報告備援進盤前頻道；Muse 端 Secure Vault capture 帶入失敗。
守住：5 檔 6 處 env 三 secret 齊全、relay category 各只用對應 secret
且無跨頻道備援（近失例：少一個 env、relay 出現 fallback 都要失敗）。
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
WF = os.path.join(ROOT, ".github", "workflows")
REPORT_FILES = ["discord-rename.yml", "dt.yml", "live.yml",
                "night.yml", "selfcheck.yml"]
SECRETS = ["DISCORD_WEBHOOK_REPORT", "DISCORD_WEBHOOK_REPORT_POST",
           "DISCORD_WEBHOOK_REPORT_PERF"]


def _read(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return f.read()


class WorkflowEnvTest(unittest.TestCase):
    def test_report_envs_complete_everywhere(self):
        total = 0
        for name in REPORT_FILES:
            text = _read(name)
            counts = {s: len(re.findall(
                rf"^\s*{s}:\s*\$\{{\{{\s*secrets\.{s}\s*\}}\}}",
                text, re.M)) for s in SECRETS}
            with self.subTest(file=name):
                self.assertGreaterEqual(counts[SECRETS[0]], 1)
                self.assertEqual(counts[SECRETS[1]], counts[SECRETS[0]])
                self.assertEqual(counts[SECRETS[2]], counts[SECRETS[0]])
            total += counts[SECRETS[0]]
        self.assertEqual(total, 6)


class ReportRelayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = _read("report-relay.yml")

    def test_dispatch_inputs(self):
        self.assertIn("workflow_dispatch:", self.text)
        for opt in ("- pre", "- post", "- perf"):
            self.assertIn(opt, self.text)
        self.assertIn("tag:", self.text)
        self.assertIn("message:", self.text)

    def test_category_secret_mapping(self):
        for cat, channel, username, secret in [
                ("pre", "📋-盤前摘要提醒", "公杯會盤前摘要",
                 "DISCORD_WEBHOOK_REPORT"),
                ("post", "📝-盤後檢討追蹤", "公杯會盤後檢討",
                 "DISCORD_WEBHOOK_REPORT_POST"),
                ("perf", "📊-檢視績效-追蹤影子", "公杯會績效影子",
                 "DISCORD_WEBHOOK_REPORT_PERF")]:
            with self.subTest(category=cat):
                self.assertIn(f'"{cat}": ("{channel}", "{username}"',
                              self.text)
                self.assertIn(f'"{secret}")', self.text)
                self.assertIn(f"{secret}: ${{{{ secrets.{secret} }}}}",
                              self.text)

    def test_no_cross_channel_fallback(self):
        # 近失例：secret 缺失只能失敗，不准改推其他頻道/備援 URL
        self.assertIn("not falling back", self.text)
        self.assertNotIn("DISCORD_WEBHOOK_URL", self.text)
        self.assertNotIn(" or os.environ", self.text)

    def test_message_not_echoed_and_truncated(self):
        self.assertNotIn('echo "$MESSAGE"', self.text)
        self.assertNotIn("print(body", self.text)
        self.assertIn("[:1900]", self.text)


if __name__ == "__main__":
    unittest.main()
