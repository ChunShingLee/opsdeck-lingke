# 设置界面

import os
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from PyQt6.QtCore import Qt, QTime
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QFileDialog,
    QSpinBox,
    QTableWidgetItem,
    QTextEdit,
)
from PyQt6.QtGui import QFont
from qfluentwidgets import (
    CardWidget,
    SubtitleLabel,
    CaptionLabel,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    LineEdit,
    ScrollArea,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    TextEdit,
    PasswordLineEdit,
    TimePicker,
    SwitchButton,
    ComboBox,
    TableWidget,
)
from utils.logger_loguru import get_logger
from config import config, config_base
from database.agent_governance_service import AgentGovernanceService
from Agent.CustomerAgent.custom.hermes_learning import (
    HermesLearningClient,
    HermesProposalError,
)


# macOS 优先 PingFang SC，其它平台回退系统 UI 字体
UI_FONT = "PingFang SC"


def _ui_font(size: int = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    return QFont(UI_FONT, size, weight)


class LLMConfigCard(CardWidget):
    """LLM配置卡片（OpenAI 兼容接口）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        """设置UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("LLM模型配置")
        title_label.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        # API Base URL — OpenAI 兼容通用示例
        self.api_base_edit = LineEdit()
        self.api_base_edit.setPlaceholderText(
            "https://api.openai.com/v1  或  https://<你的兼容网关>/v1"
        )
        form_layout.addRow("API Base URL:", self.api_base_edit)

        self.api_key_edit = PasswordLineEdit()
        self.api_key_edit.setPlaceholderText("sk-... 或服务商发放的 API Key")
        form_layout.addRow("API Key:", self.api_key_edit)

        self.model_name_edit = LineEdit()
        self.model_name_edit.setPlaceholderText(
            "模型名，如 gpt-4o-mini / deepseek-chat / doubao-xxx"
        )
        form_layout.addRow("模型名称:", self.model_name_edit)

        layout.addLayout(form_layout)

        description_label = CaptionLabel(
            "配置 LLM 连接参数。\n"
            "任意 OpenAI 兼容接口均可：OpenAI、DeepSeek、通义、豆包/火山、本地 Ollama 等。\n"
            "Base URL 一般以 /v1 结尾（部分网关为 /api/v3，按服务商文档填写）。"
        )
        description_label.setStyleSheet("color: #666; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        """获取配置"""
        return {
            "api_base": self.api_base_edit.text().strip(),
            "api_key": self.api_key_edit.text().strip(),
            "model_name": self.model_name_edit.text().strip(),
        }

    def setConfig(self, config: dict):
        """设置配置"""
        self.api_base_edit.setText(config.get("api_base", "") or "")
        self.api_key_edit.setText(config.get("api_key", "") or "")
        self.model_name_edit.setText(config.get("model_name", "") or "")


class PromptConfigCard(CardWidget):
    """基础 Prompt 配置卡片；版本化生产 Prompt 由治理卡片管理。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    @staticmethod
    def _split_lines(value: str) -> list[str]:
        return [line.strip() for line in value.splitlines() if line.strip()]

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("基础 Prompt 配置")
        title_label.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.role_prompt_edit = TextEdit()
        self.role_prompt_edit.setMaximumHeight(90)
        self.role_prompt_edit.setPlaceholderText("例如：你是{shop_name}的拼多多客服助手。")
        form_layout.addRow("角色 Prompt:", self.role_prompt_edit)

        self.tone_edit = LineEdit()
        self.tone_edit.setPlaceholderText("专业、亲切、简洁")
        form_layout.addRow("回复语气:", self.tone_edit)

        self.response_style_edit = TextEdit()
        self.response_style_edit.setMaximumHeight(90)
        self.response_style_edit.setPlaceholderText("回复结构、篇幅、澄清方式、知识引用方式")
        form_layout.addRow("回复风格:", self.response_style_edit)

        self.language_policy_edit = TextEdit()
        self.language_policy_edit.setMaximumHeight(90)
        self.language_policy_edit.setPlaceholderText("默认语言、术语规范、是否跟随客户语言")
        form_layout.addRow("语言与术语策略:", self.language_policy_edit)

        self.few_shot_examples_edit = TextEdit()
        self.few_shot_examples_edit.setMaximumHeight(130)
        self.few_shot_examples_edit.setPlaceholderText("每行一个经过人工审核的回复示例")
        form_layout.addRow("少样本示例:", self.few_shot_examples_edit)

        self.instructions_edit = TextEdit()
        self.instructions_edit.setPlaceholderText("每行一条行为指令")
        self.instructions_edit.setMaximumHeight(130)
        form_layout.addRow("行为指令:", self.instructions_edit)

        self.forbidden_topics_edit = TextEdit()
        self.forbidden_topics_edit.setPlaceholderText("每行一条禁答或不可承诺事项")
        self.forbidden_topics_edit.setMaximumHeight(110)
        form_layout.addRow("禁答规则:", self.forbidden_topics_edit)

        self.handoff_rules_edit = TextEdit()
        self.handoff_rules_edit.setPlaceholderText("每行一条转人工条件")
        self.handoff_rules_edit.setMaximumHeight(110)
        form_layout.addRow("转人工规则:", self.handoff_rules_edit)

        layout.addLayout(form_layout)
        description_label = CaptionLabel(
            "该卡片保留 config.json 兼容 Prompt；下方 PromptProfile 支持版本、生产启用与回滚快照。\n"
            "只有人工保存或显式发布的版本才会影响生产，学习提案不会自动改写 Prompt。"
        )
        description_label.setStyleSheet("color: #666; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        return {
            "role_prompt": self.role_prompt_edit.toPlainText().strip(),
            "tone": self.tone_edit.text().strip(),
            "response_style": self.response_style_edit.toPlainText().strip(),
            "language_policy": self.language_policy_edit.toPlainText().strip(),
            "few_shot_examples": self._split_lines(self.few_shot_examples_edit.toPlainText()),
            "instructions": self._split_lines(self.instructions_edit.toPlainText()),
            "forbidden_topics": self._split_lines(self.forbidden_topics_edit.toPlainText()),
            "handoff_rules": self._split_lines(self.handoff_rules_edit.toPlainText()),
        }

    def setConfig(self, data: dict):
        cfg = data or {}
        self.role_prompt_edit.setPlainText(str(cfg.get("role_prompt", "") or ""))
        self.tone_edit.setText(str(cfg.get("tone", "") or ""))
        self.response_style_edit.setPlainText(str(cfg.get("response_style", "") or ""))
        for field, editor in (
            ("few_shot_examples", self.few_shot_examples_edit),
            ("instructions", self.instructions_edit),
            ("forbidden_topics", self.forbidden_topics_edit),
            ("handoff_rules", self.handoff_rules_edit),
        ):
            value = cfg.get(field, [])
            editor.setPlainText("\n".join(value) if isinstance(value, list) else str(value or ""))
        self.language_policy_edit.setPlainText(str(cfg.get("language_policy", "") or ""))


class AgentRuntimeCard(CardWidget):
    """内置 CustomerAgent / Hermes Agent 运行后端。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)
        title = StrongBodyLabel("Agent 运行后端与安全学习")
        title.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title)

        form = QFormLayout()
        form.setSpacing(12)
        self.backend_combo = ComboBox()
        self.backend_combo.addItem("内置 CustomerAgent", "builtin")
        self.backend_combo.addItem("Hermes Agent", "hermes")
        self.backend_combo.currentIndexChanged.connect(self._update_enabled)
        form.addRow("运行后端:", self.backend_combo)

        self.hermes_endpoint_edit = LineEdit()
        self.hermes_endpoint_edit.setPlaceholderText("http://127.0.0.1:8642/v1")
        form.addRow("Hermes Endpoint:", self.hermes_endpoint_edit)
        self.hermes_model_edit = LineEdit()
        self.hermes_model_edit.setPlaceholderText("hermes-agent")
        form.addRow("Hermes Model:", self.hermes_model_edit)
        self.hermes_key_edit = PasswordLineEdit()
        self.hermes_key_edit.setPlaceholderText("本地无鉴权服务可留空")
        form.addRow("Hermes API Key:", self.hermes_key_edit)
        self.learning_enabled = SwitchButton()
        self.learning_enabled.setChecked(True)
        form.addRow("收集反馈/生成提案:", self.learning_enabled)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.health_btn = PushButton("检查 Hermes")
        self.health_btn.clicked.connect(self._check_hermes)
        self.health_label = CaptionLabel("尚未检查")
        actions.addWidget(self.health_btn)
        actions.addWidget(self.health_label)
        actions.addStretch()
        layout.addLayout(actions)

        safety = CaptionLabel(
            "安全锁定：proposal_only = true，auto_publish = false。\n"
            "生产后端选择与 Hermes 观察学习相互独立：即使生产仍使用内置 CustomerAgent，"
            "Hermes 也可以观察、归纳并生成 Prompt / Skill / 知识建议，但必须人工审核并显式发布；"
            "知识类建议仍需回到知识库人工确认。"
        )
        safety.setStyleSheet(
            "color: #8a5a00; background: rgba(250, 173, 20, 0.10); "
            "padding: 10px; border-radius: 6px;"
        )
        layout.addWidget(safety)
        self._update_enabled()

    def _update_enabled(self, *_):
        for widget in (
            self.hermes_endpoint_edit, self.hermes_model_edit,
            self.hermes_key_edit, self.health_btn,
        ):
            widget.setEnabled(True)
        if self.backend_combo.currentData() == "hermes":
            self.health_btn.setToolTip("Hermes 当前可作为生产回复后端，也可生成待审核提案")
        else:
            self.health_btn.setToolTip("内置 CustomerAgent 继续生产回复；Hermes 可独立观察并生成待审核提案")

    def _check_hermes(self):
        endpoint = self.hermes_endpoint_edit.text().strip().rstrip("/")
        if not endpoint.startswith(("http://", "https://")):
            self.health_label.setText("Endpoint 必须是 http/https 地址")
            return
        key = self.hermes_key_edit.text().strip()
        candidates = []
        base = endpoint[:-3] if endpoint.endswith("/v1") else endpoint
        candidates.append(base.rstrip("/") + "/health")
        candidates.append(endpoint.rstrip("/") + "/models")
        headers = {"Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        last_error = "未通过健康检查"
        for url in candidates:
            try:
                request = Request(url, headers=headers, method="GET")
                with urlopen(request, timeout=3.0) as response:
                    json.loads(response.read(65536).decode("utf-8") or "{}")
                    self.health_label.setText("Hermes 服务可用")
                    return
            except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                last_error = type(exc).__name__
        self.health_label.setText(f"检查失败：{last_error}")

    def getConfig(self) -> dict:
        return {
            "backend": self.backend_combo.currentData() or "builtin",
            "hermes_endpoint": self.hermes_endpoint_edit.text().strip(),
            "hermes_api_key": self.hermes_key_edit.text().strip(),
            "hermes_model": self.hermes_model_edit.text().strip(),
            "learning_enabled": bool(self.learning_enabled.isChecked()),
        }

    def setConfig(self, data: dict):
        cfg = data or {}
        backend = str(cfg.get("backend", "builtin") or "builtin")
        self.backend_combo.setCurrentIndex(1 if backend == "hermes" else 0)
        self.hermes_endpoint_edit.setText(str(cfg.get("hermes_endpoint", "http://127.0.0.1:8642/v1") or ""))
        self.hermes_model_edit.setText(str(cfg.get("hermes_model", "hermes-agent") or ""))
        self.hermes_key_edit.setText(str(cfg.get("hermes_api_key", "") or ""))
        self.learning_enabled.setChecked(bool(cfg.get("learning_enabled", True)))
        self._update_enabled()


class PromptProfileDialog(QDialog):
    def __init__(self, existing=None, parent=None):
        super().__init__(parent)
        self.existing = existing or {}
        self.setWindowTitle("PromptProfile")
        self.resize(760, 820)
        layout = QFormLayout(self)
        self.name = QLineEdit(str(self.existing.get("name", "") or ""))
        self.description = QTextEdit(str(self.existing.get("description", "") or "")); self.description.setMaximumHeight(70)
        self.role = QTextEdit(str(self.existing.get("role_prompt", "") or "")); self.role.setMaximumHeight(100)
        self.tone = QLineEdit(str(self.existing.get("tone", "") or ""))
        self.style = QTextEdit(str(self.existing.get("response_style", "") or "")); self.style.setMaximumHeight(90)
        self.language_policy = QTextEdit(str(self.existing.get("language_policy", "") or "")); self.language_policy.setMaximumHeight(90)
        self.few_shot_examples = QTextEdit("\n".join(self.existing.get("few_shot_examples", []) or [])); self.few_shot_examples.setMaximumHeight(110)
        self.instructions = QTextEdit("\n".join(self.existing.get("instructions", []) or [])); self.instructions.setMaximumHeight(100)
        self.forbidden = QTextEdit("\n".join(self.existing.get("forbidden_topics", []) or [])); self.forbidden.setMaximumHeight(90)
        self.handoff = QTextEdit("\n".join(self.existing.get("handoff_rules", []) or [])); self.handoff.setMaximumHeight(90)
        self.active = QCheckBox("保存后设为生产启用版本"); self.active.setChecked(bool(self.existing.get("active", False)))
        for label, widget in (("名称:",self.name),("说明:",self.description),("角色 Prompt:",self.role),("语气:",self.tone),("回复风格:",self.style),("语言与术语策略:",self.language_policy),("少样本示例（每行一个）:",self.few_shot_examples),("行为指令（每行一条）:",self.instructions),("禁答规则:",self.forbidden),("转人工规则:",self.handoff)):
            layout.addRow(label, widget)
        layout.addRow("生产状态:", self.active)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addRow(buttons)

    def data(self):
        lines = lambda editor: [x.strip() for x in editor.toPlainText().splitlines() if x.strip()]
        return {"name":self.name.text().strip(),"description":self.description.toPlainText().strip(),"role_prompt":self.role.toPlainText().strip(),"tone":self.tone.text().strip(),"response_style":self.style.toPlainText().strip(),"language_policy":self.language_policy.toPlainText().strip(),"few_shot_examples":lines(self.few_shot_examples),"instructions":lines(self.instructions),"forbidden_topics":lines(self.forbidden),"handoff_rules":lines(self.handoff),"active":self.active.isChecked()}


class SkillDialog(QDialog):
    def __init__(self, existing=None, parent=None):
        super().__init__(parent)
        self.existing = existing or {}
        self.setWindowTitle("Agent Skill")
        self.resize(760, 820)
        layout = QFormLayout(self)
        self.name = QLineEdit(str(self.existing.get("name", "") or ""))
        self.description = QTextEdit(str(self.existing.get("description", "") or "")); self.description.setMaximumHeight(80)
        self.content = QTextEdit(str(self.existing.get("content", "") or "")); self.content.setMinimumHeight(220)
        self.triggers = QTextEdit("\n".join(self.existing.get("trigger_phrases", []) or [])); self.triggers.setMaximumHeight(90)
        self.required_tools = QTextEdit("\n".join(self.existing.get("required_tools", []) or [])); self.required_tools.setMaximumHeight(90)
        self.success_criteria = QTextEdit("\n".join(self.existing.get("success_criteria", []) or [])); self.success_criteria.setMaximumHeight(90)
        self.scope = QLineEdit(str(self.existing.get("scope", "global") or "global")); self.scope.setMaxLength(80)
        self.priority = QSpinBox(); self.priority.setRange(0, 1000); self.priority.setValue(int(self.existing.get("priority", 100) or 100))
        self.source = QLineEdit(str(self.existing.get("source", "local") or "local")); self.source.setMaxLength(40)
        self.risk = ComboBox()
        for value, label in (("low","低"),("medium","中"),("high","高")): self.risk.addItem(label, value)
        target = str(self.existing.get("risk_level", "low") or "low")
        self.risk.setCurrentIndex({"low":0,"medium":1,"high":2}.get(target,0))
        self.enabled = QCheckBox("启用"); self.enabled.setChecked(bool(self.existing.get("enabled", True)))
        layout.addRow("名称:",self.name); layout.addRow("说明:",self.description); layout.addRow("Skill 内容:",self.content); layout.addRow("触发短语（每行一条）:",self.triggers); layout.addRow("所需工具（每行一个）:",self.required_tools); layout.addRow("成功标准（每行一条）:",self.success_criteria); layout.addRow("作用域:",self.scope); layout.addRow("优先级（越小越靠前）:",self.priority); layout.addRow("来源:",self.source); layout.addRow("风险等级:",self.risk); layout.addRow("状态:",self.enabled)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addRow(buttons)

    def data(self):
        lines = lambda editor: [x.strip() for x in editor.toPlainText().splitlines() if x.strip()]
        return {"name":self.name.text().strip(),"description":self.description.toPlainText().strip(),"content":self.content.toPlainText().strip(),"trigger_phrases":lines(self.triggers),"required_tools":lines(self.required_tools),"success_criteria":lines(self.success_criteria),"scope":self.scope.text().strip() or "global","priority":self.priority.value(),"risk_level":self.risk.currentData() or "low","enabled":self.enabled.isChecked(),"source":self.source.text().strip() or "local"}


class LearningProposalDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("创建待审核学习提案")
        self.resize(680, 560)
        layout=QFormLayout(self)
        self.kind=ComboBox()
        for value,label in (("prompt","Prompt"),("skill","Skill"),("knowledge","知识"),("platform_rule","平台规则")): self.kind.addItem(label,value)
        self.title=QLineEdit(); self.rationale=QTextEdit(); self.rationale.setMaximumHeight(100)
        self.current=QTextEdit(); self.current.setMaximumHeight(110)
        self.proposed=QTextEdit(); self.proposed.setMinimumHeight(180)
        layout.addRow("类型:",self.kind); layout.addRow("标题:",self.title); layout.addRow("依据/原因:",self.rationale); layout.addRow("当前内容:",self.current); layout.addRow("建议内容:",self.proposed)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addRow(buttons)

    def data(self):
        return {"proposal_type":self.kind.currentData() or "prompt","title":self.title.text().strip(),"rationale":self.rationale.toPlainText().strip(),"current_content":self.current.toPlainText().strip(),"proposed_content":self.proposed.toPlainText().strip(),"evidence":[]}


class AgentFeedbackDialog(QDialog):
    """记录供安全学习使用的证据，不直接改变生产配置。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("记录学习反馈")
        self.resize(700, 620)
        layout = QFormLayout(self)
        self.kind = ComboBox()
        for value, label in (
            ("manual_correction", "人工纠正"),
            ("incorrect_reply", "错误回复"),
            ("customer_complaint", "客户投诉"),
            ("operator_observation", "运营观察"),
            ("successful_reply", "成功案例"),
        ):
            self.kind.addItem(label, value)
        self.shop_id = QLineEdit()
        self.shop_id.setPlaceholderText("可选")
        self.message_record_id = QLineEdit()
        self.message_record_id.setPlaceholderText("可选，正整数")
        self.original = QTextEdit()
        self.original.setMaximumHeight(120)
        self.corrected = QTextEdit()
        self.corrected.setMaximumHeight(140)
        self.note = QTextEdit()
        self.note.setMaximumHeight(100)
        layout.addRow("反馈类型:", self.kind)
        layout.addRow("店铺 ID:", self.shop_id)
        layout.addRow("消息记录 ID:", self.message_record_id)
        layout.addRow("原回复:", self.original)
        layout.addRow("人工纠正/建议:", self.corrected)
        layout.addRow("复盘备注:", self.note)
        hint = QLabel("反馈只进入审计证据池，不会直接修改 Prompt、Skill 或知识正文。")
        hint.setStyleSheet("color: #8a5a00;")
        hint.setWordWrap(True)
        layout.addRow(hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save |
            QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def data(self):
        record_text = self.message_record_id.text().strip()
        if record_text:
            try:
                record_id = int(record_text)
            except ValueError as exc:
                raise ValueError("消息记录 ID 必须是正整数") from exc
            if record_id <= 0:
                raise ValueError("消息记录 ID 必须是正整数")
        else:
            record_id = None
        note = self.note.toPlainText().strip()
        return {
            "feedback_type": self.kind.currentData() or "manual_correction",
            "shop_id": self.shop_id.text().strip() or None,
            "message_record_id": record_id,
            "original_reply": self.original.toPlainText().strip() or None,
            "corrected_reply": self.corrected.toPlainText().strip() or None,
            "metadata": {"note": note} if note else {},
        }


class HermesProposalGenerateDialog(QDialog):
    """把已记录反馈交给 Hermes，结果只能是待审核提案。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hermes 从反馈生成待审核提案")
        self.resize(700, 520)
        layout = QFormLayout(self)
        self.kind = ComboBox()
        for value, label in (
            ("prompt", "Prompt"),
            ("skill", "Skill"),
            ("knowledge", "客服/产品知识建议"),
            ("platform_rule", "平台规则建议"),
        ):
            self.kind.addItem(label, value)
        self.kind.setCurrentIndex(1)
        self.shop_id = QLineEdit()
        self.shop_id.setPlaceholderText("可选，仅分析指定店铺")
        self.target_resource_id = QLineEdit()
        self.target_resource_id.setPlaceholderText("可选，Prompt/Skill 资源 ID")
        self.limit = QSpinBox()
        self.limit.setRange(1, 50)
        self.limit.setValue(20)
        self.instructions = QTextEdit()
        self.instructions.setMinimumHeight(180)
        self.instructions.setPlaceholderText("例如：归纳退款场景的核验步骤，生成低风险 Skill。")
        layout.addRow("提案类型:", self.kind)
        layout.addRow("店铺 ID:", self.shop_id)
        layout.addRow("目标资源 ID:", self.target_resource_id)
        layout.addRow("分析最近反馈数:", self.limit)
        layout.addRow("分析目标/约束:", self.instructions)
        hint = QLabel(
            "Hermes 只生成 pending_review 候选，不会调用工具、自动发布、修改生产配置或写入知识库。"
        )
        hint.setStyleSheet("color: #8a5a00;")
        hint.setWordWrap(True)
        layout.addRow(hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("生成待审核提案")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def data(self):
        return {
            "proposal_type": self.kind.currentData() or "skill",
            "feedback_ids": [],
            "shop_id": self.shop_id.text().strip() or None,
            "target_resource_id": self.target_resource_id.text().strip() or None,
            "instructions": self.instructions.toPlainText().strip(),
            "limit": self.limit.value(),
        }


class AgentGovernanceCard(CardWidget):
    """PromptProfile、Skill 和自进化提案的本地治理入口。"""

    ACTOR = "pyqt-operator"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = AgentGovernanceService()
        self.prompts = []
        self.skills = []
        self.feedback = []
        self.proposals = []
        self.setupUI()
        self.refresh()

    def setupUI(self):
        layout=QVBoxLayout(self); layout.setContentsMargins(20,16,20,16); layout.setSpacing(12)
        title=StrongBodyLabel("Agent 治理：Prompt、Skill、自进化提案"); title.setFont(_ui_font(12,QFont.Weight.Bold)); layout.addWidget(title)
        layout.addWidget(CaptionLabel("流程固定为：观察 → 生成提案 → 人工审核 → 显式发布 → 版本/回滚。未经审核不会修改生产配置。"))

        self.prompt_table=TableWidget(); self.prompt_table.setColumnCount(4); self.prompt_table.setHorizontalHeaderLabels(["PromptProfile","生产状态","版本","更新时间"]); self._setup_table(self.prompt_table)
        layout.addWidget(StrongBodyLabel("PromptProfile")); layout.addWidget(self.prompt_table)
        row=QHBoxLayout();
        for text,handler in (("新增 Prompt",self._new_prompt),("编辑选中",self._edit_prompt),("设为生产版本",self._activate_prompt)):
            b=PushButton(text); b.clicked.connect(handler); row.addWidget(b)
        row.addStretch(); layout.addLayout(row)

        self.skill_table=TableWidget(); self.skill_table.setColumnCount(7); self.skill_table.setHorizontalHeaderLabels(["Skill","状态","作用域","优先级","风险","版本","来源"]); self._setup_table(self.skill_table)
        layout.addWidget(StrongBodyLabel("Skills")); layout.addWidget(self.skill_table)
        row=QHBoxLayout()
        for text,handler in (("新增 Skill",self._new_skill),("编辑选中",self._edit_skill),("启用/停用",self._toggle_skill)):
            b=PushButton(text); b.clicked.connect(handler); row.addWidget(b)
        row.addStretch(); layout.addLayout(row)

        self.feedback_table=TableWidget(); self.feedback_table.setColumnCount(6); self.feedback_table.setHorizontalHeaderLabels(["ID","类型","店铺","原回复","纠正/建议","记录时间"]); self._setup_table(self.feedback_table)
        layout.addWidget(StrongBodyLabel("学习反馈（仅作为证据）")); layout.addWidget(self.feedback_table)
        row=QHBoxLayout()
        for text,handler in (("记录反馈",self._new_feedback),("Hermes 从反馈生成",self._generate_from_feedback)):
            b=PushButton(text); b.clicked.connect(handler); row.addWidget(b)
        row.addStretch(); layout.addLayout(row)
        feedback_hint=CaptionLabel("即使生产后端仍是内置 CustomerAgent，也可让 Hermes 独立分析反馈；生成结果固定为待审核提案。")
        feedback_hint.setStyleSheet("color: #666;")
        layout.addWidget(feedback_hint)

        self.proposal_table=TableWidget(); self.proposal_table.setColumnCount(4); self.proposal_table.setHorizontalHeaderLabels(["类型","标题","状态","更新时间"]); self._setup_table(self.proposal_table)
        layout.addWidget(StrongBodyLabel("自进化学习提案")); layout.addWidget(self.proposal_table)
        row=QHBoxLayout()
        for text,handler in (("创建提案",self._new_proposal),("审核通过",lambda:self._review(True)),("拒绝",lambda:self._review(False)),("显式发布",self._publish)):
            b=PushButton(text); b.clicked.connect(handler); row.addWidget(b)
        row.addStretch(); layout.addLayout(row)

    @staticmethod
    def _setup_table(table):
        table.setMinimumHeight(180); table.setAlternatingRowColors(True); table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); table.verticalHeader().setVisible(False); table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

    @staticmethod
    def _selected(table, rows):
        row=table.currentRow()
        if row < 0 or row >= len(rows): return None
        return rows[row]

    def _notify(self, level, text):
        getattr(InfoBar, level)(title="",content=text,orient=Qt.Orientation.Horizontal,isClosable=True,position=InfoBarPosition.TOP,duration=3000,parent=self)

    def refresh(self):
        try:
            self.prompts=self.service.list_prompt_profiles(); self.skills=self.service.list_skills(); self.feedback=self.service.list_feedback(limit=50); self.proposals=self.service.list_proposals()
            self.prompt_table.setRowCount(len(self.prompts))
            for r,item in enumerate(self.prompts):
                for c,value in enumerate((item["name"],"生产启用" if item["active"] else "草稿",f'v{item["version"]}',item.get("updated_at") or "")): self.prompt_table.setItem(r,c,QTableWidgetItem(str(value)))
            self.skill_table.setRowCount(len(self.skills))
            for r,item in enumerate(self.skills):
                for c,value in enumerate((item["name"],"启用" if item["enabled"] else "停用",item.get("scope") or "global",item.get("priority",100),item["risk_level"],f'v{item["version"]}',item["source"])): self.skill_table.setItem(r,c,QTableWidgetItem(str(value)))
            self.feedback_table.setRowCount(len(self.feedback))
            feedback_labels={"manual_correction":"人工纠正","incorrect_reply":"错误回复","customer_complaint":"客户投诉","operator_observation":"运营观察","successful_reply":"成功案例"}
            for r,item in enumerate(self.feedback):
                values=(item["id"],feedback_labels.get(item["feedback_type"],item["feedback_type"]),item.get("shop_id") or "—",item.get("original_reply") or "—",item.get("corrected_reply") or item.get("metadata",{}).get("note") or "—",item.get("created_at") or "")
                for c,value in enumerate(values): self.feedback_table.setItem(r,c,QTableWidgetItem(str(value)))
            self.proposal_table.setRowCount(len(self.proposals))
            for r,item in enumerate(self.proposals):
                for c,value in enumerate((item["proposal_type"],item["title"],item["status"],item.get("updated_at") or "")): self.proposal_table.setItem(r,c,QTableWidgetItem(str(value)))
        except Exception as exc:
            self._notify("error",f"治理数据加载失败：{exc}")

    def _save_prompt(self, existing=None):
        dialog=PromptProfileDialog(existing,self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        data=dialog.data()
        if not data["name"]: self._notify("warning","Prompt 名称不能为空"); return
        try: self.service.save_prompt_profile(data,actor=self.ACTOR,profile_id=existing.get("id") if existing else None); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))
    def _new_prompt(self): self._save_prompt()
    def _edit_prompt(self):
        item=self._selected(self.prompt_table,self.prompts)
        if item: self._save_prompt(item)
    def _activate_prompt(self):
        item=self._selected(self.prompt_table,self.prompts)
        if not item: return
        try: self.service.save_prompt_profile({"active":True},actor=self.ACTOR,profile_id=item["id"]); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))

    def _save_skill(self, existing=None):
        dialog=SkillDialog(existing,self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        data=dialog.data()
        if not data["name"] or not data["content"]: self._notify("warning","Skill 名称和内容不能为空"); return
        try: self.service.save_skill(data,actor=self.ACTOR,skill_id=existing.get("id") if existing else None); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))
    def _new_skill(self): self._save_skill()
    def _edit_skill(self):
        item=self._selected(self.skill_table,self.skills)
        if item: self._save_skill(item)
    def _toggle_skill(self):
        item=self._selected(self.skill_table,self.skills)
        if not item: return
        try: self.service.set_skill_enabled(item["id"],not item["enabled"],actor=self.ACTOR); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))

    def _new_feedback(self):
        dialog=AgentFeedbackDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        try:
            data=dialog.data()
            self.service.add_feedback(data,actor=self.ACTOR)
            self.refresh()
        except ValueError as exc:
            self._notify("error",str(exc))

    def _generate_from_feedback(self):
        if not self.feedback:
            self._notify("warning","请先记录至少一条学习反馈")
            return
        dialog=HermesProposalGenerateDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        try:
            client=HermesLearningClient(
                endpoint=config.get("agent.hermes_endpoint","http://127.0.0.1:8642/v1"),
                model=config.get("agent.hermes_model","hermes-agent"),
                api_key=config.get("agent.hermes_api_key",""),
            )
            proposal=self.service.generate_proposal_from_feedback(
                dialog.data(),actor=self.ACTOR,generator=client,
            )
            self.refresh()
            self._notify("success",f'已生成待审核提案：{proposal["title"]}')
        except (ValueError,HermesProposalError) as exc:
            self._notify("error",str(exc))

    def _new_proposal(self):
        dialog=LearningProposalDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        data=dialog.data()
        if not data["title"] or not data["proposed_content"]: self._notify("warning","提案标题和建议内容不能为空"); return
        try: self.service.create_proposal(data,actor=self.ACTOR); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))
    def _review(self, approve):
        item=self._selected(self.proposal_table,self.proposals)
        if not item: return
        note,ok=QInputDialog.getMultiLineText(self,"审核意见","审核备注（可选）")
        if not ok: return
        try: self.service.review_proposal(item["id"],approve=approve,actor=self.ACTOR,note=note); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))
    def _publish(self):
        item=self._selected(self.proposal_table,self.proposals)
        if not item: return
        try: self.service.publish_proposal(item["id"],actor=self.ACTOR); self.refresh()
        except ValueError as exc: self._notify("error",str(exc))


class BusinessHoursCard(CardWidget):
    """业务时间配置卡片"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        """设置UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("业务时间设置")
        title_label.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.start_time_picker = TimePicker()
        self.start_time_picker.setTime(QTime(8, 0))
        form_layout.addRow("开始时间:", self.start_time_picker)

        self.end_time_picker = TimePicker()
        self.end_time_picker.setTime(QTime(23, 0))
        form_layout.addRow("结束时间:", self.end_time_picker)

        layout.addLayout(form_layout)

        description_label = CaptionLabel(
            "设置AI客服的工作时间。在工作时间内，系统将自动响应客户消息。\n"
            "在非工作时间，系统将不会自动回复。"
        )
        description_label.setStyleSheet("color: #666; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        """获取配置"""
        start = self.start_time_picker.getTime().toString("HH:mm")
        end = self.end_time_picker.getTime().toString("HH:mm")
        return {
            "businessHours": {"start": start, "end": end},
            "business_hours": {"start": start, "end": end},
        }

    def setConfig(self, config: dict):
        """设置配置"""
        business_hours = config.get("businessHours", config.get("business_hours", {}))

        start_time_str = business_hours.get("start", "08:00")
        start_time = QTime.fromString(start_time_str, "HH:mm")
        if start_time.isValid():
            self.start_time_picker.setTime(start_time)

        end_time_str = business_hours.get("end", "23:00")
        end_time = QTime.fromString(end_time_str, "HH:mm")
        if end_time.isValid():
            self.end_time_picker.setTime(end_time)


class ObsidianConfigCard(CardWidget):
    """Obsidian 知识库对接配置卡片"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.logger = get_logger("ObsidianConfigCard")
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("Obsidian 知识库")
        title_label.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        # 启用
        self.enabled_switch = SwitchButton()
        self.enabled_switch.setChecked(True)
        form_layout.addRow("启用对接:", self.enabled_switch)

        # vault_path + 浏览
        vault_row = QWidget()
        vault_layout = QHBoxLayout(vault_row)
        vault_layout.setContentsMargins(0, 0, 0, 0)
        vault_layout.setSpacing(8)
        self.vault_path_edit = LineEdit()
        self.vault_path_edit.setPlaceholderText("Obsidian 仓库绝对路径，如 ~/Documents/Obsidian Vault")
        self.browse_btn = PushButton("浏览…")
        self.browse_btn.setIcon(FIF.FOLDER)
        self.browse_btn.setFixedWidth(90)
        self.browse_btn.clicked.connect(self._onBrowseVault)
        vault_layout.addWidget(self.vault_path_edit, 1)
        vault_layout.addWidget(self.browse_btn)
        form_layout.addRow("仓库路径:", vault_row)

        # root
        self.root_edit = LineEdit()
        self.root_edit.setPlaceholderText("PDD客服")
        self.root_edit.setText("PDD客服")
        form_layout.addRow("知识根目录:", self.root_edit)

        layout.addLayout(form_layout)

        # 操作按钮
        actions = QWidget()
        actions_layout = QHBoxLayout(actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(10)

        self.init_btn = PushButton("初始化目录")
        self.init_btn.setIcon(FIF.FOLDER_ADD)
        self.init_btn.clicked.connect(self._onInitVault)

        self.scan_btn = PrimaryPushButton("扫描知识库")
        self.scan_btn.setIcon(FIF.SEARCH)
        self.scan_btn.clicked.connect(self._onScanVault)

        actions_layout.addWidget(self.init_btn)
        actions_layout.addWidget(self.scan_btn)
        actions_layout.addStretch()
        layout.addWidget(actions)

        description_label = CaptionLabel(
            "Obsidian 是平台规则、产品知识和客服知识的唯一正文与 Agent 运行时来源；"
            "SQLite 永久保留为 PyQt 兼容、结构化索引、业务数据和待同步队列，不参与自动回复。\n"
            "「初始化目录」会创建三板块目录与 inbox；「扫描知识库」只校验并统计 Vault。\n"
            "正常写入先更新 Obsidian Markdown，再刷新 SQLite 兼容索引；Vault 不可用时只进入待同步队列。"
        )
        description_label.setStyleSheet("color: #666; padding: 8px 0;")
        layout.addWidget(description_label)

    def _onBrowseVault(self):
        start = self.vault_path_edit.text().strip() or str(
            os.path.expanduser("~/Documents")
        )
        path = QFileDialog.getExistingDirectory(
            self,
            "选择 Obsidian 仓库目录",
            start,
        )
        if path:
            self.vault_path_edit.setText(path)

    def getConfig(self) -> dict:
        root = self.root_edit.text().strip() or "PDD客服"
        return {
            "enabled": bool(self.enabled_switch.isChecked()),
            "vault_path": self.vault_path_edit.text().strip(),
            "root": root,
        }

    def setConfig(self, config: dict):
        cfg = config or {}
        self.enabled_switch.setChecked(bool(cfg.get("enabled", True)))
        self.vault_path_edit.setText(str(cfg.get("vault_path", "") or ""))
        self.root_edit.setText(str(cfg.get("root", "PDD客服") or "PDD客服"))

    def _build_bridge(self):
        """按当前表单配置构建只读写 Markdown 的 Obsidian Bridge。"""
        from utils.obsidian_bridge import ObsidianBridge

        cfg = self.getConfig()
        vault = cfg.get("vault_path") or ""
        if not vault:
            raise ValueError("请先填写 Obsidian 仓库路径")
        return ObsidianBridge(
            vault_path=vault,
            root=cfg.get("root") or "PDD客服",
        )

    def _onInitVault(self):
        try:
            bridge = self._build_bridge()
            path = bridge.setup()
            # 若路径为空配置，写回编辑框
            if not self.vault_path_edit.text().strip():
                self.vault_path_edit.setText(str(bridge.vault_path))
            self.logger.info(f"Obsidian 目录已初始化: {path}")
            InfoBar.success(
                title="初始化成功",
                content=f"目录已就绪：{path}",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self.window() or self,
            )
        except Exception as e:
            self.logger.error(f"初始化 Obsidian 失败: {e}")
            QMessageBox.critical(self, "初始化失败", str(e))

    def _onScanVault(self):
        try:
            bridge = self._build_bridge()
            path = bridge.setup()
            notes = bridge.list_notes()
            customer_service = sum(note.note_type == "cs" for note in notes)
            products = sum(note.note_type == "product" for note in notes)
            disabled = sum(not note.enabled for note in notes)
            msg = (
                f"共 {len(notes)} 篇，客服知识 {customer_service} 篇，"
                f"商品知识 {products} 篇，停用 {disabled} 篇"
            )
            self.logger.info(f"Obsidian 扫描完成: root={path}, {msg}")
            InfoBar.success(
                title="扫描完成",
                content=f"{msg}；目录：{path}",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self.window() or self,
            )
        except Exception as e:
            self.logger.error(f"扫描 Obsidian 失败: {e}")
            QMessageBox.critical(self, "扫描失败", str(e))


class AutomationReportCard(CardWidget):
    """24小时挂机、定时诊断与日报设置。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)
        title = StrongBodyLabel("24 小时运行与日报")
        title.setFont(_ui_font(12, QFont.Weight.Bold))
        layout.addWidget(title)

        form = QFormLayout()
        form.setSpacing(12)
        self.auto_start = SwitchButton()
        self.auto_start.setChecked(True)
        form.addRow("启动 App 后自动恢复全部店铺:", self.auto_start)
        self.auto_diagnosis_enabled = SwitchButton()
        self.auto_diagnosis_enabled.setChecked(True)
        form.addRow("启用每日自动诊断:", self.auto_diagnosis_enabled)
        self.auto_diagnosis_time = TimePicker()
        self.auto_diagnosis_time.setTime(QTime(8, 30))
        form.addRow("自动诊断时间:", self.auto_diagnosis_time)
        self.report_enabled = SwitchButton()
        self.report_enabled.setChecked(True)
        form.addRow("每日生成运营报告:", self.report_enabled)
        self.report_time = TimePicker()
        self.report_time.setTime(QTime(9, 0))
        form.addRow("日报时间:", self.report_time)
        layout.addLayout(form)
        note = CaptionLabel(
            "Mac 启动器已启用 caffeinate 防止空闲睡眠；"
            "服务常驻时按设定时间运行店铺诊断（生成待办/学习提案，不自动提交平台）；"
            "日报写入 Obsidian/PDD客服/运营日报。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#666;")
        layout.addWidget(note)

    def getConfig(self):
        t = self.report_time.getTime()
        d = self.auto_diagnosis_time.getTime()
        return {
            "automation": {
                "auto_start_all": self.auto_start.isChecked(),
                "prevent_sleep": True,
                "auto_diagnosis_enabled": self.auto_diagnosis_enabled.isChecked(),
                "auto_diagnosis_time": d.toString("HH:mm"),
            },
            "reports": {
                "enabled": self.report_enabled.isChecked(),
                "daily_time": t.toString("HH:mm"),
            },
        }

    def setConfig(self, data):
        automation = data.get("automation", {})
        reports = data.get("reports", {})
        self.auto_start.setChecked(bool(automation.get("auto_start_all", True)))
        self.auto_diagnosis_enabled.setChecked(
            bool(automation.get("auto_diagnosis_enabled", True))
        )
        diag_time = QTime.fromString(
            str(automation.get("auto_diagnosis_time", "08:30")), "HH:mm"
        )
        if diag_time.isValid():
            self.auto_diagnosis_time.setTime(diag_time)
        self.report_enabled.setChecked(bool(reports.get("enabled", True)))
        value = QTime.fromString(str(reports.get("daily_time", "09:00")), "HH:mm")
        if value.isValid():
            self.report_time.setTime(value)


class SettingUI(QFrame):
    """设置界面"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.logger = get_logger("SettingUI")
        self.setupUI()
        self.loadConfig()

        self.setObjectName("设置")

    def setupUI(self):
        """设置主界面UI"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(30, 30, 30, 30)
        main_layout.setSpacing(25)

        header_widget = self.createHeaderWidget()
        content_widget = self.createContentWidget()

        self.save_btn.clicked.connect(self.onSaveConfig)
        self.reset_btn.clicked.connect(self.onResetConfig)

        main_layout.addWidget(header_widget)
        main_layout.addWidget(content_widget, 1)

    def createHeaderWidget(self):
        """创建头部区域"""
        header_widget = QWidget()
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(20)

        title_label = SubtitleLabel("系统设置")
        title_label.setFont(_ui_font(18, QFont.Weight.Bold))

        description_label = CaptionLabel("配置 AI 客服参数、工作时间与 Obsidian 知识库")
        description_label.setStyleSheet("color: #666;")

        title_area = QWidget()
        title_layout = QVBoxLayout(title_area)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(5)
        title_layout.addWidget(title_label)
        title_layout.addWidget(description_label)

        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(10)

        self.reset_btn = PushButton("重置")
        self.reset_btn.setIcon(FIF.UPDATE)
        self.reset_btn.setFixedSize(80, 40)

        self.save_btn = PrimaryPushButton("保存")
        self.save_btn.setIcon(FIF.SAVE)
        self.save_btn.setFixedSize(100, 40)

        buttons_layout.addWidget(self.reset_btn)
        buttons_layout.addWidget(self.save_btn)

        header_layout.addWidget(title_area)
        header_layout.addStretch()
        header_layout.addWidget(buttons_widget)

        return header_widget

    def createContentWidget(self):
        """创建内容区域"""
        scroll_area = ScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        scroll_area.setStyleSheet(
            """
            ScrollArea {
                border: none;
                background-color: transparent;
            }
        """
        )

        content_container = QWidget()
        content_layout = QVBoxLayout(content_container)
        content_layout.setSpacing(20)
        content_layout.setContentsMargins(20, 20, 20, 20)
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.llm_config_card = LLMConfigCard()
        self.agent_runtime_card = AgentRuntimeCard()
        self.prompt_config_card = PromptConfigCard()
        self.agent_governance_card = AgentGovernanceCard()
        self.business_hours_card = BusinessHoursCard()
        self.obsidian_config_card = ObsidianConfigCard()
        self.automation_report_card = AutomationReportCard()

        content_layout.addWidget(self.llm_config_card)
        content_layout.addWidget(self.agent_runtime_card)
        content_layout.addWidget(self.automation_report_card)
        content_layout.addWidget(self.business_hours_card)
        content_layout.addWidget(self.obsidian_config_card)
        content_layout.addWidget(self.prompt_config_card)
        content_layout.addWidget(self.agent_governance_card)
        content_layout.addStretch()

        content_container.setStyleSheet(
            """
            QWidget {
                background-color: transparent;
                border: none;
            }
        """
        )

        scroll_area.setWidget(content_container)
        return scroll_area

    def loadConfig(self):
        """从config模块加载配置"""
        try:
            loaded_config = {
                "llm": {
                    "api_base": config.get("llm.api_base", ""),
                    "api_key": config.get("llm.api_key", ""),
                    "model_name": config.get("llm.model_name", ""),
                },
                "prompt": {
                    "role_prompt": config.get("prompt.role_prompt", ""),
                    "tone": config.get("prompt.tone", ""),
                    "response_style": config.get("prompt.response_style", ""),
                    "language_policy": config.get("prompt.language_policy", ""),
                    "few_shot_examples": config.get("prompt.few_shot_examples", []),
                    "instructions": config.get("prompt.instructions", []),
                    "forbidden_topics": config.get("prompt.forbidden_topics", []),
                    "handoff_rules": config.get("prompt.handoff_rules", []),
                },
                "agent": {
                    "backend": config.get("agent.backend", "builtin"),
                    "hermes_endpoint": config.get(
                        "agent.hermes_endpoint", "http://127.0.0.1:8642/v1"
                    ),
                    "hermes_api_key": config.get("agent.hermes_api_key", ""),
                    "hermes_model": config.get("agent.hermes_model", "hermes-agent"),
                },
                "learning": {
                    "enabled": config.get("learning.enabled", True),
                    "proposal_only": True,
                    "auto_publish": False,
                },
                "business_hours": {
                    "start": config.get("business_hours.start", "08:00"),
                    "end": config.get("business_hours.end", "23:00"),
                },
                "obsidian": {
                    "enabled": config.get("obsidian.enabled", True),
                    "vault_path": config.get("obsidian.vault_path", ""),
                    "root": config.get("obsidian.root", "PDD客服"),
                },
                "automation": {
                    "auto_start_all": config.get("automation.auto_start_all", True),
                    "prevent_sleep": config.get("automation.prevent_sleep", True),
                    "auto_diagnosis_enabled": config.get(
                        "automation.auto_diagnosis_enabled", True
                    ),
                    "auto_diagnosis_time": config.get(
                        "automation.auto_diagnosis_time", "08:30"
                    ),
                },
                "reports": {
                    "enabled": config.get("reports.enabled", True),
                    "daily_time": config.get("reports.daily_time", "09:00"),
                },
            }

            self._validateAndSetConfig(loaded_config)
            self.logger.info("配置加载成功")

        except Exception as e:
            self.logger.error(f"加载配置失败: {e}")
            QMessageBox.warning(self, "加载失败", f"加载配置失败：{str(e)}")
            self._loadDefaultConfig()

    def _loadDefaultConfig(self):
        """加载默认配置"""
        default_config = config_base.copy()
        # 浅拷贝不够时兜底 obsidian
        if "obsidian" not in default_config:
            default_config["obsidian"] = {
                "enabled": True,
                "vault_path": "",
                "root": "PDD客服",
            }
        default_config.setdefault("agent", config_base.get("agent", {}).copy())
        default_config.setdefault("learning", config_base.get("learning", {}).copy())
        self._validateAndSetConfig(default_config)
        self.logger.info("已加载默认配置")

    def _validateAndSetConfig(self, config_data):
        """验证并设置配置"""
        validated_config = {
            "llm": config_data.get(
                "llm",
                {
                    "api_base": "",
                    "api_key": "",
                    "model_name": "",
                },
            ),
            "prompt": config_data.get(
                "prompt",
                {
                    "role_prompt": "你是{shop_name}的拼多多客服助手。",
                    "tone": "专业、亲切、简洁",
                    "response_style": "优先基于知识库回答；信息不足时先澄清，不编造承诺。",
                    "language_policy": "默认使用简体中文；客户明确使用其他语言时可跟随，但不得改变商品、售后和平台规则原意。",
                    "few_shot_examples": [],
                    "instructions": [],
                    "forbidden_topics": [],
                    "handoff_rules": [],
                },
            ),
            "agent": config_data.get(
                "agent",
                {
                    "backend": "builtin",
                    "hermes_endpoint": "http://127.0.0.1:8642/v1",
                    "hermes_api_key": "",
                    "hermes_model": "hermes-agent",
                },
            ),
            "learning": config_data.get(
                "learning",
                {"enabled": True, "proposal_only": True, "auto_publish": False},
            ),
            "business_hours": config_data.get(
                "business_hours", {"start": "08:00", "end": "23:00"}
            ),
            "obsidian": config_data.get(
                "obsidian",
                {
                    "enabled": True,
                    "vault_path": "",
                    "root": "PDD客服",
                },
            ),
            "automation": config_data.get(
                "automation",
                {
                    "auto_start_all": True,
                    "prevent_sleep": True,
                    "auto_diagnosis_enabled": True,
                    "auto_diagnosis_time": "08:30",
                },
            ),
            "reports": config_data.get(
                "reports", {"enabled": True, "daily_time": "09:00"}
            ),
        }

        automation = validated_config["automation"]
        if not isinstance(automation, dict):
            automation = {
                "auto_start_all": True,
                "prevent_sleep": True,
                "auto_diagnosis_enabled": True,
                "auto_diagnosis_time": "08:30",
            }
            validated_config["automation"] = automation
        automation.setdefault("auto_start_all", True)
        automation.setdefault("prevent_sleep", True)
        automation.setdefault("auto_diagnosis_enabled", True)
        automation.setdefault("auto_diagnosis_time", "08:30")

        business_hours = validated_config["business_hours"]
        if not isinstance(business_hours, dict):
            business_hours = {"start": "08:00", "end": "23:00"}
            validated_config["business_hours"] = business_hours
        business_hours.setdefault("start", "08:00")
        business_hours.setdefault("end", "23:00")

        obsidian = validated_config["obsidian"]
        if not isinstance(obsidian, dict):
            obsidian = {
                "enabled": True,
                "vault_path": "",
                "root": "PDD客服",
            }
            validated_config["obsidian"] = obsidian
        obsidian.setdefault("enabled", True)
        obsidian.setdefault("vault_path", "")
        obsidian.setdefault("root", "PDD客服")

        agent = validated_config["agent"]
        if not isinstance(agent, dict):
            agent = {
                "backend": "builtin",
                "hermes_endpoint": "http://127.0.0.1:8642/v1",
                "hermes_api_key": "",
                "hermes_model": "hermes-agent",
            }
            validated_config["agent"] = agent
        agent.setdefault("backend", "builtin")
        agent.setdefault("hermes_endpoint", "http://127.0.0.1:8642/v1")
        agent.setdefault("hermes_api_key", "")
        agent.setdefault("hermes_model", "hermes-agent")

        learning = validated_config["learning"]
        if not isinstance(learning, dict):
            learning = {"enabled": True, "proposal_only": True, "auto_publish": False}
            validated_config["learning"] = learning
        learning["proposal_only"] = True
        learning["auto_publish"] = False
        agent_runtime = dict(agent)
        agent_runtime["learning_enabled"] = bool(learning.get("enabled", True))

        self.llm_config_card.setConfig(validated_config["llm"])
        self.agent_runtime_card.setConfig(agent_runtime)
        self.prompt_config_card.setConfig(validated_config["prompt"])
        self.business_hours_card.setConfig(
            {"business_hours": validated_config["business_hours"]}
        )
        self.obsidian_config_card.setConfig(validated_config["obsidian"])
        self.automation_report_card.setConfig({
            "automation": validated_config["automation"],
            "reports": validated_config["reports"],
        })

    def onSaveConfig(self):
        """保存配置到config模块"""
        try:
            llm_config = self.llm_config_card.getConfig()
            prompt_config = self.prompt_config_card.getConfig()
            agent_runtime_config = self.agent_runtime_card.getConfig()
            business_config = self.business_hours_card.getConfig()
            obsidian_config = self.obsidian_config_card.getConfig()
            runtime_config = self.automation_report_card.getConfig()

            new_config = {
                "llm": llm_config,
                "prompt": prompt_config,
                "agent": {
                    "backend": agent_runtime_config["backend"],
                    "hermes_endpoint": agent_runtime_config["hermes_endpoint"],
                    "hermes_api_key": agent_runtime_config["hermes_api_key"],
                    "hermes_model": agent_runtime_config["hermes_model"],
                },
                "learning": {
                    "enabled": agent_runtime_config["learning_enabled"],
                    "proposal_only": True,
                    "auto_publish": False,
                },
                "business_hours": business_config.get(
                    "business_hours",
                    business_config.get(
                        "businessHours", {"start": "08:00", "end": "23:00"}
                    ),
                ),
                "obsidian": obsidian_config,
                "automation": runtime_config["automation"],
                "reports": runtime_config["reports"],
                "db_path": config.get("db_path", ""),
            }

            if agent_runtime_config["backend"] == "builtin":
                if not llm_config.get("api_key"):
                    QMessageBox.warning(self, "配置错误", "内置 CustomerAgent 需要 LLM API Key！")
                    return
                if not llm_config.get("model_name"):
                    QMessageBox.warning(self, "配置错误", "内置 CustomerAgent 需要 LLM 模型名称！")
                    return
                if not llm_config.get("api_base"):
                    QMessageBox.warning(self, "配置错误", "内置 CustomerAgent 需要 LLM API Base URL！")
                    return
            endpoint = agent_runtime_config["hermes_endpoint"]
            if not endpoint.startswith(("http://", "https://")):
                QMessageBox.warning(
                    self,
                    "配置错误",
                    "Hermes 作为生产后端或独立观察者时，Endpoint 必须是 http/https 地址！",
                )
                return
            if not agent_runtime_config["hermes_model"]:
                QMessageBox.warning(self, "配置错误", "请输入 Hermes 模型名称！")
                return

            start_time = self.business_hours_card.start_time_picker.getTime()
            end_time = self.business_hours_card.end_time_picker.getTime()
            if start_time >= end_time:
                QMessageBox.warning(self, "时间设置错误", "开始时间必须早于结束时间！")
                return

            config.update(new_config, save=True)

            self.logger.info("配置保存成功")
            InfoBar.success(
                title="保存成功",
                content="配置已保存！",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=2000,
                parent=self,
            )

        except Exception as e:
            self.logger.error(f"保存配置失败: {e}")
            QMessageBox.critical(self, "保存失败", f"保存配置时发生错误：{str(e)}")

    def onResetConfig(self):
        """重置配置"""
        reply = QMessageBox.question(
            self,
            "确认重置",
            "确定要重置所有配置吗？\n这将重新加载配置文件中的原始设置。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                config.reload()
                self.loadConfig()
                self.logger.info("配置已重置")

                InfoBar.success(
                    title="重置成功",
                    content="配置已重置为配置文件中的设置！",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=2000,
                    parent=self,
                )
            except Exception as e:
                self.logger.error(f"重置配置失败: {e}")
                QMessageBox.critical(self, "重置失败", f"重置配置失败：{str(e)}")
