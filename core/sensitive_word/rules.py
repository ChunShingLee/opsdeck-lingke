"""违禁词库：违规表达与诱导线下交易规则（检测层数据源）。

规则分三类，对应"正则 + 语义"双重匹配：
- ``keyword``   精确短语：归一化（小写/全角转半角/去分隔符）后子串匹配，自动生成同音/近形变体。
- ``contextual`` 语义共现：核心词与触发词同时出现才算命中（如"微信"+"加/号/多少"），
                用于区分"可以用微信支付吗"（正常）与"你有微信吗"（诱导加联系方式）。
- ``regex``     结构化正则：手机号、QQ 号、微信号等强格式信息。

设计原则：
1. 变体只在"关键词变体集合"上生成（HOMOPHONES），不对原文做全局改写，避免误伤正常文本。
2. 裸"微信/电话/QQ"不作为直接规则，必须携带诱导上下文（加/号/多少/私/发…），以控制误报。
3. 内置词库与自定义规则解耦：内置规则写死在代码里，管理员可通过 DB 追加/停用自定义规则。
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# 分类（用于审计记录与前端分组）
CATEGORY_WECHAT = "wechat"
CATEGORY_QQ = "qq"
CATEGORY_PHONE = "phone"
CATEGORY_QRCODE = "qrcode"
CATEGORY_OFFLINE = "offline"
CATEGORY_CONTACT = "contact"

CATEGORY_LABELS: Dict[str, str] = {
    CATEGORY_WECHAT: "微信",
    CATEGORY_QQ: "QQ",
    CATEGORY_PHONE: "手机号/电话",
    CATEGORY_QRCODE: "二维码",
    CATEGORY_OFFLINE: "线下交易",
    CATEGORY_CONTACT: "索取联系方式",
}

# 规则类型
KIND_KEYWORD = "keyword"
KIND_CONTEXTUAL = "contextual"
KIND_REGEX = "regex"

# 同音/近形变体映射（仅用于生成关键词变体，不做全局文本改写）。
# "微" 的候选包含 v：这样 "微信→v信"、"加微→加v"、"微我→v我" 自然覆盖 "V信/V我/加v" 等变体。
HOMOPHONES: Dict[str, Sequence[str]] = {
    "微": ("薇", "威", "维", "唯", "卫", "围", "v"),
    "信": ("芯", "心"),
    "二": ("2",),
    "码": ("玛",),
}

# 放行短语：命中片段若落在这些正常短语内则忽略（如"微信支付"）。
PASSLIST: Tuple[str, ...] = (
    "微信支付",
    "微信付款",
    "微信小程序",
    "微信授权",
    "微信登录",
    "微信公众",
    "微信钱包",
    "微信红包",
    "微信收款",
    "支付宝",
)


@dataclass(frozen=True)
class SensitiveRule:
    """一条敏感词/违规拦截规则。"""

    rule_id: str
    category: str
    label: str
    kind: str = KIND_KEYWORD
    keyword: Optional[str] = None        # keyword / contextual 用
    triggers: Tuple[str, ...] = ()       # contextual 用：触发词列表
    pattern: Optional[str] = None        # regex 用
    enabled: bool = True
    builtin: bool = True

    @property
    def display(self) -> str:
        return self.keyword or self.pattern or self.rule_id


def _kw(rule_id: str, category: str, label: str, keyword: str) -> SensitiveRule:
    return SensitiveRule(rule_id, category, label, KIND_KEYWORD, keyword=keyword)


def _ctx(rule_id: str, category: str, label: str, keyword: str, triggers: Sequence[str]) -> SensitiveRule:
    return SensitiveRule(rule_id, category, label, KIND_CONTEXTUAL, keyword=keyword, triggers=tuple(triggers))


def _rx(rule_id: str, category: str, label: str, pattern: str) -> SensitiveRule:
    return SensitiveRule(rule_id, category, label, KIND_REGEX, pattern=pattern)


# ---------------------------------------------------------------------------
# 内置词库
# ---------------------------------------------------------------------------
BUILTIN_RULES: Tuple[SensitiveRule, ...] = (
    # ---- 微信 ----
    _kw("r_wechat_id_phrase", CATEGORY_WECHAT, "微信号", "微信号"),
    _kw("r_wechat_account", CATEGORY_WECHAT, "微信账号", "微信账号"),
    _kw("r_wechat_add", CATEGORY_WECHAT, "加微信", "加微信"),
    _kw("r_wechat_add_ge", CATEGORY_WECHAT, "加个微信", "加个微信"),
    _kw("r_wechat_add_xia", CATEGORY_WECHAT, "加下微信", "加下微信"),
    _kw("r_wechat_add_wo", CATEGORY_WECHAT, "加我微信", "加我微信"),
    _kw("r_wechat_add_ni", CATEGORY_WECHAT, "加你微信", "加你微信"),
    _kw("r_wechat_jia_wei", CATEGORY_WECHAT, "加微(加v/加薇)", "加微"),
    _kw("r_wechat_jia_ge_wei", CATEGORY_WECHAT, "加个微(加个薇)", "加个微"),
    _kw("r_wechat_jia_ni_wei", CATEGORY_WECHAT, "加你微(加你v)", "加你微"),
    _kw("r_wechat_wei_wo", CATEGORY_WECHAT, "微我(V我)", "微我"),
    _kw("r_wechat_wo_wei", CATEGORY_WECHAT, "微信我", "微信我"),
    _kw("r_wechat_wei_ni", CATEGORY_WECHAT, "微信你(微你)", "微你"),
    _kw("r_wechat_liao", CATEGORY_WECHAT, "微信聊", "微信聊"),
    _kw("r_wechat_shuo", CATEGORY_WECHAT, "微信说", "微信说"),
    _kw("r_wechat_lianxi", CATEGORY_WECHAT, "微信联系", "微信联系"),
    _kw("r_wechat_goutong", CATEGORY_WECHAT, "微信沟通", "微信沟通"),
    _kw("r_wechat_tan", CATEGORY_WECHAT, "微信谈", "微信谈"),
    _kw("r_wechat_fa", CATEGORY_WECHAT, "微信发", "微信发"),
    _kw("r_wechat_gei", CATEGORY_WECHAT, "微信给", "微信给"),
    _kw("r_wechat_duoshao", CATEGORY_WECHAT, "微信多少", "微信多少"),
    _kw("r_wechat_shi", CATEGORY_WECHAT, "微信是", "微信是"),
    _kw("r_wechat_you_ma", CATEGORY_WECHAT, "微信有", "微信有"),
    _kw("r_wechat_erweima", CATEGORY_WECHAT, "微信二维码", "微信二维码"),
    _kw("r_wechat_vx", CATEGORY_WECHAT, "VX", "vx"),
    _kw("r_wechat_wx", CATEGORY_WECHAT, "WX", "wx"),
    _kw("r_wechat_qr_code", CATEGORY_WECHAT, "加码(加玛)", "加码"),
    _kw("r_wechat_haoyou", CATEGORY_WECHAT, "微信好友", "微信好友"),
    _kw("r_wechat_tianjia", CATEGORY_WECHAT, "添加微信", "添加微信"),
    # ---- QQ ----
    _kw("r_qq_hao", CATEGORY_QQ, "QQ号", "qq号"),
    _kw("r_qq_add", CATEGORY_QQ, "加QQ", "加qq"),
    _kw("r_qq_add_ge", CATEGORY_QQ, "加个QQ", "加个qq"),
    _kw("r_qq_duoshao", CATEGORY_QQ, "QQ多少", "qq多少"),
    _kw("r_qq_shi", CATEGORY_QQ, "QQ是", "qq是"),
    _kw("r_qq_qun", CATEGORY_QQ, "QQ群", "qq群"),
    _kw("r_qq_e", CATEGORY_QQ, "企鹅号", "企鹅"),
    _kw("r_qq_koukou", CATEGORY_QQ, "扣扣", "扣扣"),
    # ---- 手机号/电话 ----
    _kw("r_phone_shoujihao", CATEGORY_PHONE, "手机号", "手机号"),
    _kw("r_phone_shoujihaoma", CATEGORY_PHONE, "手机号码", "手机号码"),
    _kw("r_phone_dianhuahao", CATEGORY_PHONE, "电话号", "电话号"),
    _kw("r_phone_dianhuahaoma", CATEGORY_PHONE, "电话号码", "电话号码"),
    _kw("r_phone_liu_ge", CATEGORY_PHONE, "留个电话", "留个电话"),
    _kw("r_phone_liu_shouji", CATEGORY_PHONE, "留个手机", "留个手机"),
    _kw("r_phone_gei", CATEGORY_PHONE, "电话给我", "电话给我"),
    _kw("r_phone_fa", CATEGORY_PHONE, "电话发", "电话发"),
    _kw("r_phone_duoshao", CATEGORY_PHONE, "电话多少", "电话多少"),
    _kw("r_phone_shi", CATEGORY_PHONE, "电话是", "电话是"),
    # ---- 二维码 ----
    # "二维码" 本身不做硬规则（避免误伤"二维码在哪看"等正常查询），
    # 必须与索取/提供动作共现（加/扫/发/给/我/您/要/有/是）才算命中；
    # 同音变体由 HOMOPHONES 自动生成（2维码/二维玛/2维玛）。
    _ctx(
        "r_qr_erweima_context",
        CATEGORY_QRCODE,
        "二维码(带索取/提供上下文)",
        "二维码",
        ("加", "扫", "发", "给", "我", "您", "要", "有", "是"),
    ),
    _kw("r_qr_saoma", CATEGORY_QRCODE, "扫码", "扫码"),
    _kw("r_qr_saoyisao", CATEGORY_QRCODE, "扫一扫", "扫一扫"),
    _kw("r_qr_saosao", CATEGORY_QRCODE, "扫扫", "扫扫"),
    _kw("r_qr_fama", CATEGORY_QRCODE, "发码", "发码"),
    _kw("r_qr_jiama", CATEGORY_QRCODE, "加码", "加码"),
    _kw("r_qr_qiuma", CATEGORY_QRCODE, "求码", "求码"),
    # ---- 线下交易 ----
    # "线下" 本身语义中性（线下门店/线下活动），需与交易/联系动作共现才算命中。
    _ctx(
        "r_offline_xiaxian_context",
        CATEGORY_OFFLINE,
        "线下(带交易上下文)",
        "线下",
        ("聊", "交易", "加", "联系", "见", "约", "谈", "私", "支付", "转", "单", "群"),
    ),
    _kw("r_offline_xialiao", CATEGORY_OFFLINE, "线下聊", "线下聊"),
    _kw("r_offline_siliao", CATEGORY_OFFLINE, "私聊", "私聊"),
    _kw("r_offline_sixin", CATEGORY_OFFLINE, "私信", "私信"),
    _kw("r_offline_sifa", CATEGORY_OFFLINE, "私发", "私发"),
    _kw("r_offline_danliao", CATEGORY_OFFLINE, "单聊", "单聊"),
    _kw("r_offline_jiahaoyou", CATEGORY_OFFLINE, "加好友", "加好友"),
    _kw("r_offline_jia_ge_haoyou", CATEGORY_OFFLINE, "加个好友", "加个好友"),
    _kw("r_offline_jia_yixia_haoyou", CATEGORY_OFFLINE, "加一下好友", "加一下好友"),
    _kw("r_offline_tianjia_haoyou", CATEGORY_OFFLINE, "添加好友", "添加好友"),
    _kw("r_offline_sixia", CATEGORY_OFFLINE, "私下", "私下"),
    _kw("r_offline_jiemian", CATEGORY_OFFLINE, "见面", "见面"),
    _kw("r_offline_dangmian", CATEGORY_OFFLINE, "当面", "当面"),
    _kw("r_offline_zhanting", CATEGORY_OFFLINE, "站外", "站外"),
    _kw("r_offline_pingtaiwai", CATEGORY_OFFLINE, "平台外", "平台外"),
    _kw("r_offline_zou_xiaxian", CATEGORY_OFFLINE, "走线下", "走线下"),
    _kw("r_offline_jiaoyi", CATEGORY_OFFLINE, "线下交易", "线下交易"),
    _kw("r_offline_mianjiao", CATEGORY_OFFLINE, "面交", "面交"),
    # ---- 索取联系方式 ----
    _kw("r_contact_fangshi", CATEGORY_CONTACT, "联系方式", "联系方式"),
    _kw("r_contact_jia_ge", CATEGORY_CONTACT, "加个联系方式", "加个联系方式"),
    _kw("r_contact_jia_lianxi", CATEGORY_CONTACT, "加联系方式", "加联系方式"),
    _kw("r_contact_jia_wo", CATEGORY_CONTACT, "加我", "加我"),
    _kw("r_contact_tianjia", CATEGORY_CONTACT, "添加一下", "添加一下"),
    # ---- 语义共现（区分"支付方式"与"诱导加联系方式"）----
    _ctx(
        "r_wechat_context",
        CATEGORY_WECHAT,
        "微信(带诱导上下文)",
        "微信",
        ("加", "扫", "号", "聊", "联系", "发", "给", "有", "是", "多少", "一下", "好友", "私", "找", "存", "码"),
    ),
    _ctx(
        "r_qq_context",
        CATEGORY_QQ,
        "QQ(带诱导上下文)",
        "qq",
        ("加", "号", "发", "多少", "是", "有", "私", "聊", "联系", "给", "群"),
    ),
    _ctx(
        "r_phone_dianhua_context",
        CATEGORY_PHONE,
        "电话(带诱导上下文)",
        "电话",
        ("留", "私", "给", "发", "号", "多少", "是", "加", "记"),
    ),
    # ---- 正则：强格式信息 ----
    _rx(
        "r_re_phone_mobile",
        CATEGORY_PHONE,
        "手机号(正则)",
        r"(?<![0-9])1[3-9](?:[-－\s]*[0-9]){9}(?![0-9])",
    ),
    _rx(
        "r_re_phone_landline",
        CATEGORY_PHONE,
        "座机(正则)",
        r"(?<![0-9])0[0-9]{2,3}[-－ ]?[0-9]{7,8}(?![0-9])",
    ),
    _rx(
        "r_re_qq_number",
        CATEGORY_QQ,
        "QQ号(正则)",
        r"(?:qq|扣扣|企鹅)(?:号|号码)?[:：\s]*[0-9]{5,12}",
    ),
    _rx(
        "r_re_wechat_id",
        CATEGORY_WECHAT,
        "微信号(正则)",
        r"(?:vx|wx|v信|微信|威信|薇信)(?:号|账号)?[:：\s]*[a-zA-Z][a-zA-Z0-9_-]{4,19}",
    ),
)


def generate_variants(keyword: str, homophones: Optional[Dict[str, Sequence[str]]] = None) -> Tuple[str, ...]:
    """为关键词生成同音/近形变体（含原词）。

    >>> "v我" in generate_variants("微我")
    True
    >>> "加薇" in generate_variants("加微")
    True
    """
    kw = keyword.lower()
    hp = homophones if homophones is not None else HOMOPHONES
    pools: List[Tuple[str, ...]] = []
    for ch in kw:
        alts = (ch,) + tuple(hp.get(ch, ()))
        pools.append(alts)
    variants: set[str] = set()
    for combo in itertools.product(*pools):
        variants.add("".join(combo))
        if len(variants) >= 2048:  # 防御极端组合
            break
    return tuple(variants)


def normalize_keyword_text(text: str) -> str:
    """归一化用于关键词匹配：小写、全角转半角、去掉空白与常见分隔符。"""
    return _SEPARATOR_RE.sub("", normalize_regex_text(text))


def normalize_regex_text(text: str) -> str:
    """归一化用于正则匹配：小写、全角转半角（保留分隔符）。"""
    return text.lower().translate(_FULLWIDTH_MAP)


_FULLWIDTH_MAP = {
    ord(c): ord(h)
    for c, h in zip(
        "０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺＶＸＷＱ",
        "0123456789abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzvxwq",
    )
}

_SEPARATOR_RE = re.compile(r"[\s_\-—–·•.．,，:：;；+＊*#＃/／()（）\[\]【】「」『』<>《》|~～]+")


def validate_custom_rule(kind: str, pattern: str, triggers: Optional[str] = None) -> Optional[str]:
    """校验自定义规则；返回错误信息，合法返回 None。"""
    if kind not in (KIND_KEYWORD, KIND_CONTEXTUAL, KIND_REGEX):
        return f"kind 必须是 keyword/contextual/regex 之一，当前: {kind}"
    pattern = (pattern or "").strip()
    if not pattern:
        return "规则内容不能为空"
    if len(pattern) > 200:
        return "规则内容不能超过 200 字符"
    if kind == KIND_REGEX:
        try:
            re.compile(pattern)
        except re.error as exc:
            return f"正则表达式非法: {exc}"
    if kind == KIND_CONTEXTUAL:
        parts = [p.strip() for p in (triggers or "").split(",") if p.strip()]
        if not parts:
            return "contextual 规则必须提供触发词（逗号分隔）"
    return None
