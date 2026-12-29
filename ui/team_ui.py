"""Backend user, role and shop-scope management for PyQt."""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import InfoBar, PrimaryPushButton, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


_ROLE_NAMES = {"owner": "所有者", "admin": "管理员", "manager": "运营经理", "agent": "客服", "viewer": "只读"}


class UserEditorDialog(QDialog):
    def __init__(self, current_user, shops: Iterable[Dict[str, Any]], existing: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.current_user = current_user
        self.existing = existing
        self.setWindowTitle("编辑后台成员" if existing else "添加后台成员")
        self.setMinimumWidth(520)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.username = QLineEdit(str(existing.get("username") if existing else ""))
        self.username.setReadOnly(existing is not None)
        form.addRow("用户名", self.username)
        self.display_name = QLineEdit(str(existing.get("display_name") if existing else ""))
        form.addRow("显示名称", self.display_name)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("编辑时留空表示不修改；新建至少 8 位")
        form.addRow("密码", self.password)
        self.role = QComboBox()
        allowed_roles = ["manager", "agent", "viewer"]
        if current_user and current_user.role == "owner":
            allowed_roles = ["owner", "admin"] + allowed_roles
        if existing and existing.get("role") not in allowed_roles:
            allowed_roles.insert(0, str(existing.get("role")))
        for value in allowed_roles:
            self.role.addItem(_ROLE_NAMES[value], value)
        if existing:
            self.role.setCurrentIndex(max(0, self.role.findData(existing.get("role"))))
        form.addRow("角色", self.role)
        self.active = QCheckBox("启用该成员")
        self.active.setChecked(bool(existing.get("active", True)) if existing else True)
        form.addRow("状态", self.active)
        self.shop_checks: Dict[str, QCheckBox] = {}
        shop_box = QWidget()
        shop_layout = QVBoxLayout(shop_box)
        shop_layout.setContentsMargins(0, 0, 0, 0)
        existing_ids = {str(x) for x in (existing or {}).get("shop_ids") or []}
        seen = set()
        for shop in shops:
            shop_id = str(shop.get("shop_id") or "")
            if not shop_id or shop_id in seen:
                continue
            seen.add(shop_id)
            check = QCheckBox(f"{shop.get('shop_name') or shop_id}（{shop_id}）")
            check.setChecked(shop_id in existing_ids)
            self.shop_checks[shop_id] = check
            shop_layout.addWidget(check)
        self.scope_hint = QLabel("所有者/管理员自动拥有全部店铺；其他角色必须勾选授权店铺。")
        self.scope_hint.setWordWrap(True)
        self.scope_hint.setStyleSheet("color:#64748b")
        shop_layout.addWidget(self.scope_hint)
        form.addRow("店铺范围", shop_box)
        root.addLayout(form)
        self.role.currentIndexChanged.connect(self._update_scope_state)
        self._update_scope_state()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _update_scope_state(self):
        enabled = self.role.currentData() not in {"owner", "admin"}
        for check in self.shop_checks.values():
            check.setEnabled(enabled)

    def _validate(self):
        if not self.username.text().strip() or not self.display_name.text().strip():
            QMessageBox.warning(self, "信息不完整", "用户名和显示名称不能为空")
            return
        if not self.existing and len(self.password.text()) < 8:
            QMessageBox.warning(self, "密码过短", "新成员密码至少 8 位")
            return
        if self.password.text() and len(self.password.text()) < 8:
            QMessageBox.warning(self, "密码过短", "密码至少 8 位")
            return
        if self.role.currentData() not in {"owner", "admin"} and not any(x.isChecked() for x in self.shop_checks.values()):
            QMessageBox.warning(self, "未授权店铺", "请至少选择一个店铺范围")
            return
        self.accept()

    def payload(self) -> Dict[str, Any]:
        role = str(self.role.currentData())
        shop_ids = [] if role in {"owner", "admin"} else sorted(k for k, v in self.shop_checks.items() if v.isChecked())
        result = {
            "display_name": self.display_name.text().strip(),
            "role": role,
            "active": self.active.isChecked(),
            "shop_ids": shop_ids,
        }
        if self.password.text():
            result["password"] = self.password.text()
        if not self.existing:
            result["username"] = self.username.text().strip()
            result.setdefault("password", self.password.text())
        return result


class TeamManagementUI(QFrame):
    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("团队与权限")
        self.api_client = api_client or operations_api
        self.users = []
        self.shops = []
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("团队与权限")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        subtitle = QLabel("与 Web、Mac 原生端共用角色、权限、店铺范围和会话撤销策略")
        subtitle.setStyleSheet("color:#64748b")
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch()
        refresh = PushButton("刷新")
        refresh.clicked.connect(self.refresh)
        head.addWidget(refresh)
        add = PrimaryPushButton("添加成员")
        add.clicked.connect(self.add_user)
        head.addWidget(add)
        root.addLayout(head)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["成员", "用户名", "角色", "店铺范围", "状态", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)
        self.refresh()

    def refresh(self):
        try:
            self.api_client.require_permission("user.manage")
            self.users = (self.api_client.get("/api/users", timeout=15) or {}).get("items") or []
            self.shops = (self.api_client.get("/api/shops", timeout=15) or {}).get("items") or []
            self._populate()
        except OperationsAPIError as exc:
            self.table.setRowCount(0)
            InfoBar.error(title="成员列表加载失败", content=str(exc), parent=self.window(), duration=5000)

    def _populate(self):
        self.table.setRowCount(len(self.users))
        for r, user in enumerate(self.users):
            scope = "全部店铺" if user.get("role") in {"owner", "admin"} else "、".join(user.get("shop_ids") or []) or "未授权"
            values = [user.get("display_name"), user.get("username"), _ROLE_NAMES.get(user.get("role"), user.get("role")), scope, "启用" if user.get("active") else "停用"]
            for c, value in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(value or "—")))
            action = QWidget()
            layout = QHBoxLayout(action)
            layout.setContentsMargins(2, 2, 2, 2)
            edit = QPushButton("编辑")
            edit.clicked.connect(lambda _checked=False, current=user: self.edit_user(current))
            layout.addWidget(edit)
            self.table.setCellWidget(r, 5, action)
            self.table.setRowHeight(r, 44)
        self.table.resizeColumnsToContents()

    def add_user(self):
        dialog = UserEditorDialog(self.api_client.user, self.shops, parent=self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        try:
            self.api_client.post("/api/users", json=payload, timeout=20)
            dialog.password.clear()
            self.refresh()
            InfoBar.success(title="成员已添加", content="角色与店铺范围已生效", parent=self.window(), duration=3500)
        except OperationsAPIError as exc:
            dialog.password.clear()
            QMessageBox.critical(self.window(), "添加失败", str(exc))

    def edit_user(self, user: Dict[str, Any]):
        dialog = UserEditorDialog(self.api_client.user, self.shops, existing=user, parent=self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        try:
            user_id = self.api_client.path_segment(user.get("id"))
            self.api_client.patch(f"/api/users/{user_id}", json=payload, timeout=20)
            dialog.password.clear()
            self.refresh()
            InfoBar.success(title="成员已更新", content="相关旧会话已按安全策略撤销", parent=self.window(), duration=3500)
        except OperationsAPIError as exc:
            dialog.password.clear()
            QMessageBox.critical(self.window(), "保存失败", str(exc))
