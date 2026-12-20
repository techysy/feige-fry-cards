"""feige Studio「独立发图目标群」弹窗与表单校验测试（全离线）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import feige  # noqa: E402
import webui  # noqa: E402


class ImageTargetsUITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_path = Path(self.tmp.name) / "settings.json"
        self.settings_path.write_text(
            json.dumps({
                "feishu_chat_id": "oc_default1234567890abcdef12345678",
                "daily_report_chat_id__10router": "oc_legacy1234567890abcdef123456789",
            }),
            encoding="utf-8",
        )
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FEIGE_", "FEISHU_", "LARK_"))}
        env["FEIGE_SETTINGS_FILE"] = str(self.settings_path)
        self._patch = mock.patch.dict(os.environ, env, clear=True)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_studio_renders_image_targets_modal_and_legacy_row(self):
        html = webui.page_studio().decode("utf-8")
        self.assertIn("modal-image-targets", html)
        self.assertIn("独立发图目标群", html)
        self.assertIn("daily_report_chat_id__10router", html)
        self.assertIn("oc_legacy1234567890abcdef123456789", html)
        self.assertIn("img-target-add", html)
        self.assertIn("仅发图请用「独立发图目标群」", html)

    def test_apply_saves_targets_and_migrates_legacy_key(self):
        settings = {
            "feishu_chat_id": "oc_default1234567890abcdef12345678",
            "daily_report_chat_id__10router": "oc_legacy1234567890abcdef123456789",
        }
        form = {
            "form": ["image_targets"],
            "img_target_key": ["daily_report_chat_id__10router", "imgmark-daily", ""],
            "img_target_chat": [
                "oc_router1234567890abcdef123456789",
                "oc_imgmark234567890abcdef123456789",
                "",
            ],
        }
        err = webui.apply_settings_card(form, settings)
        self.assertEqual(err, "")
        self.assertNotIn("daily_report_chat_id__10router", settings)
        self.assertEqual(settings["feishu_chat_id"], "oc_default1234567890abcdef12345678")
        self.assertEqual(settings["image_chat_targets"], {
            "daily_report_chat_id__10router": "oc_router1234567890abcdef123456789",
            "imgmark-daily": "oc_imgmark234567890abcdef123456789",
        })

    def test_apply_rejects_invalid_entries(self):
        cases = [
            (["only-key"], [""], "同时填写"),
            (["feishu_chat_id__10router"], ["oc_router1234567890abcdef123456789"], "普通默认战报"),
            (["feishu_chat_id"], ["oc_router1234567890abcdef123456789"], "普通默认战报"),
            (["dup", "dup"], ["oc_router1234567890abcdef123456789", "oc_other1234567890abcdef1234567890"], "重复"),
            (["bad key!"], ["oc_router1234567890abcdef123456789"], "不合法"),
            (["good-key"], ["not_a_chat_id"], "oc_"),
        ]
        for keys, chats, needle in cases:
            with self.subTest(keys=keys, chats=chats):
                err = webui.apply_settings_card(
                    {"form": ["image_targets"], "img_target_key": keys, "img_target_chat": chats},
                    {},
                )
                self.assertIn(needle, err)

    def test_post_keeps_blank_values_for_alignment(self):
        body = urllib.parse.urlencode([
            ("form", "image_targets"),
            ("img_target_key", "first-key"),
            ("img_target_chat", ""),
            ("img_target_key", "second-key"),
            ("img_target_chat", "oc_second1234567890abcdef123456789"),
        ]).encode("utf-8")
        resp = webui.handle_settings_post(body).decode("utf-8")
        self.assertIn("第 1 行键名与 chat_id 需同时填写", resp)

    def test_post_persists_empty_clear_and_keeps_other_keys(self):
        body = urllib.parse.urlencode([
            ("form", "image_targets"),
            ("img_target_key", ""),
            ("img_target_chat", ""),
        ]).encode("utf-8")
        resp = webui.handle_settings_post(body).decode("utf-8")
        self.assertIn("独立发图目标群已保存", resp)
        saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertNotIn("image_chat_targets", saved)
        self.assertNotIn("daily_report_chat_id__10router", saved)
        self.assertEqual(saved["feishu_chat_id"], "oc_default1234567890abcdef12345678")


if __name__ == "__main__":
    unittest.main()
