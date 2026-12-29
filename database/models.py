from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Boolean, UniqueConstraint, Float, Index
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from datetime import datetime
import json

Base = declarative_base()

class Channel(Base):
    """渠道表，存储电商渠道基本信息"""
    __tablename__ = 'channels'

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel_name = Column(String(50), unique=True, nullable=False, comment='渠道名称')
    description = Column(String(255), comment='渠道描述')

    # 关联关系 - 一个渠道可以有多个店铺
    shops = relationship('Shop', back_populates='channel', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Channel(channel_name='{self.channel_name}')>"


class Shop(Base):
    """店铺表，存储店铺基本信息"""
    __tablename__ = 'shops'

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel_id = Column(Integer, ForeignKey('channels.id'), nullable=False)
    shop_id = Column(String(100), nullable=False, comment='店铺ID')
    shop_name = Column(String(100), nullable=False, comment='店铺名称')
    shop_logo = Column(String(255), nullable=True, comment='店铺logo')
    description = Column(String(255), comment='店铺描述')

    # 关联关系 - 多个店铺属于一个渠道，一个店铺可以有多个账号
    channel = relationship('Channel', back_populates='shops')
    accounts = relationship('Account', back_populates='shop', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Shop(shop_id='{self.shop_id}', shop_name='{self.shop_name}', channel='{self.channel.channel_name if self.channel else None}')>"


class Account(Base):
    """账号表，存储店铺账号信息"""
    __tablename__ = 'accounts'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id'), nullable=False)
    user_id = Column(String(100), nullable=False, comment='用户ID')
    username = Column(String(100), nullable=False, comment='登录用户名')
    # 旧字段仅用于一次性迁移；新写入必须保持为空，真实凭据存放在 macOS Keychain。
    password = Column(String(255), nullable=True, comment='已弃用：旧版明文密码迁移源')
    cookies = Column(Text, nullable=True, comment='已弃用：旧版明文 Cookie 迁移源')
    credential_ref = Column(String(160), nullable=True, unique=True, index=True, comment='macOS Keychain 不透明引用')
    credential_version = Column(Integer, nullable=False, default=0, comment='安全凭据结构版本')
    status = Column(Integer, default=None, comment='账号状态: None-未验证, 0-休息,1-在线, 3-离线')
    desired_running = Column(Boolean, nullable=False, default=False, comment='用户期望消息循环保持运行：手动启动=True，手动停止=False；看门狗只恢复True的账号')

    # 关联关系 - 多个账号属于一个店铺
    shop = relationship('Shop', back_populates='accounts')

    def __repr__(self):
        return f"<Account(username='{self.username}', shop='{self.shop.shop_name if self.shop else None}')>"


class Keyword(Base):
    """关键词表，存储关键词信息"""
    __tablename__ = 'keywords'

    id = Column(Integer, primary_key=True, autoincrement=True)
    keyword = Column(String(100), nullable=False, comment='关键词')

    def __repr__(self):
        return f"<Keyword(keyword='{self.keyword}')>"


class SensitiveWordRule(Base):
    """敏感词/违规拦截规则（自定义规则；内置规则以代码形式存在于 core/sensitive_word/rules.py）。"""
    __tablename__ = 'sensitive_word_rules'

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(String(80), unique=True, nullable=False, comment='规则唯一 ID')
    category = Column(String(20), nullable=False, default='contact', comment='分类: wechat/qq/phone/qrcode/offline/contact')
    label = Column(String(120), nullable=False, comment='规则展示名')
    kind = Column(String(20), nullable=False, default='keyword', comment='keyword/contextual/regex')
    pattern = Column(String(200), nullable=True, comment='keyword 或 regex 规则内容')
    triggers = Column(String(500), nullable=True, comment='contextual 触发词（逗号分隔）')
    enabled = Column(Boolean, nullable=False, default=True, comment='是否启用')
    builtin = Column(Boolean, nullable=False, default=False, comment='是否内置规则（内置不落库）')
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    def __repr__(self):
        return f"<SensitiveWordRule(rule_id='{self.rule_id}', kind='{self.kind}')>"



class ProductKnowledge(Base):
    """产品知识表，存储LLM提取的商品详细知识"""
    __tablename__ = 'product_knowledge'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')

    __table_args__ = (
        UniqueConstraint('shop_id', 'goods_id', name='uix_product_knowledge_shop_goods'),
    )
    goods_id = Column(Integer, nullable=False, comment='商品ID')
    goods_name = Column(String(255), nullable=False, comment='商品名称')
    price = Column(String(50), nullable=True, comment='价格范围（文本格式）')
    price_min = Column(Integer, nullable=True, comment='最低价（分）')
    price_max = Column(Integer, nullable=True, comment='最高价（分）')
    sold_quantity = Column(Integer, nullable=True, comment='已售数量')
    thumb_url = Column(String(500), nullable=True, comment='商品缩略图URL')
    specifications = Column(Text, nullable=True, comment='规格信息（JSON格式）')
    extracted_content = Column(Text, nullable=True, comment='LLM提取的详细产品知识')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')
    last_extracted_at = Column(DateTime, default=datetime.now, comment='上次提取时间')

    # 关联关系
    shop = relationship('Shop', backref='product_knowledge')

    def __repr__(self):
        return f"<ProductKnowledge(goods_id='{self.goods_id}', goods_name='{self.goods_name}')>"


class CustomerServiceKnowledge(Base):
    """客服知识表，存储人工添加的客服话术和规则知识"""
    __tablename__ = 'customer_service_knowledge'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')
    title = Column(String(255), nullable=False, comment='知识标题')
    content = Column(Text, nullable=False, comment='知识内容')
    tags = Column(String(255), nullable=True, comment='标签（逗号分隔）')
    enabled = Column(Boolean, default=True, nullable=False, comment='是否启用')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    # 关联关系
    shop = relationship('Shop', backref='customer_service_knowledge')

    def __repr__(self):
        return f"<CustomerServiceKnowledge(title='{self.title}', enabled={self.enabled})>"


class PlatformKnowledge(Base):
    """平台规则知识表，存储拼多多平台规则、禁限售规范与运营 SOP。

    ``shop_id`` 允许为空：空值表示全局平台规则；有值时表示店铺级补充或覆盖。
    该表通过 ``Base.metadata.create_all`` 增量创建，不会修改或清空现有知识表。
    """
    __tablename__ = 'platform_knowledge'
    __table_args__ = (
        Index('idx_platform_knowledge_scope', 'shop_id', 'enabled', 'updated_at'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=True, comment='店铺ID；为空表示全局')
    title = Column(String(255), nullable=False, comment='规则标题')
    content = Column(Text, nullable=False, comment='平台规则或规范内容')
    tags = Column(String(255), nullable=True, comment='标签（逗号分隔）')
    enabled = Column(Boolean, default=True, nullable=False, comment='是否启用')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    shop = relationship('Shop', backref='platform_knowledge')

    def __repr__(self):
        scope = self.shop_id if self.shop_id is not None else 'global'
        return f"<PlatformKnowledge(scope='{scope}', title='{self.title}', enabled={self.enabled})>"


class KnowledgeSyncState(Base):
    """Obsidian 主存与 SQLite 兼容副本之间的非破坏同步索引。

    该表只记录映射、同步状态和删除墓碑，不替代三个历史知识表，也不会
    通过迁移清空任何旧数据。``sqlite_id`` 不设置外键，确保历史行即使被
    删除，墓碑仍可阻止旧缓存把对应知识重新带回列表。
    """
    __tablename__ = 'knowledge_sync_state'
    __table_args__ = (
        UniqueConstraint('note_type', 'sqlite_id', name='uix_knowledge_sync_type_sqlite'),
        Index('idx_knowledge_sync_status', 'note_type', 'sync_status', 'updated_at'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    note_id = Column(String(160), nullable=False, unique=True, index=True)
    note_type = Column(String(20), nullable=False, index=True)
    sqlite_id = Column(Integer, nullable=True, index=True)
    shop_raw_id = Column(String(100), nullable=True, index=True)
    goods_id = Column(Integer, nullable=True)
    path = Column(String(800), nullable=True)
    content_hash = Column(String(64), nullable=True)
    sync_status = Column(String(40), nullable=False, default='synced')
    last_error = Column(Text, nullable=True)
    deleted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class MessageRecord(Base):
    """真实客服消息与自动化处理记录，用于会话追踪和运营统计。"""
    __tablename__ = 'message_records'
    __table_args__ = (
        Index('idx_message_shop_created', 'shop_raw_id', 'created_at'),
        Index('idx_message_source', 'shop_raw_id', 'source_message_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False, comment='拼多多原始店铺ID')
    account_user_id = Column(String(100), nullable=True)
    account_username = Column(String(100), nullable=True)
    source_message_id = Column(String(160), nullable=True)
    conversation_id = Column(String(160), nullable=True, comment='通常为买家from_uid')
    buyer_uid = Column(String(160), nullable=True)
    buyer_nickname = Column(String(160), nullable=True)
    message_type = Column(String(50), nullable=False, default='text')
    inbound_content = Column(Text, nullable=True)
    outbound_content = Column(Text, nullable=True)
    handler = Column(String(50), nullable=True, comment='ai/keyword/fallback/manual/system')
    status = Column(String(30), nullable=False, default='received', comment='received/processing/replied/transferred/failed/ignored')
    success = Column(Boolean, nullable=True)
    transferred = Column(Boolean, nullable=False, default=False)
    response_time_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    raw_data = Column(Text, nullable=True)
    received_at = Column(DateTime, nullable=False, default=datetime.now)
    replied_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class ConversationReadState(Base):
    """Per-operator read cursor for a buyer conversation.

    Message processing status and UI unread state are intentionally separate:
    an AI-replied message may still be unread by an operator, while an older
    failed message must not keep a permanent red badge after it was reviewed.
    """
    __tablename__ = 'conversation_read_states'
    __table_args__ = (
        UniqueConstraint('user_id', 'shop_raw_id', 'buyer_uid', name='uq_conversation_read_user_thread'),
        Index('idx_conversation_read_user_shop', 'user_id', 'shop_raw_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    shop_raw_id = Column(String(100), nullable=False)
    buyer_uid = Column(String(160), nullable=False)
    last_read_message_id = Column(Integer, nullable=False, default=0)
    read_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class OperationalAlert(Base):
    """需要运营人员处理的告警/待办。"""
    __tablename__ = 'operational_alerts'
    __table_args__ = (Index('idx_alert_shop_created', 'shop_raw_id', 'created_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=True)
    alert_type = Column(String(60), nullable=False, comment='connection/cookie/llm/reply/transfer/dsr')
    severity = Column(String(20), nullable=False, default='warning')
    title = Column(String(255), nullable=False)
    detail = Column(Text, nullable=True)
    resolved = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    resolved_at = Column(DateTime, nullable=True)



class ShopDiagnosisRun(Base):
    """店铺运营诊断运行记录：问题、原因假设、动作建议与优先级。"""
    __tablename__ = 'shop_diagnosis_runs'
    __table_args__ = (
        Index('idx_diagnosis_shop_created', 'shop_raw_id', 'created_at'),
        Index('idx_diagnosis_status', 'status', 'created_at'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False, default='all')
    status = Column(String(30), nullable=False, default='completed')
    source = Column(String(40), nullable=False, default='rules', comment='rules/hermes/hybrid')
    summary = Column(Text, nullable=True)
    findings_json = Column(Text, nullable=False, default='[]')
    metrics_snapshot_json = Column(Text, nullable=True)
    actor = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class ActionItem(Base):
    """诊断/工作台回流产生的可执行待办。"""
    __tablename__ = 'action_items'
    __table_args__ = (
        Index('idx_action_shop_status', 'shop_raw_id', 'status', 'priority_score'),
        Index('idx_action_source', 'source_type', 'source_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(60), nullable=False, default='operations')
    collaboration_tier = Column(String(30), nullable=False, default='human_ai',
                                comment='auto/semi_auto/human_ai')
    status = Column(String(30), nullable=False, default='open')
    priority = Column(String(20), nullable=False, default='medium')
    priority_score = Column(Integer, nullable=False, default=50)
    suggested_action = Column(String(500), nullable=True)
    draft_text = Column(Text, nullable=True)
    evidence_json = Column(Text, nullable=True)
    source_type = Column(String(40), nullable=False, default='diagnosis')
    source_id = Column(String(160), nullable=True)
    assignee = Column(String(120), nullable=True)
    due_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_by = Column(String(80), nullable=True)
    updated_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class DsrSnapshot(Base):
    """店铺质量快照：经典 DSR + 扩展官方口径指标。

    仅保存可信数据源返回的真实值；字段可空，禁止伪造默认分。
    """
    __tablename__ = 'dsr_snapshots'
    __table_args__ = (Index('idx_dsr_shop_captured', 'shop_raw_id', 'captured_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    description_score = Column(Float, nullable=True)
    logistics_score = Column(Float, nullable=True)
    service_score = Column(Float, nullable=True)
    overall_star = Column(Float, nullable=True)
    growth_level = Column(String(80), nullable=True)
    evaluation_rank = Column(String(120), nullable=True)
    goods_health_score = Column(Float, nullable=True)
    service_experience_score = Column(Float, nullable=True)
    inquiry_conversion_rate = Column(Float, nullable=True)
    official_three_min_rate = Column(Float, nullable=True)
    extra_metrics = Column(Text, nullable=True)
    source = Column(String(80), nullable=False, default='manual')
    source_payload = Column(Text, nullable=True)
    captured_at = Column(DateTime, nullable=False, default=datetime.now)


class ServiceDataDaily(Base):
    """官方「服务数据」近 30 天日序列（拼多多客服数据 mallMonthServiceData）。

    率值统一存 0-100 百分数；时长单位为秒。按 店铺+日期 唯一，重复同步覆盖。
    """
    __tablename__ = 'service_data_daily'
    __table_args__ = (
        UniqueConstraint('shop_raw_id', 'stat_date', name='uix_service_data_shop_date'),
        Index('idx_service_data_shop_date', 'shop_raw_id', 'stat_date'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    stat_date = Column(String(10), nullable=False)
    consult_user_cnt = Column(Integer, nullable=True)          # 咨询人数
    need_manu_reply_cnt = Column(Integer, nullable=True)       # 需人工回复咨询人数
    receive_user_cnt = Column(Integer, nullable=True)          # 接待人数
    manu_reply_rate_3min = Column(Float, nullable=True)        # 3分钟人工回复率(%)
    manu_reply_rate_30s = Column(Float, nullable=True)         # 30秒人工回复率(%)
    artificial_response_time = Column(Float, nullable=True)    # 平均人工响应时长(秒)
    avg_reply_30s_rate_total = Column(Float, nullable=True)    # 同行30秒回复率均值(%)
    reply_30s_rate_rank = Column(Integer, nullable=True)       # 30秒回复率排名
    captured_at = Column(DateTime, nullable=False, default=datetime.now)


class ServiceSnapshot(Base):
    """官方「服务数据」最新快照：服务概览 + 服务体验分 + 店铺评分(数据赋能运营)。

    来源：mallServiceOverviewData / getMallServeScoreV2 / queryMallScoreInfo。
    率值存 0-100 百分数；体验分 0-5；店铺评分 0-100。热点问题与改进项存 JSON 文本。
    """
    __tablename__ = 'service_snapshots'
    __table_args__ = (Index('idx_service_snap_shop_captured', 'shop_raw_id', 'captured_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    # 服务概览（mallServiceOverviewData，最近一日）
    consult_user_cnt = Column(Integer, nullable=True)
    receive_user_cnt = Column(Integer, nullable=True)
    manu_reply_rate_3min = Column(Float, nullable=True)
    manu_reply_rate_30s = Column(Float, nullable=True)
    artificial_response_time = Column(Float, nullable=True)
    reply_rate_3min_threshold = Column(Float, nullable=True)   # 考核线(%)
    unsatisfied_serve_cnt = Column(Integer, nullable=True)     # 不满评价数
    serve_refund_cnt = Column(Integer, nullable=True)          # 服务退款数
    complain_cs_user_cnt = Column(Integer, nullable=True)      # 投诉客服人数
    overview_compare = Column(Text, nullable=True)             # 服务概览环比 JSON
    # 服务体验分（getMallServeScoreV2，0-5）
    cstmr_serv_score = Column(Float, nullable=True)            # 客服体验总分
    cstmr_serv_rank = Column(Float, nullable=True)             # 排名(0-1)
    sp_lm_score = Column(Float, nullable=True)                 # 商品体验分
    fh_lm_score = Column(Float, nullable=True)                 # 发货体验分
    wl_lm_score = Column(Float, nullable=True)                 # 物流体验分
    jcfw_lm_score = Column(Float, nullable=True)               # 基础服务分
    atti_lm_score = Column(Float, nullable=True)               # 服务态度分
    pt_help_rate_1m = Column(Float, nullable=True)             # 平台介入率(%)
    # 店铺评分 · 数据赋能运营（queryMallScoreInfo）
    mall_level = Column(Integer, nullable=True)                # 店铺层级
    mall_score = Column(Float, nullable=True)                  # 店铺总分(0-100)
    cfm_ordr_amt = Column(Float, nullable=True)                # 确认订单金额
    goods_quality_pct = Column(Float, nullable=True)           # 商品质量占比(0-1)
    promotion_capacity_pct = Column(Float, nullable=True)      # 推广能力占比(0-1)
    service_quality_pct = Column(Float, nullable=True)         # 服务质量占比(0-1)
    hot_problems = Column(Text, nullable=True)                 # 热点问题 JSON
    improvement_items = Column(Text, nullable=True)            # 赋能改进项 JSON
    source = Column(String(80), nullable=False, default='pdd_mms_browser')
    captured_at = Column(DateTime, nullable=False, default=datetime.now)

class PromotionSnapshot(Base):
    """拼多多推广平台只读快照；数值来自真实页面 JSON 响应，无可信字段时不落库。"""
    __tablename__ = 'promotion_snapshots'
    __table_args__ = (Index('idx_promotion_shop_captured', 'shop_raw_id', 'captured_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    spend = Column(Float, nullable=True)
    impressions = Column(Integer, nullable=True)
    clicks = Column(Integer, nullable=True)
    orders = Column(Integer, nullable=True)
    gmv = Column(Float, nullable=True)
    roi = Column(Float, nullable=True)
    ctr = Column(Float, nullable=True)
    cvr = Column(Float, nullable=True)
    campaign_count = Column(Integer, nullable=True)
    active_campaign_count = Column(Integer, nullable=True)
    amount_unit = Column(String(40), nullable=False, default='platform_raw')
    campaigns_json = Column(Text, nullable=True)
    source_fields_json = Column(Text, nullable=True)
    source_urls_json = Column(Text, nullable=True)
    source = Column(String(80), nullable=False, default='pdd_promotion_browser')
    captured_at = Column(DateTime, nullable=False, default=datetime.now)


class PromotionSyncRun(Base):
    """推广同步运行状态，失败也保留，便于 UI 如实显示连接问题。"""
    __tablename__ = 'promotion_sync_runs'
    __table_args__ = (Index('idx_promotion_sync_shop_started', 'shop_raw_id', 'started_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    status = Column(String(30), nullable=False, default='running')
    hit_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)


class BusinessDataSnapshot(Base):
    """拼多多数据中心固定 schema 快照；规范化内容保存在 JSON 中。"""
    __tablename__ = 'business_data_snapshots'
    __table_args__ = (Index('idx_business_data_shop_captured', 'shop_raw_id', 'captured_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    ready_date = Column(String(20), nullable=True)
    payload_json = Column(Text, nullable=False)
    source = Column(String(80), nullable=False, default='pdd_business_data_fixed_schema')
    captured_at = Column(DateTime, nullable=False, default=datetime.now)


class BusinessDataSyncRun(Base):
    """经营数据同步状态；失败也保留供 UI 明示。"""
    __tablename__ = 'business_data_sync_runs'
    __table_args__ = (Index('idx_business_data_sync_shop_started', 'shop_raw_id', 'started_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    status = Column(String(30), nullable=False, default='running')
    hit_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)


class DailyReport(Base):
    """每日运营报告记录。"""
    __tablename__ = 'daily_reports'
    __table_args__ = (
        UniqueConstraint('report_date', 'shop_raw_id', name='uix_daily_report_shop_date'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    report_date = Column(String(10), nullable=False)
    shop_raw_id = Column(String(100), nullable=False, default='all')
    title = Column(String(255), nullable=False)
    content_markdown = Column(Text, nullable=False)
    output_path = Column(String(600), nullable=True)
    delivered = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class OrderRecord(Base):
    """拼多多订单的最小必要运营投影，不保存手机号、地址或完整原始响应。"""
    __tablename__ = 'order_records'
    __table_args__ = (
        UniqueConstraint('shop_raw_id', 'external_id', name='uix_order_record_shop_external'),
        Index('idx_order_shop_status', 'shop_raw_id', 'status', 'ordered_at'),
        Index('idx_order_shop_synced', 'shop_raw_id', 'synced_at'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    external_id = Column(String(160), nullable=False, comment='平台订单号')
    status = Column(String(80), nullable=True)
    status_name = Column(String(160), nullable=True, comment='平台返回的订单状态名称')
    shipping_status = Column(String(80), nullable=True)
    shipping_status_name = Column(String(160), nullable=True)
    delivery_status = Column(String(80), nullable=True)
    delivery_status_name = Column(String(160), nullable=True)
    fulfillment_status = Column(String(80), nullable=True)
    fulfillment_status_name = Column(String(160), nullable=True)
    risk_status = Column(String(80), nullable=True)
    risk_status_name = Column(String(160), nullable=True)
    group_status = Column(String(80), nullable=True)
    group_status_name = Column(String(160), nullable=True)
    goods_id = Column(String(100), nullable=True)
    goods_name = Column(String(500), nullable=True)
    goods_spec = Column(String(500), nullable=True)
    goods_quantity = Column(Integer, nullable=True)
    goods_amount = Column(Integer, nullable=True, comment='商品金额，单位分')
    shipping_amount = Column(Integer, nullable=True, comment='运费，单位分')
    buyer_alias = Column(String(80), nullable=True, comment='仅保存脱敏后的买家昵称')
    province = Column(String(80), nullable=True)
    tracking_number = Column(String(160), nullable=True)
    outer_goods_id = Column(String(160), nullable=True)
    outer_sku_id = Column(String(160), nullable=True)
    ordered_at = Column(DateTime, nullable=True)
    created_at_source = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class AfterSalesCase(Base):
    """售后单运营投影；仅保留处理、金额、商品和时限相关字段。"""
    __tablename__ = 'after_sales_cases'
    __table_args__ = (
        UniqueConstraint('shop_raw_id', 'external_id', name='uix_after_sales_shop_external'),
        Index('idx_after_sales_shop_status', 'shop_raw_id', 'status', 'deadline_at'),
        Index('idx_after_sales_order', 'shop_raw_id', 'order_external_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    external_id = Column(String(160), nullable=False, comment='平台售后单ID')
    order_external_id = Column(String(160), nullable=True)
    ticket_external_id = Column(String(160), nullable=True)
    case_type = Column(String(100), nullable=True)
    type_name = Column(String(160), nullable=True)
    status = Column(String(100), nullable=True)
    status_name = Column(String(160), nullable=True, comment='平台返回的售后状态名称')
    title = Column(String(500), nullable=True)
    reason_code = Column(String(100), nullable=True)
    reason = Column(String(500), nullable=True)
    refund_amount = Column(Integer, nullable=True, comment='退款金额，单位分')
    coupon_amount = Column(Integer, nullable=True, comment='退券金额，单位分')
    order_amount = Column(Integer, nullable=True)
    received_amount = Column(Integer, nullable=True)
    goods_name = Column(String(500), nullable=True)
    goods_spec = Column(String(500), nullable=True)
    goods_quantity = Column(Integer, nullable=True)
    thumb_url = Column(String(800), nullable=True)
    merchant_shipping_status = Column(String(160), nullable=True)
    reverse_tracking_number = Column(String(160), nullable=True)
    remaining_seconds = Column(Integer, nullable=True)
    deadline_at = Column(DateTime, nullable=True)
    deadline_action = Column(String(500), nullable=True)
    available_actions = Column(Text, nullable=True, comment='安全归一化后的动作名称 JSON')
    merchant_remark = Column(String(500), nullable=True)
    merchant_remark_tag = Column(String(160), nullable=True)
    opened_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class ServiceTicket(Base):
    """平台工单/服务单的处理队列投影。"""
    __tablename__ = 'service_tickets'
    __table_args__ = (
        UniqueConstraint('shop_raw_id', 'external_id', name='uix_service_ticket_shop_external'),
        Index('idx_service_ticket_shop_status', 'shop_raw_id', 'status', 'deadline_at'),
        Index('idx_service_ticket_order', 'shop_raw_id', 'order_external_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    external_id = Column(String(160), nullable=False, comment='平台工单实例ID')
    order_external_id = Column(String(160), nullable=True)
    business_type = Column(String(100), nullable=True)
    business_type_name = Column(String(160), nullable=True)
    problem_type = Column(String(160), nullable=True)
    title = Column(String(500), nullable=True)
    status = Column(String(100), nullable=True)
    display_status = Column(String(160), nullable=True)
    service_domain = Column(String(160), nullable=True)
    service_domain_name = Column(String(160), nullable=True)
    goods_name = Column(String(500), nullable=True)
    thumb_url = Column(String(800), nullable=True)
    punished = Column(Boolean, nullable=False, default=False)
    deadline_at = Column(DateTime, nullable=True)
    hide_countdown = Column(Boolean, nullable=False, default=False)
    opened_at = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class AppealCase(Base):
    """订单/售后申诉与复议机会投影。"""
    __tablename__ = 'appeal_cases'
    __table_args__ = (
        UniqueConstraint('shop_raw_id', 'external_id', name='uix_appeal_case_shop_external'),
        Index('idx_appeal_shop_kind', 'shop_raw_id', 'appeal_kind', 'deadline_at'),
        Index('idx_appeal_order', 'shop_raw_id', 'order_external_id'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    external_id = Column(String(200), nullable=False)
    appeal_kind = Column(String(80), nullable=False, default='aftersales')
    order_external_id = Column(String(160), nullable=True)
    after_sales_external_id = Column(String(160), nullable=True)
    ticket_external_id = Column(String(160), nullable=True)
    after_sales_type = Column(String(100), nullable=True)
    after_sales_status = Column(String(100), nullable=True)
    after_sales_status_name = Column(String(160), nullable=True)
    reason_code = Column(String(100), nullable=True)
    reason = Column(String(500), nullable=True)
    goods_name = Column(String(500), nullable=True)
    goods_spec = Column(String(500), nullable=True)
    thumb_url = Column(String(800), nullable=True)
    refund_amount = Column(Integer, nullable=True)
    received_amount = Column(Integer, nullable=True)
    cargo_appeal_amount = Column(Integer, nullable=True)
    freight_appeal_amount = Column(Integer, nullable=True)
    remaining_seconds = Column(Integer, nullable=True)
    deadline_at = Column(DateTime, nullable=True)
    precheck_result = Column(String(160), nullable=True)
    hidden = Column(Boolean, nullable=False, default=False)
    temporarily_unavailable = Column(Boolean, nullable=False, default=False)
    low_pass_rate = Column(Float, nullable=True)
    reconsideration = Column(Boolean, nullable=False, default=False)
    evidence_required = Column(Boolean, nullable=False, default=False)
    refunded_at = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class CommerceWorkItem(Base):
    """售后处理工作台的内部草稿与流程状态，不代表平台侧已经提交。"""
    __tablename__ = 'commerce_work_items'
    __table_args__ = (
        UniqueConstraint(
            'shop_raw_id', 'resource_type', 'external_id',
            name='uix_commerce_work_item_identity',
        ),
        Index(
            'idx_commerce_work_item_queue',
            'shop_raw_id', 'workflow_status', 'priority_score', 'updated_at',
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    resource_type = Column(String(40), nullable=False)
    external_id = Column(String(200), nullable=False)
    order_external_id = Column(String(160), nullable=True)
    workflow_status = Column(String(40), nullable=False, default='new')
    priority_override = Column(String(20), nullable=True)
    priority_score = Column(Integer, nullable=False, default=0)
    assignee = Column(String(120), nullable=True)
    next_action = Column(String(500), nullable=True)
    draft_text = Column(Text, nullable=True)
    internal_note = Column(Text, nullable=True)
    evidence_checklist = Column(Text, nullable=True, comment='JSON checklist; only operator-authored labels and completion flags')
    ai_suggestion_json = Column(Text, nullable=True, comment='AI/规则建议：分类、风险、草案、层级')
    collaboration_tier = Column(String(30), nullable=True, comment='auto/semi_auto/human_ai')
    suggested_at = Column(DateTime, nullable=True)
    preview_key = Column(String(64), nullable=True)
    previewed_at = Column(DateTime, nullable=True)
    result_note = Column(Text, nullable=True, comment='人工回填的官方处理结果备注；非平台回写')
    result_recorded_at = Column(DateTime, nullable=True)
    result_recorded_by = Column(String(80), nullable=True)
    created_by = Column(String(80), nullable=True)
    updated_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class CommerceSyncRun(Base):
    """订单域同步结果；不记录 Cookie、账号、买家或完整原始响应。"""
    __tablename__ = 'commerce_sync_runs'
    __table_args__ = (Index('idx_commerce_sync_shop_type', 'shop_raw_id', 'resource_type', 'started_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=False)
    resource_type = Column(String(40), nullable=False)
    status = Column(String(30), nullable=False, default='success')
    fetched_count = Column(Integer, nullable=False, default=0)
    stored_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)


class AdminUser(Base):
    """管理后台用户。"""
    __tablename__ = 'admin_users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(80), unique=True, nullable=False, index=True)
    display_name = Column(String(120), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False, default='viewer')
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class UserShopAccess(Base):
    """非管理员用户的店铺数据授权。"""
    __tablename__ = 'user_shop_access'
    __table_args__ = (UniqueConstraint('user_id', 'shop_raw_id', name='uix_user_shop_access'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('admin_users.id', ondelete='CASCADE'), nullable=False, index=True)
    shop_raw_id = Column(String(100), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class AuthSession(Base):
    """可撤销后台登录会话，仅保存令牌摘要。"""
    __tablename__ = 'auth_sessions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('admin_users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    client_name = Column(String(120), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class AuditLog(Base):
    """高价值管理操作审计。"""
    __tablename__ = 'audit_logs'
    __table_args__ = (Index('idx_audit_created', 'created_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('admin_users.id', ondelete='SET NULL'), nullable=True, index=True)
    username = Column(String(80), nullable=True)
    action = Column(String(100), nullable=False)
    resource_type = Column(String(80), nullable=False)
    resource_id = Column(String(160), nullable=True)
    shop_raw_id = Column(String(100), nullable=True)
    detail = Column(Text, nullable=True)
    ip_address = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class PromptProfile(Base):
    """Versioned prompt profile managed by operators; additive and rollback-safe."""
    __tablename__ = 'prompt_profiles'
    __table_args__ = (Index('idx_prompt_profile_active', 'active', 'updated_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False, unique=True)
    description = Column(Text, nullable=True)
    role_prompt = Column(Text, nullable=True)
    tone = Column(String(120), nullable=True)
    response_style = Column(Text, nullable=True)
    language_policy = Column(Text, nullable=True)
    few_shot_examples = Column(Text, nullable=True, comment='JSON string array')
    instructions = Column(Text, nullable=True, comment='JSON string array')
    forbidden_topics = Column(Text, nullable=True, comment='JSON string array')
    handoff_rules = Column(Text, nullable=True, comment='JSON string array')
    active = Column(Boolean, nullable=False, default=False)
    version = Column(Integer, nullable=False, default=1)
    created_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class AgentSkill(Base):
    """Operator-approved skill content that can be injected into the customer agent."""
    __tablename__ = 'agent_skills'
    __table_args__ = (Index('idx_agent_skill_enabled', 'enabled', 'updated_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False, unique=True)
    description = Column(Text, nullable=True)
    content = Column(Text, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    risk_level = Column(String(20), nullable=False, default='low')
    source = Column(String(40), nullable=False, default='local')
    trigger_phrases = Column(Text, nullable=True, comment='JSON string array')
    required_tools = Column(Text, nullable=True, comment='JSON string array')
    success_criteria = Column(Text, nullable=True, comment='JSON string array')
    priority = Column(Integer, nullable=False, default=100)
    scope = Column(String(80), nullable=False, default='global')
    version = Column(Integer, nullable=False, default=1)
    hit_count = Column(Integer, nullable=False, default=0, comment='runtime selection / injection count')
    last_hit_at = Column(DateTime, nullable=True, comment='last runtime selection time')
    created_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class LearningProposal(Base):
    """Self-evolution candidate requiring review before publication."""
    __tablename__ = 'learning_proposals'
    __table_args__ = (Index('idx_learning_proposal_status', 'status', 'updated_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    proposal_type = Column(String(40), nullable=False, comment='prompt/skill/knowledge/platform_rule')
    title = Column(String(255), nullable=False)
    rationale = Column(Text, nullable=True)
    current_content = Column(Text, nullable=True)
    proposed_content = Column(Text, nullable=False)
    evidence = Column(Text, nullable=True, comment='JSON evidence references')
    target_resource_id = Column(String(160), nullable=True)
    status = Column(String(30), nullable=False, default='pending_review')
    created_by = Column(String(80), nullable=True)
    reviewed_by = Column(String(80), nullable=True)
    review_note = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    published_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class AgentFeedback(Base):
    """Signals used to create learning proposals without directly mutating production."""
    __tablename__ = 'agent_feedback'
    __table_args__ = (Index('idx_agent_feedback_shop_created', 'shop_raw_id', 'created_at'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_raw_id = Column(String(100), nullable=True)
    message_record_id = Column(Integer, nullable=True)
    feedback_type = Column(String(60), nullable=False)
    original_reply = Column(Text, nullable=True)
    corrected_reply = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class AgentConfigVersion(Base):
    """Immutable snapshots for prompt/skill/config rollback and audit."""
    __tablename__ = 'agent_config_versions'
    __table_args__ = (Index('idx_agent_config_version', 'config_type', 'resource_id', 'version'),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    config_type = Column(String(40), nullable=False)
    resource_id = Column(String(160), nullable=True)
    version = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    created_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

class AgentMemory(Base):
    """Layered local agent memory: shop SOP / buyer notes / environment facts.

    Only enabled rows are injected into runtime prompts. Learning writes stay proposal-only
    until operators publish; curated rows may be written by operators directly.
    """
    __tablename__ = 'agent_memories'
    __table_args__ = (
        Index('idx_agent_memory_shop_type', 'shop_raw_id', 'memory_type', 'enabled'),
        Index('idx_agent_memory_buyer', 'shop_raw_id', 'buyer_uid', 'enabled'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    memory_type = Column(String(40), nullable=False, comment='shop_sop/buyer_profile/env_fact')
    shop_raw_id = Column(String(100), nullable=True, index=True)
    buyer_uid = Column(String(120), nullable=True)
    title = Column(String(255), nullable=False)
    content = Column(Text, nullable=False)
    source = Column(String(40), nullable=False, default='curated')
    enabled = Column(Boolean, nullable=False, default=True)
    priority = Column(Integer, nullable=False, default=100)
    hit_count = Column(Integer, nullable=False, default=0, comment='runtime injection count')
    last_hit_at = Column(DateTime, nullable=True, comment='last runtime injection time')
    metadata_json = Column(Text, nullable=True)
    created_by = Column(String(80), nullable=True)
    updated_by = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)
