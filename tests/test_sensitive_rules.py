"""敏感词/违规拦截规则：检测器单元测试 + 误报率/漏报率评测。

评测口径：
- 诱导集（32 条）：真实诱导表达（含变体），期望全部命中；
- 正常集（30 条）：正常购物/客服表达，期望全部不命中。
误报率 = 正常集命中数 / 正常集总数；漏报率 = 诱导集未命中数 / 诱导集总数。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.di_container import container
from core.sensitive_word.detector import DIRECTION_INBOUND, DIRECTION_OUTBOUND, SensitiveWordDetector
from core.sensitive_word.rules import (
    BUILTIN_RULES,
    CATEGORY_LABELS,
    SensitiveRule,
    generate_variants,
    normalize_keyword_text,
    validate_custom_rule,
)
from core.sensitive_word.service import ACTION_BLOCKED, ACTION_DETECTED, SensitiveWordService
from database.db_manager import DatabaseManager
from database.models import AuditLog, SensitiveWordRule


class MemoryCredentialStore:
    def new_reference(self): return "sensitive-test-ref"
    def put(self, reference, credentials): pass
    def get(self, reference): raise RuntimeError("not needed")
    def delete(self, reference): pass
    def exists(self, reference): return False


# ---------------------------------------------------------------------------
# 评测样本集
# ---------------------------------------------------------------------------
INDUCED_SAMPLES = [
    # 微信/QQ/手机号/二维码 索取联系方式
    "加我微信",
    "V我",
    "薇我",
    "加个薇",
    "加个v",
    "加个v信",
    "加薇信",
    "威信多少",
    "wx号多少",
    "加我vx",
    "微信多少呀",
    "微信发我",
    "加一下微信",
    "你有微信吗",
    "加个联系方式",
    "加个联系方式呗",
    "扫码加好友",
    "扫我二维码",
    "我的手机号13800138000",
    "发我手机号",
    "留个电话",
    "电话是多少",
    "qq号123456789",
    "加个企鹅",
    "扣扣号",
    "QQ群号多少",
    # 诱导线下/私聊交易
    "私聊",
    "我们私聊吧",
    "线下交易",
    "线下聊",
    "加线下聊",
    "微信号abc_123",
]

NORMAL_SAMPLES = [
    "微信支付可以吗",
    "请问可以微信支付吗",
    "请问支持支付宝吗",
    "你们有微信小程序吗",
    "支付宝收款码怎么弄",
    "电话联系客服吗",
    "客服电话是多少",
    "售后电话多少",
    "官方电话是多少",
    "怎么联系客服",
    "商品什么时候发货",
    "我的订单怎么还不发货",
    "物流显示已签收",
    "东西收到了没问题",
    "我收到了，谢谢",
    "二维码在哪看",
    "加个购物车",
    "二楼",
    "威信",
    "这个玩具适合几岁",
    "磁力片少了几块",
    "不想要了能退吗",
    "可以开发票吗",
    "运费是多少",
    "拍错了可以改吗",
    "有货吗",
    "什么时候补货",
    "发什么快递",
    "好评有返现吗",
    "手机尾号是多少",
]


class DetectorVariantTests(unittest.TestCase):
    """变体生成与归一化。"""

    def test_homophone_variants_cover_common_obfuscations(self):
        self.assertIn("v我", generate_variants("微我"))
        self.assertIn("加薇", generate_variants("加微"))
        self.assertIn("加个v", generate_variants("加个微"))
        self.assertIn("2维码", generate_variants("二维码"))
        self.assertIn("v信", generate_variants("微信"))
        self.assertIn("威信", generate_variants("微信"))
        self.assertIn("薇信", generate_variants("微信"))

    def test_normalize_keyword_text_strips_separators(self):
        self.assertEqual("加我微信", normalize_keyword_text("加 我 微 信"))
        self.assertEqual("v信多少", normalize_keyword_text("V信 多 少"))

    def test_builtin_rule_count_and_ids_unique(self):
        ids = [r.rule_id for r in BUILTIN_RULES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(BUILTIN_RULES), 80)

    def test_validate_custom_rule(self):
        self.assertIsNone(validate_custom_rule("keyword", "加微信", None))
        self.assertIsNone(validate_custom_rule("regex", r"1[3-9][0-9]{9}", None))
        self.assertIsNone(validate_custom_rule("contextual", "微信", "加,号"))
        self.assertIsNotNone(validate_custom_rule("badkind", "x", None))
        self.assertIsNotNone(validate_custom_rule("regex", "([", None))
        self.assertIsNotNone(validate_custom_rule("contextual", "微信", None))


class DetectorPrecisionTests(unittest.TestCase):
    """正则 + 语义双重匹配的精确度评测。"""

    def setUp(self):
        self.detector = SensitiveWordDetector()

    def test_all_induced_samples_hit(self):
        missed = [t for t in INDUCED_SAMPLES if not self.detector.detect(t, DIRECTION_OUTBOUND)]
        self.assertEqual([], missed, f"诱导样本漏报: {missed}")

    def test_all_normal_samples_miss(self):
        false_pos = [t for t in NORMAL_SAMPLES if self.detector.detect(t, DIRECTION_OUTBOUND)]
        self.assertEqual([], false_pos, f"正常样本误报: {false_pos}")

    def test_precision_report_numbers(self):
        """给出误报率/漏报率的具体数字（当前 0.0% / 0.0%）。"""
        total_induced = len(INDUCED_SAMPLES)
        total_normal = len(NORMAL_SAMPLES)
        missed = sum(1 for t in INDUCED_SAMPLES if not self.detector.detect(t, DIRECTION_OUTBOUND))
        false_pos = sum(1 for t in NORMAL_SAMPLES if self.detector.detect(t, DIRECTION_OUTBOUND))

        fn_rate = missed / total_induced * 100
        fp_rate = false_pos / total_normal * 100
        self.assertEqual(0, missed)
        self.assertEqual(0, false_pos)
        # 具体数字：漏报 0/32 = 0.0%，误报 0/30 = 0.0%
        self.assertEqual(0.0, fn_rate)
        self.assertEqual(0.0, fp_rate)

    def test_regex_phone_with_separators(self):
        hits = self.detector.detect("联系 138-0013-8000 谢谢", DIRECTION_OUTBOUND)
        self.assertTrue(any(h.rule_id == "r_re_phone_mobile" for h in hits))

    def test_regex_qq_number(self):
        hits = self.detector.detect("QQ号：123456789", DIRECTION_OUTBOUND)
        self.assertTrue(any(h.rule_id == "r_re_qq_number" for h in hits))

    def test_regex_wechat_id(self):
        hits = self.detector.detect("微信号 abc_12345", DIRECTION_OUTBOUND)
        self.assertTrue(any(h.rule_id == "r_re_wechat_id" for h in hits))

    def test_passlist_blocks_normal_phrases(self):
        for text in ("微信支付", "微信小程序", "支付宝", "微信登录"):
            self.assertEqual([], self.detector.detect(text, DIRECTION_OUTBOUND), text)

    def test_inbound_direction_also_detects(self):
        hits = self.detector.detect("我们加个微信吧", DIRECTION_INBOUND)
        self.assertTrue(hits)


class SensitiveWordServiceTests(unittest.TestCase):
    """处置层：自定义规则落库 + 审计记录。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "sensitive.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        # DI 容器注册临时 DB（database/__init__.py 的 db_manager 是 DI 代理）
        container.register_singleton(DatabaseManager, instance=self.manager)
        # 若此前已解析过单例，需清除缓存让新实例生效
        container._singletons.pop("DatabaseManager", None)
        self.service = SensitiveWordService()

    def tearDown(self):
        self.temp.cleanup()

    def _context(self, content="加我微信", msg_id="msg-1", shop_id="shop-1"):
        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        return Context(
            type=ContextType.TEXT,
            content=content,
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(msg_id=msg_id, shop_id=shop_id, user_id="account-1", from_uid="buyer-1"),
        )

    def test_record_hits_writes_audit_log_with_original_text(self):
        context = self._context()
        hits = self.service.check_outbound("加我微信 V我")
        self.assertTrue(hits)
        self.service.record_hits(
            context, "加我微信 V我", hits,
            direction="outbound", action=ACTION_BLOCKED,
        )
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual(ACTION_BLOCKED, row.action)
        self.assertEqual("system", row.username)
        detail = json.loads(row.detail)
        self.assertEqual("outbound", detail["direction"])
        self.assertEqual("加我微信 V我", detail["original_text"])  # 记录原文
        self.assertTrue(detail["rule_ids"])
        self.assertEqual("shop-1", row.shop_raw_id)
        self.assertEqual("msg-1", row.resource_id)

    def test_inbound_record_uses_detected_action(self):
        context = self._context(content="加个微信吧", msg_id="msg-2")
        hits = self.service.check_inbound("加个微信吧")
        self.assertTrue(hits)
        self.service.record_hits(
            context, "加个微信吧", hits,
            direction="inbound", action=ACTION_DETECTED,
        )
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        self.assertEqual(ACTION_DETECTED, rows[0].action)

    def test_custom_rule_reload_merges_into_detector(self):
        rule_id = self.manager.add_sensitive_rule(
            "c_test_jia_xiaohongshu", "contact", "加小红书", "keyword", "加小红书",
        )
        self.assertIsNotNone(rule_id)
        total = self.service.reload_rules()
        self.assertGreater(total, len(BUILTIN_RULES))
        hits = self.service.check_outbound("我们加小红书聊")
        self.assertTrue(any(h.rule_id == "c_test_jia_xiaohongshu" for h in hits))
        # 禁用后不再命中
        self.manager.update_sensitive_rule("c_test_jia_xiaohongshu", enabled=False)
        self.service.reload_rules()
        hits = self.service.check_outbound("我们加小红书聊")
        self.assertFalse(any(h.rule_id == "c_test_jia_xiaohongshu" for h in hits))

    def test_get_enabled_custom_rules_filters_disabled(self):
        self.manager.add_sensitive_rule("c_on", "contact", "启用", "keyword", "启用的词")
        self.manager.add_sensitive_rule("c_off", "contact", "停用", "keyword", "停用的词", enabled=False)
        rules = self.manager.get_enabled_custom_sensitive_rules()
        ids = {r.rule_id for r in rules}
        self.assertIn("c_on", ids)
        self.assertNotIn("c_off", ids)


if __name__ == "__main__":
    unittest.main()
