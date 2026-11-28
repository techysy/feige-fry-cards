"""发版卡内置识别回归测试（纯标准库 unittest，不发网络）。

覆盖：识别信号正反例（临时 git 仓 fixture）、CHANGELOG 解析与文案净化、
发版卡产物硬规则断言（schema 2.0 / 无 button / 无反引号 / header 无 emoji）、
run_send 接线（命中替换、不命中回归普通战报、dry-run 不写去重状态）。

    python -m unittest discover -s tests -p "test_*.py"
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import feige  # noqa: E402

VERSION = "2.5.0"
PREV = "2.4.0"
RELEASE_SUBJECT = f"Chore: 发版 v{VERSION} — 战报内置发版卡"


def git(repo: Path, *args: str, dates: tuple[str, str] | None = None) -> None:
    """临时仓 git 调用：固定身份、关 gpgsign，dates 造过期提交。"""
    env = dict(os.environ)
    if dates:
        env["GIT_AUTHOR_DATE"], env["GIT_COMMITTER_DATE"] = dates
    subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True, capture_output=True,
        env={**env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})


def changelog(version: str, prev: str) -> str:
    return (
        "# 更新日志\n\n"
        "## [Unreleased]\n\n（空）\n\n"
        f"## [{version}] - 2026-11-29 — 🕊️ 战报内置发版卡\n\n"
        "### Added\n\n"
        "- **战报内置发版卡**：条目带 `反引号` 与 <占位符> 验证净化\n"
        "  续行并入同一条\n"
        "- 第二条新增\n\n"
        "### Fixed\n\n"
        "- **修复某问题**：说明\n\n"
        f"## [{prev}] - 2026-11-01 — 上一版\n\n"
        "### Changed\n\n- **旧变更**\n")


def make_repo(tmp: str, *, version: str = VERSION, prev: str = PREV,
              subject: str = RELEASE_SUBJECT, dates: tuple[str, str] | None = None,
              remote: str = "", tag_prev: bool = False) -> Path:
    """造临时 git 仓：先提交上一版 CHANGELOG（可选打 tag），再提交发版提交。"""
    repo = Path(tmp) / "release-repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "CHANGELOG.md").write_text(changelog(prev, prev), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", f"chore: bump to v{prev}")
    if tag_prev:
        git(repo, "tag", f"v{prev}")
    (repo / "CHANGELOG.md").write_text(changelog(version, prev), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", subject, dates=dates)
    if remote:
        git(repo, "remote", "add", "origin", remote)
    return repo


class ReleaseEnvCase(unittest.TestCase):
    """FEIGE_*/FEISHU_* 全隔离：设置/路由/去重状态都落到本轮临时目录。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FEIGE_", "FEISHU_", "LARK_"))}
        env["FEIGE_SETTINGS_FILE"] = str(Path(self.tmp.name) / "settings.json")
        env["FEIGE_ROUTES_FILE"] = str(Path(self.tmp.name) / "routes.json")
        env["FEIGE_RELEASE_STATE_FILE"] = str(Path(self.tmp.name) / "release-state.json")
        self._patch = mock.patch.dict(os.environ, env, clear=True)
        self._patch.start()
        self.addCleanup(self._patch.stop)


class DetectTest(ReleaseEnvCase):

    def test_hit(self):
        repo = make_repo(self.tmp.name, remote="https://github.com/techysy/demo.git",
                         tag_prev=True)
        info = feige.detect_release(str(repo), "proj-x")
        self.assertIsNotNone(info)
        self.assertEqual(info["version"], VERSION)
        self.assertEqual(info["prev"], PREV)
        self.assertEqual(info["commit_count"], "1")  # v2.4.0..HEAD 只含发版提交
        self.assertEqual(info["repo_url"], "https://github.com/techysy/demo")
        self.assertEqual(info["theme"], "🕊️ 战报内置发版卡")
        self.assertEqual(len(info["kinds"]["added"]), 2)  # 续行并入后仍是两条
        self.assertIn("续行并入同一条", info["kinds"]["added"][0])

    def test_no_remote_no_count(self):
        info = feige.detect_release(str(make_repo(self.tmp.name)), "proj-x")
        self.assertIsNotNone(info)
        self.assertEqual(info["repo_url"], "")
        self.assertEqual(info["commit_count"], "")  # 没打 tag → 不算提交数

    def test_subject_not_release(self):
        repo = make_repo(self.tmp.name, subject="Fix: 普通修复若干")
        self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_version_mismatch_with_changelog(self):
        repo = make_repo(self.tmp.name, version="2.6.0")  # 顶部节 2.6.0，提交说 2.5.0
        self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_stale_commit_out_of_window(self):
        repo = make_repo(self.tmp.name,
                         dates=("2026-11-25T10:00:00+08:00", "2026-11-25T10:00:00+08:00"))
        self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_window_disabled_by_env(self):
        repo = make_repo(self.tmp.name,
                         dates=("2026-11-25T10:00:00+08:00", "2026-11-25T10:00:00+08:00"))
        with mock.patch.dict(os.environ, {"FEIGE_RELEASE_MAX_AGE": "0"}):
            self.assertIsNotNone(feige.detect_release(str(repo), "proj-x"))

    def test_dedup_once_per_version(self):
        repo = make_repo(self.tmp.name)
        self.assertIsNotNone(feige.detect_release(str(repo), "proj-x"))
        feige.mark_release_sent("proj-x", VERSION)
        self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_disabled_by_env(self):
        repo = make_repo(self.tmp.name)
        with mock.patch.dict(os.environ, {"FEIGE_RELEASE_CARD": "0"}):
            self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_missing_changelog(self):
        repo = make_repo(self.tmp.name)
        (repo / "CHANGELOG.md").unlink()
        self.assertIsNone(feige.detect_release(str(repo), "proj-x"))

    def test_non_git_dir(self):
        plain = Path(self.tmp.name) / "plain"
        plain.mkdir()
        self.assertIsNone(feige.detect_release(str(plain), "proj-x"))
        self.assertIsNone(feige.detect_release("", "proj-x"))


class ParseChangelogTest(ReleaseEnvCase):

    def test_sections(self):
        sections = feige.parse_changelog(changelog(VERSION, PREV))
        self.assertEqual([s["version"] for s in sections], [VERSION, PREV])
        top = sections[0]
        self.assertEqual(top["theme"], "🕊️ 战报内置发版卡")
        self.assertEqual(top["date"], "2026-11-29")
        self.assertEqual(sorted(top["kinds"]), ["added", "fixed"])
        self.assertEqual(len(top["kinds"]["added"]), 2)

    def test_unreleased_and_vprefix(self):
        text = ("## [Unreleased]\n\n（空）\n\n"
                "## [v1.0.1] - 2026-01-02 — 首发后小修\n\n### Fixed\n\n- 修了\n")
        sections = feige.parse_changelog(text)
        self.assertEqual([s["version"] for s in sections], ["1.0.1"])

    def test_unknown_kind_interrupts(self):
        text = ("## [1.0.0] - 2026-01-01 — x\n\n"
                "### Notes\n\n- 说明文字\n\n### Added\n\n- 真条目\n")
        sections = feige.parse_changelog(text)
        # 未知子节单独存（不混进已知子节），出卡只渲染 RELEASE_SECTION_ORDER 六类
        self.assertEqual(sections[0]["kinds"]["added"], ["真条目"])
        self.assertEqual(sections[0]["kinds"]["notes"], ["说明文字"])

    def test_non_semver_section_closes(self):
        text = ("## [1.0.0] - 2026-01-01 — x\n\n### Added\n\n- a\n\n"
                "## 链接\n\n[1.0.0]: https://example.com\n")
        sections = feige.parse_changelog(text)
        self.assertEqual([s["version"] for s in sections], ["1.0.0"])
        self.assertEqual(sections[0]["kinds"]["added"], ["a"])


class SanitizeTest(ReleaseEnvCase):

    def test_sanitize_md(self):
        self.assertEqual(feige.sanitize_md("用 `code` 标记"), "用 code 标记")
        self.assertEqual(feige.sanitize_md("泄露 <think> 思考"), "泄露 思考")
        self.assertEqual(feige.sanitize_md("单尖括号 a<b"), "单尖括号 a＜b")
        self.assertEqual(feige.sanitize_md("多  空格"), "多 空格")

    def test_strip_header_emoji(self):
        self.assertEqual(feige.strip_header_emoji("🕊️ Dots Studio 图标 ⚡加速"),
                         "Dots Studio 图标 加速")
        self.assertEqual(feige.strip_header_emoji("v2 → v3"), "v2 → v3")  # 箭头不是 emoji


def _info(**over) -> dict:
    info = {"version": VERSION, "prev": PREV, "date": "2026-11-29",
            "theme": "🕊️ 战报内置发版卡", "project": "proj-x",
            "kinds": {"added": ["条目 `code` 一", "条目二"], "fixed": ["修复 <think> 泄露"]},
            "repo_url": "https://github.com/techysy/demo", "commit_count": "1"}
    info.update(over)
    return info


class BuildReleaseCardTest(ReleaseEnvCase):

    def _elements(self, card):
        return card["body"]["elements"]

    def test_hard_rules(self):
        card = feige.build_release_card(_info())
        self.assertEqual(card["schema"], "2.0")
        header_text = card["header"]["title"]["content"] + \
            card["header"].get("subtitle", {}).get("content", "")
        self.assertIsNone(feige._HEADER_EMOJI_RE.search(header_text))  # header 不带 emoji
        for el in self._elements(card):
            self.assertNotIn(el.get("tag"), ("action", "button"))  # 无按钮
            content = str(el.get("content", ""))
            self.assertNotIn("`", content)  # 无反引号
            i = content.find("<")
            if i >= 0:  # 唯一允许的尖括号是自绘灰页脚 font 标签
                self.assertTrue(content.startswith("<font color='grey'>"), content)

    def test_sections_and_links(self):
        card = feige.build_release_card(_info())
        contents = [str(el.get("content", "")) for el in self._elements(card)]
        self.assertTrue(any(c.startswith("**✨ 新增**") for c in contents))
        self.assertTrue(any(c.startswith("**🐛 修复**") for c in contents))
        self.assertTrue(any("修复 泄露" in c for c in contents))  # <think> 已剥
        links = next(c for c in contents if c.startswith("👉"))
        self.assertIn("[Release 详情](https://github.com/techysy/demo/releases/tag/v2.5.0)", links)
        self.assertIn("[代码对比](https://github.com/techysy/demo/compare/v2.4.0...v2.5.0)", links)

    def test_no_repo_no_links(self):
        card = feige.build_release_card(_info(repo_url="", commit_count=""))
        contents = [str(el.get("content", "")) for el in self._elements(card)]
        self.assertFalse(any(c.startswith("👉") for c in contents))
        self.assertIn("v2.5.0", contents[-1])  # 页脚仍报版本

    def test_footer_stats(self):
        card = feige.build_release_card(
            _info(), {"thinking": 12, "tools": 34, "tokens": 5600, "elapsed": "2m38s"})
        footer = self._elements(card)[-1]["content"]
        self.assertIn("v2.4.0 → v2.5.0 · 1 个提交", footer)
        self.assertIn("💭12", footer)
        self.assertIn("🔧34", footer)
        self.assertIn("🎫5.6k", footer)
        self.assertIn("⏱️2m38s", footer)

    def test_item_cap(self):
        kinds = {"added": [f"条目{i}" for i in range(12)]}
        card = feige.build_release_card(_info(kinds=kinds))
        added = next(str(el["content"]) for el in self._elements(card)
                     if str(el.get("content", "")).startswith("**✨ 新增**"))
        self.assertIn("- 条目9\n", added)     # 前 10 条平铺
        self.assertNotIn("- 条目10", added)   # 第 11 条起折叠
        self.assertIn("……其余 2 条见 Release 详情", added)

    def test_budget_clamp(self):
        kinds = {"added": ["长" * 5000, "长" * 5000, "长" * 5000],
                 "changed": ["更" * 5000], "fixed": ["修" * 5000]}
        card = feige.build_release_card(_info(kinds=kinds))
        raw = json.dumps(card, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(raw), feige.CARD_CARDKIT_SAFE_BYTES)


class ReleaseTargetsFeishuTest(ReleaseEnvCase):

    def _routes(self, doc):
        Path(os.environ["FEIGE_ROUTES_FILE"]).write_text(
            json.dumps({"routes": doc}, ensure_ascii=False), encoding="utf-8")

    def test_all_feishu(self):
        self._routes({"proj-x": [{"channel": "feishu-cardkit", "chat_id": "oc_x"}],
                      "*": [{"channel": "feishu-webhook"}]})
        self.assertTrue(feige.release_targets_feishu("proj-x"))

    def test_dingtalk_target_blocks(self):
        self._routes({"proj-x": [{"channel": "dingtalk-webhook"}]})
        self.assertFalse(feige.release_targets_feishu("proj-x"))

    def test_no_routes_follows_pick_channel(self):
        with mock.patch.object(feige, "pick_channel", return_value="telegram"):
            self.assertFalse(feige.release_targets_feishu("proj-x"))
        with mock.patch.object(feige, "pick_channel", return_value=""):
            self.assertTrue(feige.release_targets_feishu("proj-x"))


class RunSendIntegrationTest(ReleaseEnvCase):

    def _args(self, repo: Path, *extra: str):
        return feige._build_parser().parse_args(
            ["send", "--title=t", "--body=b", "--project=proj-x",
             f"--cwd={repo}", *extra])

    def test_release_replaces_report(self):
        repo = make_repo(self.tmp.name)
        args = self._args(repo, "--route")
        with mock.patch.object(feige, "send_routed", return_value=(True, "ok")) as m:
            self.assertEqual(feige.run_send(args), 0)
        card = m.call_args.kwargs["prebuilt_card"]
        self.assertIsNotNone(card)
        self.assertEqual(card["header"]["title"]["content"], "proj-x v2.5.0 发布")
        # 发送成功 → 记去重状态
        with open(os.environ["FEIGE_RELEASE_STATE_FILE"], encoding="utf-8") as fh:
            self.assertIn("proj-x:2.5.0", json.load(fh))

    def test_non_release_keeps_report(self):
        repo = make_repo(self.tmp.name, subject="Fix: 普通修复若干")
        args = self._args(repo, "--route")
        with mock.patch.object(feige, "send_routed", return_value=(True, "ok")) as m:
            self.assertEqual(feige.run_send(args), 0)
        self.assertIsNone(m.call_args.kwargs["prebuilt_card"])
        self.assertFalse(Path(os.environ["FEIGE_RELEASE_STATE_FILE"]).exists())

    def test_error_status_no_detection(self):
        repo = make_repo(self.tmp.name)
        args = self._args(repo, "--route", "--status=error")
        with mock.patch.object(feige, "send_routed", return_value=(True, "ok")) as m:
            feige.run_send(args)
        self.assertIsNone(m.call_args.kwargs["prebuilt_card"])

    def test_dry_run_no_state_write(self):
        repo = make_repo(self.tmp.name)
        args = self._args(repo, "--route", "--dry-run")
        with mock.patch.object(feige, "send_routed", return_value=(True, "ok")) as m:
            feige.run_send(args)
        self.assertIsNotNone(m.call_args.kwargs["prebuilt_card"])  # 预览也出发版卡
        self.assertFalse(Path(os.environ["FEIGE_RELEASE_STATE_FILE"]).exists())

    def test_non_route_single_channel(self):
        repo = make_repo(self.tmp.name)
        args = self._args(repo)
        with mock.patch.object(feige, "send_report", return_value=(True, "ok")) as m:
            self.assertEqual(feige.run_send(args), 0)
        card = m.call_args.kwargs["prebuilt_card"]
        self.assertIsNotNone(card)

    def test_dingtalk_route_keeps_report(self):
        repo = make_repo(self.tmp.name)
        Path(os.environ["FEIGE_ROUTES_FILE"]).write_text(
            json.dumps({"routes": {"proj-x": [{"channel": "dingtalk-webhook"}]}}),
            encoding="utf-8")
        args = self._args(repo, "--route")
        with mock.patch.object(feige, "send_routed", return_value=(True, "ok")) as m:
            feige.run_send(args)
        self.assertIsNone(m.call_args.kwargs["prebuilt_card"])


if __name__ == "__main__":
    unittest.main()
