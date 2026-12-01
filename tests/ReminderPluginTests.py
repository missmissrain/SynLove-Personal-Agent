"""功能：验证提醒插件迁移后的规则、所属仓储和公共 MCP。
实现：临时数据库、固定时钟与注入投递；不创建真实提醒或发送平台消息。
注册参数：无，unittest 自动发现测试类。
"""

import os
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.reminders.Plugin import Plugin
from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
from pluginService.plugins.reminders.ReminderScheduler import ReminderScheduler
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp
from microServices.McpWorker import McpWorker
from reminders.reminderService import ReminderService

ROOT = Path(__file__).resolve().parents[1]


class ReminderPluginTests(unittest.TestCase):
    """使用真实插件与数据库检验迁移链路，外部投递仅注入假结果。"""

    def setUp(self):
        """无参数；隔离数据库并固定为本地 2030-01-01 12:30。"""
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "提醒.sqlite"
        self.env = patch.dict(os.environ, {"SYNLOVE_REMINDERS_DB": str(self.path)})
        self.env.start()
        self.now = time.mktime(time.strptime("2030-01-01 12:30", "%Y-%m-%d %H:%M"))
        self.repo = ReminderRepository(self.path)
        self.plugin = Plugin(repo=self.repo, clock=lambda: self.now)

    def tearDown(self):
        """无参数；恢复环境并清理所有测试数据。"""
        self.env.stop()
        self.temp.cleanup()

    def call(self, name, args):
        """name/args 为工具名和参数；通过真实 Worker 公共 MCP 调用。"""
        return McpWorker("reminders").handle({"id": 1, "method": "tools/call",
                                             "params": {"name": name, "arguments": args}})

    def test_discovery_does_not_create_database(self):
        """无参数；发现和空库快照不能创建库或暴露别的插件。"""
        result = McpWorker("reminders").handle({"id": 1, "method": "tools/list"})
        self.assertEqual({item["name"] for item in result["result"]["tools"]},
                         {"remind_add", "remind_list", "remind_delete"})
        self.assertEqual(McpWorker("reminders").handle({"method": "service/snapshot"})["result"],
                         {"total": 0, "rows": [], "events": []})
        self.assertFalse(self.path.exists())

    def test_real_worker_crud_and_snapshot_share_storage(self):
        """无参数；原工具名真实写入、展示和删除使用同一份所属仓储。"""
        result = self.call("remind_add", {"text": "只在测试库", "at": "2099-01-01 12:00"})
        self.assertIn("已创建提醒 #1", result["result"]["content"][0]["text"])
        self.assertIn("只在测试库", self.call("remind_list", {})["result"]["content"][0]["text"])
        snap = McpWorker("reminders").handle({"method": "service/snapshot"})["result"]
        self.assertEqual(snap["total"], 1)
        self.assertEqual(snap["rows"][0]["id"], 1)
        self.assertIn("已删除", self.call("remind_delete", {"id": 1})["result"]["content"][0]["text"])
        self.assertEqual(ReminderRepository(self.path).pending(), [])

    def test_fixed_clock_time_options(self):
        """无参数；相对时间、当天每日和次日每日全部依据注入时钟计算。"""
        for payload, expected in [
            ({"inSeconds": 60}, "2030-01-01 12:31:00"),
            ({"dailyAt": "13:00"}, "2030-01-01 13:00:00"),
            ({"dailyAt": "12:30"}, "2030-01-02 12:30:00"),
        ]:
            _, when = self.plugin.add({"text": "固定时间", **payload})
            self.assertEqual(when, expected)

    def test_invalid_rules_never_write(self):
        """无参数；错误日期、空正文、类型及多重时间都不能产生记录。"""
        for payload in [
            {"text": " "}, {"text": "x", "at": "2031-02-30 12:00"},
            {"text": "x", "dailyAt": "24:00"}, {"text": "x", "inSeconds": True},
            {"text": "x", "inSeconds": 1.5}, {"text": "x", "inSeconds": 0},
            {"text": "x", "at": "2020-01-01 12:00"},
            {"text": "x", "dailyAt": "12:00", "inSeconds": 60},
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.plugin.add(payload)
        self.assertFalse(self.path.exists())

    def test_common_mcp_rejects_schema_and_internal_actions(self):
        """无参数；负 ID、额外字段和未注册内部动作被公共层拒绝。"""
        for name, args in [("remind_delete", {"id": -1}),
                           ("remind_delete", {"id": True}),
                           ("remind_list", {"unexpected": 1}),
                           ("complete", {"id": 1})]:
            reply = self.call(name, args)
            self.assertIn("error", reply)
        self.assertFalse(self.path.exists())

    def test_business_error_and_scope_are_visible(self):
        """无参数；业务失败携带 isError；其他插件工具与技能不可越作用域。"""
        reply = self.call("remind_add", {"text": "x", "dailyAt": "99:00"})
        self.assertTrue(reply["result"]["isError"])
        mcp = PluginMcp(PluginServiceApp(ROOT / "pluginService"))
        reply = mcp.handle({"id": 1, "method": "tools/call", "params": {
            "name": "crawler_fetch", "arguments": {"url": "https://example.com"}}},
            allowed_plugin="reminders")
        self.assertIn("error", reply)

    def test_snapshot_limits_and_existing_records(self):
        """无参数；已有兼容表可重开，展示最多20条及最近4条事件，总量不截断。"""
        for index in range(25):
            self.plugin.add({"text": str(index), "inSeconds": 60})
        for index in range(1, 7):
            self.repo.complete(index, "2030-01-01 12:30:00")
        reopened = ReminderRepository(self.path)
        snap = reopened.snapshot()
        self.assertEqual(snap["total"], 19)
        self.assertEqual(len(snap["rows"]), 19)
        self.assertEqual(len(snap["events"]), 4)
        self.plugin.add({"text": "extra", "inSeconds": 60})
        self.plugin.add({"text": "extra", "inSeconds": 60})
        self.assertEqual(reopened.snapshot()["total"], 21)
        self.assertEqual(len(reopened.snapshot()["rows"]), 20)

    def test_legacy_tick_uses_plugin_and_keeps_failures(self):
        """无参数；到期旧桥接插件仓储，失败保留，成功只推进已投递记录。"""
        key = self.repo.add("只投假接收器", "2000-01-01 00:00:00", None, "2000-01-01 00:00:00")
        app = PluginServiceApp(ROOT / "pluginService")
        service = ReminderService(app=app, sender=lambda text: {"ok": False})
        self.assertEqual(service.fire_due(), 0)
        self.assertEqual(self.repo.pending()[0][0], key)
        service.sender = lambda text: {"ok": True}
        self.assertEqual(service.fire_due(), 1)
        self.assertEqual(service.fire_due(), 0)
        self.assertEqual(self.repo.pending(), [])
        self.assertEqual(self.repo.snapshot()["events"][0]["id"], key)

    def test_tick_default_sender_uses_relay_payload(self):
        """默认投递使用真实 Relay 适配，配置覆盖有效，失败后仍可重试同一提醒。"""
        root = Path(self.temp.name)
        config = root / "ReminderConfig.json"
        config.write_text(json.dumps({"push": {"channel": "qq", "userOpenid": "fixture-user",
                                               "allowWakeupFallback": False}}), encoding="utf-8")
        key = self.repo.add("仅测试提醒", "2000-01-01 00:00:00", None, "2000-01-01 00:00:00")
        with patch.dict(os.environ, {"SYNLOVE_REMINDERS_CONFIG": str(config)}), \
                patch("pluginService.plugins.reminders.ReminderTick.QqDeliveryClient") as client:
            client.return_value.push.side_effect = [
                {"ok": False, "detail": "拒绝"},
                {"ok": True, "state": "delivered", "id": "fixture-id"}]
            service = ReminderService(root=ROOT)
            self.assertEqual(service.fire_due(), 0)
            self.assertEqual(self.repo.pending()[0][0], key)
            self.assertEqual(service.fire_due(), 1)
            self.assertEqual(self.repo.pending(), [])
            client.assert_called_with("fixture-user", False)
            self.assertEqual(client.return_value.push.call_count, 2)
            client.return_value.push.assert_called_with("仅测试提醒")

    def test_scheduler_failure_retry_and_daily_rollover(self):
        """固定时钟下，失败保持 pending，成功的一次性和每日提醒各只推进一次。"""
        one = self.repo.add("一次", "2000-01-01 00:00:00", None, "2000-01-01 00:00:00")
        daily = self.repo.add("每日", "2000-01-01 00:00:00", "08:30", "2000-01-01 00:00:00")
        sender = lambda text, key, expires: {"ok": False}
        scheduler = ReminderScheduler(self.repo, sender, clock=lambda: self.now)
        self.assertEqual(scheduler.fire_due(), 0)
        self.assertEqual({row[0] for row in self.repo.pending()}, {one, daily})
        calls = []

        def successful(text, key, expires):
            """记录投递参数并返回成功回执。"""
            calls.append((text, key, expires))
            return {"ok": True, "state": "queued"}

        scheduler.sender = successful
        self.assertEqual(scheduler.fire_due(), 2)
        self.assertEqual(len(calls), 2)
        remaining = self.repo.pending()
        self.assertEqual([row[0] for row in remaining], [daily])
        self.assertEqual(remaining[0][2], "2030-01-02 08:30:00")
        self.assertEqual(self.repo.snapshot()["events"][0]["id"], daily)
