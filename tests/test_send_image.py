"""feige send-image 离线单元测试（纯标准库 unittest，不发网络）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import feige  # noqa: E402


class SendImageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_path = Path(self.tmp.name) / "settings.json"
        self.settings_path.write_text(
            json.dumps({
                "feishu_chat_id": "oc_default1234567890abcdef12345678",
                "feishu_chat_id__10router": "oc_router1234567890abcdef123456789",
                "daily_report_chat_id__10router": "oc_daily1234567890abcdef1234567890",
            }),
            encoding="utf-8",
        )
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FEIGE_", "FEISHU_", "LARK_"))}
        env["FEIGE_SETTINGS_FILE"] = str(self.settings_path)
        self._patch = mock.patch.dict(os.environ, env, clear=True)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def _make_file(self, name: str, data: bytes = b"\x89PNG\r\n\x1a\nfake") -> Path:
        p = Path(self.tmp.name) / name
        p.write_bytes(data)
        return p

    def test_rejects_svg(self):
        svg = self._make_file("report.svg", b"<svg></svg>")
        ok, msg = feige.send_feishu_image(str(svg), project="10router")
        self.assertFalse(ok)
        self.assertIn("SVG", msg)

    def test_rejects_missing_and_unsupported(self):
        ok, msg = feige.send_feishu_image(str(Path(self.tmp.name) / "missing.png"))
        self.assertFalse(ok)
        self.assertIn("not found", msg)

        txt = self._make_file("note.txt", b"hello")
        ok, msg = feige.send_feishu_image(str(txt))
        self.assertFalse(ok)
        self.assertIn("unsupported", msg)

    def test_dry_run_masks_chat_id_and_uses_project_chat(self):
        png = self._make_file("10r.png")
        with mock.patch.object(feige, "upload_image_bytes") as mock_up, \
             mock.patch.object(feige, "call_app_api") as mock_api:
            ok, detail = feige.send_feishu_image(str(png), project="10router", dry_run=True)
        self.assertTrue(ok)
        mock_up.assert_not_called()
        mock_api.assert_not_called()
        payload = json.loads(detail)
        self.assertEqual(payload["msg_type"], "image")
        self.assertEqual(payload["project"], "10router")
        self.assertEqual(payload["content_type"], "image/png")
        self.assertEqual(payload["chat_id"], "oc_r...6789")

    def test_sends_image_to_project_chat(self):
        png = self._make_file("10r.png", b"\x89PNG\r\n\x1a\nbody")
        with mock.patch.object(feige, "upload_image_bytes", return_value="img_v3_test") as mock_up, \
             mock.patch.object(feige, "call_app_api",
                               return_value={"code": 0, "data": {"message_id": "om_123"}}) as mock_api:
            ok, detail = feige.send_feishu_image(str(png), project="10router")
        self.assertTrue(ok)
        self.assertIn("om_123", detail)
        mock_up.assert_called_once_with(b"\x89PNG\r\n\x1a\nbody", filename="10r.png", content_type="image/png")
        method, path, body = mock_api.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/im/v1/messages?receive_id_type=chat_id")
        self.assertEqual(body["receive_id"], "oc_router1234567890abcdef123456789")
        self.assertEqual(body["msg_type"], "image")
        self.assertEqual(json.loads(body["content"]), {"image_key": "img_v3_test"})

    def test_reply_to_message_uses_reply_endpoint(self):
        jpg = self._make_file("pic.jpg", b"\xff\xd8\xff\xe0jpg")
        with mock.patch.object(feige, "upload_image_bytes", return_value="img_jpg") as mock_up, \
             mock.patch.object(feige, "call_app_api",
                               return_value={"code": 0, "data": {"message_id": "om_456"}}) as mock_api:
            ok, detail = feige.send_feishu_image(str(jpg), reply_to_message_id="om_parent")
        self.assertTrue(ok)
        self.assertIn("om_456", detail)
        mock_up.assert_called_once_with(b"\xff\xd8\xff\xe0jpg", filename="pic.jpg", content_type="image/jpeg")
        method, path, body = mock_api.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/im/v1/messages/om_parent/reply")
        self.assertEqual(body["msg_type"], "image")

    def test_fail_open_on_upload_error(self):
        png = self._make_file("bad.png")
        with mock.patch.object(feige, "upload_image_bytes", side_effect=RuntimeError("boom")):
            ok, detail = feige.send_feishu_image(str(png), project="10router")
        self.assertFalse(ok)
        self.assertIn("boom", detail)

    def test_chat_key_overrides_project_and_never_falls_back(self):
        png = self._make_file("daily.png")
        with mock.patch.object(feige, "upload_image_bytes", return_value="img_daily") as mock_up, \
             mock.patch.object(feige, "call_app_api",
                               return_value={"code": 0, "data": {"message_id": "om_daily"}}) as mock_api:
            ok, detail = feige.send_feishu_image(str(png), chat_key="daily_report_chat_id__10router")
        self.assertTrue(ok)
        self.assertIn("om_daily", detail)
        mock_up.assert_called_once()
        _, _, body = mock_api.call_args.args
        self.assertEqual(body["receive_id"], "oc_daily1234567890abcdef1234567890")

        ok_miss, msg_miss = feige.send_feishu_image(str(png), chat_key="nonexistent_chat_key")
        self.assertFalse(ok_miss)
        self.assertIn("no fallback", msg_miss)

    def test_image_chat_targets_map_takes_priority_over_top_level(self):
        self.settings_path.write_text(
            json.dumps({
                "feishu_chat_id": "oc_default1234567890abcdef12345678",
                "daily_report_chat_id__10router": "oc_legacy1234567890abcdef123456789",
                "image_chat_targets": {
                    "daily_report_chat_id__10router": "oc_mapped1234567890abcdef123456789",
                    "ops-alert": "oc_ops1234567890abcdef123456789012",
                },
            }),
            encoding="utf-8",
        )
        self.assertEqual(
            feige.resolve_image_chat_id("daily_report_chat_id__10router"),
            "oc_mapped1234567890abcdef123456789",
        )
        self.assertEqual(
            feige.resolve_image_chat_id("ops-alert"),
            "oc_ops1234567890abcdef123456789012",
        )
        self.assertEqual(feige.resolve_image_chat_id("missing"), "")

    def test_cli_send_image_dry_run(self):
        png = self._make_file("cli.png")
        rc = feige.main(["send-image", "--image", str(png), "--project", "10router", "--dry-run"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
