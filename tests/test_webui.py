"""Offline tests for WebUI pages, route editing, and HTTP guards."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import feige  # noqa: E402
import webui  # noqa: E402


class WebuiPagesTest(unittest.TestCase):
    def test_page_escapes_title_and_includes_generated_markup(self):
        rendered = webui.page('<title>', '<b>generated markup</b>').decode("utf-8")
        self.assertIn("&lt;title&gt;", rendered)
        self.assertIn("<b>generated markup</b>", rendered)

    def test_header_links_to_github_repo(self):
        # 页头右上角：主题切换钮左侧的 GitHub 仓库入口（外链必须带 rel=noopener）
        rendered = webui.page("配置", "").decode("utf-8")
        self.assertIn('href="https://github.com/techysy/feige-fry-cards"', rendered)
        self.assertIn('rel="noopener noreferrer"', rendered)
        self.assertLess(rendered.index("github.com/techysy/feige-fry-cards"),
                        rendered.index('id="btn-theme"'))

    def test_channel_status_exposes_only_booleans(self):
        with mock.patch.object(webui.feige, "webhook_url", return_value="https://secret.invalid/key"), \
                mock.patch.object(webui.feige, "_env", side_effect=lambda name, *aliases: {
                    "FEISHU_APP_ID": "app-id", "FEISHU_APP_SECRET": "app-secret",
                    "DINGTALK_WEBHOOK": "ding-key", "TELEGRAM_BOT_TOKEN": "bot-token",
                    "TELEGRAM_CHAT_ID": "chat-id",
                }.get(name, "")):
            result = webui.channel_status()

        self.assertEqual(result, {
            "feishu-webhook": True,
            "feishu-cardkit": True,
            "dingtalk-webhook": True,
            "telegram": True,
        })
        self.assertTrue(all(type(value) is bool for value in result.values()))

    def test_studio_shows_configuration_without_secret_values(self):
        marker = "never-render-this-secret"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FEIGE_", "FEISHU_"))}
        env["FEISHU_CARD_WEBHOOK"] = marker
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(webui.feige, "routes_file_path", return_value="routes.json"), \
                mock.patch.object(webui.feige, "load_routes", return_value=None):
            rendered = webui.page_studio().decode("utf-8")

        self.assertIn("飞书渠道", rendered)
        self.assertNotIn(marker, rendered)  # webhook 值绝不回显，只显已配置徽章

    def test_studio_grid_is_width_adaptive_masonry(self):
        # CSS 多列是顺序填充：高卡断到下一列、前一列吊大空洞、窄屏横向溢出顶出滚动条。
        # 配置页必须是按宽度自适应的真瀑布流：等宽 flex 列 + JS 装最矮列。
        rendered = webui.page_studio().decode("utf-8")
        self.assertIn(".grid{display:flex;flex-direction:column", rendered)
        self.assertIn(".grid>.mcol{flex:1 1 0", rendered)
        self.assertIn("function layoutMasonry", rendered)
        self.assertNotIn("columns:420px", rendered)   # 不得退回多列
        self.assertNotIn(".grid{display:grid", rendered)  # 也不得退回行式 grid

    def test_studio_menus_anchor_to_viewport(self):
        # 下拉菜单必须 fixed 锚定按钮视口坐标：不被卡片/列宽裁切、贴底自动上翻
        rendered = webui.page_studio().decode("utf-8")
        self.assertIn("function positionMenu", rendered)
        self.assertIn(".menu-select .ms-menu{position:fixed", rendered)
        self.assertIn(".preset-menu{position:fixed", rendered)
        self.assertIn("positionMenu(menu, btn)", rendered)

    def test_nav_aligns_with_card_left_edge(self):
        # 导航左缘 = 居中列外缘 + 22px 内边距，与卡片左缘齐平（此前凸出 22px）
        rendered = webui.page_studio().decode("utf-8")
        self.assertIn("calc((100% - var(--col-w))/2 + 22px)", rendered)

    def test_warn_banner_truncates_on_narrow_screens(self):
        # 非宽屏提示单行截断（不再挤四排），宽屏恢复完整换行
        rendered = webui.page_studio().decode("utf-8")
        self.assertIn(".warn-line{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}", rendered)
        self.assertIn("@media (min-width:1420px){.warn-line{white-space:normal;overflow:visible}}", rendered)
        self.assertEqual(rendered.count("class=\"warn-line\""), 2)

    def test_wide_banner_exposes_closed_details_content(self):
        # 隐藏 summary 后，宽屏必须显式显示 details 的伪元素，不能只设置子元素 display。
        self.assertIn(
            "details.warn-fold:not([open])::details-content{content-visibility:visible}",
            webui.page_studio().decode("utf-8"),
        )

    def test_studio_home_has_no_duplicate_routes_card(self):
        # 群路由有独立页签，主页底部不再重复挂入口卡
        rendered = webui.page_studio().decode("utf-8")
        self.assertNotIn("编辑群路由", rendered)
        self.assertIn("/routes", rendered)  # 页签导航入口仍在

    def test_status_page_lists_channels_and_test_buttons(self):
        rendered = webui.page_status().decode("utf-8")
        for ch in webui.feige.CHANNELS:
            self.assertIn(ch, rendered)
        self.assertIn("发送测试卡", rendered)

    def test_routes_form_escapes_user_values(self):
        doc = {"routes": {"<project>": [{
            "channel": "feishu-webhook", "webhook": "<img src=x>",
        }]}}
        rendered = webui._routes_form(doc).decode("utf-8")

        self.assertIn("&lt;project&gt;", rendered)
        self.assertIn("&lt;img src=x&gt;", rendered)
        self.assertNotIn("<img src=x>", rendered)

    def test_preview_dry_run_escapes_user_content(self):
        query = urllib.parse.parse_qs(urllib.parse.urlencode({
            "go": "1", "title": "<script>title</script>",
            "body": "<img src=x>", "status": "running", "thinking": "2", "tools": "3",
        }))
        with mock.patch.object(webui.feige, "send_report", return_value=(True, '{"ok":true}')) as send:
            rendered = webui.page_preview(query).decode("utf-8")

        send.assert_called_once()
        self.assertTrue(send.call_args.kwargs["dry_run"])
        self.assertIn("&lt;script&gt;title&lt;/script&gt;", rendered)
        self.assertIn("&lt;img src=x&gt;", rendered)
        self.assertNotIn("<script>title</script>", rendered)
        self.assertNotIn("<img src=x>", rendered)


class RoutesFormTest(unittest.TestCase):
    def test_parse_form_skips_empty_rows_and_preserves_env_references(self):
        form = {
            "proj_0": [" project-a "],
            "ch_0_0": ["dingtalk-webhook"], "wh_0_0": ["$DINGTALK_WEBHOOK"],
            "sec_0_0": ["$DINGTALK_SECRET"],
            "ch_0_1": [""], "wh_0_1": [""],
            "proj_1": ["*"],
        }
        doc, error = webui._parse_routes_form(form)

        self.assertEqual(error, "")
        self.assertEqual(doc, {"routes": {
            "project-a": [{"channel": "dingtalk-webhook", "webhook": "$DINGTALK_WEBHOOK",
                           "secret": "$DINGTALK_SECRET"}],
            "*": [],
        }})

    def test_parse_form_rejects_target_without_valid_channel(self):
        form = {"proj_0": ["project-a"], "wh_0_0": ["https://hook.invalid"]}
        doc, error = webui._parse_routes_form(form)

        self.assertIsNone(doc)
        self.assertIn("channel", error)

    def test_save_routes_creates_backup_and_keeps_env_reference(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            routes_file = Path(temp_dir) / "routes.json"
            routes_file.write_text('{"routes": {}}\n', encoding="utf-8")
            body = urllib.parse.urlencode({
                "proj_0": "project-a", "ch_0_0": "dingtalk-webhook",
                "wh_0_0": "$DINGTALK_WEBHOOK", "sec_0_0": "$DINGTALK_SECRET",
            }).encode("utf-8")
            with mock.patch.object(webui.feige, "routes_file_path", return_value=str(routes_file)), \
                    mock.patch.object(webui.feige, "load_routes", return_value={"routes": {}}):
                rendered = webui.handle_routes_post(body).decode("utf-8")

            saved = json.loads(routes_file.read_text(encoding="utf-8"))
            backup = json.loads(Path(str(routes_file) + ".bak").read_text(encoding="utf-8"))

        self.assertEqual(saved["routes"]["project-a"][0]["webhook"], "$DINGTALK_WEBHOOK")
        self.assertEqual(saved["routes"]["project-a"][0]["secret"], "$DINGTALK_SECRET")
        self.assertEqual(backup, {"routes": {}})
        self.assertIn("已保存", rendered)

    def test_save_failure_is_rendered_as_error(self):
        body = urllib.parse.urlencode({"proj_0": "project-a"}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            routes_file = Path(temp_dir) / "routes.json"
            with mock.patch.object(webui.feige, "routes_file_path", return_value=str(routes_file)), \
                    mock.patch.object(webui.feige, "load_routes", return_value={"routes": {}}), \
                    mock.patch.object(webui.os, "replace", side_effect=OSError("disk unavailable")):
                rendered = webui.handle_routes_post(body).decode("utf-8")

        self.assertIn("保存失败", rendered)
        self.assertIn("disk unavailable", rendered)


class TestSendHandlerTest(unittest.TestCase):
    def test_unconfigured_channel_does_not_send(self):
        body = urllib.parse.urlencode({"channel": "feishu-webhook"}).encode("utf-8")
        with mock.patch.object(webui, "channel_status", return_value={"feishu-webhook": False}), \
                mock.patch.object(webui.feige, "send_report") as send:
            rendered = webui.handle_test_post(body).decode("utf-8")

        send.assert_not_called()
        self.assertIn("未配置", rendered)

    def test_configured_channel_sends_fixed_card_and_redacts_result(self):
        body = urllib.parse.urlencode({"channel": "feishu-webhook"}).encode("utf-8")
        with mock.patch.object(webui, "channel_status", return_value={"feishu-webhook": True}), \
                mock.patch.object(webui.feige, "send_report", return_value=(False, "failed SECRET_VALUE")) as send, \
                mock.patch.object(webui.feige, "redact", return_value="failed [REDACTED]"):
            rendered = webui.handle_test_post(body).decode("utf-8")

        self.assertEqual(send.call_args.kwargs["channel"], "feishu-webhook")
        self.assertIn("failed [REDACTED]", rendered)
        self.assertNotIn("SECRET_VALUE", rendered)


class WebuiHttpTest(unittest.TestCase):
    def setUp(self):
        self.server = webui.Server(("127.0.0.1", 0), webui.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        result = response.status, response.getheader("Content-Type"), response.read().decode("utf-8")
        conn.close()
        return result

    def test_overview_http_response(self):
        with mock.patch.object(webui, "page_studio", return_value=b"studio"):
            status, content_type, body = self.request("GET", "/")

        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/html; charset=utf-8")
        self.assertEqual(body, "studio")

    def test_cross_site_post_is_rejected_before_dispatch(self):
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://evil.example",
        }
        with mock.patch.object(webui, "handle_routes_post") as handler:
            status, _, body = self.request("POST", "/routes", body=b"proj_0=x", headers=headers)

        self.assertEqual(status, 403)
        self.assertIn("跨站请求被拒绝", body)
        handler.assert_not_called()

    def test_dns_rebinding_host_is_rejected(self):
        headers = {"Host": f"evil.example:{self.port}"}
        status, _, body = self.request("GET", "/", headers=headers)

        self.assertEqual(status, 403)
        self.assertIn("Host 不被允许", body)


class StatsScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Path(self.tmp.name) / "s.json"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FEIGE_", "FEISHU_", "LARK_", "DINGTALK_", "TELEGRAM_"))}
        env["FEIGE_SETTINGS_FILE"] = str(self.settings)
        self._patch = mock.patch.dict(os.environ, env, clear=True)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_scope_resolution_order(self):
        """env FEIGE_STATS_SCOPE > 设置文件 > 默认 turn。"""
        self.assertEqual(feige.stats_scope(), "turn")
        self.settings.write_text('{"stats_scope": "session"}', encoding="utf-8")
        self.assertEqual(feige.stats_scope(), "session")
        self.settings.write_text('{"stats_scope": "bogus"}', encoding="utf-8")
        self.assertEqual(feige.stats_scope(), "turn")
        with mock.patch.dict(os.environ, {"FEIGE_STATS_SCOPE": "session"}):
            self.assertEqual(feige.stats_scope(), "session")

    def test_handle_settings_post(self):
        resp = webui.handle_settings_post(b"form=behavior&stats_scope=session").decode("utf-8")
        self.assertIn("行为开关已保存", resp)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["stats_scope"], "session")
        self.assertFalse(Path(str(self.settings) + ".tmp").exists())  # 原子写不留临时文件
        # 首次保存没有旧文件可备份；第二次才产生 .bak
        webui.handle_settings_post(b"form=behavior&stats_scope=turn&debounce_seconds=5")
        self.assertEqual(json.loads(Path(str(self.settings) + ".bak").read_text(encoding="utf-8"))["stats_scope"],
                         "session")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["stats_scope"], "turn")
        resp = webui.handle_settings_post(b"form=behavior&stats_scope=bogus").decode("utf-8")
        self.assertIn("非法统计口径", resp)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["stats_scope"], "turn")

    def test_secret_keys_never_render_and_keep_on_empty(self):
        """密钥：保存后页面不回显值；留空不修改；勾选清除才删。"""
        body = urllib.parse.urlencode({"form": "llm", "llm_api_key": "sk-studio-1"}).encode()
        resp = webui.handle_settings_post(body).decode("utf-8")
        self.assertIn("总结凭据已保存", resp)
        self.assertNotIn("sk-studio-1", resp)
        doc = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(doc["llm_api_key"], "sk-studio-1")
        # 空提交：保持现状
        webui.handle_settings_post(b"form=llm")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["llm_api_key"],
                         "sk-studio-1")
        # 清除
        webui.handle_settings_post(b"form=llm&clear_llm_api_key=1")
        self.assertNotIn("llm_api_key", json.loads(self.settings.read_text(encoding="utf-8")))
        page = webui.page_studio().decode("utf-8")
        self.assertNotIn("sk-studio-1", page)

    def test_studio_page_shows_current_values_and_badges(self):
        self.settings.write_text(json.dumps({"feishu_app_id": "cli_123",
                                             "llm_api_key": "sk-page-keep",
                                             "llm_model": "glm-4", "stats_scope": "session"}),
                                 encoding="utf-8")
        page = webui.page_studio().decode("utf-8")
        self.assertIn("cli_123", page)          # 非敏感值回显
        self.assertIn("glm-4", page)
        self.assertNotIn("sk-page-keep", page)  # 密钥绝不回显
        self.assertIn("已配置 · 设置文件", page)
        self.assertIn("value='session' selected", page)
        # 环境变量优先来源标注
        os.environ["FEISHU_APP_ID"] = "cli_env"
        page = webui.page_studio().decode("utf-8")
        self.assertIn("已配置 · 环境变量", page)

    def test_unknown_card_and_validation_errors(self):
        resp = webui.handle_settings_post(b"form=nope").decode("utf-8")
        self.assertIn("未知设置卡片", resp)
        resp = webui.handle_settings_post(b"form=llm_policy&llm_max_chars=abc").decode("utf-8")
        self.assertIn("非法摘要目标字数", resp)
        resp = webui.handle_settings_post(b"form=llm_policy&llm_min_chars=abc").decode("utf-8")
        self.assertIn("非法总结触发字数", resp)
        resp = webui.handle_settings_post(b"form=behavior&debounce_seconds=x").decode("utf-8")
        self.assertIn("非法去抖秒数", resp)

    def test_llm_min_chars_save_and_page(self):
        """总结触发字数：保存校验（≥0）、留空回默认、页面渲染提示文案。"""
        webui.handle_settings_post(b"form=llm_policy&llm_min_chars=500")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["llm_min_chars"], "500")
        webui.handle_settings_post(b"form=llm_policy&llm_min_chars=0")  # 0 合法：只在超上限才总结
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["llm_min_chars"], "0")
        webui.handle_settings_post(b"form=llm_policy")  # 留空 = 删键回默认 300
        self.assertNotIn("llm_min_chars", json.loads(self.settings.read_text(encoding="utf-8")))
        page = webui.page_studio().decode("utf-8")
        self.assertIn("总结触发字数", page)
        self.assertIn("llm_min_chars", page)

    def test_panel_and_footer_chips_save_independently(self):
        """面板头/脚注两套 chips + 脚注显隐开关：面板卡白名单内独立保存。

        「面板设置」已从交互卡里拆成独立弹窗，保存作用域也跟着独立——
        拆的时候最容易出的事故是存交互卡把面板那组键刷成默认（_BOOL_KEYS
        不勾就写 "0"），所以这里两条都锁住。
        """
        page = webui.page_studio().decode("utf-8")
        self.assertIn("统一面板头字段（panel）", page)
        self.assertIn("底部脚注字段（footer）", page)
        self.assertIn("显示底部统计脚注行", page)
        self.assertIn("panel_fields-chips-box", page)
        self.assertIn("footer_fields-chips-box", page)
        # 面板默认不含项目 chip 激活；脚注默认全字段激活
        self.assertIn("name='panel_fields' id='panel_fields_val' value='model,thinking,tools,context,tokens,elapsed'", page)
        self.assertIn("name='footer_fields' id='footer_fields_val' value='project,model,thinking,tools,context,tokens,elapsed'", page)
        # 这组字段现在活在弹窗里，不再摊在长卡正文上
        self.assertIn("modal-panel", page)

        body = urllib.parse.urlencode({
            "form": "panel",
            "panel_fields": "model,tools",
            "footer_enabled": "1",
            "footer_fields": "project,elapsed",
        }).encode("utf-8")
        resp = webui.handle_settings_post(body).decode("utf-8")
        self.assertIn("面板设置已保存", resp)
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved["panel_fields"], ["model", "tools"])
        self.assertEqual(saved["footer_fields"], ["project", "elapsed"])
        self.assertEqual(saved["footer_enabled"], "1")
        self.assertEqual(feige._panel_field_order(), ("model", "tools"))
        self.assertTrue(feige.footer_enabled())
        # 不勾开关再存：显式写 0（关），字段配置保留
        webui.handle_settings_post(b"form=panel&panel_fields=model&footer_fields=")
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved["footer_enabled"], "0")
        self.assertEqual(saved["panel_fields"], ["model"])
        self.assertEqual(saved["footer_fields"], [])  # 空 = 全隐藏（合法）
        self.assertFalse(feige.footer_enabled())

    def test_saving_interactive_card_keeps_panel_settings(self):
        """拆卡后最该防的回归：存交互卡不得把面板那组键刷成默认。

        两组共用 _BOOL_KEYS 里的布尔口径（表单没带该键 = 没勾 = 显式写 "0"），
        所以白名单必须各自收窄；沿用并集的话，只勾一下 CardKit 开关就会顺手
        关掉厂商 Logo、折叠面板默认展开、宿主前缀，用户看不出发生了什么。
        """
        webui.handle_settings_post(urllib.parse.urlencode({
            "form": "panel",
            "vendor_logo_enabled": "1",
            "panel_expanded": "1",
            "panel_host_prefix": "1",
            "context_style": "bar",
            "panel_fields": "model,tools",
        }).encode("utf-8"))
        before = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(before["vendor_logo_enabled"], "1")

        webui.handle_settings_post(urllib.parse.urlencode({
            "form": "interactive",
            "feishu_interactive": "1",
            "feishu_ws_enabled": "0",
        }).encode("utf-8"))
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved["feishu_interactive"], "1")
        for key in ("vendor_logo_enabled", "panel_expanded", "panel_host_prefix",
                    "context_style", "panel_fields"):
            self.assertEqual(saved[key], before[key], f"存交互卡把 {key} 刷掉了")

    def test_llm_off_toggle_writes_and_clears_summarize(self):
        webui.handle_settings_post(b"form=llm&llm_api_key=sk-1")
        webui.handle_settings_post(b"form=llm_policy&llm_off=1")
        self.assertIs(json.loads(self.settings.read_text(encoding="utf-8"))["summarize"], False)
        webui.handle_settings_post(b"form=llm_policy")  # 不勾 = 回到跟随 key
        self.assertNotIn("summarize", json.loads(self.settings.read_text(encoding="utf-8")))

    def test_fetch_models_api_endpoint(self):
        """测试 /api/llm/models 路由：成功与错误返回标准 JSON 结构。"""
        server = webui.Server(("127.0.0.1", 0), webui.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]

        mock_models = [
            {"id": "openai/gpt-4o", "owned_by": "openai", "context_window": 128000},
            {"id": "qwen/qwen-2.5", "owned_by": "alibaba", "context_window": 32000}
        ]

        try:
            with mock.patch.object(feige, "fetch_models", return_value=mock_models):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                payload = json.dumps({"base_url": "https://api.openai.com/v1", "api_key": "sk-test"}).encode("utf-8")
                conn.request("POST", "/api/llm/models", body=payload,
                             headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data.get("ok"))
                self.assertEqual(len(data.get("models")), 2)
                self.assertEqual(data["models"][0]["id"], "openai/gpt-4o")
                conn.close()

            # 异常时返回 502 并携带错误信息
            with mock.patch.object(feige, "fetch_models", side_effect=RuntimeError("服务拒绝连接")):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                payload = json.dumps({"base_url": "https://bad.url"}).encode("utf-8")
                conn.request("POST", "/api/llm/models", body=payload,
                             headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 502)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(data.get("ok"))
                self.assertIn("服务拒绝连接", data.get("error"))
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


class ContextStyleStudioTest(unittest.TestCase):
    """#224 四项：渠道收进一个菜单、「具体设置」弹窗、状态灯、上下文样式可切换。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Path(self.tmp.name) / "s.json"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FEIGE_", "FEISHU_", "LARK_", "DINGTALK_", "TELEGRAM_"))}
        env["FEIGE_SETTINGS_FILE"] = str(self.settings)
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_channels_collapsed_into_one_menu_card(self):
        page = webui.page_studio().decode("utf-8")
        self.assertIn("ch-menu", page)
        self.assertIn("具体设置", page)
        # 三个渠道各一行菜单 + 独立发图目标群一行 + 「面板设置」一行 + 长连接实况一行 = 6 行。
        self.assertEqual(page.count("class='ch-row'"), 6)
        for did in ("modal-feishu", "modal-dingtalk", "modal-telegram", "modal-image-targets", "modal-panel"):
            self.assertIn(f"id='{did}'", page)
        self.assertIn("<dialog class='feige-modal'", page)
        # 弹窗内表单仍能独立保存（白名单卡片键没丢）
        self.assertIn("name='form' value='dingtalk'", page)
        self.assertIn("name='form' value='telegram'", page)
        self.assertIn("name='form' value='image_targets'", page)
        self.assertIn("name='form' value='panel'", page)

    def test_modal_css_seals_both_open_paths(self):
        """弹层样式必须自己定死几何，且收起态显式不显示。

        showModal() 不可用时会退回非模态 open 属性，那时 UA 不给限高/居中/遮罩，
        内容就长到视口外（用户截图里「字段跑到框外」）；而基样式一旦给出 display，
        优先级又高于 dialog:not([open]){display:none}，关着的弹窗也会被排出来互相叠压。
        """
        page = webui.page_studio().decode("utf-8")
        base = page.split("dialog.feige-modal{")[1].split("}")[0]
        self.assertNotIn("display", base)          # 基样式不许声明 display
        for decl in ("position:fixed", "inset:0", "margin:auto", "max-height:calc(100vh - 32px)"):
            self.assertIn(decl, base)              # 两条路径都居中限高
        self.assertIn("dialog.feige-modal:not([open]){display:none}", page)
        self.assertIn("dialog.feige-modal[open]{display:flex}", page)
        # 收起的折叠区不能押 ::details-content 的引擎行为
        self.assertIn("details.fold-card:not([open])>.fold-body{display:none}", page)
        # 兜底路径没有 ::backdrop，必须自带遮罩
        self.assertIn("data-scrim-for=", page)
        self.assertIn(".fm-scrim{position:fixed", page)

    def test_menu_select_outside_click_uses_contains(self):
        """closest() 只吃选择器字符串，传 Element 会在每次点击时抛 SyntaxError。"""
        page = webui.page_studio().decode("utf-8")
        self.assertNotIn("closest(box)", page)
        self.assertIn("box.contains(t)", page)

    def test_position_menu_honors_dialog_bounds(self):
        """弹窗里的下拉必须按弹窗正文边界定位，不能只按整页视口。

        实测（1200×760，把「面板头上下文样式」滚到正文最下缘点开）：旧实现算出菜单
        [641, 738]，弹窗底 703 / 保存条顶 649 —— 第三个选项整个掉到圆角框外压在遮罩上；
        认边界后向上翻成 [508, 605]，全在框内。这条只锁静态形状，行为由浏览器实测保证。
        """
        page = webui.page_studio().decode("utf-8")
        body = page.split("function positionMenu(menu, btn){")[1].split("\n}")[0]
        self.assertIn("closest('dialog.feige-modal')", body)
        self.assertIn(".fm-body", body)
        # 下缘要让开 sticky 保存条，否则菜单压在按钮上
        self.assertIn("form>p:last-child", body)
        # 兜底：可用空间太窄就退回按视口算，别把菜单压成一条
        self.assertIn("if(hi - lo >= 90)", body)

    def test_status_lamps_render_with_badges(self):
        page = webui.page_studio().decode("utf-8")
        self.assertIn("class='lamp'", page)          # 未配置 = 灰灯
        self.settings.write_text(json.dumps({"feishu_app_id": "cli_1"}), encoding="utf-8")
        page = webui.page_studio().decode("utf-8")
        self.assertIn("class='lamp on'", page)        # 设置文件已配 = 绿灯
        self.assertIn("已配置 · 设置文件", page)
        with mock.patch.dict(os.environ, {"FEISHU_APP_ID": "cli_env"}):
            page = webui.page_studio().decode("utf-8")
            self.assertIn("class='lamp env'", page)   # 环境变量接管 = 橙灯
            self.assertIn("已配置 · 环境变量", page)

    def test_context_style_menu_field_saves(self):
        page = webui.page_studio().decode("utf-8")
        self.assertIn("面板头上下文样式", page)
        self.assertIn("name='context_style'", page)
        self.assertIn("menu-select", page)
        # 三档齐备，默认 text_bar（菜单按钮显示组合档标签）
        for v in ("text", "bar", "text_bar"):
            self.assertIn(f"data-value='{v}'", page)
        webui.handle_settings_post(b"form=panel&context_style=text")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["context_style"],
                         "text")
        self.assertEqual(feige.context_style(), "text")
        # 旧口径 plain 归一存成 text（不再写回旧值）
        webui.handle_settings_post(b"form=panel&context_style=plain")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["context_style"],
                         "text")
        # 非法值原样拒绝
        resp = webui.handle_settings_post(b"form=panel&context_style=sparkline").decode("utf-8")
        self.assertIn("非法上下文样式", resp)
        # 留空（手搓请求不带键）保持现状
        webui.handle_settings_post(b"form=panel")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["context_style"],
                         "text")

    def test_preview_passes_context_style_without_writing_settings(self):
        for style, expect_bar in (("text", False), ("bar", "bare"), ("text_bar", True)):
            q = urllib.parse.parse_qs(urllib.parse.urlencode({
                "go": "1", "channel": "feishu-cardkit", "model": "claude-sonnet-4",
                "context": "150.0k/1.0m (15%)", "context_style": style}))
            with mock.patch.object(webui.feige, "send_report",
                                   return_value=(True, '{"ok":true}')) as send:
                page = webui.page_preview(q).decode("utf-8")
            self.assertEqual(send.call_args.kwargs["context_style"], style)
            self.assertFalse(self.settings.exists())  # 预览临时覆盖，绝不写设置文件
            if expect_bar is True:
                self.assertIn("150.0k/1.0m [█▓░░░░░░] 15%", page)
            elif expect_bar == "bare":
                self.assertIn("[█▓░░░░░░] 15%", page)
                self.assertNotIn("150.0k/1.0m [█▓░░░░░░] 15%", page)
            else:
                self.assertNotIn("[█▓░░░░░░] 15%", page)  # SSR 基线不画进度条
                self.assertIn("150.0k/1.0m (15%)", page)
        # 跟随设置口径（默认 text_bar）
        with mock.patch.object(webui.feige, "send_report",
                               return_value=(True, '{"ok":true}')) as send:
            follow_page = webui.page_preview(urllib.parse.parse_qs(
                "go=1&context=150.0k/1.0m (15%)")).decode("utf-8")
        self.assertEqual(send.call_args.kwargs["context_style"], "text_bar")
        self.assertIn("150.0k/1.0m [█▓░░░░░░] 15%", follow_page)

    def test_panel_host_prefix_checkbox_saves_and_previews(self):
        page = webui.page_studio().decode("utf-8")
        self.assertIn("面板头模型名带宿主前缀", page)
        self.assertIn("name='panel_host_prefix'", page)
        self.assertIn("卡片标题已含「项目 · 宿主」", page)
        # 默认关 → 复选框不带 checked
        self.assertNotIn("name='panel_host_prefix' value='1' checked", page)
        # 勾上保存为 "1"，取消保存为 "0"（整卡布尔口径与其余开关一致）
        # 作用域走「面板设置」弹窗：不带该键只影响这张卡，不再连带刷别的组
        webui.handle_settings_post(b"form=panel&panel_host_prefix=1")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["panel_host_prefix"],
                         "1")
        self.assertTrue(feige.panel_host_prefix_enabled())
        webui.handle_settings_post(b"form=panel")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["panel_host_prefix"],
                         "0")
        self.assertFalse(feige.panel_host_prefix_enabled())
        # 预览页三态菜单（跟随设置 / 不带 / 带），且不写设置文件
        pv_page = webui.page_preview({}).decode("utf-8")
        self.assertIn("data-key='panel_host_prefix'", pv_page)
        self.assertIn("跟随设置（不带）", pv_page)

    def test_preview_panel_host_prefix_passthrough(self):
        base = {"go": "1", "channel": "feishu-cardkit",
                "model": "claude-code · qwen4-max"}
        with mock.patch.object(webui.feige, "send_report",
                               return_value=(True, '{"ok":true}')) as send:
            webui.page_preview(urllib.parse.parse_qs(urllib.parse.urlencode(base)))
        self.assertIsNone(send.call_args.kwargs["panel_host_prefix"])  # 跟随设置
        q_on = urllib.parse.parse_qs(urllib.parse.urlencode(
            dict(base, panel_host_prefix="1")))
        with mock.patch.object(webui.feige, "send_report",
                               return_value=(True, '{"ok":true}')):
            page_on = webui.page_preview(q_on).decode("utf-8")
        self.assertIn("claude-code · Qwen 4-max", page_on)
        q_off = urllib.parse.parse_qs(urllib.parse.urlencode(
            dict(base, panel_host_prefix="0")))
        with mock.patch.object(webui.feige, "send_report",
                               return_value=(True, '{"ok":true}')):
            page_off = webui.page_preview(q_off).decode("utf-8")
        self.assertIn("Qwen 4-max", page_off)
        self.assertNotIn("claude-code · Qwen 4-max", page_off)
        self.assertFalse(self.settings.exists())  # 临时覆盖绝不落盘

    def test_preview_channel_host_status_use_menu_selectors(self):
        page = webui.page_preview({}).decode("utf-8")
        for name in ("channel", "host", "status"):
            self.assertIn(f"data-key='{name}'", page)
        # 原生 select 已被菜单控件替代（模型速选仍是 select，非本次范围）
        self.assertNotIn("<select name='channel'", page)
        self.assertNotIn("<select name='host'", page)
        self.assertNotIn("<select name='status'", page)


class StudioKeepAliveTest(unittest.TestCase):
    """后台保活：pidfile 读写、探活、启停编排、supervise 裁决（全离线 mock）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("FEIGE_STUDIO_")}
        env["FEIGE_STUDIO_PID_FILE"] = str(Path(self.tmp.name, "studio.json"))
        env["FEIGE_STUDIO_LOG_FILE"] = str(Path(self.tmp.name, "studio.log"))
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_supervise_decision(self):
        # worker 绑不上端口且已有人接管 → 守护功成身退
        self.assertEqual(webui._supervise_decision(3, 0.5, True), (False, 0.0))
        # 端口仍空着（stop/start 竞态）→ 退避重启
        self.assertEqual(webui._supervise_decision(3, 0.5, False), (True, 5.0))
        # 活得太短 = 崩溃循环 → 退避 5s；正常退出 → 立即拉起
        self.assertEqual(webui._supervise_decision(1, 0.5, False), (True, 5.0))
        self.assertEqual(webui._supervise_decision(0, 3600.0, False), (True, 1.0))

    def test_pidfile_roundtrip_and_garbage(self):
        self.assertIsNone(webui.read_studio_pid())
        webui.write_studio_pid(42, 8787)
        self.assertEqual(webui.read_studio_pid(), {"pid": 42, "port": 8787})
        webui.clear_studio_pid()
        self.assertIsNone(webui.read_studio_pid())
        Path(os.environ["FEIGE_STUDIO_PID_FILE"]).write_text("not json", encoding="utf-8")
        self.assertIsNone(webui.read_studio_pid())  # 脏 pidfile 当没配，不炸

    def test_start_when_port_already_alive(self):
        buf = io.StringIO()
        with mock.patch.object(webui, "port_alive", return_value=True), \
                mock.patch.object(webui, "read_studio_pid",
                                  return_value={"pid": 7, "port": 8787}), \
                mock.patch("subprocess.Popen") as popen, \
                contextlib.redirect_stdout(buf):
            rc = webui.cmd_start(8787)
        self.assertEqual(rc, 0)
        self.assertIn("已在运行", buf.getvalue())
        popen.assert_not_called()  # 已在跑绝不再拉第二个守护

    def test_start_spawns_detached_supervisor_and_waits_for_port(self):
        buf = io.StringIO()
        with mock.patch.object(webui, "port_alive", side_effect=[False, True]), \
                mock.patch.object(webui, "read_studio_pid", return_value=None), \
                mock.patch("subprocess.Popen") as popen, \
                contextlib.redirect_stdout(buf):
            rc = webui.cmd_start(8787)
        self.assertEqual(rc, 0)
        self.assertIn("已后台拉起", buf.getvalue())
        argv = popen.call_args[0][0]
        self.assertIn("supervise", argv)
        self.assertIn("8787", argv[-1])
        if os.name == "nt":
            self.assertTrue(popen.call_args[1]["creationflags"]
                            & subprocess.DETACHED_PROCESS)

    def test_start_restarts_living_supervisor_with_dead_port(self):
        buf = io.StringIO()
        webui.write_studio_pid(99, 8787)
        with mock.patch.object(webui, "port_alive", return_value=False), \
                mock.patch.object(webui, "pid_alive", return_value=True), \
                mock.patch.object(webui, "kill_tree") as kt, \
                mock.patch.object(webui, "time") as fake_time, \
                mock.patch("subprocess.Popen") as popen, \
                contextlib.redirect_stdout(buf):
            popen.return_value.poll.return_value = None  # 永远起不来 → 走超时分支
            rc = webui.cmd_start(8787)
        self.assertEqual(rc, 1)
        kt.assert_called_once_with(99)  # 崩溃循环里的旧守护被整树杀掉重来
        fake_time.sleep.assert_called()  # 等待被 mock，测试不真等 10s
        self.assertIn("尚未就绪", buf.getvalue())

    def test_stop_kills_tree_and_clears_pidfile(self):
        buf = io.StringIO()
        webui.write_studio_pid(42, 8787)
        with mock.patch.object(webui, "pid_alive", return_value=True), \
                mock.patch.object(webui, "port_alive", return_value=False), \
                mock.patch.object(webui, "kill_tree") as kt, \
                contextlib.redirect_stdout(buf):
            rc = webui.cmd_stop()
        self.assertEqual(rc, 0)
        kt.assert_called_once_with(42)
        self.assertIn("已停止", buf.getvalue())
        self.assertIsNone(webui.read_studio_pid())

    def test_stop_without_pidfile_reports_front_process(self):
        webui.write_studio_pid(42, 8787)  # 守护死了但 pidfile 还在
        buf = io.StringIO()
        with mock.patch.object(webui, "pid_alive", return_value=False), \
                mock.patch.object(webui, "port_alive", return_value=True), \
                contextlib.redirect_stdout(buf):
            rc = webui.cmd_stop()
        self.assertEqual(rc, 1)
        self.assertIn("前台进程", buf.getvalue())
        self.assertIsNone(webui.read_studio_pid())  # 脏 pidfile 顺手清掉

    def test_status_states(self):
        cases = [
            (True, {"pid": 7, "port": 8787}, True, "运行中", 0),
            (True, None, False, "无守护", 0),
            (False, {"pid": 7, "port": 8787}, True, "崩溃循环", 1),
            (False, None, False, "未在运行", 1),
        ]
        for port_ok, info, alive, needle, rc in cases:
            buf = io.StringIO()
            with mock.patch.object(webui, "port_alive", return_value=port_ok), \
                    mock.patch.object(webui, "read_studio_pid", return_value=info), \
                    mock.patch.object(webui, "pid_alive", return_value=alive), \
                    contextlib.redirect_stdout(buf):
                self.assertEqual(webui.cmd_status(), rc)
            self.assertIn(needle, buf.getvalue())

    def test_supervise_worker_spawn_is_detached_and_exits_when_port_taken(self):
        # worker 也必须带脱离标志：无控制台的守护生出控制台程序会弹可见空窗口
        webui.write_studio_pid(111, 8787)
        buf = io.StringIO()
        with mock.patch.object(webui, "port_alive", return_value=True), \
                mock.patch("subprocess.Popen") as popen, \
                contextlib.redirect_stdout(buf):
            popen.return_value.wait.return_value = 3  # worker 报端口被占
            rc = webui.cmd_supervise(8787)
        self.assertEqual(rc, 0)  # 端口已被别人接管 → 守护功成身退
        self.assertIsNone(webui.read_studio_pid())  # pidfile 顺手清掉
        kwargs = popen.call_args[1]
        if os.name == "nt":
            self.assertTrue(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)
        self.assertEqual(kwargs["stdout"].name, str(webui.studio_log_file()))

    def test_main_dispatch_wiring(self):
        with mock.patch.object(sys, "argv", ["webui.py", "restart", "--port", "8787"]), \
                mock.patch.object(webui, "cmd_stop", return_value=0) as stop, \
                mock.patch.object(webui, "cmd_start", return_value=0) as start:
            self.assertEqual(webui.main(), 0)
        stop.assert_called_once()
        start.assert_called_once_with(8787)


class AdaptersInspectionAndPruneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_page_adapters_includes_antigravity_cli_configured_and_unconfigured(self):
        html_unconfigured = webui.page_adapters(self.home).decode("utf-8")
        self.assertIn("Antigravity CLI", html_unconfigured)
        self.assertIn("未接入", html_unconfigured)

        gemini_dir = self.home / ".gemini" / "config"
        gemini_dir.mkdir(parents=True)
        hooks_json = gemini_dir / "hooks.json"
        hooks_json.write_text(json.dumps({
            "feige": {
                "Stop": [{"type": "command", "command": 'python "F:/repo/adapters/antigravity/stop_notify.py"'}]
            }
        }), encoding="utf-8")

        html_configured = webui.page_adapters(self.home).decode("utf-8")
        self.assertIn("Antigravity CLI", html_configured)
        self.assertIn("已配置全局 Stop hook", html_configured)

    def test_inspect_adapter_caches_detects_antigravity_hook_fresh_and_stale(self):
        gemini_dir = self.home / ".gemini" / "config"
        gemini_dir.mkdir(parents=True)
        hooks_json = gemini_dir / "hooks.json"

        stale_cmd = 'python "C:/old/plugins/cache/feige-fry-cards/2.1.0/adapters/antigravity/stop_notify.py"'
        hooks_json.write_text(json.dumps({
            "feige": {
                "Stop": [{"type": "command", "command": stale_cmd}]
            }
        }), encoding="utf-8")

        findings = webui.inspect_adapter_caches(self.home)
        agy_findings = [f for f in findings if "Antigravity" in f["host"]]
        self.assertEqual(len(agy_findings), 1)
        self.assertTrue(agy_findings[0]["stale"])
        self.assertEqual(agy_findings[0]["version"], "2.1.0")

        updated, errors = webui.sync_adapters_to_latest(self.home)
        self.assertEqual(errors, [])
        self.assertTrue(any("Antigravity" in u for u in updated))

        findings_after = webui.inspect_adapter_caches(self.home)
        agy_findings_after = [f for f in findings_after if "Antigravity" in f["host"]]
        self.assertEqual(len(agy_findings_after), 1)
        self.assertFalse(agy_findings_after[0]["stale"])
        self.assertEqual(agy_findings_after[0]["version"], feige.__version__)

    def test_cleanable_caches_and_prune(self):
        cache_dir = self.home / ".codex" / "plugins" / "cache" / "feige-fry-cards" / "feige-fry-cards"
        ver_100 = cache_dir / "1.0.0"
        ver_200 = cache_dir / "2.0.0"
        ver_cur = cache_dir / feige.__version__
        for v in (ver_100, ver_200, ver_cur):
            v.mkdir(parents=True)
            (v / "feige.py").write_text(f'__version__ = "{v.name}"\n', encoding="utf-8")

        cleanables = webui.cleanable_caches(self.home)
        cleanable_vers = {c["version"] for c in cleanables}
        self.assertIn("1.0.0", cleanable_vers)
        self.assertIn("2.0.0", cleanable_vers)
        self.assertNotIn(feige.__version__, cleanable_vers)

        removed, errors = webui.prune_adapter_caches(self.home, paths=[str(ver_100)])
        self.assertEqual(errors, [])
        self.assertEqual(len(removed), 1)
        self.assertFalse(ver_100.exists())
        self.assertTrue(ver_200.exists())
        self.assertTrue(ver_cur.exists())

        removed_all, errors_all = webui.prune_adapter_caches(self.home)
        self.assertEqual(errors_all, [])
        self.assertEqual(len(removed_all), 1)
        self.assertFalse(ver_200.exists())
        self.assertTrue(ver_cur.exists())


if __name__ == "__main__":
    unittest.main()
