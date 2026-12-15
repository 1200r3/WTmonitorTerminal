"""战斗提示弹窗位置编辑对话框与独立模拟预览卡。

预览卡是单独创建的临时窗口，不读取/触发真实告警与音效，也不改变真实事件；
关闭对话框时一定会停止屏幕监听并销毁预览窗口。
"""
from __future__ import annotations

import copy
import inspect
from collections import Counter

from PySide6.QtCore import QPoint, QRect, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFrame, QHBoxLayout,
    QGridLayout, QLabel, QSpinBox, QVBoxLayout,
)

from ..agent.overlay_position import (
    PRIMARY_SCREEN, available_rect, choose_primary_screen, current_position_details,
    find_screen_by_key, fraction_from_point, normalize_overlay_position, place_fraction,
    resolve_legacy_position, screen_geometry_rect, screen_keys, screen_model, screen_name,
    screen_resolution,
)
from ..i18n import tr
from .overlay_screen_watcher import OverlayScreenWatcher

_PREVIEW_SIZE = (300, 96)
_OVERLAY_SCALE_MIN = 50
_OVERLAY_SCALE_MAX = 200
_OVERLAY_SCALE_DEFAULT = 100


def _normalize_scale(value) -> int:
    if type(value) is int and _OVERLAY_SCALE_MIN <= value <= _OVERLAY_SCALE_MAX:
        return value
    return _OVERLAY_SCALE_DEFAULT


def _accepts_two_args(callback) -> bool:
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        return False
    positional = [parameter for parameter in signature.parameters.values()
                  if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                        inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    return len(positional) >= 2


def _screen_snapshot() -> tuple[list, object | None]:
    return list(QApplication.screens()), QApplication.primaryScreen()


def _dispose_preview(preview) -> None:
    if preview is None:
        return
    try:
        preview.set_drag_enabled(False)
        preview.close()
        preview.hide()
        preview.deleteLater()
    except RuntimeError:
        pass


class CombatOverlayPreviewCard(QFrame):
    """可拖动的模拟提示卡；仅在位置编辑对话框打开时允许拖动。"""

    moved = Signal(QPoint)
    dragFinished = Signal()

    def __init__(self, parent=None):
        flags = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                 | Qt.WindowDoesNotAcceptFocus)
        super().__init__(parent, flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("combatOverlayPreview")
        self.setStyleSheet(
            "QFrame#combatOverlayPreview QLabel { background: transparent; }")
        self._scale = 1.0
        self._layout = layout = QVBoxLayout(self)
        self.title = QLabel(tr("拖动此卡片调整位置"))
        self.subtitle = QLabel(tr("仅预览，不会触发真实告警或声音。"))
        self.position_label = QLabel()
        for label in (self.title, self.subtitle, self.position_label):
            label.setTextFormat(Qt.PlainText)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(label)
        self._drag_enabled = False
        self._dragging = False
        self._grab_offset = QPoint()
        self._apply_scale()

    def _scaled(self, base: float) -> int:
        return max(1, int(round(base * self._scale)))

    def set_scale(self, percent) -> None:
        try:
            if isinstance(percent, bool):
                raise ValueError
            value = int(round(float(percent)))
        except (TypeError, ValueError, OverflowError):
            value = _OVERLAY_SCALE_DEFAULT
        value = max(_OVERLAY_SCALE_MIN, min(_OVERLAY_SCALE_MAX, value))
        self._scale = value / 100.0
        self._apply_scale()

    def _apply_scale(self) -> None:
        self.setFixedSize(round(_PREVIEW_SIZE[0] * self._scale),
                          round(_PREVIEW_SIZE[1] * self._scale))
        self._layout.setContentsMargins(self._scaled(11), self._scaled(8),
                                        self._scaled(11), self._scaled(8))
        self._layout.setSpacing(self._scaled(3))
        self.title.setStyleSheet(
            f"color: #f2c578; font-size: {self._scaled(13)}px; font-weight: bold;")
        self.subtitle.setStyleSheet(f"color: #afbdc7; font-size: {self._scaled(11)}px;")
        self.position_label.setStyleSheet(f"color: #d5dbe1; font-size: {self._scaled(12)}px;")
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor("#42535d"), 1.0))
        painter.setBrush(QColor("#162128"))
        radius = 7.0 * self._scale
        painter.drawRoundedRect(body, radius, radius)
        bar_height = max(0.0, body.height() - 16.0 * self._scale)
        bar = QRectF(body.left() + 1.0 * self._scale, body.top() + 8.0 * self._scale,
                     3.0 * self._scale, bar_height)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f2c578"))
        bar_radius = 1.5 * self._scale
        painter.drawRoundedRect(bar, bar_radius, bar_radius)
        painter.end()

    @property
    def drag_enabled(self) -> bool:
        return self._drag_enabled

    def set_drag_enabled(self, enabled: bool) -> None:
        self._drag_enabled = bool(enabled)
        if not self._drag_enabled:
            self._dragging = False
        self.setCursor(Qt.OpenHandCursor if self._drag_enabled else Qt.ArrowCursor)

    def set_position_text(self, horizontal: float, vertical: float) -> None:
        self.position_label.setText(
            tr("横向 {0}% · 纵向 {1}%", f"{horizontal:.2f}", f"{vertical:.2f}"))

    def mousePressEvent(self, event) -> None:
        if self._drag_enabled and event.button() == Qt.LeftButton:
            self._dragging = True
            self._grab_offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_enabled and self._dragging:
            self.moved.emit(event.globalPosition().toPoint() - self._grab_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor if self._drag_enabled else Qt.ArrowCursor)
            self.dragFinished.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        self._drag_enabled = False
        self._dragging = False
        super().closeEvent(event)


class CombatOverlayPositionDialog(QDialog):
    def __init__(self, parent=None, *, window=None, prefs=None, config_x=None, config_y=None,
                 on_save=None):
        super().__init__(parent)
        if window is None and parent is not None and hasattr(parent, "ui_prefs") and hasattr(parent, "cfg"):
            window = parent
        if prefs is None:
            prefs = window.ui_prefs if window is not None else None
        if prefs is None:
            from ..agent.uiprefs import UiPrefs
            prefs = UiPrefs.defaults()
        self._prefs = prefs
        overlay_cfg = getattr(getattr(window, "cfg", None), "combat_overlay", None)
        self._config_x = int(config_x if config_x is not None else getattr(overlay_cfg, "x", -1))
        self._config_y = int(config_y if config_y is not None else getattr(overlay_cfg, "y", -1))
        self._on_save = on_save
        self._on_save_layout = None
        if on_save is None and window is not None:
            layout_callback = getattr(window, "set_combat_overlay_position_and_scale", None)
            if callable(layout_callback):
                self._on_save_layout = layout_callback
            else:
                self._on_save = getattr(window, "set_combat_overlay_position", None)
        self._initial_pref = normalize_overlay_position(self._prefs.combat_overlay_position)
        self._initial_scale = _normalize_scale(
            getattr(self._prefs, "combat_overlay_scale", _OVERLAY_SCALE_DEFAULT))
        self._default_mode = self._initial_pref is None
        self._dirty = False
        self._loading = False

        self.setWindowTitle(tr("弹窗位置与大小"))
        self.setModal(True)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(430)

        self._build_ui()
        self._preview = CombatOverlayPreviewCard(self)
        self._preview.moved.connect(self._on_preview_moved)
        self._preview.dragFinished.connect(self._on_preview_drag_finished)
        self._preview.hide()
        self._watcher = OverlayScreenWatcher(self)
        self._watcher.changed.connect(self._on_screens_changed)

        self._load_initial_state()

    # ------------------------------------------------------------------ 界面
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        intro = QLabel(tr("拖动预览卡片，或输入位置百分比。0% 靠左或靠上，100% 靠右或靠下。"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        screen_label = QLabel(tr("选择屏幕"))
        self.screen_combo = QComboBox()
        self.screen_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.screen_combo.setMinimumContentsLength(14)
        self.screen_combo.setAccessibleName(tr("选择屏幕"))
        screen_label.setBuddy(self.screen_combo)
        scale_label = QLabel(tr("弹窗大小"))
        self.scale_spin = QSpinBox()
        self.scale_spin.setObjectName("scale_spin")
        self.scale_spin.setRange(_OVERLAY_SCALE_MIN, _OVERLAY_SCALE_MAX)
        self.scale_spin.setSingleStep(1)
        self.scale_spin.setSuffix("%")
        self.scale_spin.setValue(_OVERLAY_SCALE_DEFAULT)
        self.scale_spin.setAccessibleName(tr("弹窗大小"))
        scale_label.setBuddy(self.scale_spin)
        x_label = QLabel(tr("横向位置"))
        self.x_spin = QDoubleSpinBox()
        self.x_spin.setDecimals(2)
        self.x_spin.setRange(0.0, 100.0)
        self.x_spin.setSingleStep(1.0)
        self.x_spin.setSuffix("%")
        self.x_spin.setAccessibleName(tr("横向位置"))
        x_label.setBuddy(self.x_spin)
        y_label = QLabel(tr("纵向位置"))
        self.y_spin = QDoubleSpinBox()
        self.y_spin.setDecimals(2)
        self.y_spin.setRange(0.0, 100.0)
        self.y_spin.setSingleStep(1.0)
        self.y_spin.setSuffix("%")
        self.y_spin.setAccessibleName(tr("纵向位置"))
        y_label.setBuddy(self.y_spin)
        settings = QGridLayout()
        settings.setHorizontalSpacing(8)
        settings.setVerticalSpacing(10)
        settings.setColumnMinimumWidth(2, 8)
        field_width = self.screen_combo.sizeHint().width()
        for column in (1, 4):
            settings.setColumnMinimumWidth(column, field_width)
            settings.setColumnStretch(column, 1)
        for row, (left_label, left_field, right_label, right_field) in enumerate((
            (screen_label, self.screen_combo, scale_label, self.scale_spin),
            (x_label, self.x_spin, y_label, self.y_spin),
        )):
            settings.addWidget(left_label, row, 0, Qt.AlignRight | Qt.AlignVCenter)
            settings.addWidget(left_field, row, 1)
            settings.addWidget(right_label, row, 3, Qt.AlignRight | Qt.AlignVCenter)
            settings.addWidget(right_field, row, 4)
        self.setTabOrder(self.screen_combo, self.scale_spin)
        self.setTabOrder(self.scale_spin, self.x_spin)
        self.setTabOrder(self.x_spin, self.y_spin)
        layout.addLayout(settings)

        note = QLabel(tr("仅预览，不会触发真实告警或声音。"))
        note.setWordWrap(True)
        note.setProperty("muted", True)
        layout.addWidget(note)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setProperty("muted", True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.buttons = QDialogButtonBox(self)
        self.restore_button = self.buttons.addButton(tr("恢复默认"), QDialogButtonBox.ButtonRole.ResetRole)
        self.cancel_button = self.buttons.addButton(tr("取消"), QDialogButtonBox.ButtonRole.RejectRole)
        self.save_button = self.buttons.addButton(tr("保存"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.restore_button.setObjectName("overlayPositionRestore")
        self.cancel_button.setObjectName("overlayPositionCancel")
        self.save_button.setObjectName("overlayPositionSave")
        self.restore_button.clicked.connect(self.restore_defaults)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.save)
        layout.addWidget(self.buttons)

        self.screen_combo.currentIndexChanged.connect(self._on_controls_changed)
        self.x_spin.valueChanged.connect(self._on_controls_changed)
        self.y_spin.valueChanged.connect(self._on_controls_changed)
        self.scale_spin.valueChanged.connect(self._on_scale_changed)

    @property
    def preview_card(self):
        return self._preview

    @property
    def preview(self):
        return self._preview

    def _preview_size(self) -> tuple[int, int]:
        if self._preview is not None:
            return self._preview.width(), self._preview.height()
        return _PREVIEW_SIZE

    def _populate_screens(self, screens: list, primary) -> None:
        blocker = QSignalBlocker(self.screen_combo)
        self.screen_combo.clear()
        self.screen_combo.addItem(tr("系统主屏"), PRIMARY_SCREEN)
        keys = screen_keys(screens)
        names = [screen_name(screen) or screen_model(screen) or tr("显示器") for screen in screens]
        counts = Counter(names)
        used: set[str] = set()
        for index, (screen, key, name) in enumerate(zip(screens, keys, names)):
            label = name
            resolution = screen_resolution(screen)
            if resolution is not None:
                label += f" · {resolution[0]}×{resolution[1]}"
            if counts[name] > 1:
                label += f" · #{index + 1}"
                geometry = screen_geometry_rect(screen)
                if geometry is not None:
                    label += f" · ({geometry[0]}, {geometry[1]})"
            if screen is primary:
                label += f" · {tr('当前主屏')}"
            if label in used:
                label += f" · #{index + 1}"
            used.add(label)
            self.screen_combo.addItem(label, key)
        del blocker

    def _set_combo_key(self, key: str) -> None:
        blocker = QSignalBlocker(self.screen_combo)
        index = self.screen_combo.findData(key)
        self.screen_combo.setCurrentIndex(index if index >= 0 else 0)
        del blocker

    def _set_percent(self, fx: float, fy: float) -> None:
        x = min(1.0, max(0.0, float(fx))) * 100.0
        y = min(1.0, max(0.0, float(fy))) * 100.0
        x_blocker = QSignalBlocker(self.x_spin)
        y_blocker = QSignalBlocker(self.y_spin)
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        del x_blocker, y_blocker

    def _set_scale(self, percent: int) -> None:
        with QSignalBlocker(self.scale_spin):
            self.scale_spin.setValue(percent)
        if self._preview is not None:
            self._preview.set_scale(self.scale_spin.value())

    def _on_scale_changed(self, value: int) -> None:
        if self._loading or self._preview is None:
            return
        self._preview.set_scale(value)
        self.error_label.clear()
        self.error_label.setVisible(False)
        if self._default_mode:
            screens, primary = _screen_snapshot()
            details = current_position_details(
                None, self._config_x, self._config_y,
                self._preview_size(), screens, primary)
            self._apply_details(details)
        self._render_preview()

    def _apply_details(self, details: dict | None) -> None:
        if details is None:
            self._set_combo_key(PRIMARY_SCREEN)
            self._set_percent(0.0, 0.0)
            return
        self._set_combo_key(str(details.get("key") or PRIMARY_SCREEN))
        self._set_percent(details.get("x", 0.0), details.get("y", 0.0))

    def _load_initial_state(self) -> None:
        self._loading = True
        try:
            screens, primary = _screen_snapshot()
            self._populate_screens(screens, primary)
            self._set_scale(self._initial_scale)
            if self._initial_pref is not None:
                details = current_position_details(
                    self._initial_pref, self._config_x, self._config_y,
                    self._preview_size(), screens, primary)
                self._apply_details(details)
                self._default_mode = False
            else:
                details = current_position_details(
                    None, self._config_x, self._config_y,
                    self._preview_size(), screens, primary)
                self._apply_details(details)
                self._default_mode = True
            self._dirty = False
        finally:
            self._loading = False
        self._render_preview()

    # ------------------------------------------------------------------ 定位/预览
    def _current_target(self, screens: list, primary):
        key = self.screen_combo.currentData() or PRIMARY_SCREEN
        if key == PRIMARY_SCREEN:
            target = choose_primary_screen(screens, primary)
        else:
            target = find_screen_by_key(key, screens)
            if target is None:
                target = choose_primary_screen(screens, primary)
        return target, available_rect(target)

    def _render_preview(self) -> None:
        preview = self._preview
        if preview is None:
            return
        screens, primary = _screen_snapshot()
        size = self._preview_size()
        if self._default_mode:
            _target, rect, px, py = resolve_legacy_position(
                self._config_x, self._config_y, size, screens, primary)
            if px is None or py is None:
                return
        else:
            _target, rect = self._current_target(screens, primary)
            if rect is None:
                return
            px, py = place_fraction(rect, size, self.x_spin.value() / 100.0,
                                    self.y_spin.value() / 100.0)
        preview.move(int(px), int(py))
        preview.set_position_text(self.x_spin.value(), self.y_spin.value())
        self._place_dialog_clear_of_preview()

    def _on_controls_changed(self, *_args) -> None:
        if self._loading:
            return
        self._default_mode = False
        self._dirty = True
        self.error_label.clear()
        self.error_label.setVisible(False)
        self._render_preview()

    def _on_preview_moved(self, target: QPoint) -> None:
        if self._preview is None:
            return
        screens, primary = _screen_snapshot()
        _target, rect = self._current_target(screens, primary)
        if rect is None:
            return
        size = self._preview_size()
        fx, fy = fraction_from_point(rect, size, target.x(), target.y())
        self._loading = True
        try:
            self._set_percent(fx, fy)
        finally:
            self._loading = False
        self._default_mode = False
        self._dirty = True
        self.error_label.clear()
        self.error_label.setVisible(False)
        fx = self.x_spin.value() / 100.0
        fy = self.y_spin.value() / 100.0
        px, py = place_fraction(rect, size, fx, fy)
        self._preview.move(int(px), int(py))
        self._preview.set_position_text(fx * 100.0, fy * 100.0)

    def _on_preview_drag_finished(self) -> None:
        self._place_dialog_clear_of_preview()

    def _on_screens_changed(self, *_args) -> None:
        selected = self.screen_combo.currentData()
        x = self.x_spin.value()
        y = self.y_spin.value()
        screens, primary = _screen_snapshot()
        self._loading = True
        try:
            self._populate_screens(screens, primary)
            if self._default_mode:
                details = current_position_details(
                    None, self._config_x, self._config_y,
                    self._preview_size(), screens, primary)
                self._apply_details(details)
            else:
                index = self.screen_combo.findData(selected)
                if index < 0:
                    index = self.screen_combo.findData(PRIMARY_SCREEN)
                    if selected != PRIMARY_SCREEN:
                        self._dirty = True
                self.screen_combo.setCurrentIndex(max(0, index))
                self._set_percent(x / 100.0, y / 100.0)
        finally:
            self._loading = False
        self._render_preview()

    def _place_dialog_clear_of_preview(self) -> None:
        preview = self._preview
        if not self.isVisible() or preview is None or not preview.isVisible():
            return
        preview_rect = QRect(preview.frameGeometry())
        dialog_rect = QRect(self.frameGeometry())
        if not dialog_rect.intersects(preview_rect):
            return
        screens, primary = _screen_snapshot()
        target = None
        center = dialog_rect.center()
        for screen in screens:
            rect = available_rect(screen)
            if rect is not None and rect[0] <= center.x() < rect[0] + rect[2] and \
                    rect[1] <= center.y() < rect[1] + rect[3]:
                target = screen
                break
        if target is None:
            target = choose_primary_screen(screens, primary)
        rect = available_rect(target)
        if rect is None:
            self.raise_()
            return
        available = QRect(rect[0], rect[1], rect[2], rect[3])
        gap = 12
        candidates = [
            QPoint(preview_rect.left() - dialog_rect.width() - gap, dialog_rect.top()),
            QPoint(preview_rect.right() + 1 + gap, dialog_rect.top()),
            QPoint(dialog_rect.left(), preview_rect.top() - dialog_rect.height() - gap),
            QPoint(dialog_rect.left(), preview_rect.bottom() + 1 + gap),
        ]
        for candidate in candidates:
            x = min(max(candidate.x(), available.left()),
                    available.left() + max(0, available.width() - dialog_rect.width()))
            y = min(max(candidate.y(), available.top()),
                    available.top() + max(0, available.height() - dialog_rect.height()))
            test_rect = QRect(QPoint(x, y), dialog_rect.size())
            if not test_rect.intersects(preview_rect):
                self.move(x, y)
                break
        self.raise_()

    # ------------------------------------------------------------------ 保存/默认
    def _current_position(self) -> dict | None:
        if self._default_mode:
            return None
        if not self._dirty and self._initial_pref is not None:
            return copy.deepcopy(self._initial_pref)
        key = self.screen_combo.currentData() or PRIMARY_SCREEN
        return normalize_overlay_position({
            "screen": key,
            "x": self.x_spin.value() / 100.0,
            "y": self.y_spin.value() / 100.0,
        })

    def restore_defaults(self) -> None:
        self._loading = True
        try:
            screens, primary = _screen_snapshot()
            self._populate_screens(screens, primary)
            self._set_scale(_OVERLAY_SCALE_DEFAULT)
            details = current_position_details(
                None, self._config_x, self._config_y,
                self._preview_size(), screens, primary)
            self._apply_details(details)
            self._default_mode = True
            self._dirty = False
            self.error_label.clear()
            self.error_label.setVisible(False)
        finally:
            self._loading = False
        self._render_preview()

    def save(self) -> None:
        position = self._current_position()
        scale = max(_OVERLAY_SCALE_MIN, min(_OVERLAY_SCALE_MAX, int(self.scale_spin.value())))
        if self._on_save_layout is not None or self._on_save is not None:
            try:
                if self._on_save_layout is not None:
                    ok = self._on_save_layout(position, scale)
                elif _accepts_two_args(self._on_save):
                    ok = self._on_save(position, scale)
                else:
                    ok = self._on_save(position)
            except Exception:
                ok = False
            if ok is False:
                self.error_label.setText(tr("无法保存弹窗位置。"))
                self.error_label.setVisible(True)
                return
        else:
            self._prefs.set_combat_overlay_position(position)
            self._prefs.set_combat_overlay_scale(scale)
        self.cleanup_preview()
        self.accept()

    def cleanup_preview(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
        preview = self._preview
        if preview is None:
            return
        self._preview = None
        try:
            preview.moved.disconnect(self._on_preview_moved)
            preview.dragFinished.disconnect(self._on_preview_drag_finished)
        except (RuntimeError, TypeError):
            pass
        _dispose_preview(preview)

    # ------------------------------------------------------------------ 生命周期
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._watcher.running:
            self._watcher.start()
        if self._preview is not None:
            self._preview.set_drag_enabled(True)
            self._render_preview()
            if not self._preview.isVisible():
                self._preview.show()
        self.raise_()
        QTimer.singleShot(0, self._place_dialog_clear_of_preview)

    def done(self, result: int) -> None:
        self.cleanup_preview()
        super().done(result)

    def reject(self) -> None:
        self.cleanup_preview()
        super().reject()

    def closeEvent(self, event) -> None:
        self.cleanup_preview()
        super().closeEvent(event)
