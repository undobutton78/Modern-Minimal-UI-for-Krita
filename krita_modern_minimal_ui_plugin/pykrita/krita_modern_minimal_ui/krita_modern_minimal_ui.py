# -*- coding: utf-8 -*-
"""
Krita Modern Minimal UI Redesign Plugin — v2.7 (Desktop-Centric Edition)
========================================================================
Designed for Krita 5.3 (Qt5 / PyQt5).

What's New & Improved in v2.7:
  1. 8-Direction Frameless Main Window Edge & Corner Resizing (P1):
     - Added `FramelessMainWindowResizeHandler` so that when the Unified Menu & Title Bar
       (`Qt.FramelessWindowHint`) is active and the window is in normal (non-maximized)
       state, hovering or dragging any of the 8 outer window edges/corners (5px perimeter,
       12px corners) shows native resize cursors and resizes Krita smoothly via Qt 5.15's
       `windowHandle().startSystemResize(edges)` with an interactive geometry fallback.
  2. Automatic Floating Panel Hide/Restore in Canvas-Only Mode (`Tab` Key) (P2):
     - Added `"hide_floating_in_canvas_only"` setting (enabled by default) that hooks
       Krita's `view_show_canvas_only` action and workspace visibility state. Pressing
       `Tab` to enter Canvas-Only mode automatically hides the floating Toolbox and
       Tool Options panels and restores them immediately upon exiting Canvas-Only mode.
  3. Canvas-Viewport Coordinate Clamping & Magnetic Edge Snapping (P3):
     - Added `"magnetic_canvas_snap"` setting (enabled by default). Dragging the
       floating Toolbox or Tool Options within 10px of the inner `QMdiArea` canvas
       border (left, right, top, or bottom) magnetically snaps the panel to an 8px
       inset along the canvas edge and keeps panels inside the unobscured canvas area
       when side dockers are widened or collapsed.
  4. Responsive Menu Bar Narrow-Window Collision Guard (P4):
     - `_reposition_overlays()` now measures the exact right edge of the last visible
       `QMenuBar` item (`menubar.actionGeometry(act).right()`). On narrow or 1/3-snapped
       windows, the active document badge automatically compacts to dimensions-only
       (`W×H`) or hides so `File ... Modern UI` and `─ □ ✕` never overlap.
  5. Persistent Sub-Tool Memory, Signal Hygiene & Flyout Shortcut Hints (P5):
     - `PhotoshopToolGroupButton` now persists your active sub-tool selection per group
       (`shapes_geometric` and `select_shape`) in `QSettings` across Krita restarts,
       guards `toggled` signal connections against duplicate lambda stacking, and shows
       keyboard shortcuts right-aligned inside the flyout menu.
  6. Pointer & Elision-Safe Docker Tab Close Resolution (P6):
     - `_on_docker_tab_close_requested()` now resolves target `QDockWidget`s via C++
       pointer (`tabData` / `sip.unwrapinstance`), un-elided `tabToolTip`, and prefix
       fallback so closing narrow elided docker tabs (`Advanced Color...`) always works.
  7. Live Canvas Crop/Scale Dimension Sync & Instant Subwindow Activation (P7):
     - Hooks `QMdiArea.subWindowActivated` and Krita's crop/scale/resize actions so
       the unified top-right document badge (`Name [W×H px]`) updates immediately
       after cropping or scaling the canvas.
"""

import os
import re
import math
from PyQt5.QtCore import (
    Qt,
    QObject,
    QEvent,
    QSettings,
    QSize,
    QTimer,
    QPoint,
    QPointF,
    QRect,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QPalette,
    QPainter,
    QPen,
    QBrush,
    QFont,
    QIcon,
    QCursor,
    QPolygonF,
)
from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QDockWidget,
    QToolBar,
    QToolButton,
    QPushButton,
    QLabel,
    QComboBox,
    QCheckBox,
    QSpinBox,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QGroupBox,
    QColorDialog,
    QMenu,
    QAction,
    QFrame,
    QScrollArea,
    QAbstractScrollArea,
    QAbstractButton,
    QMdiArea,
    QTabBar,
    QStatusBar,
)

try:
    import sip
except ImportError:
    try:
        from PyQt5 import sip
    except ImportError:
        sip = None

try:
    from krita import Krita, Extension
    HAS_KRITA = True
except ImportError:
    HAS_KRITA = False
    Extension = object


def is_alive(qobj) -> bool:
    """
    Safely checks if a Qt C++ wrapper object is still alive by calling
    `qobj.objectName()` inside a `try ... except RuntimeError` block.
    """
    if qobj is None:
        return False
    if sip is not None:
        try:
            if sip.isdeleted(qobj):
                return False
        except Exception:
            pass
    try:
        qobj.objectName()
        return True
    except (RuntimeError, Exception):
        return False


def get_dock_widget(dock: QDockWidget) -> QWidget:
    """
    Safely retrieves the inner content QWidget of a QDockWidget via the C++
    QDockWidget class getter so Python dockers that assign `self.widget = QWidget()`
    never raise `TypeError: 'QWidget' object is not callable`.
    """
    if not is_alive(dock):
        return None
    try:
        w = QDockWidget.widget(dock)
        return w if is_alive(w) else None
    except Exception:
        attr = getattr(dock, "widget", None)
        if isinstance(attr, QWidget):
            return attr if is_alive(attr) else None
        try:
            w = attr() if callable(attr) else None
            return w if is_alive(w) else None
        except Exception:
            return None


def get_dock_titlebar(dock: QDockWidget) -> QWidget:
    """
    Safely retrieves the titleBarWidget of a QDockWidget via the C++ class method.
    """
    if not is_alive(dock):
        return None
    try:
        tb = QDockWidget.titleBarWidget(dock)
        return tb if is_alive(tb) else None
    except Exception:
        attr = getattr(dock, "titleBarWidget", None)
        if isinstance(attr, QWidget):
            return attr if is_alive(attr) else None
        try:
            tb = attr() if callable(attr) else None
            return tb if is_alive(tb) else None
        except Exception:
            return None


def is_dock_open(dock: QDockWidget) -> bool:
    """
    Returns True if `dock` is open in Krita's workspace (even if it is currently
    an unselected tab inside a tabified QDockWidget group where `isVisible()` is False).
    """
    if not is_alive(dock):
        return False
    try:
        act = QDockWidget.toggleViewAction(dock)
        if is_alive(act):
            return bool(act.isChecked())
    except Exception:
        pass
    return not dock.isHidden()


def get_canvas_safe_rect(qwin: QMainWindow) -> QRect:
    """
    Returns the unobscured central canvas (`QMdiArea`) rectangle mapped into `qwin`
    coordinates, or a sensible fallback rectangle inside `qwin` when no `QMdiArea`
    is visible yet.
    """
    if not is_alive(qwin):
        return QRect(4, 30, 1200, 740)
    win_w = max(240, qwin.width())
    win_h = max(240, qwin.height())
    try:
        mdi = qwin.findChild(QMdiArea)
        if is_alive(mdi) and mdi.isVisible() and mdi.width() > 140 and mdi.height() > 100:
            tl = mdi.mapTo(qwin, QPoint(0, 0))
            return QRect(
                max(2, tl.x()),
                max(28, tl.y()),
                min(win_w - 4, mdi.width()),
                min(win_h - 30, mdi.height()),
            )
    except (RuntimeError, Exception):
        pass
    return QRect(4, 30, max(120, win_w - 8), max(120, win_h - 34))


# ---------------------------------------------------------------------------
# 1. CONFIGURATION & OFFICIAL KRITA PALETTE EXTRACTOR
# ---------------------------------------------------------------------------

class RedesignConfig:
    """Manages persistent desktop-centric UI settings via QSettings."""

    DEFAULTS = {
        "enabled": True,
        "custom_accent_enabled": False,
        "custom_accent_color": "#3B82F6",
        "border_radius": 4,
        "floating_panels_enabled": True,
        "floating_bg_opacity": 84,           # 25-100% opacity for floating Toolbox & Tool Options
        "group_tools_like_photoshop": True,  # Group Shape & Shape Selection tools into flyout buttons
        "active_grouped_subtools": "",       # Persisted sub-tool per group ("shapes_geometric=...;select_shape=...")
        "hide_floating_in_canvas_only": True,# Auto-hide floating panels when pressing Tab (Canvas-Only Mode)
        "magnetic_canvas_snap": True,        # Magnetically snap floating panels to inner canvas edges
        "toolbox_collapsed": False,
        "tooloptions_collapsed": False,
        "toolbox_cols": 2,                   # 1 = 1-col vertical, 2+ = multi-col, or horizontal row
        "toolbox_rows": 0,                   # >0 when in horizontal mode (e.g. 1 = 1-row horizontal bar)
        "toolbox_horizontal": False,         # True when resized into a horizontal bar
        "floating_toolbox_width": 64,
        "floating_tooloptions_width": 265,
        "floating_tooloptions_height": 320,
        "toolbox_rel_x": 12,
        "toolbox_rel_y": 64,
        "tooloptions_rel_x": 86,
        "tooloptions_rel_y": 64,
        "thin_document_tabs": True,
        "document_tab_height": 19,
        "unified_menubar_titlebar": True,
        "thin_toolbars": True,
        "toolbar_icon_size": 16,
        "remove_docker_titlebars": True,
        "docker_tab_close_buttons": True,
        "docker_tab_height": 20,
        "hide_statusbar": False,
    }

    def __init__(self):
        self._settings = QSettings("krita", "KritaModernMinimalUI_v26")
        self.values = {}
        self.load()

    def load(self):
        for key, default in self.DEFAULTS.items():
            val = self._settings.value(key, default)
            if isinstance(default, bool):
                if isinstance(val, str):
                    val = val.lower() in ("true", "1", "yes")
                else:
                    val = bool(val)
            elif isinstance(default, int):
                try:
                    val = int(val)
                except (ValueError, TypeError):
                    val = default
            else:
                val = str(val) if val is not None else ""
            self.values[key] = val

    def save(self):
        for key, val in self.values.items():
            self._settings.setValue(key, val)
        self._settings.sync()

    def get(self, key):
        return self.values.get(key, self.DEFAULTS.get(key))

    def set(self, key, value):
        self.values[key] = value
        self._settings.setValue(key, value)

    def get_saved_subtool(self, group_id: str) -> str:
        raw = str(self.get("active_grouped_subtools") or "")
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() == group_id:
                    return v.strip()
        return ""

    def set_saved_subtool(self, group_id: str, tool_identifier: str):
        if not group_id or not tool_identifier:
            return
        raw = str(self.get("active_grouped_subtools") or "")
        mapping = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip():
                    mapping[k.strip()] = v.strip()
        if mapping.get(group_id) == tool_identifier:
            return
        mapping[group_id] = tool_identifier
        encoded = ";".join(f"{k}={v}" for k, v in mapping.items())
        self.set("active_grouped_subtools", encoded)
        self._settings.sync()

    def reset_defaults(self):
        self.values = dict(self.DEFAULTS)
        self.save()

    def extract_krita_palette(self, base_palette: QPalette = None) -> dict:
        """
        Extracts colors dynamically from Krita's active official theme (QPalette),
        applying the optional custom accent color override when enabled.
        """
        pal = base_palette or QApplication.instance().palette()

        c_win = pal.color(QPalette.Window)
        c_base = pal.color(QPalette.Base)
        c_alt = pal.color(QPalette.AlternateBase)
        c_btn = pal.color(QPalette.Button)
        c_text = pal.color(QPalette.WindowText)
        c_btn_text = pal.color(QPalette.ButtonText)
        c_highlight = pal.color(QPalette.Highlight)
        c_hi_text = pal.color(QPalette.HighlightedText)

        is_dark = c_win.lightness() < 128

        if is_dark:
            c_elevated = c_btn.lighter(112) if c_btn.lightness() > 15 else QColor("#2B2E33")
            c_hover = c_win.lighter(128) if c_win.lightness() > 12 else QColor("#343840")
            c_pressed = c_win.lighter(142) if c_win.lightness() > 12 else QColor("#3E434D")
            c_border = c_win.lighter(135) if c_win.lightness() > 12 else QColor("#33373E")
            c_text_sec = c_text.darker(120)
            c_text_muted = c_text.darker(145)
            c_canvas = c_win.darker(125)
        else:
            c_elevated = c_btn.lighter(104)
            c_hover = c_win.darker(108)
            c_pressed = c_win.darker(116)
            c_border = c_win.darker(118)
            c_text_sec = c_text.lighter(125)
            c_text_muted = c_text.lighter(150)
            c_canvas = c_win.darker(112)

        if self.get("custom_accent_enabled"):
            custom_c = QColor(self.get("custom_accent_color"))
            if custom_c.isValid():
                c_highlight = custom_c
                c_hi_text = QColor("#FFFFFF") if custom_c.lightness() < 165 else QColor("#111827")

        c_accent_hover = c_highlight.lighter(115) if is_dark else c_highlight.darker(110)
        accent_soft = f"rgba({c_highlight.red()}, {c_highlight.green()}, {c_highlight.blue()}, 0.25)"

        float_alpha = int(round(max(25, min(100, int(self.get("floating_bg_opacity")))) * 2.55))
        floating_bg_rgba = f"rgba({c_win.red()}, {c_win.green()}, {c_win.blue()}, {float_alpha})"
        floating_header_rgba = f"rgba({c_btn.red()}, {c_btn.green()}, {c_btn.blue()}, {min(255, float_alpha + 28)})"
        floating_border_rgba = f"rgba({c_border.red()}, {c_border.green()}, {c_border.blue()}, 215)"

        return {
            "is_dark": is_dark,
            "bg_window": c_win.name(),
            "bg_base": c_base.name(),
            "bg_alt": c_alt.name(),
            "bg_button": c_btn.name(),
            "bg_elevated": c_elevated.name(),
            "bg_hover": c_hover.name(),
            "bg_pressed": c_pressed.name(),
            "bg_canvas": c_canvas.name(),
            "border_subtle": c_border.name(),
            "text_primary": c_text.name(),
            "text_button": c_btn_text.name(),
            "text_secondary": c_text_sec.name(),
            "text_muted": c_text_muted.name(),
            "accent": c_highlight.name(),
            "accent_text": c_hi_text.name(),
            "accent_hover": c_accent_hover.name(),
            "accent_soft": accent_soft,
            "floating_bg_rgba": floating_bg_rgba,
            "floating_header_rgba": floating_header_rgba,
            "floating_border_rgba": floating_border_rgba,
        }


# ---------------------------------------------------------------------------
# 2. DESKTOP-CENTRIC SPACE-SAVING QSS BUILDER (v2.7)
# ---------------------------------------------------------------------------

def build_desktop_qss(config: RedesignConfig, base_palette: QPalette = None) -> str:
    p = config.extract_krita_palette(base_palette)
    r = int(config.get("border_radius"))
    r_sm = max(2, r - 1)
    doc_tab_h = int(config.get("document_tab_height")) if config.get("thin_document_tabs") else 26
    dock_tab_h = int(config.get("docker_tab_height"))
    left_menu_pad = "30px" if config.get("unified_menubar_titlebar") else "4px"

    if config.get("thin_toolbars"):
        tb_css = f"""
        QToolBar {{
            background-color: {p['bg_window']};
            border: none;
            border-bottom: 1px solid {p['border_subtle']};
            padding: 2px 4px;
            spacing: 3px;
            min-height: 28px;
        }}
        QToolBar QToolButton {{
            padding: 2px 3px;
            margin: 0px;
            min-height: 22px;
            max-height: 25px;
            border-radius: {r_sm}px;
        }}
        QToolBar QComboBox {{
            min-height: 22px;
            max-height: 24px;
            padding: 1px 6px;
            margin: 0px 2px;
            font-size: 11px;
        }}
        QToolBar QAbstractSpinBox,
        QToolBar KisSliderSpinBox,
        QToolBar KisDoubleSliderSpinBox,
        QToolBar KisMultipliersDoubleSliderSpinBox {{
            min-height: 22px;
            max-height: 24px;
            padding: 0px 4px;
            margin: 0px 2px;
            font-size: 11px;
        }}
        """
    else:
        tb_css = f"""
        QToolBar {{
            background-color: {p['bg_window']};
            border: none;
            border-bottom: 1px solid {p['border_subtle']};
            padding: 3px 6px;
            spacing: 4px;
        }}
        """

    qss = f"""
    /* =====================================================================
       KRITA 5.3 MODERN MINIMAL UI v2.7 — DESKTOP-CENTRIC SPACE SAVER
       Official Theme Surface: {p['bg_window']} | Accent: {p['accent']}
       ===================================================================== */

    QMenuBar {{
        background-color: {p['bg_window']};
        color: {p['text_primary']};
        border-bottom: 1px solid {p['border_subtle']};
        padding-left: {left_menu_pad};
        padding-top: 2px;
        padding-bottom: 2px;
        min-height: 26px;
    }}
    QMenuBar::item {{
        background: transparent;
        color: {p['text_primary']};
        padding: 3px 8px;
        margin: 0px 1px;
        border-radius: {r_sm}px;
    }}
    QMenuBar::item:selected {{
        background-color: {p['bg_hover']};
        color: {p['text_primary']};
    }}
    QMenuBar::item:pressed {{
        background-color: {p['accent_soft']};
        color: {p['accent']};
    }}

    QMenu {{
        background-color: {p['bg_window']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r}px;
        padding: 3px;
    }}
    QMenu::item {{
        padding: 4px 20px 4px 10px;
        border-radius: {r_sm}px;
        margin: 1px;
    }}
    QMenu::item:selected {{
        background-color: {p['accent']};
        color: {p['accent_text']};
    }}
    QMenu::separator {{
        height: 1px;
        background-color: {p['border_subtle']};
        margin: 3px 6px;
    }}

    {tb_css}

    QToolBar::handle {{
        background: transparent;
        width: 5px;
    }}
    QToolBar::separator {{
        background-color: {p['border_subtle']};
        width: 1px;
        height: 16px;
        margin: 3px 4px;
    }}

    QToolButton {{
        background-color: transparent;
        color: {p['text_primary']};
        border: 1px solid transparent;
        border-radius: {r_sm}px;
        padding: 2px;
    }}
    QToolButton:hover {{
        background-color: {p['bg_hover']};
        border-color: {p['border_subtle']};
    }}
    QToolButton:pressed {{
        background-color: {p['bg_pressed']};
    }}
    QToolButton:checked {{
        background-color: {p['accent_soft']};
        border: 1px solid {p['accent']};
    }}

    QMainWindow::separator {{
        background-color: {p['border_subtle']};
        width: 1px;
        height: 1px;
    }}
    QMainWindow::separator:hover {{
        background-color: {p['accent']};
    }}

    QDockWidget {{
        border: none;
    }}

    QTabBar {{
        qproperty-drawBase: 0;
        background: transparent;
    }}
    QTabBar::tab {{
        background-color: {p['bg_window']};
        color: {p['text_secondary']};
        height: {dock_tab_h}px;
        max-height: {dock_tab_h}px;
        padding: 0px 7px;
        margin-right: 1px;
        font-size: 11px;
        border: 1px solid transparent;
        border-bottom: 2px solid transparent;
    }}
    QTabBar::tab:hover {{
        background-color: {p['bg_hover']};
        color: {p['text_primary']};
    }}
    QTabBar::tab:selected {{
        background-color: {p['bg_base']};
        color: {p['text_primary']};
        border-bottom: 2px solid {p['accent']};
        font-weight: 600;
    }}
    QTabBar::close-button {{
        subcontrol-position: right;
        width: 12px;
        height: 12px;
        margin: 1px 0px 1px 4px;
        border-radius: 2px;
    }}
    QTabBar::close-button:hover {{
        background-color: rgba(232, 17, 35, 0.85);
    }}

    QMdiArea QTabBar::tab {{
        height: {doc_tab_h}px;
        max-height: {doc_tab_h}px;
        min-height: {doc_tab_h}px;
        padding: 0px 8px;
        margin: 0px 1px 0px 0px;
        font-size: 11px;
        background-color: {p['bg_window']};
        color: {p['text_secondary']};
        border: none;
        border-right: 1px solid {p['border_subtle']};
        border-bottom: 2px solid transparent;
    }}
    QMdiArea QTabBar::tab:hover {{
        background-color: {p['bg_hover']};
        color: {p['text_primary']};
    }}
    QMdiArea QTabBar::tab:selected {{
        background-color: {p['bg_button']};
        color: {p['text_primary']};
        border-bottom: 2px solid {p['accent']};
        font-weight: 600;
    }}

    QPushButton {{
        background-color: {p['bg_button']};
        color: {p['text_button']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r_sm}px;
        padding: 3px 8px;
    }}
    QPushButton:hover {{
        background-color: {p['bg_hover']};
    }}
    QPushButton:pressed {{
        background-color: {p['bg_pressed']};
    }}
    QPushButton:checked {{
        background-color: {p['accent_soft']};
        border-color: {p['accent']};
    }}

    QLineEdit, QAbstractSpinBox, QSpinBox, QDoubleSpinBox, QComboBox {{
        background-color: {p['bg_base']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r_sm}px;
        padding: 2px 5px;
        selection-background-color: {p['accent']};
        selection-color: {p['accent_text']};
    }}
    QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus {{
        border: 1px solid {p['accent']};
    }}

    QTreeView, QListView, QTableView {{
        background-color: {p['bg_base']};
        alternate-background-color: {p['bg_alt']};
        color: {p['text_primary']};
        border: 1px solid {p['border_subtle']};
        border-radius: {r_sm}px;
        outline: 0;
    }}
    QTreeView::item:hover, QListView::item:hover {{
        background-color: {p['bg_hover']};
    }}
    QTreeView::item:selected, QListView::item:selected {{
        background-color: {p['accent_soft']};
        color: {p['text_primary']};
        border-left: 2px solid {p['accent']};
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 6px;
        margin: 0px;
    }}
    QScrollBar::handle:vertical {{
        background-color: {p['border_subtle']};
        min-height: 24px;
        border-radius: 3px;
    }}
    QScrollBar::handle:vertical:hover {{
        background-color: {p['accent']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 6px;
        margin: 0px;
    }}
    QScrollBar::handle:horizontal {{
        background-color: {p['border_subtle']};
        min-width: 24px;
        border-radius: 3px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background-color: {p['accent']};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: none;
        width: 0px;
    }}

    QStatusBar {{
        background-color: {p['bg_window']};
        color: {p['text_secondary']};
        border-top: 1px solid {p['border_subtle']};
        max-height: 20px;
        font-size: 11px;
    }}
    """
    return qss


# ---------------------------------------------------------------------------
# 3. CRASH-PROOF DOCKER SPACE RECLAIMER & SINGLE-DOCKER TAB OVERLAY
# ---------------------------------------------------------------------------

class SingleDockerTabOverlay(QFrame):
    def __init__(self, dock: QDockWidget, controller):
        super().__init__(dock)
        self.dock = dock
        self.controller = controller
        self.setObjectName("SingleDockerTabOverlay")
        self.setAttribute(Qt.WA_StyledBackground, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(0)

        self.tab_pill = QFrame(self)
        self.tab_pill.setObjectName("SingleDockerTabPill")
        pill_layout = QHBoxLayout(self.tab_pill)
        pill_layout.setContentsMargins(7, 0, 4, 0)
        pill_layout.setSpacing(6)

        clean_title = (dock.windowTitle() or dock.objectName() or "Docker").replace("&", "")
        self.title_lbl = QLabel(clean_title, self.tab_pill)
        pill_layout.addWidget(self.title_lbl)

        self.close_btn = QToolButton(self.tab_pill)
        self.close_btn.setObjectName("SingleDockerCloseBtn")
        self.close_btn.setText("✕")
        self.close_btn.setFixedSize(14, 14)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip(f"Close {clean_title} docker")
        self.close_btn.clicked.connect(self._on_close_clicked)
        pill_layout.addWidget(self.close_btn)

        layout.addWidget(self.tab_pill, 0, Qt.AlignLeft)
        layout.addStretch(1)
        self.apply_style()

    def _on_close_clicked(self):
        if is_alive(self.dock):
            self.dock.close()
            self.controller._last_dock_topology = None
            QTimer.singleShot(40, self.controller._refresh_dockers_deferred)

    def apply_style(self):
        if not is_alive(self) or not is_alive(self.dock):
            return
        try:
            p = self.controller.config.extract_krita_palette(self.controller._base_palette)
            show_close = bool(self.controller.config.get("docker_tab_close_buttons"))
            self.close_btn.setVisible(show_close)
            clean_title = (self.dock.windowTitle() or self.dock.objectName() or "Docker").replace("&", "")
            self.title_lbl.setText(clean_title)

            self.setStyleSheet(
                f"""
                QFrame#SingleDockerTabOverlay {{
                    background-color: {p['bg_window']};
                    border-bottom: 1px solid {p['border_subtle']};
                }}
                QFrame#SingleDockerTabPill {{
                    background-color: {p['bg_base']};
                    border-bottom: 2px solid {p['accent']};
                }}
                QFrame#SingleDockerTabPill QLabel {{
                    color: {p['text_primary']};
                    font-size: 11px;
                    font-weight: 600;
                    background: transparent;
                }}
                QToolButton#SingleDockerCloseBtn {{
                    background: transparent;
                    color: {p['text_secondary']};
                    border: none;
                    border-radius: 2px;
                    font-size: 9px;
                    padding: 0px;
                }}
                QToolButton#SingleDockerCloseBtn:hover {{
                    background-color: #E81123;
                    color: #FFFFFF;
                }}
                """
            )
        except (RuntimeError, Exception):
            pass


class DockerSpaceReclaimer(QObject):
    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self._in_layout = False
        self.single_overlays = {}
        self.solo_state = {}
        self._filtered_objects = []

    def manage_dock(self, dock: QDockWidget, is_solo: bool, reclaim_active: bool, style_dirty: bool = False):
        if not is_alive(dock):
            return
        dock_id = id(dock)
        prev_solo = self.solo_state.get(dock_id)
        self.solo_state[dock_id] = bool(is_solo)

        inner = get_dock_widget(dock)
        is_new = dock_id not in self.single_overlays
        if is_new:
            overlay = SingleDockerTabOverlay(dock, self.controller)
            overlay.hide()
            self.single_overlays[dock_id] = overlay
            dock.installEventFilter(self)
            self._filtered_objects.append(dock)
            if is_alive(inner):
                inner.installEventFilter(self)
                self._filtered_objects.append(inner)

        overlay = self.single_overlays.get(dock_id)
        tb = get_dock_titlebar(dock)

        if not reclaim_active or dock.isFloating():
            if is_alive(overlay) and overlay.isVisible():
                overlay.hide()
            if is_alive(tb) and tb is not overlay and not tb.isVisible():
                tb.setMinimumHeight(18)
                tb.setMaximumHeight(24)
                tb.show()
            return

        if is_alive(tb) and tb is not overlay and tb.isVisible():
            tb.setMinimumHeight(0)
            tb.setMaximumHeight(0)
            tb.hide()

        if is_alive(overlay) and (is_new or style_dirty or prev_solo != bool(is_solo)):
            overlay.apply_style()
        self.apply_dock_geometry(dock)

    def remove_all_filters(self):
        for obj in self._filtered_objects:
            if is_alive(obj):
                try:
                    obj.removeEventFilter(self)
                except (RuntimeError, Exception):
                    pass
        self._filtered_objects.clear()

    def restore_all(self, qwin: QMainWindow):
        self.remove_all_filters()
        if not is_alive(qwin):
            return
        for dock in qwin.findChildren(QDockWidget):
            if not is_alive(dock):
                continue
            try:
                dock_id = id(dock)
                overlay = self.single_overlays.get(dock_id)
                if is_alive(overlay):
                    overlay.hide()
                tb = get_dock_titlebar(dock)
                if is_alive(tb) and tb is not overlay:
                    tb.setMinimumHeight(18)
                    tb.setMaximumHeight(24)
                    tb.show()
                dock.updateGeometry()
            except (RuntimeError, Exception):
                pass

    def apply_dock_geometry(self, dock: QDockWidget):
        if self._in_layout or not self.controller.config.get("enabled"):
            return
        if not is_alive(dock):
            return
        try:
            if not self.controller.config.get("remove_docker_titlebars") or dock.isFloating():
                return

            dock_id = id(dock)
            overlay = self.single_overlays.get(dock_id)
            inner = get_dock_widget(dock)
            if not is_alive(inner):
                return

            self._in_layout = True
            try:
                w = dock.width()
                h = dock.height()
                if w <= 4 or h <= 4:
                    return

                is_solo = self.solo_state.get(dock_id, False)
                tab_h = int(self.controller.config.get("docker_tab_height")) + 2

                tb = get_dock_titlebar(dock)
                if is_alive(tb) and tb is not overlay and tb.isVisible():
                    tb.hide()

                if is_solo:
                    if is_alive(overlay):
                        if overlay.width() != w or overlay.height() != tab_h or overlay.x() != 0 or overlay.y() != 0:
                            overlay.setGeometry(0, 0, w, tab_h)
                        if not overlay.isVisible():
                            overlay.show()
                        overlay.raise_()
                    target_y = tab_h
                    target_h = max(10, h - tab_h)
                else:
                    if is_alive(overlay) and overlay.isVisible():
                        overlay.hide()
                    target_y = 0
                    target_h = h

                if inner.y() != target_y or inner.height() != target_h or inner.width() != w:
                    inner.setGeometry(0, target_y, w, target_h)
            finally:
                self._in_layout = False
        except (RuntimeError, Exception):
            self._in_layout = False

    def eventFilter(self, obj, event):
        if self._in_layout:
            return False
        try:
            if not is_alive(obj):
                return False
            etype = event.type()
            if etype in (QEvent.Destroy, QEvent.DeferredDelete, QEvent.Close):
                return False
            if isinstance(obj, QDockWidget):
                if etype in (QEvent.Resize, QEvent.Show, QEvent.LayoutRequest, QEvent.WindowTitleChange):
                    if etype == QEvent.WindowTitleChange:
                        ov = self.single_overlays.get(id(obj))
                        if is_alive(ov):
                            ov.apply_style()
                    self.apply_dock_geometry(obj)
            elif isinstance(obj, QWidget):
                parent = obj.parentWidget()
                if is_alive(parent) and isinstance(parent, QDockWidget) and id(parent) in self.single_overlays:
                    if etype in (QEvent.Move, QEvent.Resize):
                        self.apply_dock_geometry(parent)
        except (RuntimeError, Exception):
            return False
        return False


# ---------------------------------------------------------------------------
# 4. FREELY RESIZABLE FLOATING TOOLBOX (1-COL VERTICAL, MULTI-COL, OR 1-ROW
#    HORIZONTAL) WITH SELECTIVE PHOTOSHOP-STYLE GROUPING, SUB-TOOL MEMORY &
#    MAGNETIC CANVAS EDGE SNAPPING
# ---------------------------------------------------------------------------

PHOTOSHOP_TOOL_GROUP_SPECS = [
    (
        "shapes_geometric",
        "Shape Tools (Line, Rectangle, Ellipse, Polygon)",
        (
            "kistoolline",
            "kis_tool_line",
            "kistoolrectangle",
            "kis_tool_rectangle",
            "kistoolellipse",
            "kis_tool_ellipse",
            "kistoolpolygon",
            "kis_tool_polygon",
            "straight line",
            "line tool",
            "draw a straight line",
            "rectangle tool",
            "draw a rectangle",
            "ellipse tool",
            "draw an ellipse",
            "polygon tool",
            "draw a polygon",
        ),
    ),
    (
        "select_shape",
        "Shape Selection Tools (Rectangle, Ellipse, Polygon, Freehand)",
        (
            "kistoolselectrectangular",
            "kis_tool_select_rectangular",
            "kistoolselectelliptical",
            "kis_tool_select_elliptical",
            "kistoolselectpolygonal",
            "kis_tool_select_polygonal",
            "kistoolselectoutline",
            "kis_tool_select_outline",
            "rectangular selection",
            "select a rectangular",
            "elliptical selection",
            "select an elliptical",
            "polygonal selection",
            "polygon selection",
            "select a polygonal",
            "freehand selection",
            "outline selection",
            "select a freehand",
            "by its outline",
        ),
    ),
]


def classify_krita_tool_button(orig_btn: QToolButton) -> str:
    """
    Groups ONLY:
      1. Shape Tools (`shapes_geometric`): Line, Rectangle, Ellipse, Polygon
      2. Shape Selection Tools (`select_shape`): Rectangular, Elliptical, Polygonal, Freehand/Outline
    All other tools return `f"single_{id(orig_btn)}"` so they remain ungrouped.
    """
    obj_name = (orig_btn.objectName() or "").lower()
    tip = (orig_btn.toolTip() or orig_btn.text() or "").lower()
    combined = f"{obj_name} {tip}"

    if "selection" in combined or "select" in obj_name:
        if any(
            excl in combined
            for excl in (
                "contiguous",
                "similar",
                "magnetic",
                "bezier",
                "path selection",
                "kistoolselectpath",
                "kistoolselectmagnetic",
                "kistoolselectcontiguous",
                "kistoolselectsimilar",
            )
        ):
            return f"single_{id(orig_btn)}"
        for spec_id, _label, keywords in PHOTOSHOP_TOOL_GROUP_SPECS:
            if spec_id == "select_shape" and any(k in combined for k in keywords):
                return "select_shape"
        return f"single_{id(orig_btn)}"

    if any(
        excl in combined
        for excl in (
            "polyline",
            "kistoolpolyline",
            "freehand brush",
            "kistoolbrush",
            "dynamic brush",
            "multibrush",
            "bezier",
            "calligraphy",
            "freehand path",
            "kistoolpencil",
        )
    ):
        return f"single_{id(orig_btn)}"

    for spec_id, _label, keywords in PHOTOSHOP_TOOL_GROUP_SPECS:
        if spec_id == "shapes_geometric" and any(k in combined for k in keywords):
            return "shapes_geometric"

    return f"single_{id(orig_btn)}"


def _extract_tool_label_and_shortcut(btn: QToolButton) -> tuple:
    """
    Extracts a clean human-readable tool label and optional keyboard shortcut
    badge from a Krita `QToolButton`.
    """
    raw = (btn.toolTip() or btn.text() or btn.objectName() or "Tool").replace("\n", " ").strip()
    raw = re.sub(r"<[^>]+>", "", raw).strip()
    shortcut_str = ""
    try:
        sc = btn.shortcut().toString()
        if sc:
            shortcut_str = sc
    except Exception:
        pass
    m = re.match(r"^(.*?)\s*\(([^()]{1,14})\)\s*$", raw)
    if m:
        clean_label = m.group(1).strip()
        if not shortcut_str:
            shortcut_str = m.group(2).strip()
    else:
        clean_label = raw
    return clean_label or "Tool", shortcut_str


class PhotoshopToolGroupButton(QToolButton):
    """
    A single tool button inside the Resizable Floating Toolbox that can represent
    either a single Krita tool OR a Photoshop-style group of related Krita tools:
      - Left-click activates the currently displayed tool.
      - Right-click, long-press (240ms), or clicking the bottom-right `◢` corner
        indicator opens a flyout menu of all tools in the group (with shortcut hints).
      - Remembers the last selected sub-tool in `QSettings` across Krita restarts (P5).
    """

    tool_activated = pyqtSignal()

    def __init__(self, orig_buttons: list, group_id: str, group_label: str, controller, parent=None):
        super().__init__(parent)
        self.orig_buttons = [b for b in orig_buttons if is_alive(b)]
        self.group_id = group_id
        self.group_label = group_label
        self.controller = controller
        self.current_orig = self.orig_buttons[0] if self.orig_buttons else None

        self.setCheckable(True)
        self.setFixedSize(28, 28)
        self.setIconSize(QSize(18, 18))
        self.setCursor(Qt.PointingHandCursor)

        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(240)
        self._hold_timer.timeout.connect(self._on_long_press)
        self._menu_opened_on_press = False

        # Restore persisted active sub-tool for multi-tool groups (P5)
        if len(self.orig_buttons) > 1 and self.group_id:
            saved_key = self.controller.config.get_saved_subtool(self.group_id)
            if saved_key:
                for b in self.orig_buttons:
                    if is_alive(b) and self._btn_key(b) == saved_key:
                        self.current_orig = b
                        break

        for b in self.orig_buttons:
            if is_alive(b):
                if b.isChecked():
                    self.current_orig = b
                # Signal hygiene (P5): disconnect previous slot if any before reconnecting
                prev_slot = getattr(b, "_kmui_toggled_slot", None)
                if prev_slot is not None:
                    try:
                        b.toggled.disconnect(prev_slot)
                    except (TypeError, RuntimeError, Exception):
                        pass
                slot = lambda checked, btn=b: self._on_orig_toggled(btn, checked)
                b._kmui_toggled_slot = slot
                b.toggled.connect(slot)

        self.sync_from_orig()

    @staticmethod
    def _btn_key(btn: QToolButton) -> str:
        if not is_alive(btn):
            return ""
        return (btn.objectName() or btn.toolTip() or btn.text() or "").strip()

    def _on_orig_toggled(self, btn: QToolButton, checked: bool):
        if checked and is_alive(btn):
            self.current_orig = btn
            if len(self.orig_buttons) > 1 and self.group_id:
                self.controller.config.set_saved_subtool(self.group_id, self._btn_key(btn))
        self.sync_from_orig()

    def sync_from_orig(self):
        if not is_alive(self):
            return
        alive_list = [b for b in self.orig_buttons if is_alive(b)]
        if not alive_list:
            return
        if not is_alive(self.current_orig):
            self.current_orig = alive_list[0]

        for b in alive_list:
            if b.isChecked():
                self.current_orig = b
                break

        self.setIcon(self.current_orig.icon())
        any_checked = any(b.isChecked() for b in alive_list)
        if self.isChecked() != any_checked:
            self.blockSignals(True)
            self.setChecked(any_checked)
            self.blockSignals(False)

        base_tip = (self.current_orig.toolTip() or self.current_orig.text() or "Tool").strip()
        if len(alive_list) > 1:
            self.setToolTip(
                f"{base_tip}\n[{self.group_label}: {len(alive_list)} tools — Right-click or hold for flyout]"
            )
        else:
            self.setToolTip(base_tip)
        self.update()

    def activate_tool(self, target_btn: QToolButton):
        if not is_alive(target_btn):
            return
        self.current_orig = target_btn
        if len(self.orig_buttons) > 1 and self.group_id:
            self.controller.config.set_saved_subtool(self.group_id, self._btn_key(target_btn))
        try:
            if is_alive(target_btn.parentWidget()):
                target_btn.parentWidget().setEnabled(True)
            target_btn.setEnabled(True)
            target_btn.click()
            if not target_btn.isChecked() and target_btn.defaultAction():
                target_btn.defaultAction().trigger()
        except (RuntimeError, Exception):
            pass
        self.sync_from_orig()
        self.tool_activated.emit()

    def show_flyout_menu(self):
        alive_list = [b for b in self.orig_buttons if is_alive(b)]
        if len(alive_list) <= 1:
            return
        menu = QMenu(self)
        p = self.controller.config.extract_krita_palette(self.controller._base_palette)
        r = int(self.controller.config.get("border_radius"))
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {p['bg_window']};
                color: {p['text_primary']};
                border: 1px solid {p['border_subtle']};
                border-radius: {r}px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 5px 18px 5px 8px;
                border-radius: 3px;
                font-size: 11px;
            }}
            QMenu::item:selected {{
                background-color: {p['accent']};
                color: {p['accent_text']};
            }}
            """
        )

        for b in alive_list:
            clean_label, shortcut_str = _extract_tool_label_and_shortcut(b)
            item_text = f"{clean_label}\t{shortcut_str}" if shortcut_str else clean_label
            act = QAction(b.icon(), item_text, menu)
            act.setCheckable(True)
            act.setChecked(b.isChecked() or (b is self.current_orig and self.isChecked()))
            act.triggered.connect(lambda _chk=False, btn=b: self.activate_tool(btn))
            menu.addAction(act)

        popup_pos = self.mapToGlobal(QPoint(self.width() + 2, 0))
        menu.exec_(popup_pos)

    def _on_long_press(self):
        if len(self.orig_buttons) > 1:
            self._menu_opened_on_press = True
            self.show_flyout_menu()

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self._hold_timer.stop()
            if len(self.orig_buttons) > 1:
                self.show_flyout_menu()
                event.accept()
                return
        elif event.button() == Qt.LeftButton:
            self._menu_opened_on_press = False
            if len(self.orig_buttons) > 1 and event.pos().x() >= self.width() - 9 and event.pos().y() >= self.height() - 9:
                self._menu_opened_on_press = True
                self.show_flyout_menu()
                event.accept()
                return
            if len(self.orig_buttons) > 1:
                self._hold_timer.start()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._hold_timer.stop()
        if event.button() == Qt.LeftButton and not self._menu_opened_on_press:
            if self.rect().contains(event.pos()) and is_alive(self.current_orig):
                self.activate_tool(self.current_orig)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if len(self.orig_buttons) > 1:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            p = self.controller.config.extract_krita_palette(self.controller._base_palette)
            col = QColor(p["accent_text"] if self.isChecked() else p["text_secondary"])
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(col))
            w = self.width()
            h = self.height()
            tri = QPolygonF([
                QPointF(w - 2.5, h - 7.0),
                QPointF(w - 2.5, h - 2.5),
                QPointF(w - 7.0, h - 2.5),
            ])
            painter.drawPolygon(tri)


def apply_magnetic_canvas_snap(qwin: QMainWindow, nx: int, ny: int, w: int, h: int, enabled: bool) -> tuple:
    """
    Applies a 10px magnetic snap to the inner edges of Krita's central `QMdiArea`
    canvas viewport (with an 8px visual breathing inset) when `enabled` is True (P3).
    """
    if not enabled or not is_alive(qwin):
        return nx, ny
    crect = get_canvas_safe_rect(qwin)
    snap_thresh = 10
    inset = 8

    left_target = crect.left() + inset
    right_target = crect.right() - w - inset
    top_target = crect.top() + inset
    bottom_target = crect.bottom() - h - inset

    if abs(nx - left_target) <= snap_thresh:
        nx = left_target
    elif right_target > left_target and abs(nx - right_target) <= snap_thresh:
        nx = right_target

    if abs(ny - top_target) <= snap_thresh:
        ny = top_target
    elif bottom_target > top_target and abs(ny - bottom_target) <= snap_thresh:
        ny = bottom_target

    return nx, ny


class ResizableFloatingToolboxPanel(QFrame):
    """
    A freely resizable, draggable, collapsible, translucent Floating Toolbox panel:
      - Can be resized by dragging any edge or corner into:
        * 1 Column Vertical Bar
        * 2, 3, 4+ Column Vertical Grid
        * 1 Row or 2 Row Horizontal Bar (automatically switches header to the left side!)
      - Supports selective Photoshop-style tool grouping (`group_tools_like_photoshop`)
        and magnetic canvas-border snapping (`magnetic_canvas_snap`).
    """

    tool_button_clicked = pyqtSignal()

    RESIZE_MARGIN = 6
    CELL_STEP = 29     # 28px button + 1px spacing
    HEADER_THICK = 22

    def __init__(self, parent_qwin: QMainWindow, controller):
        super().__init__(parent_qwin)
        self.qwin = parent_qwin
        self.controller = controller
        self.config = controller.config

        self.setObjectName("KritaResizableFloatingToolbox")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMouseTracking(True)

        self.toolbox_dock = None
        self.tool_buttons = []

        self._dragging_move = False
        self._drag_offset = QPoint()
        self._resizing = False
        self._resize_edges = 0  # bitmask: 1=Left, 2=Right, 4=Top, 8=Bottom
        self._resize_start_gpos = QPoint()
        self._resize_start_geom = QRect()

        self.header = QFrame(self)
        self.header.setObjectName("KritaFloatingDrawerHeader")
        self.header.setMouseTracking(True)

        self.grip_lbl = QLabel("⋮⋮", self.header)
        self.grip_lbl.setCursor(Qt.SizeAllCursor)
        self.grip_lbl.setToolTip(
            "Drag to move Toolbox | Drag any edge/corner to resize (1 col vertical, multi-col, or 1 row horizontal) | Right-click for layout & grouping options"
        )

        self.toggle_btn = QToolButton(self.header)
        self.toggle_btn.setObjectName("KritaFloatingToggleBtn")
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.setToolTip("Collapse / Expand Floating Toolbox (Right-click for layout & grouping menu)")
        self.toggle_btn.clicked.connect(self.toggle_collapsed)

        self.tools_canvas = QWidget(self)
        self.tools_canvas.setObjectName("KritaFloatingToolboxCanvas")
        self.tools_canvas.setMouseTracking(True)

    def bind_toolbox_dock(self, toolbox_dock: QDockWidget):
        self.toolbox_dock = toolbox_dock
        self.rebuild_tool_buttons()

    def _discover_krita_tool_buttons(self) -> list:
        if not is_alive(self.toolbox_dock):
            return []
        raw_btns = [
            b for b in self.toolbox_dock.findChildren(QToolButton)
            if is_alive(b) and b.isCheckable() and not b.icon().isNull()
        ]
        def _sort_key(b):
            try:
                p = b.mapTo(self.toolbox_dock, QPoint(0, 0))
                return (p.y() // 18, p.x())
            except Exception:
                return (0, 0)

        raw_btns.sort(key=_sort_key)
        return raw_btns

    def rebuild_tool_buttons(self):
        for btn in self.tool_buttons:
            if is_alive(btn):
                btn.hide()
                btn.deleteLater()
        self.tool_buttons.clear()

        orig_btns = self._discover_krita_tool_buttons()
        if not orig_btns:
            return

        grouped_mode = bool(self.config.get("group_tools_like_photoshop"))

        if not grouped_mode:
            for ob in orig_btns:
                gb = PhotoshopToolGroupButton([ob], "", "Tool", self.controller, self.tools_canvas)
                gb.tool_activated.connect(self.tool_button_clicked.emit)
                gb.show()
                self.tool_buttons.append(gb)
        else:
            groups_map = {}
            group_order = []
            group_labels = {gid: glabel for gid, glabel, _kw in PHOTOSHOP_TOOL_GROUP_SPECS}

            for ob in orig_btns:
                gid = classify_krita_tool_button(ob)
                if gid not in groups_map:
                    groups_map[gid] = []
                    group_order.append(gid)
                groups_map[gid].append(ob)

            for gid in group_order:
                g_btns = groups_map[gid]
                g_label = group_labels.get(gid, "Tool Group")
                persist_id = gid if not gid.startswith("single_") else ""
                gb = PhotoshopToolGroupButton(g_btns, persist_id, g_label, self.controller, self.tools_canvas)
                gb.tool_activated.connect(self.tool_button_clicked.emit)
                gb.show()
                self.tool_buttons.append(gb)

        self.apply_style()
        self.sync_all_buttons()
        self.reflow_to_saved_state()

    def sync_all_buttons(self):
        if is_alive(self.toolbox_dock) and not self.toolbox_dock.isEnabled():
            self.toolbox_dock.setEnabled(True)
        for gb in self.tool_buttons:
            if is_alive(gb):
                gb.sync_from_orig()

    def toggle_collapsed(self):
        collapsed = not bool(self.config.get("toolbox_collapsed"))
        self.config.set("toolbox_collapsed", collapsed)
        self.config.save()
        self.reflow_to_saved_state()

    def set_preset_layout(self, cols: int, rows: int, horizontal: bool):
        self.config.set("toolbox_collapsed", False)
        self.config.set("toolbox_cols", int(cols))
        self.config.set("toolbox_rows", int(rows))
        self.config.set("toolbox_horizontal", bool(horizontal))
        self.config.save()
        self.reflow_to_saved_state()

    def toggle_photoshop_grouping(self):
        new_val = not bool(self.config.get("group_tools_like_photoshop"))
        self.config.set("group_tools_like_photoshop", new_val)
        self.config.save()
        self.rebuild_tool_buttons()

    def reflow_to_saved_state(self):
        if not is_alive(self) or not is_alive(self.qwin):
            return
        collapsed = bool(self.config.get("toolbox_collapsed"))
        horiz = bool(self.config.get("toolbox_horizontal"))
        rx = int(self.config.get("toolbox_rel_x"))
        ry = int(self.config.get("toolbox_rel_y"))

        win_w = self.qwin.width() if self.qwin.width() > 240 else 1280
        win_h = self.qwin.height() if self.qwin.height() > 240 else 800
        rx = max(4, min(rx, win_w - 64))
        ry = max(28, min(ry, win_h - 34))

        if collapsed:
            self.tools_canvas.hide()
            self.toggle_btn.setText("Tools ▸")
            self.header.setGeometry(2, 2, 74, 24)
            self.grip_lbl.setGeometry(4, 2, 16, 20)
            self.toggle_btn.setGeometry(20, 2, 52, 20)
            self.resize(78, 28)
            self.move(rx, ry)
            self.raise_()
            return

        self.tools_canvas.show()
        n = max(1, len(self.tool_buttons))

        if horiz:
            rows = max(1, min(n, int(self.config.get("toolbox_rows")) or 1))
            cols = max(1, math.ceil(n / rows))
        else:
            cols = max(1, min(n, int(self.config.get("toolbox_cols")) or 2))
            rows = max(1, math.ceil(n / cols))
            max_avail_h = max(260, win_h - 36)
            while cols < n and (rows * self.CELL_STEP + self.HEADER_THICK + 10) > max_avail_h and cols >= 2:
                cols += 1
                rows = max(1, math.ceil(n / cols))

        self._layout_grid(cols, rows, horiz, rx, ry, snap_container=True)

    def _layout_grid(self, cols: int, rows: int, horiz: bool, rx: int, ry: int, snap_container: bool = True):
        step = self.CELL_STEP

        if horiz:
            hdr_w = 26
            grid_w = cols * step + 4
            grid_h = rows * step + 4
            total_w = hdr_w + grid_w + 8
            total_h = max(34, grid_h + 6)

            self.toggle_btn.setText("▾")
            self.header.setGeometry(3, 3, hdr_w, total_h - 6)
            self.grip_lbl.setGeometry(4, 2, 18, 12)
            self.toggle_btn.setGeometry(2, max(14, (total_h - 22) // 2), 22, 16)
            self.tools_canvas.setGeometry(hdr_w + 4, 3, grid_w, grid_h)
        else:
            grid_w = cols * step + 4
            grid_h = rows * step + 4
            total_w = max(36, grid_w + 6)
            total_h = self.HEADER_THICK + grid_h + 8

            self.toggle_btn.setText("▾" if cols == 1 else "Tools ▾")
            self.header.setGeometry(3, 3, total_w - 6, self.HEADER_THICK)
            if cols == 1:
                self.grip_lbl.setGeometry(3, 2, 14, 18)
                self.toggle_btn.setGeometry(16, 2, max(14, total_w - 22), 18)
            else:
                self.grip_lbl.setGeometry(5, 2, 16, 18)
                self.toggle_btn.setGeometry(21, 2, max(36, total_w - 28), 18)
            self.tools_canvas.setGeometry(3, self.HEADER_THICK + 4, grid_w, grid_h)

        for idx, btn in enumerate(self.tool_buttons):
            if not is_alive(btn):
                continue
            if horiz:
                r_idx = idx % rows
                c_idx = idx // rows
            else:
                r_idx = idx // cols
                c_idx = idx % cols
            bx = 2 + c_idx * step
            by = 2 + r_idx * step
            if btn.x() != bx or btn.y() != by:
                btn.move(bx, by)

        if snap_container:
            win_w = self.qwin.width() if self.qwin.width() > 240 else 1280
            win_h = self.qwin.height() if self.qwin.height() > 240 else 800
            if ry + total_h > win_h - 4:
                ry = max(28, win_h - total_h - 4)
            if rx + total_w > win_w - 4:
                rx = max(4, win_w - total_w - 4)
            self.setGeometry(rx, ry, total_w, total_h)
            self.raise_()

    def _reflow_for_live_rect(self, rect: QRect, snap_container: bool):
        n = max(1, len(self.tool_buttons))
        step = self.CELL_STEP
        w = max(36, rect.width())
        h = max(34, rect.height())

        if w > h * 1.25 and h < max(110, n * step // 2):
            horiz = True
            avail_h = max(step, h - 8)
            rows = max(1, min(n, round(avail_h / step)))
            cols = max(1, math.ceil(n / rows))
        else:
            horiz = False
            avail_w = max(step, w - 8)
            cols = max(1, min(n, round(avail_w / step)))
            rows = max(1, math.ceil(n / cols))

        self.config.set("toolbox_horizontal", horiz)
        self.config.set("toolbox_cols", cols)
        self.config.set("toolbox_rows", rows if horiz else 0)
        if not horiz:
            self.config.set("floating_toolbox_width", cols * step + 10)

        self._layout_grid(cols, rows, horiz, rect.x(), rect.y(), snap_container=snap_container)

    def apply_style(self):
        if not is_alive(self):
            return
        p = self.config.extract_krita_palette(self.controller._base_palette)
        r = int(self.config.get("border_radius"))

        self.setStyleSheet(
            f"""
            QFrame#KritaResizableFloatingToolbox {{
                background-color: {p['floating_bg_rgba']};
                border: 1px solid {p['floating_border_rgba']};
                border-radius: {r + 2}px;
            }}
            QFrame#KritaFloatingDrawerHeader {{
                background-color: {p['floating_header_rgba']};
                border-radius: {r}px;
            }}
            QFrame#KritaFloatingDrawerHeader QLabel {{
                color: {p['text_muted']};
                font-size: 10px;
                font-weight: bold;
                background: transparent;
            }}
            QToolButton#KritaFloatingToggleBtn {{
                background: transparent;
                color: {p['text_primary']};
                border: none;
                font-size: 11px;
                font-weight: 600;
                padding: 0px 2px;
            }}
            QToolButton#KritaFloatingToggleBtn:hover {{
                background-color: {p['bg_hover']};
                border-radius: 3px;
            }}
            QWidget#KritaFloatingToolboxCanvas {{
                background: transparent;
            }}
            QWidget#KritaFloatingToolboxCanvas QToolButton {{
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: {r}px;
                padding: 2px;
            }}
            QWidget#KritaFloatingToolboxCanvas QToolButton:hover {{
                background-color: {p['bg_hover']};
                border-color: {p['border_subtle']};
            }}
            QWidget#KritaFloatingToolboxCanvas QToolButton:checked {{
                background-color: {p['accent']};
                color: {p['accent_text']};
                border-color: {p['accent']};
            }}
            """
        )
        for gb in self.tool_buttons:
            if is_alive(gb):
                gb.update()
        self.update()

    def _hit_test_resize_edges(self, pos: QPoint) -> int:
        if bool(self.config.get("toolbox_collapsed")):
            return 0
        m = self.RESIZE_MARGIN
        w = self.width()
        h = self.height()
        edges = 0
        if pos.x() <= m:
            edges |= 1  # Left
        elif pos.x() >= w - m:
            edges |= 2  # Right
        if pos.y() <= m:
            edges |= 4  # Top
        elif pos.y() >= h - m:
            edges |= 8  # Bottom
        return edges

    def _update_cursor_for_edges(self, edges: int):
        if edges in (1 | 4, 2 | 8):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edges in (2 | 4, 1 | 8):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edges in (1, 2):
            self.setCursor(Qt.SizeHorCursor)
        elif edges in (4, 8):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        p = self.config.extract_krita_palette(self.controller._base_palette)
        r = int(self.config.get("border_radius"))
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {p['bg_window']};
                color: {p['text_primary']};
                border: 1px solid {p['border_subtle']};
                border-radius: {r}px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 4px 16px 4px 10px;
                border-radius: 3px;
                font-size: 11px;
            }}
            QMenu::item:selected {{
                background-color: {p['accent']};
                color: {p['accent_text']};
            }}
            """
        )

        act_group = menu.addAction("Group Shape & Shape Selection Tools")
        act_group.setCheckable(True)
        act_group.setChecked(bool(self.config.get("group_tools_like_photoshop")))
        act_group.triggered.connect(self.toggle_photoshop_grouping)

        menu.addSeparator()
        menu.addAction("1 Column (Vertical Bar)", lambda: self.set_preset_layout(1, 0, False))
        menu.addAction("2 Columns (Vertical Bar)", lambda: self.set_preset_layout(2, 0, False))
        menu.addAction("3 Columns (Vertical Grid)", lambda: self.set_preset_layout(3, 0, False))
        menu.addAction("1 Row (Horizontal Bar)", lambda: self.set_preset_layout(1, 1, True))
        menu.addAction("2 Rows (Horizontal Bar)", lambda: self.set_preset_layout(1, 2, True))
        menu.addSeparator()
        menu.addAction("Collapse / Expand Toolbox", self.toggle_collapsed)
        menu.exec_(event.globalPos())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            edges = self._hit_test_resize_edges(event.pos())
            if edges != 0:
                self._resizing = True
                self._resize_edges = edges
                self._resize_start_gpos = event.globalPos()
                self._resize_start_geom = QRect(self.geometry())
                self.raise_()
                event.accept()
                return

            if self.header.geometry().contains(event.pos()):
                self._dragging_move = True
                self._drag_offset = event.globalPos() - self.pos()
                self.raise_()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resizing and (event.buttons() & Qt.LeftButton):
            delta = event.globalPos() - self._resize_start_gpos
            g = QRect(self._resize_start_geom)
            if self._resize_edges & 1:  # Left
                new_left = min(g.right() - 36, max(4, g.left() + delta.x()))
                g.setLeft(new_left)
            if self._resize_edges & 2:  # Right
                g.setWidth(max(36, g.width() + delta.x()))
            if self._resize_edges & 4:  # Top
                new_top = min(g.bottom() - 34, max(28, g.top() + delta.y()))
                g.setTop(new_top)
            if self._resize_edges & 8:  # Bottom
                g.setHeight(max(34, g.height() + delta.y()))

            self.setGeometry(g)
            self._reflow_for_live_rect(g, snap_container=False)
            self.raise_()
            event.accept()
            return

        if self._dragging_move and (event.buttons() & Qt.LeftButton) and is_alive(self.qwin):
            new_pos = event.globalPos() - self._drag_offset
            max_x = max(20, self.qwin.width() - self.width() - 4)
            max_y = max(28, self.qwin.height() - self.height() - 4)
            nx = max(4, min(new_pos.x(), max_x))
            ny = max(28, min(new_pos.y(), max_y))
            nx, ny = apply_magnetic_canvas_snap(
                self.qwin,
                nx,
                ny,
                self.width(),
                self.height(),
                bool(self.config.get("magnetic_canvas_snap")),
            )
            self.move(nx, ny)
            self.raise_()
            self.config.set("toolbox_rel_x", int(nx))
            self.config.set("toolbox_rel_y", int(ny))
            event.accept()
            return

        edges = self._hit_test_resize_edges(event.pos())
        self._update_cursor_for_edges(edges)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._resizing:
                self._resizing = False
                self._resize_edges = 0
                self.unsetCursor()
                self._reflow_for_live_rect(self.geometry(), snap_container=True)
                self.config.set("toolbox_rel_x", int(self.x()))
                self.config.set("toolbox_rel_y", int(self.y()))
                self.config.save()
                event.accept()
                return
            if self._dragging_move:
                self._dragging_move = False
                self.config.save()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event):
        self.sync_all_buttons()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self._resizing:
            self.unsetCursor()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not bool(self.config.get("toolbox_collapsed")):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            p = self.config.extract_krita_palette(self.controller._base_palette)
            pen = QPen(QColor(p["text_muted"]), 1.2)
            painter.setPen(pen)
            w = self.width()
            h = self.height()
            painter.drawLine(w - 8, h - 3, w - 3, h - 8)
            painter.drawLine(w - 5, h - 3, w - 3, h - 5)


class FloatingDrawerPanel(QFrame):
    """
    Draggable, collapsible, auto-fitting translucent floating panel used for
    Krita's Tool Options (`sharedtooldocker`), with magnetic canvas snapping.
    """

    collapse_toggled = pyqtSignal(bool)

    def __init__(
        self,
        parent_qwin: QMainWindow,
        title: str,
        rel_x_key: str,
        rel_y_key: str,
        collapsed_key: str,
        controller,
    ):
        super().__init__(parent_qwin)
        self.qwin = parent_qwin
        self.panel_title = title
        self.rel_x_key = rel_x_key
        self.rel_y_key = rel_y_key
        self.collapsed_key = collapsed_key
        self.controller = controller
        self.config = controller.config

        self.setObjectName(f"KritaFloatingPanel_{title.replace(' ', '')}")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self._dragging = False
        self._drag_offset = QPoint()
        self._fitting = False
        self._watched_widgets = []
        self.hosted_widget = None

        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(40)
        self._refit_timer.timeout.connect(self.update_panel_geometry)

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(3, 3, 3, 3)
        self.root_layout.setSpacing(2)

        self.header = QFrame(self)
        self.header.setObjectName("KritaFloatingDrawerHeader")
        self.header.setFixedHeight(22)
        h_layout = QHBoxLayout(self.header)
        h_layout.setContentsMargins(5, 1, 4, 1)
        h_layout.setSpacing(3)

        self.grip_lbl = QLabel("⋮⋮", self.header)
        self.grip_lbl.setCursor(Qt.SizeAllCursor)
        self.grip_lbl.setToolTip(f"Drag to reposition floating {title}")
        h_layout.addWidget(self.grip_lbl)

        self.toggle_btn = QToolButton(self.header)
        self.toggle_btn.setObjectName("KritaFloatingToggleBtn")
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.setToolTip(f"Collapse / Expand floating {title}")
        self.toggle_btn.clicked.connect(self.toggle_collapsed)
        h_layout.addWidget(self.toggle_btn)

        h_layout.addStretch(1)
        self.root_layout.addWidget(self.header)

        self.body_container = QFrame(self)
        self.body_container.setObjectName("KritaFloatingDrawerBody")
        self.body_layout = QVBoxLayout(self.body_container)
        self.body_layout.setContentsMargins(1, 1, 1, 1)
        self.body_layout.setSpacing(0)
        self.root_layout.addWidget(self.body_container, 1)

    def stop_timers_and_filters(self):
        self._refit_timer.stop()
        for w in self._watched_widgets:
            if is_alive(w):
                try:
                    w.removeEventFilter(self)
                except (RuntimeError, Exception):
                    pass
        self._watched_widgets.clear()

    def host_widget(self, widget: QWidget):
        if not is_alive(widget):
            return
        self.hosted_widget = widget
        try:
            if widget.parentWidget() is not self.body_container:
                widget.setParent(self.body_container)
                self.body_layout.addWidget(widget)
            widget.setMinimumSize(0, 0)
            widget.setMaximumSize(16777215, 16777215)
            if isinstance(widget, QScrollArea):
                widget.setWidgetResizable(True)
                widget.setFrameShape(QFrame.NoFrame)
            if isinstance(widget, QAbstractScrollArea):
                widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                widget.setFrameShape(QFrame.NoFrame)
            self._install_watchers(widget)
            widget.show()
            self._ensure_interactive()
            self.update_panel_geometry()
        except (RuntimeError, Exception):
            pass

    def _install_watchers(self, widget: QWidget):
        if not is_alive(widget):
            return
        if widget not in self._watched_widgets:
            widget.installEventFilter(self)
            self._watched_widgets.append(widget)
        if isinstance(widget, QScrollArea) and is_alive(widget.widget()):
            inner = widget.widget()
            if inner not in self._watched_widgets:
                inner.installEventFilter(self)
                self._watched_widgets.append(inner)

    def release_widget(self, target_dock: QDockWidget):
        self.stop_timers_and_filters()
        if is_alive(self.hosted_widget) and is_alive(target_dock):
            try:
                if isinstance(self.hosted_widget, QAbstractScrollArea):
                    self.hosted_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                    self.hosted_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                self.body_layout.removeWidget(self.hosted_widget)
                QDockWidget.setWidget(target_dock, self.hosted_widget)
                self.hosted_widget.setMinimumSize(0, 0)
                self.hosted_widget.setMaximumSize(16777215, 16777215)
                self.hosted_widget.setEnabled(True)
                self.hosted_widget.show()
            except (RuntimeError, Exception):
                pass
        self.hosted_widget = None

    def _ensure_interactive(self):
        if not is_alive(self.hosted_widget):
            return
        try:
            if not self.hosted_widget.isEnabled():
                self.hosted_widget.setEnabled(True)
            if isinstance(self.hosted_widget, QAbstractScrollArea):
                vp = self.hosted_widget.viewport()
                if is_alive(vp):
                    vp.setAutoFillBackground(False)
                    if not vp.isEnabled():
                        vp.setEnabled(True)
            for child in self.hosted_widget.findChildren(QWidget):
                if is_alive(child) and not child.isEnabled():
                    child.setEnabled(True)
        except (RuntimeError, Exception):
            pass

    def enterEvent(self, event):
        self._ensure_interactive()
        super().enterEvent(event)

    def eventFilter(self, obj, event):
        if self._fitting:
            return False
        try:
            if not is_alive(obj):
                return False
            if event.type() in (QEvent.ChildAdded, QEvent.ChildRemoved):
                self._refit_timer.start()
        except (RuntimeError, Exception):
            return False
        return False

    def toggle_collapsed(self):
        collapsed = not bool(self.config.get(self.collapsed_key))
        self.config.set(self.collapsed_key, collapsed)
        self.config.save()
        self.update_panel_geometry()
        self.collapse_toggled.emit(collapsed)

    def apply_style(self):
        if not is_alive(self):
            return
        try:
            p = self.config.extract_krita_palette(self.controller._base_palette)
            r = int(self.config.get("border_radius"))
            obj_name = self.objectName()

            self.setStyleSheet(
                f"""
                QFrame#{obj_name} {{
                    background-color: {p['floating_bg_rgba']};
                    border: 1px solid {p['floating_border_rgba']};
                    border-radius: {r + 2}px;
                }}
                QFrame#KritaFloatingDrawerHeader {{
                    background-color: {p['floating_header_rgba']};
                    border-radius: {r}px;
                }}
                QFrame#KritaFloatingDrawerHeader QLabel {{
                    color: {p['text_muted']};
                    font-size: 10px;
                    font-weight: bold;
                    background: transparent;
                }}
                QToolButton#KritaFloatingToggleBtn {{
                    background: transparent;
                    color: {p['text_primary']};
                    border: none;
                    font-size: 11px;
                    font-weight: 600;
                    padding: 1px 4px;
                }}
                QToolButton#KritaFloatingToggleBtn:hover {{
                    background-color: {p['bg_hover']};
                    border-radius: 3px;
                }}
                QFrame#KritaFloatingDrawerBody {{
                    background: transparent;
                    border: none;
                }}
                QFrame#KritaFloatingDrawerBody QAbstractScrollArea,
                QFrame#KritaFloatingDrawerBody QScrollArea,
                QFrame#KritaFloatingDrawerBody QWidget {{
                    background: transparent;
                }}
                QFrame#KritaFloatingDrawerBody QLineEdit,
                QFrame#KritaFloatingDrawerBody QAbstractSpinBox,
                QFrame#KritaFloatingDrawerBody QComboBox {{
                    background-color: {p['bg_base']};
                    color: {p['text_primary']};
                    border: 1px solid {p['border_subtle']};
                }}
                """
            )
            self.update_panel_geometry()
        except (RuntimeError, Exception):
            pass

    def _compute_tooloptions_auto_size(self, avail_h: int) -> tuple:
        min_w = max(220, int(self.config.get("floating_tooloptions_width")))
        if not is_alive(self.hosted_widget):
            return min_w, 240

        content_w = None
        if isinstance(self.hosted_widget, QScrollArea):
            content_w = self.hosted_widget.widget()

        if not is_alive(content_w):
            sh = self.hosted_widget.sizeHint()
            return max(min_w, sh.width() + 16), max(90, min(avail_h, sh.height() + 36))

        try:
            cw_sh = content_w.sizeHint()
            cw_msh = content_w.minimumSizeHint()
            req_w = max(min_w - 12, cw_sh.width(), cw_msh.width())

            lay = content_w.layout()
            if lay is not None:
                req_w = max(req_w, lay.sizeHint().width(), lay.minimumSize().width())

            for child in content_w.findChildren(QWidget):
                if is_alive(child) and child.parentWidget() is content_w and not child.isHidden():
                    req_w = max(req_w, child.sizeHint().width() + 12, child.minimumSizeHint().width() + 12)

            win_w = self.qwin.width() if is_alive(self.qwin) else 1280
            max_allowed_w = max(320, min(440, win_w // 3))
            inner_w = max(min_w - 10, min(req_w + 8, max_allowed_w))

            req_h = max(cw_sh.height(), cw_msh.height())
            if content_w.hasHeightForWidth():
                req_h = max(req_h, content_w.heightForWidth(inner_w))
            if lay is not None:
                req_h = max(req_h, lay.sizeHint().height(), lay.minimumSize().height())
                if lay.hasHeightForWidth():
                    req_h = max(req_h, lay.totalHeightForWidth(inner_w))

            max_child_bottom = 0
            sum_child_h = 0
            visible_children = 0
            for child in content_w.findChildren(QWidget):
                if is_alive(child) and child.parentWidget() is content_w and not child.isHidden():
                    visible_children += 1
                    b = child.geometry().bottom()
                    if b > max_child_bottom:
                        max_child_bottom = b
                    ch_h = max(child.sizeHint().height(), child.minimumSizeHint().height())
                    if child.hasHeightForWidth():
                        ch_h = max(ch_h, child.heightForWidth(inner_w - 8))
                    sum_child_h += max(0, ch_h)
            if visible_children > 0:
                req_h = max(req_h, max_child_bottom + 8, sum_child_h + 12)

            if req_h <= 16:
                req_h = 56

            panel_w = inner_w + 14
            panel_h = max(78, min(avail_h, req_h + 38))
            return panel_w, panel_h
        except (RuntimeError, Exception):
            return min_w, 260

    def update_panel_geometry(self):
        if self._fitting or not is_alive(self) or not is_alive(self.qwin):
            return
        self._fitting = True
        try:
            collapsed = bool(self.config.get(self.collapsed_key))
            arrow = "▸" if collapsed else "▾"
            new_title_text = f"{self.panel_title} {arrow}"
            if self.toggle_btn.text() != new_title_text:
                self.toggle_btn.setText(new_title_text)

            if self.body_container.isVisible() != (not collapsed):
                self.body_container.setVisible(not collapsed)

            rx = int(self.config.get(self.rel_x_key))
            ry = int(self.config.get(self.rel_y_key))

            win_w = self.qwin.width() if self.qwin.width() > 240 else 1280
            win_h = self.qwin.height() if self.qwin.height() > 240 else 800

            rx = max(4, min(rx, win_w - 72))
            ry = max(28, min(ry, win_h - 36))

            if collapsed:
                self.header.adjustSize()
                pill_w = max(74, self.header.sizeHint().width() + 14)
                if self.width() != pill_w or self.height() != 28:
                    self.setFixedSize(pill_w, 28)
                if self.x() != rx or self.y() != ry:
                    self.move(rx, ry)
                self.raise_()
                return

            self._ensure_interactive()
            max_win_avail_h = max(280, win_h - 38)
            panel_w, panel_h = self._compute_tooloptions_auto_size(max_win_avail_h)

            if self.width() != panel_w or self.height() != panel_h:
                self.setFixedSize(panel_w, panel_h)

            if ry + self.height() > win_h - 6:
                ry = max(30, win_h - self.height() - 6)
            if rx + self.width() > win_w - 6:
                rx = max(4, win_w - self.width() - 6)

            if self.x() != rx or self.y() != ry:
                self.move(rx, ry)
            self.raise_()
        except (RuntimeError, Exception):
            pass
        finally:
            self._fitting = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.pos().y() <= 26:
            self._dragging = True
            self._drag_offset = event.globalPos() - self.pos()
            self.raise_()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.LeftButton) and is_alive(self.qwin):
            new_pos = event.globalPos() - self._drag_offset
            max_x = max(20, self.qwin.width() - self.width() - 4)
            max_y = max(28, self.qwin.height() - self.height() - 4)
            nx = max(4, min(new_pos.x(), max_x))
            ny = max(28, min(new_pos.y(), max_y))
            nx, ny = apply_magnetic_canvas_snap(
                self.qwin,
                nx,
                ny,
                self.width(),
                self.height(),
                bool(self.config.get("magnetic_canvas_snap")),
            )
            self.move(nx, ny)
            self.raise_()
            self.config.set(self.rel_x_key, int(nx))
            self.config.set(self.rel_y_key, int(ny))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.config.save()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SeparateFloatingPanelsManager(QObject):
    """
    Manages the Resizable Floating Toolbox Panel (with optional Photoshop-style
    tool grouping) and the Auto-Fitting Floating Tool Options Panel, including
    Canvas-Only Mode (`Tab` key) synchronization (P2).
    """

    def __init__(self, controller, qwin: QMainWindow):
        super().__init__(qwin)
        self.controller = controller
        self.config = controller.config
        self.qwin = qwin

        self.toolbox_dock = None
        self.toolopts_dock = None
        self.saved_inner_to = None
        self.toolbox_panel = None
        self.toolopts_panel = None
        self._last_grouping_state = None
        self._active = False
        self._in_canvas_only = False
        self._canvas_only_action_hooked = False

    def _hook_canvas_only_action(self):
        if self._canvas_only_action_hooked:
            return
        act = None
        if HAS_KRITA:
            try:
                app = Krita.instance()
                if app:
                    act = app.action("view_show_canvas_only")
            except Exception:
                act = None
        if act is None and is_alive(self.qwin):
            act = self.qwin.findChild(QAction, "view_show_canvas_only")
        if is_alive(act):
            try:
                act.toggled.connect(self._on_canvas_only_toggled)
                act.triggered.connect(self._on_canvas_only_triggered)
                self._canvas_only_action_hooked = True
                if act.isCheckable():
                    self._in_canvas_only = bool(act.isChecked())
            except Exception:
                pass

    def _on_canvas_only_toggled(self, checked: bool):
        self._in_canvas_only = bool(checked)
        self._apply_canvas_only_visibility()

    def _on_canvas_only_triggered(self, *_args):
        act = None
        if HAS_KRITA:
            try:
                act = Krita.instance().action("view_show_canvas_only")
            except Exception:
                act = None
        if is_alive(act) and act.isCheckable():
            self._in_canvas_only = bool(act.isChecked())
        else:
            self._in_canvas_only = not self._in_canvas_only
        self._apply_canvas_only_visibility()

    def _apply_canvas_only_visibility(self):
        if not self._active:
            return
        should_hide = self._in_canvas_only and bool(self.config.get("hide_floating_in_canvas_only"))
        for panel in (self.toolbox_panel, self.toolopts_panel):
            if is_alive(panel):
                if should_hide:
                    panel.hide()
                else:
                    panel.show()
                    panel.raise_()

    def _locate_docks(self):
        if not is_alive(self.qwin):
            return None, None
        toolbox = self.qwin.findChild(QDockWidget, "ToolBox")
        toolopts = self.qwin.findChild(QDockWidget, "sharedtooldocker")
        if toolopts is None:
            for d in self.qwin.findChildren(QDockWidget):
                if not is_alive(d):
                    continue
                obj = (d.objectName() or "").lower()
                title = (d.windowTitle() or "").lower()
                if "tooloption" in obj or "sharedtooldocker" in obj or "tool option" in title:
                    toolopts = d
                    break
        return toolbox, toolopts

    def _park_dock_offscreen(self, dock: QDockWidget):
        if not is_alive(dock) or not is_alive(self.qwin):
            return
        try:
            if dock.isFloating():
                dock.setFloating(False)
            if self.qwin.dockWidgetArea(dock) != Qt.NoDockWidgetArea:
                self.qwin.removeDockWidget(dock)
            if dock.parentWidget() is not self.qwin:
                dock.setParent(self.qwin)
            tb_bar = get_dock_titlebar(dock)
            if is_alive(tb_bar) and tb_bar.isVisible():
                tb_bar.hide()
            if dock.x() != -50 or dock.y() != -50 or dock.width() != 2 or dock.height() != 4:
                dock.setMinimumSize(0, 0)
                dock.setMaximumSize(2, 4)
                dock.setGeometry(-50, -50, 2, 4)
            if not dock.isEnabled():
                dock.setEnabled(True)
            if not dock.isVisible():
                dock.show()
        except (RuntimeError, Exception):
            pass

    def enable(self):
        if not is_alive(self.qwin):
            return
        self._hook_canvas_only_action()
        toolbox, toolopts = self._locate_docks()

        if is_alive(toolbox):
            self.toolbox_dock = toolbox
            self._park_dock_offscreen(toolbox)
            cur_group_flag = bool(self.config.get("group_tools_like_photoshop"))

            if not is_alive(self.toolbox_panel):
                self.toolbox_panel = ResizableFloatingToolboxPanel(self.qwin, self.controller)
                self.toolbox_panel.tool_button_clicked.connect(self._on_tool_switched)
                self.toolbox_panel.bind_toolbox_dock(toolbox)
                self._last_grouping_state = cur_group_flag
            else:
                if self._last_grouping_state != cur_group_flag or not self.toolbox_panel.tool_buttons:
                    self._last_grouping_state = cur_group_flag
                    self.toolbox_panel.bind_toolbox_dock(toolbox)
                else:
                    self.toolbox_panel.apply_style()
                    self.toolbox_panel.reflow_to_saved_state()

            self.toolbox_panel.show()
            self.toolbox_panel.raise_()

        if is_alive(toolopts):
            self.toolopts_dock = toolopts
            cur_to_widget = get_dock_widget(toolopts)
            if is_alive(cur_to_widget):
                self.saved_inner_to = cur_to_widget

            if not is_alive(self.toolopts_panel):
                self.toolopts_panel = FloatingDrawerPanel(
                    self.qwin,
                    "Options",
                    "tooloptions_rel_x",
                    "tooloptions_rel_y",
                    "tooloptions_collapsed",
                    self.controller,
                )

            if is_alive(self.saved_inner_to):
                self.toolopts_panel.host_widget(self.saved_inner_to)

            self._park_dock_offscreen(toolopts)
            self.toolopts_panel.show()
            self.toolopts_panel.apply_style()
            self.toolopts_panel.raise_()

        self._active = True
        self._apply_canvas_only_visibility()

    def _on_tool_switched(self):
        if is_alive(self.toolbox_panel):
            self.toolbox_panel.sync_all_buttons()
        if is_alive(self.toolopts_panel):
            QTimer.singleShot(30, self.toolopts_panel.update_panel_geometry)
            QTimer.singleShot(120, self.toolopts_panel.update_panel_geometry)

    def ensure_persistent(self):
        if not self._active:
            return
        if not self.config.get("enabled") or not self.config.get("floating_panels_enabled"):
            return
        if not is_alive(self.qwin) or not self.qwin.isVisible():
            return

        self._hook_canvas_only_action()
        should_hide = self._in_canvas_only and bool(self.config.get("hide_floating_in_canvas_only"))

        try:
            if is_alive(self.toolbox_dock):
                self._park_dock_offscreen(self.toolbox_dock)

            if is_alive(self.toolopts_dock):
                new_to = get_dock_widget(self.toolopts_dock)
                if is_alive(new_to):
                    self.saved_inner_to = new_to
                self._park_dock_offscreen(self.toolopts_dock)

            if should_hide:
                if is_alive(self.toolbox_panel) and self.toolbox_panel.isVisible():
                    self.toolbox_panel.hide()
                if is_alive(self.toolopts_panel) and self.toolopts_panel.isVisible():
                    self.toolopts_panel.hide()
                return

            if is_alive(self.toolbox_panel):
                if not self.toolbox_panel.isVisible():
                    self.toolbox_panel.show()
                self.toolbox_panel.raise_()

            if is_alive(self.toolopts_panel):
                if (
                    is_alive(self.saved_inner_to)
                    and self.saved_inner_to.parentWidget() is not self.toolopts_panel.body_container
                ):
                    self.toolopts_panel.host_widget(self.saved_inner_to)
                if not self.toolopts_panel.isVisible():
                    self.toolopts_panel.show()
                self.toolopts_panel.raise_()
        except (RuntimeError, Exception):
            pass

    def disable(self, for_shutdown: bool = False):
        if not self._active:
            return

        if is_alive(self.toolbox_panel):
            self.toolbox_panel.hide()

        if is_alive(self.toolopts_panel):
            self.toolopts_panel.release_widget(self.toolopts_dock)
            self.toolopts_panel.hide()

        if not for_shutdown and is_alive(self.qwin):
            if is_alive(self.toolbox_dock):
                try:
                    self.toolbox_dock.setMinimumSize(48, 120)
                    self.toolbox_dock.setMaximumSize(16777215, 16777215)
                    self.qwin.addDockWidget(Qt.LeftDockWidgetArea, self.toolbox_dock)
                    tb_bar = get_dock_titlebar(self.toolbox_dock)
                    if is_alive(tb_bar):
                        tb_bar.setMinimumHeight(18)
                        tb_bar.setMaximumHeight(24)
                        tb_bar.show()
                    self.toolbox_dock.show()
                    self.toolbox_dock.updateGeometry()
                except (RuntimeError, Exception):
                    pass

            if is_alive(self.toolopts_dock):
                try:
                    self.toolopts_dock.setMinimumSize(120, 120)
                    self.toolopts_dock.setMaximumSize(16777215, 16777215)
                    self.qwin.addDockWidget(Qt.RightDockWidgetArea, self.toolopts_dock)
                    to_bar = get_dock_titlebar(self.toolopts_dock)
                    if is_alive(to_bar):
                        to_bar.setMinimumHeight(18)
                        to_bar.setMaximumHeight(24)
                        to_bar.show()
                    self.toolopts_dock.show()
                    self.toolopts_dock.updateGeometry()
                except (RuntimeError, Exception):
                    pass

        self._active = False

    def toggle_toolbox_collapsed(self):
        if is_alive(self.toolbox_panel):
            self.toolbox_panel.toggle_collapsed()

    def toggle_toolopts_collapsed(self):
        if is_alive(self.toolopts_panel):
            self.toolopts_panel.toggle_collapsed()

    def apply_styles_and_geometry(self):
        if not self._active:
            return
        cur_group_flag = bool(self.config.get("group_tools_like_photoshop"))
        if is_alive(self.toolbox_panel):
            if self._last_grouping_state != cur_group_flag:
                self._last_grouping_state = cur_group_flag
                self.toolbox_panel.rebuild_tool_buttons()
            else:
                self.toolbox_panel.apply_style()
                self.toolbox_panel.reflow_to_saved_state()
        if is_alive(self.toolopts_panel):
            self.toolopts_panel.apply_style()
        self._apply_canvas_only_visibility()

    def rebind_canvas_observers(self):
        if not self._active:
            return
        self.ensure_persistent()
        if is_alive(self.toolbox_panel):
            if not self.toolbox_panel.tool_buttons and is_alive(self.toolbox_dock):
                self.toolbox_panel.bind_toolbox_dock(self.toolbox_dock)
            self.toolbox_panel.sync_all_buttons()
            self.toolbox_panel.reflow_to_saved_state()
            if not (self._in_canvas_only and bool(self.config.get("hide_floating_in_canvas_only"))):
                self.toolbox_panel.raise_()
        if is_alive(self.toolopts_panel):
            self.toolopts_panel._ensure_interactive()
            self.toolopts_panel.update_panel_geometry()
            if not (self._in_canvas_only and bool(self.config.get("hide_floating_in_canvas_only"))):
                self.toolopts_panel.raise_()


# ---------------------------------------------------------------------------
# 5. PHOTOSHOP-STYLE UNIFIED MENU & TITLE BAR WITH WINDOWS TOP-EDGE QUICK
#    LAYOUT SNAP BAR, 8-EDGE FRAMELESS WINDOW RESIZE & COLLISION GUARD (v2.7)
# ---------------------------------------------------------------------------

class QuickSnapPreviewOverlay(QWidget):
    """
    Translucent screen-edge / layout-zone snap preview indicator shown when
    dragging the Krita window to the top edge or into the Quick Snap Layout Bar.
    """

    def __init__(self, controller):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.BypassWindowManagerHint,
        )
        self.controller = controller
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def paintEvent(self, event):
        if not is_alive(self):
            return
        p = self.controller.config.extract_krita_palette(self.controller._base_palette)
        accent = QColor(p["accent"])
        fill = QColor(accent.red(), accent.green(), accent.blue(), 48)
        border = QColor(accent.red(), accent.green(), accent.blue(), 215)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(4, 4, -4, -4)
        painter.setPen(QPen(border, 2))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 8, 8)


class TopEdgeQuickSnapBar(QWidget):
    """
    Windows 11-style Quick Layout Snap Bar displayed at the top-center of the
    monitor when dragging the Krita window to the top edge of the screen.
    """

    def __init__(self, controller):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.BypassWindowManagerHint,
        )
        self.controller = controller
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(336, 62)
        self.hovered_zone_index = -1
        self.zones = []
        self._build_zones()

    def _build_zones(self):
        self.zones = [
            (QRect(12, 10, 56, 42), "maximize", (0.0, 0.0, 1.0, 1.0)),
            (QRect(80, 10, 34, 42), "rect", (0.0, 0.0, 0.5, 1.0)),
            (QRect(117, 10, 34, 42), "rect", (0.5, 0.0, 0.5, 1.0)),
            (QRect(163, 10, 42, 42), "rect", (0.0, 0.0, 0.65, 1.0)),
            (QRect(208, 10, 26, 42), "rect", (0.65, 0.0, 0.35, 1.0)),
            (QRect(246, 10, 24, 42), "rect", (0.0, 0.0, 0.333, 1.0)),
            (QRect(273, 10, 24, 42), "rect", (0.333, 0.0, 0.334, 1.0)),
            (QRect(300, 10, 24, 42), "rect", (0.667, 0.0, 0.333, 1.0)),
        ]

    def position_on_screen(self, avail: QRect):
        bx = avail.left() + (avail.width() - self.width()) // 2
        by = avail.top() + 6
        if self.x() != bx or self.y() != by:
            self.move(bx, by)

    def hit_test_global(self, gpos: QPoint, avail: QRect):
        if not self.isVisible() or not self.geometry().contains(gpos):
            return None, None
        local = gpos - self.geometry().topLeft()
        new_hover = -1
        matched_mode = "maximize"
        matched_rect = avail

        for idx, (zrect, mode, (fx, fy, fw, fh)) in enumerate(self.zones):
            if zrect.contains(local):
                new_hover = idx
                matched_mode = mode
                matched_rect = QRect(
                    avail.left() + int(round(avail.width() * fx)),
                    avail.top() + int(round(avail.height() * fy)),
                    int(round(avail.width() * fw)),
                    int(round(avail.height() * fh)),
                )
                break

        if new_hover != self.hovered_zone_index:
            self.hovered_zone_index = new_hover
            self.update()
        return matched_mode, matched_rect

    def clear_hover(self):
        if self.hovered_zone_index != -1:
            self.hovered_zone_index = -1
            self.update()

    def paintEvent(self, event):
        if not is_alive(self):
            return
        p = self.controller.config.extract_krita_palette(self.controller._base_palette)
        bg = QColor(p["bg_window"])
        bg.setAlpha(242)
        border = QColor(p["border_subtle"])
        zone_bg = QColor(p["bg_button"])
        accent = QColor(p["accent"])

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        outer = self.rect().adjusted(2, 2, -2, -2)
        painter.setPen(QPen(border, 1.5))
        painter.setBrush(QBrush(bg))
        painter.drawRoundedRect(outer, 8, 8)

        for idx, (zrect, _mode, _fracs) in enumerate(self.zones):
            is_hov = idx == self.hovered_zone_index
            painter.setPen(QPen(accent if is_hov else border, 1.5 if is_hov else 1.0))
            painter.setBrush(QBrush(accent if is_hov else zone_bg))
            painter.drawRoundedRect(zrect, 3, 3)


class FramelessMainWindowResizeHandler(QObject):
    """
    Restores 8-direction outer window edge & corner resizing (Left, Right, Top,
    Bottom, TopLeft, TopRight, BottomLeft, BottomRight) when `Qt.FramelessWindowHint`
    is enabled on Krita's `QMainWindow` (P1).
    Uses Qt 5.15's native `windowHandle().startSystemResize(edges)` with a smooth
    interactive `setGeometry()` fallback.
    """

    BORDER_PX = 5
    TOP_BORDER_PX = 3
    CORNER_PX = 12
    MIN_WIN_W = 640
    MIN_WIN_H = 420

    def __init__(self, unified_ctrl, qwin: QMainWindow):
        super().__init__(qwin)
        self.unified_ctrl = unified_ctrl
        self.qwin = qwin
        self._installed = False
        self._override_cursor_active = False
        self._manual_resizing = False
        self._resize_edges = Qt.Edges()
        self._start_gpos = QPoint()
        self._start_geom = QRect()

    def enable(self):
        if not self._installed:
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
                self._installed = True

    def disable(self):
        self._clear_override_cursor()
        self._manual_resizing = False
        if self._installed:
            app = QApplication.instance()
            if app is not None:
                try:
                    app.removeEventFilter(self)
                except Exception:
                    pass
            self._installed = False

    def _clear_override_cursor(self):
        if self._override_cursor_active:
            try:
                QApplication.restoreOverrideCursor()
            except Exception:
                pass
            self._override_cursor_active = False

    def _set_edge_cursor(self, edges: Qt.Edges):
        if not edges:
            self._clear_override_cursor()
            return
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            shape = Qt.SizeFDiagCursor
        elif edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            shape = Qt.SizeBDiagCursor
        elif edges in (Qt.LeftEdge, Qt.RightEdge):
            shape = Qt.SizeHorCursor
        else:
            shape = Qt.SizeVerCursor

        if not self._override_cursor_active:
            QApplication.setOverrideCursor(QCursor(shape))
            self._override_cursor_active = True
        else:
            QApplication.changeOverrideCursor(QCursor(shape))

    def hit_test_edges_global(self, gpos: QPoint) -> Qt.Edges:
        if not is_alive(self.qwin) or not self.qwin.isVisible():
            return Qt.Edges()
        if self.qwin.isMaximized() or self.qwin.isFullScreen():
            return Qt.Edges()
        if not (self.qwin.windowFlags() & Qt.FramelessWindowHint):
            return Qt.Edges()

        pos = self.qwin.mapFromGlobal(gpos)
        w = self.qwin.width()
        h = self.qwin.height()
        if pos.x() < -2 or pos.y() < -2 or pos.x() > w + 2 or pos.y() > h + 2:
            return Qt.Edges()

        m = self.BORDER_PX
        tm = self.TOP_BORDER_PX
        c = self.CORNER_PX

        on_left = pos.x() <= m
        on_right = pos.x() >= w - m
        on_top = pos.y() <= tm
        on_bottom = pos.y() >= h - m

        edges = Qt.Edges()
        if on_left or (pos.x() <= c and (on_top or on_bottom)):
            edges |= Qt.LeftEdge
        elif on_right or (pos.x() >= w - c and (on_top or on_bottom)):
            edges |= Qt.RightEdge

        if on_top or (pos.y() <= c and (on_left or on_right)):
            edges |= Qt.TopEdge
        elif on_bottom or (pos.y() >= h - c and (on_left or on_right)):
            edges |= Qt.BottomEdge

        return edges

    def eventFilter(self, obj, event):
        if not self._installed or not is_alive(self.qwin):
            return False
        try:
            etype = event.type()
            if etype not in (
                QEvent.MouseMove,
                QEvent.MouseButtonPress,
                QEvent.MouseButtonRelease,
                QEvent.Leave,
            ):
                return False

            if not isinstance(obj, QWidget) or not is_alive(obj):
                return False
            if obj.window() is not self.qwin:
                return False

            if etype == QEvent.MouseMove:
                if self._manual_resizing:
                    if not (event.buttons() & Qt.LeftButton):
                        self._manual_resizing = False
                        self._clear_override_cursor()
                        return False
                    self._apply_manual_resize_step(event.globalPos())
                    return True

                if event.buttons() != Qt.NoButton:
                    self._clear_override_cursor()
                    return False

                edges = self.hit_test_edges_global(event.globalPos())
                self._set_edge_cursor(edges)
                return False

            elif etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                edges = self.hit_test_edges_global(event.globalPos())
                if edges != Qt.Edges():
                    self.unified_ctrl._is_edge_snapped = False
                    wh = self.qwin.windowHandle()
                    if wh is not None and hasattr(wh, "startSystemResize"):
                        try:
                            if wh.startSystemResize(edges):
                                self._clear_override_cursor()
                                return True
                        except Exception:
                            pass
                    self._manual_resizing = True
                    self._resize_edges = edges
                    self._start_gpos = event.globalPos()
                    self._start_geom = QRect(self.qwin.geometry())
                    return True

            elif etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._manual_resizing:
                    self._manual_resizing = False
                    self._clear_override_cursor()
                    if self.qwin.width() > 300 and self.qwin.height() > 200:
                        self.unified_ctrl._pre_snap_normal_size = self.qwin.size()
                    self.unified_ctrl._reposition_overlays()
                    return True

            elif etype == QEvent.Leave and obj is self.qwin and not self._manual_resizing:
                self._clear_override_cursor()
        except (RuntimeError, Exception):
            return False
        return False

    def _apply_manual_resize_step(self, gpos: QPoint):
        if not is_alive(self.qwin):
            return
        delta = gpos - self._start_gpos
        g = QRect(self._start_geom)
        min_w = self.MIN_WIN_W
        min_h = self.MIN_WIN_H

        if self._resize_edges & Qt.LeftEdge:
            new_l = min(g.right() - min_w, g.left() + delta.x())
            g.setLeft(new_l)
        elif self._resize_edges & Qt.RightEdge:
            g.setWidth(max(min_w, g.width() + delta.x()))

        if self._resize_edges & Qt.TopEdge:
            new_t = min(g.bottom() - min_h, g.top() + delta.y())
            g.setTop(new_t)
        elif self._resize_edges & Qt.BottomEdge:
            g.setHeight(max(min_h, g.height() + delta.y()))

        self.qwin.setGeometry(g)
        self.unified_ctrl._reposition_overlays()


class KritaLeftBrandIcon(QWidget):
    """Draws the Krita application icon on the leftmost side of QMenuBar."""

    def __init__(self, qwin: QMainWindow, parent=None):
        super().__init__(parent)
        self.qwin = qwin
        self.setFixedSize(22, 22)
        self.setToolTip("Krita | Drag to move window, Double-click to Maximize/Restore")

    def paintEvent(self, event):
        if not is_alive(self):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        icon = self.qwin.windowIcon() if is_alive(self.qwin) else QIcon()
        if icon.isNull():
            icon = QApplication.windowIcon()
        if not icon.isNull():
            pix = icon.pixmap(18, 18)
            if not pix.isNull():
                painter.drawPixmap(2, 2, 18, 18, pix)
                return

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor("#3B82F6")))
        painter.drawEllipse(2, 2, 18, 18)
        painter.setPen(QPen(QColor("#FFFFFF"), 1.8))
        painter.drawLine(6, 15, 15, 6)


class UnifiedMenuTitleBarController(QObject):
    """
    Unifies Krita's QMenuBar and the OS Title Bar with:
      - Native OS window dragging (`startSystemMove`) + proportional un-maximize
      - Active top-edge cursor tracking during `startSystemMove` with a
        Windows 11-style `TopEdgeQuickSnapBar` and `QuickSnapPreviewOverlay`
      - 8-direction outer window edge & corner resizing via `FramelessMainWindowResizeHandler` (P1)
      - Responsive narrow-window collision guard for `info_label` vs menu items (P4)
      - Instant double-click Maximize / Restore
    """

    def __init__(self, controller, qwin: QMainWindow):
        super().__init__(qwin)
        self.controller = controller
        self.qwin = qwin
        self.left_icon = None
        self.right_bar = None
        self.info_label = None
        self.snap_preview = None
        self.snap_layout_bar = None
        self.resize_handler = FramelessMainWindowResizeHandler(self, qwin)
        self._full_doc_info_text = "Krita"
        self._compact_doc_info_text = ""
        self._pending_snap_mode = None
        self._pending_snap_geom = None
        self._pre_snap_normal_size = QSize(1280, 820)
        self._is_edge_snapped = False
        self._left_pressed = False
        self._manual_dragging = False
        self._in_system_move = False
        self._press_global_pos = QPoint()
        self._drag_offset = QPoint()
        self._is_active = False

        self._snap_track_timer = QTimer(self)
        self._snap_track_timer.setInterval(25)
        self._snap_track_timer.timeout.connect(self._on_system_move_tick)

    def enable(self):
        if not is_alive(self.qwin):
            return
        menubar = self.qwin.menuBar()
        if not is_alive(menubar):
            return

        menubar.setNativeMenuBar(False)
        menubar.setVisible(True)
        menubar.setCornerWidget(None, Qt.TopLeftCorner)
        menubar.setCornerWidget(None, Qt.TopRightCorner)

        if self.qwin.isVisible() and not (self.qwin.windowFlags() & Qt.FramelessWindowHint):
            was_max = self.qwin.isMaximized()
            was_full = self.qwin.isFullScreen()
            geom = self.qwin.geometry()
            if not was_max and not was_full and geom.width() > 300 and geom.height() > 200:
                self._pre_snap_normal_size = geom.size()

            self.qwin.setWindowFlags(
                self.qwin.windowFlags()
                | Qt.FramelessWindowHint
                | Qt.WindowSystemMenuHint
                | Qt.WindowMinimizeButtonHint
                | Qt.WindowMaximizeButtonHint
                | Qt.WindowCloseButtonHint
            )
            self.qwin.show()
            menubar.setVisible(True)
            if was_full:
                self.qwin.showFullScreen()
            elif was_max:
                self.qwin.showMaximized()
            else:
                self.qwin.setGeometry(geom)

        if not is_alive(self.left_icon):
            self.left_icon = KritaLeftBrandIcon(self.qwin, menubar)
        self.left_icon.show()
        self.left_icon.raise_()

        if not is_alive(self.right_bar):
            self.right_bar = QWidget(menubar)
            self.right_bar.setObjectName("KritaUnifiedRightControls")
            self.right_bar.setAttribute(Qt.WA_StyledBackground, True)
            layout = QHBoxLayout(self.right_bar)
            layout.setContentsMargins(8, 0, 2, 0)
            layout.setSpacing(3)

            self.info_label = QLabel("Krita", self.right_bar)
            self.info_label.setObjectName("KritaUnifiedDocInfoLabel")
            self.info_label.setToolTip(
                "Active Document Info | Drag to top edge for Quick Snap Layouts, Double-click to Maximize/Restore"
            )
            layout.addWidget(self.info_label)

            self.btn_min = QToolButton(self.right_bar)
            self.btn_min.setText("─")
            self.btn_min.setFixedSize(26, 22)
            self.btn_min.setToolTip("Minimize Window")
            self.btn_min.clicked.connect(self._on_minimize_clicked)
            layout.addWidget(self.btn_min)

            self.btn_max = QToolButton(self.right_bar)
            self.btn_max.setText("□")
            self.btn_max.setFixedSize(26, 22)
            self.btn_max.setToolTip("Maximize / Restore Window")
            self.btn_max.clicked.connect(self._toggle_maximize)
            layout.addWidget(self.btn_max)

            self.btn_close = QToolButton(self.right_bar)
            self.btn_close.setObjectName("UnifiedCloseBtn")
            self.btn_close.setText("✕")
            self.btn_close.setFixedSize(28, 22)
            self.btn_close.setToolTip("Close Krita")
            self.btn_close.clicked.connect(self._on_close_clicked)
            layout.addWidget(self.btn_close)

        self.right_bar.show()
        self.right_bar.raise_()
        self.style_controls()
        self.update_document_info()
        self._reposition_overlays()

        menubar.installEventFilter(self)
        self.left_icon.installEventFilter(self)
        self.right_bar.installEventFilter(self)
        self.info_label.installEventFilter(self)
        self.resize_handler.enable()
        self._is_active = True

    def _on_minimize_clicked(self):
        if is_alive(self.qwin):
            self.qwin.showMinimized()

    def _on_close_clicked(self):
        if is_alive(self.qwin):
            self.qwin.close()

    def _hide_snap_preview(self):
        self._pending_snap_mode = None
        self._pending_snap_geom = None
        if is_alive(self.snap_preview) and self.snap_preview.isVisible():
            self.snap_preview.hide()
        if is_alive(self.snap_layout_bar) and self.snap_layout_bar.isVisible():
            self.snap_layout_bar.clear_hover()
            self.snap_layout_bar.hide()

    def _update_snap_preview(self, gpos: QPoint):
        screen = QApplication.screenAt(gpos) or QApplication.primaryScreen()
        if screen is None:
            self._hide_snap_preview()
            return

        avail = screen.availableGeometry()
        top_trigger_h = 16
        side_margin = 12

        if not is_alive(self.snap_layout_bar):
            self.snap_layout_bar = TopEdgeQuickSnapBar(self.controller)
        self.snap_layout_bar.position_on_screen(avail)

        near_top = gpos.y() <= avail.top() + top_trigger_h
        in_bar = self.snap_layout_bar.isVisible() and self.snap_layout_bar.geometry().adjusted(-8, -8, 8, 12).contains(gpos)

        mode = None
        target_geom = None

        if near_top or in_bar:
            if not self.snap_layout_bar.isVisible():
                self.snap_layout_bar.show()
            self.snap_layout_bar.raise_()

            bar_mode, bar_rect = self.snap_layout_bar.hit_test_global(gpos, avail)
            if bar_mode is not None:
                mode = bar_mode
                target_geom = bar_rect
            elif near_top:
                self.snap_layout_bar.clear_hover()
                mode = "maximize"
                target_geom = avail
        else:
            if self.snap_layout_bar.isVisible():
                self.snap_layout_bar.clear_hover()
                self.snap_layout_bar.hide()

            if gpos.x() <= avail.left() + side_margin:
                mode = "rect"
                target_geom = QRect(avail.left(), avail.top(), avail.width() // 2, avail.height())
            elif gpos.x() >= avail.right() - side_margin:
                mode = "rect"
                target_geom = QRect(
                    avail.left() + avail.width() // 2,
                    avail.top(),
                    avail.width() - (avail.width() // 2),
                    avail.height(),
                )

        if mode is None or target_geom is None:
            self._pending_snap_mode = None
            self._pending_snap_geom = None
            if is_alive(self.snap_preview) and self.snap_preview.isVisible():
                self.snap_preview.hide()
            return

        self._pending_snap_mode = mode
        self._pending_snap_geom = target_geom
        if not is_alive(self.snap_preview):
            self.snap_preview = QuickSnapPreviewOverlay(self.controller)
        if self.snap_preview.geometry() != target_geom:
            self.snap_preview.setGeometry(target_geom)
        if not self.snap_preview.isVisible():
            self.snap_preview.show()
        if is_alive(self.snap_layout_bar) and self.snap_layout_bar.isVisible():
            self.snap_layout_bar.raise_()
        self.snap_preview.update()

    def _on_system_move_tick(self):
        if not self._in_system_move or not is_alive(self.qwin):
            self._snap_track_timer.stop()
            return
        self._update_snap_preview(QCursor.pos())

    def _apply_pending_snap_on_release(self):
        self._update_snap_preview(QCursor.pos())
        snap_mode = self._pending_snap_mode
        snap_geom = self._pending_snap_geom
        self._hide_snap_preview()

        if not is_alive(self.qwin) or snap_mode is None:
            return

        if snap_mode == "maximize":
            self._is_edge_snapped = False
            self.qwin.showMaximized()
        elif snap_mode == "rect" and snap_geom is not None:
            if self.qwin.isMaximized():
                self.qwin.showNormal()
            self._is_edge_snapped = True
            self.qwin.setGeometry(snap_geom)
        QTimer.singleShot(25, self._reposition_overlays)

    def disable(self, for_shutdown: bool = False):
        self._snap_track_timer.stop()
        self._in_system_move = False
        self.resize_handler.disable()
        self._hide_snap_preview()
        for w_attr in ("snap_preview", "snap_layout_bar"):
            w = getattr(self, w_attr, None)
            if is_alive(w):
                try:
                    w.close()
                except Exception:
                    pass
            setattr(self, w_attr, None)

        self._is_active = False
        self._left_pressed = False
        self._manual_dragging = False

        if for_shutdown:
            return

        if is_alive(self.left_icon):
            self.left_icon.hide()
        if is_alive(self.right_bar):
            self.right_bar.hide()

        if is_alive(self.qwin) and self.qwin.isVisible() and (self.qwin.windowFlags() & Qt.FramelessWindowHint):
            was_max = self.qwin.isMaximized()
            geom = self.qwin.geometry()
            self.qwin.setWindowFlags(self.qwin.windowFlags() & ~Qt.FramelessWindowHint)
            self.qwin.show()
            if was_max:
                self.qwin.showMaximized()
            else:
                self.qwin.setGeometry(geom)

    def _get_menus_right_edge(self, menubar) -> int:
        right_edge = 180
        try:
            for act in menubar.actions():
                if act.isVisible():
                    r = menubar.actionGeometry(act).right()
                    if r > right_edge:
                        right_edge = r
        except Exception:
            pass
        return right_edge

    def _reposition_overlays(self):
        """
        Positions the left Krita icon and right document-badge + window control buttons,
        dynamically compacting or hiding `info_label` on narrow / 1/3-snapped windows
        so `right_bar` never collides with the menu items (P4).
        """
        if not is_alive(self.qwin):
            return
        try:
            menubar = self.qwin.menuBar()
            if not is_alive(menubar):
                return
            mb_h = max(26, menubar.height())
            mb_w = menubar.width()
            if is_alive(self.left_icon):
                self.left_icon.move(5, max(2, (mb_h - 22) // 2))
                self.left_icon.raise_()
            if is_alive(self.right_bar) and is_alive(self.info_label):
                menus_right = self._get_menus_right_edge(menubar)
                avail_for_right = mb_w - menus_right - 12

                self.info_label.setVisible(True)
                self.info_label.setText(self._full_doc_info_text)
                self.right_bar.adjustSize()
                rw_full = self.right_bar.sizeHint().width()

                if rw_full > avail_for_right:
                    if self._compact_doc_info_text:
                        self.info_label.setText(self._compact_doc_info_text)
                        self.right_bar.adjustSize()
                        rw_compact = self.right_bar.sizeHint().width()
                        if rw_compact > avail_for_right:
                            self.info_label.setVisible(False)
                    else:
                        self.info_label.setVisible(False)

                self.right_bar.adjustSize()
                rw = self.right_bar.sizeHint().width()
                rh = min(mb_h - 2, 24)
                rx = max(menus_right + 6, mb_w - rw - 4)
                self.right_bar.setGeometry(rx, max(1, (mb_h - rh) // 2), rw, rh)
                self.right_bar.raise_()
        except (RuntimeError, Exception):
            pass

    def style_controls(self):
        if not is_alive(self.right_bar):
            return
        p = self.controller.config.extract_krita_palette(self.controller._base_palette)
        self.right_bar.setStyleSheet(
            f"""
            QWidget#KritaUnifiedRightControls {{
                background-color: {p['bg_window']};
            }}
            QLabel#KritaUnifiedDocInfoLabel {{
                color: {p['text_primary']};
                background-color: {p['bg_button']};
                border: 1px solid {p['border_subtle']};
                border-radius: 3px;
                font-size: 11px;
                font-weight: 600;
                padding: 1px 8px;
                margin-right: 4px;
            }}
            QWidget#KritaUnifiedRightControls QToolButton {{
                background: transparent;
                color: {p['text_primary']};
                border: none;
                border-radius: 3px;
                font-size: 11px;
            }}
            QWidget#KritaUnifiedRightControls QToolButton:hover {{
                background-color: {p['bg_hover']};
                color: {p['text_primary']};
            }}
            QWidget#KritaUnifiedRightControls QToolButton#UnifiedCloseBtn:hover {{
                background-color: #E81123;
                color: #FFFFFF;
            }}
            """
        )

    def update_document_info(self):
        if not is_alive(self.right_bar) or not is_alive(self.qwin):
            return
        try:
            if not self.right_bar.isVisible():
                return

            info_text = ""
            compact_text = ""
            if HAS_KRITA:
                try:
                    app = Krita.instance()
                    doc = app.activeDocument() if app else None
                    if doc is not None:
                        fname = doc.fileName()
                        short_name = os.path.basename(fname) if fname else (doc.name() or "Untitled")
                        w = doc.width()
                        h = doc.height()
                        mod = " *" if doc.modified() else ""
                        info_text = f"{short_name}{mod}  ({w}×{h} px)"
                        compact_text = f"{w}×{h}"
                except Exception:
                    pass

            if not info_text:
                raw_title = (self.qwin.windowTitle() or "Krita").replace(" — Krita", "").strip()
                info_text = raw_title if raw_title else "Krita"

            if len(info_text) > 54:
                info_text = info_text[:51] + "..."

            if info_text != self._full_doc_info_text or compact_text != self._compact_doc_info_text:
                self._full_doc_info_text = info_text
                self._compact_doc_info_text = compact_text
                self._reposition_overlays()
        except (RuntimeError, Exception):
            pass

    def _toggle_maximize(self):
        if not is_alive(self.qwin):
            return
        self._hide_snap_preview()
        if self.qwin.isMaximized() or self.qwin.isFullScreen():
            self._is_edge_snapped = False
            self.qwin.showNormal()
        elif self._is_edge_snapped:
            self._is_edge_snapped = False
            screen = QApplication.screenAt(self.qwin.geometry().center()) or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen else QRect(100, 100, 1400, 900)
            nw = min(max(800, self._pre_snap_normal_size.width()), avail.width() - 40)
            nh = min(max(550, self._pre_snap_normal_size.height()), avail.height() - 40)
            nx = avail.left() + (avail.width() - nw) // 2
            ny = avail.top() + (avail.height() - nh) // 2
            self.qwin.setGeometry(nx, ny, nw, nh)
        else:
            if self.qwin.width() > 300 and self.qwin.height() > 200:
                self._pre_snap_normal_size = self.qwin.size()
            self.qwin.showMaximized()
        QTimer.singleShot(25, self._reposition_overlays)

    def _is_draggable_bar_region(self, obj, menubar, local_pos: QPoint) -> bool:
        if obj == menubar:
            return menubar.actionAt(local_pos) is None
        if is_alive(self.left_icon) and obj == self.left_icon:
            return True
        if is_alive(self.info_label) and obj == self.info_label:
            return True
        if is_alive(self.right_bar) and obj == self.right_bar:
            child = self.right_bar.childAt(local_pos)
            return child is None or (is_alive(self.info_label) and child == self.info_label)
        return False

    def eventFilter(self, obj, event):
        try:
            if not is_alive(self.qwin):
                return False
            menubar = self.qwin.menuBar()
            if not is_alive(menubar):
                return False

            etype = event.type()
            if etype == QEvent.Resize and obj == menubar:
                self._reposition_overlays()
                return False

            if etype == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                if self._is_draggable_bar_region(obj, menubar, event.pos()):
                    self._left_pressed = False
                    self._manual_dragging = False
                    self._hide_snap_preview()
                    self._toggle_maximize()
                    return True

            elif etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                # Let top-edge window resize take precedence in the top 3px when not maximized (P1)
                if self.resize_handler.hit_test_edges_global(event.globalPos()) != Qt.Edges():
                    return False
                if self._is_draggable_bar_region(obj, menubar, event.pos()):
                    self._left_pressed = True
                    self._manual_dragging = False
                    self._press_global_pos = event.globalPos()
                    self._drag_offset = event.globalPos() - self.qwin.frameGeometry().topLeft()
                    if not self.qwin.isMaximized() and not self.qwin.isFullScreen() and not self._is_edge_snapped:
                        if self.qwin.width() > 300 and self.qwin.height() > 200:
                            self._pre_snap_normal_size = self.qwin.size()
                    return False

            elif etype == QEvent.MouseMove:
                if not (event.buttons() & Qt.LeftButton):
                    self._left_pressed = False
                    self._manual_dragging = False
                    self._hide_snap_preview()
                    return False

                if self._left_pressed and not self._manual_dragging:
                    gpos = event.globalPos()
                    if (gpos - self._press_global_pos).manhattanLength() >= 3:
                        if self.qwin.isMaximized() or self.qwin.isFullScreen() or self._is_edge_snapped:
                            ratio_x = max(0.1, min(0.9, gpos.x() / max(1, self.qwin.width())))
                            local_y = max(8, min(22, gpos.y() - self.qwin.y()))
                            self._is_edge_snapped = False
                            self.qwin.showNormal()
                            screen = QApplication.screenAt(gpos) or QApplication.primaryScreen()
                            avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
                            target_w = min(max(850, self._pre_snap_normal_size.width()), int(avail.width() * 0.85))
                            target_h = min(max(600, self._pre_snap_normal_size.height()), int(avail.height() * 0.85))
                            self.qwin.resize(target_w, target_h)
                            self._drag_offset = QPoint(int(target_w * ratio_x), local_y)
                            self.qwin.move(gpos - self._drag_offset)
                            self._reposition_overlays()

                        win_handle = self.qwin.windowHandle()
                        if win_handle is not None and hasattr(win_handle, "startSystemMove"):
                            self._left_pressed = False
                            self._in_system_move = True
                            self._snap_track_timer.start()
                            try:
                                started = bool(win_handle.startSystemMove())
                            finally:
                                self._in_system_move = False
                                self._snap_track_timer.stop()
                            if started:
                                self._apply_pending_snap_on_release()
                                return True

                        self._manual_dragging = True

                if self._manual_dragging:
                    gpos = event.globalPos()
                    self.qwin.move(gpos - self._drag_offset)
                    self._update_snap_preview(gpos)
                    return True

            elif etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self._left_pressed = False
                if self._manual_dragging:
                    self._manual_dragging = False
                    self._apply_pending_snap_on_release()
                    return True
        except (RuntimeError, Exception):
            return False
        return False


# ---------------------------------------------------------------------------
# 6. SETTINGS DIALOG (v2.7 DESKTOP-CENTRIC EDITION)
# ---------------------------------------------------------------------------

class ModernUISettingsDialog(QDialog):
    """Configuration dialog for Krita Modern Minimal UI v2.7."""

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.config = controller.config
        self.setWindowTitle("Krita Modern Minimal UI v2.7 — Desktop Redesign Settings")
        self.setMinimumWidth(520)
        self._build_ui()
        self._load_into_widgets()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(14, 14, 14, 14)

        title = QLabel("Krita 5.3 Desktop-Centric Minimal UI Redesign (v2.7)")
        f = QFont()
        f.setPointSize(11)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        subtitle = QLabel(
            "Inherits Krita's official color themes (Settings → Themes) with 8-edge frameless "
            "window resizing, Canvas-Only (Tab) auto-hide, magnetic canvas-edge snapping, a "
            "freely resizable floating Toolbox, selective Shape & Shape Selection tool grouping, "
            "Top-Edge Quick Layout Snap, and zero-gap docker tabs."
        )
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self.chk_enabled = QCheckBox("Enable Desktop-Centric UI Redesign")
        self.chk_enabled.toggled.connect(self._on_live_change)
        root.addWidget(self.chk_enabled)

        grp_color = QGroupBox("Official Krita Theme & Custom Accent")
        form_color = QFormLayout(grp_color)

        accent_row = QHBoxLayout()
        self.chk_custom_accent = QCheckBox("Override Highlight with Custom Accent:")
        self.chk_custom_accent.toggled.connect(self._on_live_change)
        self.btn_pick_accent = QPushButton("Pick Color")
        self.btn_pick_accent.clicked.connect(self._pick_accent_color)
        accent_row.addWidget(self.chk_custom_accent)
        accent_row.addWidget(self.btn_pick_accent)
        form_color.addRow("Accent Color:", accent_row)

        self.spn_radius = QSpinBox()
        self.spn_radius.setRange(0, 10)
        self.spn_radius.setSuffix(" px")
        self.spn_radius.valueChanged.connect(self._on_live_change)
        form_color.addRow("Control Corner Radius:", self.spn_radius)
        root.addWidget(grp_color)

        grp_float = QGroupBox("Resizable Floating Toolbox & Auto-Fitting Tool Options")
        form_float = QFormLayout(grp_float)

        self.chk_floating_panels = QCheckBox(
            "Float Toolbox & Tool Options as two separate collapsible panels"
        )
        self.chk_floating_panels.toggled.connect(self._on_live_change)
        form_float.addRow(self.chk_floating_panels)

        self.chk_group_tools = QCheckBox(
            "Group Shape tools (Line/Rect/Ellipse/Polygon) & Shape Selection tools (Rect/Ellipse/Polygon/Freehand)"
        )
        self.chk_group_tools.toggled.connect(self._on_live_change)
        form_float.addRow(self.chk_group_tools)

        self.chk_hide_canvas_only = QCheckBox(
            "Auto-hide floating Toolbox & Tool Options in Canvas-Only mode (Tab)"
        )
        self.chk_hide_canvas_only.toggled.connect(self._on_live_change)
        form_float.addRow(self.chk_hide_canvas_only)

        self.chk_magnetic_snap = QCheckBox(
            "Magnetically snap floating panels to inner canvas edges"
        )
        self.chk_magnetic_snap.toggled.connect(self._on_live_change)
        form_float.addRow(self.chk_magnetic_snap)

        preset_row = QHBoxLayout()
        btn_1col = QPushButton("1 Col (Vertical)")
        btn_1col.clicked.connect(lambda: self._apply_toolbox_preset(1, 0, False))
        btn_2col = QPushButton("2 Cols (Vertical)")
        btn_2col.clicked.connect(lambda: self._apply_toolbox_preset(2, 0, False))
        btn_1row = QPushButton("1 Row (Horizontal)")
        btn_1row.clicked.connect(lambda: self._apply_toolbox_preset(1, 1, True))
        preset_row.addWidget(btn_1col)
        preset_row.addWidget(btn_2col)
        preset_row.addWidget(btn_1row)
        form_float.addRow("Quick Toolbox Layout:", preset_row)

        self.spn_float_opacity = QSpinBox()
        self.spn_float_opacity.setRange(25, 100)
        self.spn_float_opacity.setSingleStep(5)
        self.spn_float_opacity.setSuffix(" %")
        self.spn_float_opacity.valueChanged.connect(self._on_live_change)
        form_float.addRow("Floating Panel Opacity:", self.spn_float_opacity)

        self.spn_toolopts_w = QSpinBox()
        self.spn_toolopts_w.setRange(200, 380)
        self.spn_toolopts_w.setSingleStep(10)
        self.spn_toolopts_w.setSuffix(" px")
        self.spn_toolopts_w.valueChanged.connect(self._on_live_change)
        form_float.addRow("Minimum Tool Options Width:", self.spn_toolopts_w)

        root.addWidget(grp_float)

        grp_space = QGroupBox("Space-Saving Bars, Document Tabs & Dockers")
        form_space = QFormLayout(grp_space)

        self.chk_unified_bar = QCheckBox(
            "Unified Menu & Title Bar (drag, 8-edge resize, double-click maximize, top-edge quick snap)"
        )
        self.chk_unified_bar.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_unified_bar)

        self.chk_thin_doc_tabs = QCheckBox("Ultra-thin document tabs (19px)")
        self.chk_thin_doc_tabs.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_thin_doc_tabs)

        self.chk_thin_toolbars = QCheckBox("Compact unclipped top toolbars & sliders")
        self.chk_thin_toolbars.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_thin_toolbars)

        self.spn_tb_icons = QSpinBox()
        self.spn_tb_icons.setRange(14, 24)
        self.spn_tb_icons.setSingleStep(1)
        self.spn_tb_icons.setSuffix(" px")
        self.spn_tb_icons.valueChanged.connect(self._on_live_change)
        form_space.addRow("Toolbar Icon Size:", self.spn_tb_icons)

        self.chk_remove_dock_titles = QCheckBox(
            "Reclaim docker titlebar space & keep tab + close button on single dockers"
        )
        self.chk_remove_dock_titles.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_remove_dock_titles)

        self.chk_dock_tab_close = QCheckBox(
            "Show close (✕) buttons directly on docker tabs"
        )
        self.chk_dock_tab_close.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_dock_tab_close)

        self.chk_hide_statusbar = QCheckBox("Hide bottom status bar")
        self.chk_hide_statusbar.toggled.connect(self._on_live_change)
        form_space.addRow(self.chk_hide_statusbar)

        root.addWidget(grp_space)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._on_reset_defaults)
        btn_close = QPushButton("Save && Close")
        btn_close.setDefault(True)
        btn_close.clicked.connect(self.accept)

        btn_row.addWidget(btn_reset)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

    def _apply_toolbox_preset(self, cols: int, rows: int, horiz: bool):
        if self.controller._floating_mgr and is_alive(self.controller._floating_mgr.toolbox_panel):
            self.controller._floating_mgr.toolbox_panel.set_preset_layout(cols, rows, horiz)
        else:
            self.config.set("toolbox_cols", cols)
            self.config.set("toolbox_rows", rows)
            self.config.set("toolbox_horizontal", horiz)
            self.config.save()

    def _load_into_widgets(self):
        self._loading = True
        try:
            self.chk_enabled.setChecked(self.config.get("enabled"))
            self.chk_custom_accent.setChecked(self.config.get("custom_accent_enabled"))
            self._update_accent_btn()
            self.spn_radius.setValue(int(self.config.get("border_radius")))

            self.chk_floating_panels.setChecked(self.config.get("floating_panels_enabled"))
            self.chk_group_tools.setChecked(self.config.get("group_tools_like_photoshop"))
            self.chk_hide_canvas_only.setChecked(self.config.get("hide_floating_in_canvas_only"))
            self.chk_magnetic_snap.setChecked(self.config.get("magnetic_canvas_snap"))
            self.spn_float_opacity.setValue(int(self.config.get("floating_bg_opacity")))
            self.spn_toolopts_w.setValue(int(self.config.get("floating_tooloptions_width")))

            self.chk_unified_bar.setChecked(self.config.get("unified_menubar_titlebar"))
            self.chk_thin_doc_tabs.setChecked(self.config.get("thin_document_tabs"))
            self.chk_thin_toolbars.setChecked(self.config.get("thin_toolbars"))
            self.spn_tb_icons.setValue(int(self.config.get("toolbar_icon_size")))
            self.chk_remove_dock_titles.setChecked(self.config.get("remove_docker_titlebars"))
            self.chk_dock_tab_close.setChecked(self.config.get("docker_tab_close_buttons"))
            self.chk_hide_statusbar.setChecked(self.config.get("hide_statusbar"))
        finally:
            self._loading = False

    def _update_accent_btn(self):
        col = self.config.get("custom_accent_color")
        self.btn_pick_accent.setText(col)
        self.btn_pick_accent.setStyleSheet(
            f"background-color: {col}; color: #FFFFFF; font-weight: bold;"
        )

    def _pick_accent_color(self):
        initial = QColor(self.config.get("custom_accent_color"))
        color = QColorDialog.getColor(initial, self, "Select Custom Accent Color")
        if color.isValid():
            self.config.set("custom_accent_color", color.name())
            self.chk_custom_accent.setChecked(True)
            self._update_accent_btn()
            self._on_live_change()

    def _on_live_change(self):
        if getattr(self, "_loading", False):
            return
        self.config.set("enabled", self.chk_enabled.isChecked())
        self.config.set("custom_accent_enabled", self.chk_custom_accent.isChecked())
        self.config.set("border_radius", self.spn_radius.value())
        self.config.set("floating_panels_enabled", self.chk_floating_panels.isChecked())
        self.config.set("group_tools_like_photoshop", self.chk_group_tools.isChecked())
        self.config.set("hide_floating_in_canvas_only", self.chk_hide_canvas_only.isChecked())
        self.config.set("magnetic_canvas_snap", self.chk_magnetic_snap.isChecked())
        self.config.set("floating_bg_opacity", self.spn_float_opacity.value())
        self.config.set("floating_tooloptions_width", self.spn_toolopts_w.value())
        self.config.set("unified_menubar_titlebar", self.chk_unified_bar.isChecked())
        self.config.set("thin_document_tabs", self.chk_thin_doc_tabs.isChecked())
        self.config.set("thin_toolbars", self.chk_thin_toolbars.isChecked())
        self.config.set("toolbar_icon_size", self.spn_tb_icons.value())
        self.config.set("remove_docker_titlebars", self.chk_remove_dock_titles.isChecked())
        self.config.set("docker_tab_close_buttons", self.chk_dock_tab_close.isChecked())
        self.config.set("hide_statusbar", self.chk_hide_statusbar.isChecked())
        self.config.save()
        self.controller._last_dock_topology = None
        self.controller.apply_redesign()

    def _on_reset_defaults(self):
        self.config.reset_defaults()
        self._load_into_widgets()
        self.controller._last_dock_topology = None
        self.controller.apply_redesign()


# ---------------------------------------------------------------------------
# 7. MAIN DESKTOP UI REDESIGN CONTROLLER (v2.7)
# ---------------------------------------------------------------------------

class KritaModernUIController(QObject):
    """
    Coordinates all desktop-centric v2.7 features across Krita's QMainWindow.
    """

    def __init__(self):
        super().__init__()
        self.config = RedesignConfig()
        self._original_stylesheet = None
        self._base_palette = None
        self._floating_mgr = None
        self._unified_bar = None
        self._docker_reclaimer = DockerSpaceReclaimer(self)
        self._connected_tabbars = set()
        self._connected_docks = []
        self._hooked_doc_actions = set()
        self._hooked_mdi_id = None
        self._last_dock_topology = None
        self._installed_on_qwin = False
        self._qwin_ref = None
        self._applying = False

        self._dock_refresh_timer = QTimer(self)
        self._dock_refresh_timer.setSingleShot(True)
        self._dock_refresh_timer.setInterval(50)
        self._dock_refresh_timer.timeout.connect(self._do_refresh_dockers)

    def cleanup_on_exit(self, *_args):
        try:
            self._dock_refresh_timer.stop()
        except Exception:
            pass
        if self._floating_mgr is not None:
            try:
                self._floating_mgr.disable(for_shutdown=True)
            except Exception:
                pass
        if self._unified_bar is not None:
            try:
                self._unified_bar.disable(for_shutdown=True)
            except Exception:
                pass

    def get_main_window(self) -> QMainWindow:
        if is_alive(self._qwin_ref):
            return self._qwin_ref
        if HAS_KRITA:
            try:
                app = Krita.instance()
                if app and app.activeWindow() and is_alive(app.activeWindow().qwindow()):
                    self._qwin_ref = app.activeWindow().qwindow()
                    return self._qwin_ref
                if app and app.windows():
                    w0 = app.windows()[0].qwindow()
                    if is_alive(w0):
                        self._qwin_ref = w0
                        return self._qwin_ref
            except Exception:
                pass
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QMainWindow) and is_alive(widget):
                self._qwin_ref = widget
                return widget
        return None

    def _hook_live_document_dimension_observers(self, qwin: QMainWindow):
        """
        Hooks `QMdiArea.subWindowActivated` and Krita's canvas-size mutating actions
        (`image_scale`, `image_resize_canvas`, `crop`, `resizeimagetolayer`) so
        cropping or scaling immediately refreshes the top-right `[W×H]` badge (P7).
        """
        if not is_alive(qwin):
            return
        mdi = qwin.findChild(QMdiArea)
        if is_alive(mdi) and id(mdi) != self._hooked_mdi_id:
            try:
                mdi.subWindowActivated.connect(self._on_subwindow_or_canvas_mutated)
                self._hooked_mdi_id = id(mdi)
            except Exception:
                pass

        if HAS_KRITA:
            try:
                app = Krita.instance()
                if app:
                    for act_name in (
                        "image_scale",
                        "image_resize_canvas",
                        "crop",
                        "resizeimagetolayer",
                        "layersize",
                    ):
                        act = app.action(act_name)
                        if is_alive(act) and id(act) not in self._hooked_doc_actions:
                            act.triggered.connect(self._on_subwindow_or_canvas_mutated)
                            self._hooked_doc_actions.add(id(act))
            except Exception:
                pass

    def _on_subwindow_or_canvas_mutated(self, *_args):
        if self._unified_bar and self._unified_bar._is_active:
            QTimer.singleShot(25, self._unified_bar.update_document_info)
            QTimer.singleShot(180, self._unified_bar.update_document_info)
            QTimer.singleShot(500, self._unified_bar.update_document_info)

    def apply_redesign(self, qwin: QMainWindow = None):
        if self._applying:
            return
        if qwin is None:
            qwin = self.get_main_window()
        if not is_alive(qwin):
            return
        self._qwin_ref = qwin

        if not qwin.isVisible():
            QTimer.singleShot(350, lambda: self.apply_redesign(qwin))
            return

        self._applying = True
        try:
            if self._original_stylesheet is None:
                self._original_stylesheet = qwin.styleSheet()

            self._base_palette = QApplication.instance().palette()

            if not self._installed_on_qwin:
                qwin.installEventFilter(self)
                self._installed_on_qwin = True

            if not self.config.get("enabled"):
                self.restore_default_ui(qwin)
                return

            qss = build_desktop_qss(self.config, self._base_palette)
            qwin.setStyleSheet(qss)

            if self._unified_bar is None:
                self._unified_bar = UnifiedMenuTitleBarController(self, qwin)
            if self.config.get("unified_menubar_titlebar"):
                self._unified_bar.enable()
            else:
                self._unified_bar.disable()

            self._hook_live_document_dimension_observers(qwin)
            self._apply_thin_toolbars(qwin)
            self._apply_thin_document_tabs(qwin)

            if self._floating_mgr is None:
                self._floating_mgr = SeparateFloatingPanelsManager(self, qwin)
            if self.config.get("floating_panels_enabled"):
                self._floating_mgr.enable()
            else:
                self._floating_mgr.disable()

            self._last_dock_topology = None
            self._apply_docker_optimizations(qwin, force_style=True)

            if self._floating_mgr and self._floating_mgr._active:
                self._floating_mgr.ensure_persistent()

            status = qwin.findChild(QStatusBar)
            if is_alive(status):
                status.setVisible(not self.config.get("hide_statusbar"))
        except (RuntimeError, Exception):
            pass
        finally:
            self._applying = False

    def restore_default_ui(self, qwin: QMainWindow = None):
        if qwin is None:
            qwin = self.get_main_window()
        if not is_alive(qwin):
            return

        if self._floating_mgr is not None:
            self._floating_mgr.disable()

        if self._unified_bar is not None:
            self._unified_bar.disable()

        self._docker_reclaimer.restore_all(qwin)

        if self._original_stylesheet is not None:
            qwin.setStyleSheet(self._original_stylesheet)
        else:
            qwin.setStyleSheet("")

        status = qwin.findChild(QStatusBar)
        if is_alive(status):
            status.setVisible(True)

    def _apply_thin_toolbars(self, qwin: QMainWindow):
        if not is_alive(qwin):
            return
        icon_px = int(self.config.get("toolbar_icon_size"))
        thin = bool(self.config.get("thin_toolbars"))
        qwin.setIconSize(QSize(icon_px, icon_px))

        for tb in qwin.findChildren(QToolBar):
            if not is_alive(tb):
                continue
            tb.setIconSize(QSize(icon_px, icon_px))
            tb.setMinimumHeight(28 if thin else 0)
            tb.setMaximumHeight(16777215)
            for child in tb.findChildren(QWidget):
                if not is_alive(child):
                    continue
                cls_name = child.metaObject().className()
                if "SliderSpinBox" in cls_name or isinstance(child, QComboBox):
                    child.setMinimumHeight(22 if thin else 0)
                    child.setMaximumHeight(24 if thin else 16777215)
                elif isinstance(child, QToolButton):
                    child.setMinimumHeight(22 if thin else 0)
                    child.setMaximumHeight(25 if thin else 16777215)

    def _apply_thin_document_tabs(self, qwin: QMainWindow):
        if not is_alive(qwin):
            return
        mdi = qwin.findChild(QMdiArea)
        if not is_alive(mdi):
            return
        p = self.config.extract_krita_palette(self._base_palette)
        mdi.setBackground(QBrush(QColor(p["bg_canvas"])))

        thin = bool(self.config.get("thin_document_tabs"))
        tab_h = int(self.config.get("document_tab_height")) if thin else 28

        for tabbar in mdi.findChildren(QTabBar):
            if not is_alive(tabbar):
                continue
            tabbar.setExpanding(False)
            tabbar.setDrawBase(False)
            tabbar.setDocumentMode(True)
            if thin:
                tabbar.setMaximumHeight(tab_h + 2)
            else:
                tabbar.setMaximumHeight(16777215)

    def _compute_dock_topology(self, qwin: QMainWindow, hidden_docks: set) -> tuple:
        items = []
        for dock in qwin.findChildren(QDockWidget):
            if not is_alive(dock) or dock in hidden_docks:
                continue
            obj_name = (dock.objectName() or "").lower()
            if obj_name in ("toolbox", "sharedtooldocker"):
                continue
            open_state = is_dock_open(dock)
            peers = tuple(
                id(p)
                for p in qwin.tabifiedDockWidgets(dock)
                if is_alive(p) and p is not dock and is_dock_open(p) and not p.isFloating() and p not in hidden_docks
            )
            items.append((id(dock), open_state, dock.isFloating(), int(qwin.dockWidgetArea(dock)), peers))
        return tuple(items)

    def _apply_docker_optimizations(self, qwin: QMainWindow, force_style: bool = False):
        if not is_alive(qwin) or not self.config.get("enabled"):
            return

        remove_titles = bool(self.config.get("remove_docker_titlebars"))
        closable_tabs = bool(self.config.get("docker_tab_close_buttons"))
        dock_tab_h = int(self.config.get("docker_tab_height"))

        hidden_docks = set()
        if self._floating_mgr and self._floating_mgr._active:
            if is_alive(self._floating_mgr.toolbox_dock):
                hidden_docks.add(self._floating_mgr.toolbox_dock)
            if is_alive(self._floating_mgr.toolopts_dock):
                hidden_docks.add(self._floating_mgr.toolopts_dock)

        cur_topology = self._compute_dock_topology(qwin, hidden_docks)
        if not force_style and cur_topology == self._last_dock_topology:
            return
        self._last_dock_topology = cur_topology

        for dock in qwin.findChildren(QDockWidget):
            if not is_alive(dock):
                continue
            obj_name = (dock.objectName() or "").lower()
            if dock in hidden_docks or obj_name in ("toolbox", "sharedtooldocker"):
                hidden_docks.add(dock)
                continue

            try:
                if dock not in self._connected_docks:
                    dock.visibilityChanged.connect(self._refresh_dockers_deferred)
                    dock.topLevelChanged.connect(self._refresh_dockers_deferred)
                    dock.dockLocationChanged.connect(self._refresh_dockers_deferred)
                    self._connected_docks.append(dock)

                tab_peers = [
                    peer for peer in qwin.tabifiedDockWidgets(dock)
                    if is_alive(peer)
                    and peer is not dock
                    and is_dock_open(peer)
                    and not peer.isFloating()
                    and peer not in hidden_docks
                ]
                is_solo = len(tab_peers) == 0

                self._docker_reclaimer.manage_dock(
                    dock,
                    is_solo=is_solo,
                    reclaim_active=remove_titles,
                    style_dirty=force_style,
                )
            except (RuntimeError, Exception):
                pass

        mdi = qwin.findChild(QMdiArea)
        mdi_tabbars = set(mdi.findChildren(QTabBar)) if is_alive(mdi) else set()

        for tabbar in qwin.findChildren(QTabBar):
            if not is_alive(tabbar) or tabbar in mdi_tabbars:
                continue
            if tabbar.parentWidget() is qwin:
                tabbar.setExpanding(False)
                tabbar.setDrawBase(False)
                tabbar.setElideMode(Qt.ElideRight)
                tabbar.setTabsClosable(closable_tabs)
                tabbar.setMaximumHeight(dock_tab_h + 3)

                tb_id = id(tabbar)
                if tb_id not in self._connected_tabbars:
                    tabbar.tabCloseRequested.connect(
                        lambda idx, tb=tabbar: self._on_docker_tab_close_requested(tb, idx)
                    )
                    self._connected_tabbars.add(tb_id)

    def _refresh_dockers_deferred(self, *_args):
        if not self._applying and self.config.get("enabled"):
            self._dock_refresh_timer.start()

    def _do_refresh_dockers(self):
        if self._applying or not self.config.get("enabled"):
            return
        qwin = self.get_main_window()
        if is_alive(qwin) and qwin.isVisible():
            prev_topo = self._last_dock_topology
            self._apply_docker_optimizations(qwin, force_style=False)
            if self._last_dock_topology != prev_topo and self._floating_mgr and self._floating_mgr._active:
                self._floating_mgr.ensure_persistent()

    def _on_docker_tab_close_requested(self, tabbar: QTabBar, index: int):
        """
        Resolves the clicked docker tab to its `QDockWidget` via:
          1. C++ pointer stored in `tabbar.tabData(index)` matched via `sip.unwrapinstance(dock)`
          2. Un-elided `tabbar.tabToolTip(index)` or `tabbar.tabText(index)`
          3. Prefix match when Qt elides narrow tab titles with `...` or `…` (P6).
        """
        if not is_alive(tabbar):
            return
        qwin = self.get_main_window()
        if not is_alive(qwin) or index < 0 or index >= tabbar.count():
            return

        open_docks = [
            d for d in qwin.findChildren(QDockWidget)
            if is_alive(d) and is_dock_open(d)
        ]

        # 1. Pointer lookup via tabData (Qt QMainWindowTabBar stores quintptr of QDockWidget*)
        if sip is not None:
            try:
                tdata = tabbar.tabData(index)
                if tdata is not None:
                    ptr_val = int(tdata)
                    for dock in open_docks:
                        if sip.unwrapinstance(dock) == ptr_val:
                            dock.close()
                            self._last_dock_topology = None
                            self._refresh_dockers_deferred()
                            return
            except Exception:
                pass

        # 2. Exact title match against tabToolTip or tabText
        raw_tip = (tabbar.tabToolTip(index) or "").replace("&", "").strip()
        raw_tab_text = (tabbar.tabText(index) or "").replace("&", "").strip()

        for candidate in (raw_tip, raw_tab_text):
            if not candidate:
                continue
            for dock in open_docks:
                dock_title = (dock.windowTitle() or "").replace("&", "").strip()
                if dock_title == candidate:
                    dock.close()
                    self._last_dock_topology = None
                    self._refresh_dockers_deferred()
                    return

        # 3. Elided prefix fallback (handles "..." or "…")
        elided_prefix = raw_tab_text.rstrip(".…").strip()
        if len(elided_prefix) >= 2:
            for dock in open_docks:
                dock_title = (dock.windowTitle() or "").replace("&", "").strip()
                if dock_title.startswith(elided_prefix):
                    dock.close()
                    self._last_dock_topology = None
                    self._refresh_dockers_deferred()
                    return

    def eventFilter(self, obj, event):
        try:
            if not is_alive(obj):
                return False
            etype = event.type()
            if etype == QEvent.Move and self._unified_bar and self._unified_bar._in_system_move:
                self._unified_bar._update_snap_preview(QCursor.pos())
            elif etype == QEvent.Resize:
                if self._floating_mgr and self._floating_mgr._active:
                    self._floating_mgr.apply_styles_and_geometry()
                if self._unified_bar and self._unified_bar._is_active:
                    self._unified_bar._reposition_overlays()
            elif etype == QEvent.WindowTitleChange:
                if self._unified_bar:
                    self._unified_bar.update_document_info()
            elif etype in (QEvent.ApplicationPaletteChange, QEvent.PaletteChange):
                new_pal = QApplication.instance().palette()
                if self._base_palette is None or new_pal.color(QPalette.Window) != self._base_palette.color(QPalette.Window):
                    self._base_palette = new_pal
                    if self.config.get("enabled"):
                        QTimer.singleShot(80, self.apply_redesign)
        except (RuntimeError, Exception):
            return False
        return False

    def toggle_plugin_enabled(self):
        self.config.set("enabled", not self.config.get("enabled"))
        self.config.save()
        self.apply_redesign()

    def toggle_floating_toolbox(self):
        if self._floating_mgr and self._floating_mgr._active:
            self._floating_mgr.toggle_toolbox_collapsed()
        else:
            qwin = self.get_main_window()
            if is_alive(qwin):
                tb = qwin.findChild(QDockWidget, "ToolBox")
                if is_alive(tb):
                    tb.setVisible(not tb.isVisible())

    def toggle_floating_tooloptions(self):
        if self._floating_mgr and self._floating_mgr._active:
            self._floating_mgr.toggle_toolopts_collapsed()
        else:
            qwin = self.get_main_window()
            if is_alive(qwin):
                to = qwin.findChild(QDockWidget, "sharedtooldocker")
                if is_alive(to):
                    to.setVisible(not to.isVisible())

    def toggle_unified_titlebar(self):
        self.config.set("unified_menubar_titlebar", not self.config.get("unified_menubar_titlebar"))
        self.config.save()
        self.apply_redesign()

    def open_settings_dialog(self):
        qwin = self.get_main_window()
        dlg = ModernUISettingsDialog(self, qwin)
        dlg.exec_()


# ---------------------------------------------------------------------------
# 8. KRITA 5.3 EXTENSION REGISTRATION (SAFE STARTUP & SHUTDOWN)
# ---------------------------------------------------------------------------

class KritaModernMinimalExtension(Extension):
    """Krita 5.3 Python Plugin Extension for Desktop-Centric UI Redesign v2.7."""

    def __init__(self, parent):
        super().__init__(parent)
        self.controller = KritaModernUIController()
        self._startup_timer = QTimer()
        self._startup_timer.setSingleShot(True)
        self._startup_timer.setInterval(750)
        self._startup_timer.timeout.connect(self.controller.apply_redesign)

    def setup(self):
        if HAS_KRITA:
            notifier = Krita.instance().notifier()
            notifier.setActive(True)
            notifier.windowCreated.connect(self._on_window_created)
            if hasattr(notifier, "viewCreated"):
                notifier.viewCreated.connect(self._on_view_created)
            if hasattr(notifier, "imageSaved"):
                notifier.imageSaved.connect(self._on_doc_updated)
            if hasattr(notifier, "applicationClosing"):
                notifier.applicationClosing.connect(self._on_application_closing)

    def _on_doc_updated(self, *_args):
        if self.controller._unified_bar:
            QTimer.singleShot(50, self.controller._unified_bar.update_document_info)

    def _on_application_closing(self, *_args):
        self._startup_timer.stop()
        self.controller.cleanup_on_exit()

    def createActions(self, window):
        qwin = window.qwindow()

        act_settings = window.createAction(
            "krita_modern_ui_settings",
            "Modern Minimal UI: Settings...",
            "tools/scripts",
        )
        act_settings.triggered.connect(self.controller.open_settings_dialog)

        act_toggle = window.createAction(
            "krita_modern_ui_toggle",
            "Modern Minimal UI: Toggle Redesign On/Off",
            "tools/scripts",
        )
        act_toggle.triggered.connect(self.controller.toggle_plugin_enabled)

        act_toolbox = window.createAction(
            "krita_modern_ui_toggle_toolbox",
            "Modern Minimal UI: Collapse/Expand Floating Toolbox",
            "tools/scripts",
        )
        act_toolbox.triggered.connect(self.controller.toggle_floating_toolbox)

        act_toolopts = window.createAction(
            "krita_modern_ui_toggle_tooloptions",
            "Modern Minimal UI: Collapse/Expand Floating Tool Options",
            "tools/scripts",
        )
        act_toolopts.triggered.connect(self.controller.toggle_floating_tooloptions)

        act_unified = window.createAction(
            "krita_modern_ui_toggle_unified_bar",
            "Modern Minimal UI: Toggle Unified Menu & Title Bar",
            "tools/scripts",
        )
        act_unified.triggered.connect(self.controller.toggle_unified_titlebar)

        if is_alive(qwin) and is_alive(qwin.menuBar()):
            menu = QMenu("Modern UI", qwin.menuBar())
            menu.addAction(act_settings)
            menu.addSeparator()
            menu.addAction(act_toolbox)
            menu.addAction(act_toolopts)
            menu.addAction(act_unified)
            menu.addSeparator()
            menu.addAction(act_toggle)
            qwin.menuBar().addMenu(menu)

        self._startup_timer.start()

    def _on_window_created(self):
        self._startup_timer.start()

    def _on_view_created(self, view):
        qwin = self.controller.get_main_window()
        if is_alive(qwin) and self.controller.config.get("enabled"):
            QTimer.singleShot(100, lambda: self.controller._apply_thin_document_tabs(qwin))
            QTimer.singleShot(100, self.controller._refresh_dockers_deferred)
            if self.controller._floating_mgr:
                QTimer.singleShot(120, self.controller._floating_mgr.rebind_canvas_observers)
            if self.controller._unified_bar:
                QTimer.singleShot(140, self.controller._unified_bar.update_document_info)


# ---------------------------------------------------------------------------
# 9. ENTRY POINT (Supports both PyKrita Extension & Live Scripter Execution)
# ---------------------------------------------------------------------------

_ACTIVE_CONTROLLER = None


def register_plugin():
    if HAS_KRITA:
        app = Krita.instance()
        ext = KritaModernMinimalExtension(app)
        app.addExtension(ext)


def run_live_in_scripter():
    global _ACTIVE_CONTROLLER
    if _ACTIVE_CONTROLLER is None:
        _ACTIVE_CONTROLLER = KritaModernUIController()
    _ACTIVE_CONTROLLER.config.set("enabled", True)
    _ACTIVE_CONTROLLER.apply_redesign()
    _ACTIVE_CONTROLLER.open_settings_dialog()


if __name__ == "__main__":
    run_live_in_scripter()
