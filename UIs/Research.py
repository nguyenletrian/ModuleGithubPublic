import os
import sys
import ast
import hashlib
import json
import math
import shutil
import importlib.machinery
import importlib.util
from pathlib import Path

import maya.cmds as cmds
import maya.OpenMayaUI as omui

try:
    from PySide6 import QtWidgets, QtCore
    from shiboken6 import getCppPointer
except ImportError:
    from PySide2 import QtWidgets, QtCore
    from shiboken2 import getCppPointer

import NLTA_General

UI = {}


def _WithResearchUI(state, function, *args):
    """Keep main and popup panels isolated while reusing their existing slots."""
    global UI
    previous = UI
    UI = state
    try:
        result = function(*args)
        if function is GenerateUICode and state.get("popupMain") is not None and result:
            main = state["popupMain"]
            main["lastPopupCode"] = result
            try:
                main["copyPopupCode"].setEnabled(True)
            except RuntimeError:
                pass
        return result
    finally:
        UI = previous


def _ConnectResearch(signal, function):
    state = UI
    signal.connect(lambda *args: _WithResearchUI(state, function, *args))


def _IsResearchWindow(window):
    try:
        while window is not None:
            if window.objectName() in ("NLTA_ResearchWidget", "NLTA_ResearchPopupInspector"):
                return True
            window = window.parentWidget()
    except RuntimeError:
        pass
    return False


def _RefreshPopupTarget(*args):
    target = UI.get("popupTarget")
    combo = UI["window"]
    combo.blockSignals(True)
    try:
        combo.clear()
        if target is not None and target.isVisible():
            combo.addItem(target.windowTitle(), target)
    except RuntimeError:
        pass
    finally:
        combo.blockSignals(False)
    LoadHierarchy()


def _LoadResearchHelper():
    path = HelperSourcePath()
    spec = importlib.util.spec_from_file_location("_NLTA_ResearchScopeHelper", str(path))
    helper = importlib.util.module_from_spec(spec)
    exec(compile(path.read_bytes(), str(path), "exec"), helper.__dict__)
    return helper


def _WorkspaceEntries(inspector):
    """List existing Maya workspace controls, including inactive dock tabs."""
    helper = _LoadResearchHelper()
    entries = []
    for name in dict.fromkeys(cmds.lsUI(workspaceControls=True) or []):
        try:
            if not cmds.workspaceControl(name, exists=True):
                continue
            root = helper.workspace_control_widget(name)
            if root is not None and (_IsResearchWindow(root) or
                    root is inspector or (inspector is not None and root.isAncestorOf(inspector))):
                continue
            label = cmds.workspaceControl(name, query=True, label=True) or name
            entries.append((label, helper.WORKSPACE_PREFIX + name))
        except (RuntimeError, ReferenceError, TypeError, ValueError):
            continue
    return sorted(entries, key=lambda entry: (entry[0].casefold(), entry[1]))


def ReloadWindows(*args):
    if UI.get("popupTarget") is not None:
        return _RefreshPopupTarget()
    combo = UI.get("window")
    if combo is None:
        return

    app = QtWidgets.QApplication.instance()
    if app is None:
        return

    inspector = UI.get("widget")
    inspectorWindow = inspector.window() if inspector else None

    combo.blockSignals(True)

    try:
        combo.clear()
        combo.addItem("Select Window / Dock", None)

        windows = sorted(
            app.topLevelWidgets(),
            key=lambda w: w.windowTitle().casefold()
            if w.windowTitle() else ""
        )

        for window in windows:
            try:
                if not window.isWindow() or not window.isVisible():
                    continue

                # Exclude NLTA Research and its owning window
                if window is inspector or window is inspectorWindow or _IsResearchWindow(window):
                    continue

                title = window.windowTitle().strip()

                if title:
                    combo.addItem(title, window)

            except RuntimeError:
                continue
        try:
            for label, scope in _WorkspaceEntries(inspector):
                combo.addItem("[Dock] " + label, scope)
        except (RuntimeError, ImportError, OSError, AttributeError, TypeError) as error:
            cmds.warning("Research: cannot list workspace controls: {}".format(error))
    finally:
        combo.blockSignals(False)

    UI["scopeRoot"] = None
    UI["scopeTitle"] = ""
    UI["scopeGeneration"] = UI.get("scopeGeneration", 0) + 1
    UI["tree"].clear()
    ClearDetail()
    UI["sourceResults"].clear()
    UI["sourceMatches"] = []
    UI["originalModule"] = ""
    print("Loaded {} windows / dock panels".format(combo.count() - 1))


def GetUIDisplay(widget):
    """Visible label of a QWidget. Model item data is handled separately."""
    try:
        if isinstance(widget, QtWidgets.QLineEdit):
            return widget.placeholderText() or widget.text()
        if isinstance(widget, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            return widget.placeholderText() or widget.toPlainText()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentText()
        if isinstance(widget, QtWidgets.QAbstractButton):
            return (widget.text() or widget.toolTip() or
                    widget.accessibleName() or widget.whatsThis())
        if isinstance(widget, QtWidgets.QLabel):
            return widget.text()
        if isinstance(widget, QtWidgets.QGroupBox):
            return widget.title()
        if isinstance(widget, QtWidgets.QTabWidget):
            index = widget.currentIndex()
            return widget.tabText(index) if index >= 0 else ""
        if isinstance(widget, QtWidgets.QTabBar):
            index = widget.currentIndex()
            return widget.tabText(index) if index >= 0 else ""
        if isinstance(widget, QtWidgets.QAbstractSpinBox):
            return widget.text()
        if isinstance(widget, QtWidgets.QProgressBar):
            return str(widget.value())
        if isinstance(widget, QtWidgets.QWidget):
            return (widget.windowTitle() or widget.accessibleName() or
                    widget.toolTip() or widget.whatsThis())
    except (RuntimeError, ReferenceError, AttributeError, TypeError):
        pass
    return ""


def GetQtDataEntries(widget, limit=250):
    """Inspect data owned by Qt views, tabs, combo items, actions and scenes.

    Entries are snapshots; no clicks, events, imports or scene changes.
    Caps on visited rows/columns/depth avoid traversing giant Qt models.
    """
    entries = []

    def add(name, kind, value):
        if len(entries) >= limit or value is None:
            return
        try:
            value = str(value).strip()
        except (RuntimeError, ReferenceError, ValueError, TypeError):
            return
        if value:
            entries.append({"name": name, "type": kind, "text": value[:3000]})

    try:
        if isinstance(widget, QtWidgets.QAbstractItemView):
            model = widget.model()
            if model is not None:
                for col in range(min(max(0, model.columnCount()), 12)):
                    add("Header[{}]".format(col), "Model Header",
                        model.headerData(col, QtCore.Qt.Horizontal,
                                         QtCore.Qt.DisplayRole))

                # BFS visits visible/proxy model rows, including nested tree rows.
                queue = [(QtCore.QModelIndex(), (), 0)]
                inspected = 0
                while queue and inspected < limit and len(entries) < limit:
                    parent, path, depth = queue.pop(0)
                    row_count = min(max(0, model.rowCount(parent)), 150)
                    col_count = min(max(1, model.columnCount(parent)), 8)
                    for row in range(row_count):
                        if inspected >= limit or len(entries) >= limit:
                            break
                        inspected += 1
                        indices = [model.index(row, col, parent)
                                   for col in range(col_count)]
                        values = []
                        for col, index in enumerate(indices):
                            if not index.isValid():
                                continue
                            display = model.data(index, QtCore.Qt.DisplayRole)
                            if display is None or str(display) == "":
                                display = model.data(index, QtCore.Qt.ToolTipRole)
                            if display is None or str(display) == "":
                                display = model.data(index, QtCore.Qt.UserRole)
                            if display is not None and str(display).strip():
                                values.append("{}: {}".format(col, display))
                        row_path = path + (row,)
                        path_text = "/".join(str(n) for n in row_path)
                        if values:
                            add("Row[{}]".format(path_text), "Model Item",
                                " | ".join(values))
                            entries[-1]["path"] = tuple(row_path)
                        if depth < 5 and indices and indices[0].isValid():
                            if model.hasChildren(indices[0]):
                                queue.append((indices[0], row_path, depth + 1))

        if isinstance(widget, QtWidgets.QComboBox):
            for index in range(min(widget.count(), limit)):
                add("Combo[{}]".format(index), "Combo Item",
                    widget.itemText(index))

        if isinstance(widget, QtWidgets.QTabBar):
            for index in range(min(widget.count(), limit)):
                add("Tab[{}]".format(index), "Tab Text",
                    widget.tabText(index) or widget.tabToolTip(index))

        if isinstance(widget, QtWidgets.QGraphicsView):
            scene = widget.scene()
            if scene is not None:
                for index, obj in enumerate(scene.items()[:limit]):
                    if isinstance(obj, QtWidgets.QGraphicsTextItem):
                        add("Graphics[{}]".format(index), "Graphics Text",
                            obj.toPlainText())
                    elif isinstance(obj, QtWidgets.QGraphicsSimpleTextItem):
                        add("Graphics[{}]".format(index), "Graphics Text",
                            obj.text())

        for index, action in enumerate(widget.actions()[:limit]):
            add("Action[{}]".format(index), "QAction",
                action.text() or action.toolTip() or action.whatsThis())

    except (RuntimeError, ReferenceError, AttributeError, TypeError, ValueError) as error:
        cmds.warning("GetQtDataEntries: {}".format(error))

    return entries


# ============================================================
# QT MODEL / CUSTOM WIDGET READ-ONLY INSPECTOR
# ============================================================

def _ReadQtShort(value, limit=500):
    """Bound output; avoid materializing arbitrary large objects."""
    if value is None:
        return "None"
    try:
        result = repr(value)
    except Exception as error:
        result = "<unrepresentable {}: {}>".format(type(value).__name__, error)
    return result[:limit] + ("..." if len(result) > limit else "")


def _ReadQtRoleMap(model):
    names = {
        int(QtCore.Qt.DisplayRole): "DisplayRole",
        int(QtCore.Qt.EditRole): "EditRole",
        int(QtCore.Qt.ToolTipRole): "ToolTipRole",
        int(QtCore.Qt.StatusTipRole): "StatusTipRole",
        int(QtCore.Qt.WhatsThisRole): "WhatsThisRole",
        int(QtCore.Qt.DecorationRole): "DecorationRole",
        int(QtCore.Qt.CheckStateRole): "CheckStateRole",
        int(QtCore.Qt.AccessibleTextRole): "AccessibleTextRole",
        int(QtCore.Qt.AccessibleDescriptionRole): "AccessibleDescriptionRole",
    }
    for offset in range(33):
        names[int(QtCore.Qt.UserRole) + offset] = "UserRole+{}".format(offset)
    try:
        for key, name in model.roleNames().items():
            try:
                label = bytes(name).decode("utf-8", errors="replace")
            except (AttributeError, ValueError, TypeError):
                label = str(name)
            role = int(key)
            names[role] = "{} ({})".format(names.get(role, "Role"), label)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return names


def _ReadQtObjectReport(obj, lines, prefix=""):
    """Inspect the object's own Qt/Python metadata without invoking behavior."""
    cls = type(obj)
    lines.append("{}Python class: {}.{}".format(prefix, cls.__module__, cls.__name__))
    if isinstance(obj, QtCore.QObject):
        lines.append("{}Qt class: {}".format(prefix, obj.metaObject().className()))
        lines.append("{}objectName: {}".format(prefix, _ReadQtShort(obj.objectName())))
        try:
            for name in list(obj.dynamicPropertyNames())[:40]:
                name = bytes(name).decode("utf-8", errors="replace")
                if any(secret in name.lower() for secret in ("password", "secret", "token", "credential")):
                    continue
                lines.append("{}dynamic[{}]: {}".format(
                    prefix, name, _ReadQtShort(obj.property(name))))
        except (AttributeError, RuntimeError, TypeError, ValueError) as error:
            lines.append("{}Dynamic property read failed: {}".format(prefix, error))
    try:
        attributes = vars(obj)
    except (AttributeError, RuntimeError, TypeError):
        attributes = {}
    if attributes:
        lines.append("{}Python instance fields (up to 50):".format(prefix))
        for name, value in list(attributes.items())[:50]:
            if any(secret in name.lower() for secret in ("password", "secret", "token", "credential")):
                continue
            if isinstance(value, (str, int, float, bool)):
                desc = _ReadQtShort(value)
            else:
                desc = "<{}>".format(type(value).__name__)
                if isinstance(value, (list, dict, set, tuple)):
                    desc += " len={}".format(len(value))
            lines.append("{}  {}: {}".format(prefix, name, desc))


def _ReadQtIndexReport(model, index, lines, label, roles):
    if not index.isValid():
        lines.append("{}: invalid QModelIndex".format(label))
        return
    lines.append("{} (row={}, column={}):".format(label, index.row(), index.column()))
    for role, role_name in sorted(roles.items()):
        try:
            value = model.data(index, role)
        except (RuntimeError, ReferenceError, TypeError, ValueError, AttributeError) as error:
            lines.append("  {}: <error {}>".format(role_name, error))
            continue
        if value is not None and value != "":
            lines.append("  {} [{}]: {}".format(
                role_name, role, _ReadQtShort(value)))


def _ReadQtModelReport(view, lines, entry=None):
    model = view.model()
    if model is None:
        lines.append("No model attached")
        return
    lines.append("\n--- Qt Model ---")
    _ReadQtObjectReport(model, lines)
    if isinstance(model, QtCore.QAbstractProxyModel):
        source_model = model.sourceModel()
        if source_model is not None:
            lines.append("\n--- Proxy source model ---")
            _ReadQtObjectReport(source_model, lines)
    roles = _ReadQtRoleMap(model)
    lines.append("Roles available for inspection: {}".format(
        ", ".join("{}={}".format(key, name) for key, name in sorted(roles.items()))))
    selected_index = None
    path = entry.get("path") if entry else None
    if path is not None:
        # Resolve a fresh QModelIndex rather than retaining potentially stale Qt handles.
        parent = QtCore.QModelIndex()
        for row in path:
            selected_index = model.index(int(row), 0, parent)
            if not selected_index.isValid():
                break
            parent = selected_index
        lines.append("Selected Research row path: {}".format(path))
    else:
        selected_index = view.currentIndex()
        if not selected_index.isValid():
            chosen = view.selectedIndexes()
            if chosen:
                selected_index = chosen[0]
    if selected_index is not None and selected_index.isValid():
        # Row may have multiple columns; report them all, with limits.
        parent = selected_index.parent()
        for col in range(min(model.columnCount(parent), 8)):
            index = model.index(selected_index.row(), col, parent)
            _ReadQtIndexReport(model, index, lines, "Selected column {}".format(col), roles)
    else:
        lines.append("No valid selected model row. Showing first few root items.")
        for row in range(min(model.rowCount(), 5)):
            _ReadQtIndexReport(model, model.index(row, 0), lines,
                               "Root row {}".format(row), roles)


def ReadUIData(*args):
    """Read selected NLTA Research widget/model item, present a copyable report."""
    item = UI.get("tree").currentItem() if UI.get("tree") else None
    if item is None:
        cmds.warning("Read: Select a widget or Model Item in UI Explorer first.")
        return
    widget = item.data(0, QtCore.Qt.UserRole)
    entry = item.data(0, QtCore.Qt.UserRole + 1)
    if widget is None:
        return
    try:
        lines = ["NLTA RESEARCH - QT DATA READ (read only)",
                 "Selected: {} / {}".format(item.text(0), item.text(1)),
                 "Display: {}".format(item.data(2, QtCore.Qt.UserRole) or item.text(2)),
                 ""]
        _ReadQtObjectReport(widget, lines)
        if isinstance(widget, QtWidgets.QAbstractItemView):
            _ReadQtModelReport(widget, lines, entry)
        if isinstance(widget, QtWidgets.QWidget):
            lines.append("\n--- Visible text descendants (up to 80) ---")
            count = 0
            for child in widget.findChildren(QtWidgets.QWidget):
                if child.window() != widget.window():
                    continue
                if count >= 80:
                    break
                if isinstance(child, QtWidgets.QLineEdit):
                    # Never inspect hidden/password input contents.
                    if child.echoMode() == QtWidgets.QLineEdit.Password:
                        continue
                content = GetUIDisplay(child)
                if content:
                    count += 1
                    lines.append("{} [{}]: {}".format(
                        child.objectName() or "(Unnamed)",
                        child.metaObject().className(),
                        _ReadQtShort(content)))
        report = "\n".join(lines)
    except (RuntimeError, ReferenceError, AttributeError, ValueError, TypeError) as error:
        cmds.warning("Read failed: {}".format(error))
        return

    dialog = QtWidgets.QDialog(UI.get("widget"))
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.setWindowTitle("NLTA Research / Read Qt Data")
    dialog.resize(900, 640)
    layout = QtWidgets.QVBoxLayout(dialog)
    field = QtWidgets.QPlainTextEdit(dialog)
    field.setReadOnly(True)
    field.setPlainText(report)
    layout.addWidget(field)
    controls = QtWidgets.QHBoxLayout()
    copy = QtWidgets.QPushButton("Copy Report", dialog)
    close = QtWidgets.QPushButton("Close", dialog)
    copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(report))
    close.clicked.connect(dialog.close)
    controls.addWidget(copy)
    controls.addWidget(close)
    layout.addLayout(controls)
    dialog.show()
    UI["readDialog"] = dialog
    return report


def ClearDetail():
    for key in ("name", "type", "showText", "windowName", "parentName",
                "module", "moduleFile", "rootPath", "widgetState"):
        field = UI.get(key)
        if field is not None:
            field.clear()


def LoadHierarchy(*args):
    tree = UI["tree"]
    UI["scopeRoot"] = None
    UI["scopeTitle"] = ""
    generation = UI["scopeGeneration"] = UI.get("scopeGeneration", 0) + 1
    tree.clear()
    ClearDetail()
    UI["sourceResults"].clear()
    UI["sourceMatches"] = []
    UI["originalModule"] = ""

    target = UI["window"].currentData()
    if target is None:
        return
    if isinstance(target, str) and target.startswith("workspaceControl:"):
        try:
            helper = _LoadResearchHelper()
            name = target[len(helper.WORKSPACE_PREFIX):]
            helper.workspace_control_widget(name, activate=True)
            # Let Maya finish deferred UI creation after restoring the tab.
            state = UI
            QtCore.QTimer.singleShot(0, lambda: _WithResearchUI(
                state, _LoadWorkspaceHierarchy, target, generation))
        except (RuntimeError, ReferenceError, TypeError, ValueError, OSError, ImportError) as error:
            cmds.warning("Research: cannot open dock: {}".format(error))
        return
    _PopulateHierarchy(target, target.windowTitle())


def _LoadWorkspaceHierarchy(scope, generation):
    try:
        if UI.get("scopeGeneration") != generation or UI["window"].currentData() != scope:
            return
        root = _LoadResearchHelper().window_scope(scope)
        _PopulateHierarchy(root, scope)
    except (RuntimeError, ReferenceError, TypeError, ValueError, OSError, ImportError) as error:
        cmds.warning("Research: cannot load dock: {}".format(error))


def _ScopeWidgetVisible(widget):
    """Match the helper visibility rule without loading it for every tree row."""
    root = UI.get("scopeRoot")
    if root is not None and UI.get("scopeTitle", "").startswith("workspaceControl:"):
        return widget == root or (root.isAncestorOf(widget) and widget.isVisibleTo(root))
    return widget.isVisible()


def WidgetState(widget):
    """Current Qt state relative to the selected dock, not its active tab."""
    try:
        if widget is None:
            return "Unavailable"
        if not _ScopeWidgetVisible(widget):
            return "Hidden"
        if not widget.isEnabled():
            return "Disabled"
        return "Visible"
    except (RuntimeError, ReferenceError, AttributeError, TypeError):
        return "Unavailable"


def _PopulateHierarchy(window, scope):
    tree = UI["tree"]
    UI["scopeRoot"] = window
    UI["scopeTitle"] = scope
    if UI.get("windowName") is not None:
        UI["windowName"].setText(scope)

    def AddWidget(widget, parentItem=None):
        try:
            name = widget.objectName() or "(Unnamed)"
            widgetType = widget.metaObject().className()
            display = str(GetUIDisplay(widget)).replace("\n", " ")
            values = [name, widgetType, display[:150], WidgetState(widget)]
            item = QtWidgets.QTreeWidgetItem(
                tree if parentItem is None else parentItem, values
            )
            item.setData(0, QtCore.Qt.UserRole, widget)
            item.setData(2, QtCore.Qt.UserRole, display)

            # Model rows / tab titles / graphics text are NOT QWidget children.
            # Show them as research-only entries under their owning QWidget.
            for entry in GetQtDataEntries(widget):
                childItem = QtWidgets.QTreeWidgetItem(item, [
                    entry["name"], entry["type"],
                    entry["text"].replace("\n", " ")[:150], ""
                ])
                childItem.setData(0, QtCore.Qt.UserRole, widget)
                childItem.setData(0, QtCore.Qt.UserRole + 1, entry)
                childItem.setData(2, QtCore.Qt.UserRole, entry["text"])

            for child in widget.children():
                if isinstance(child, QtWidgets.QWidget) and not child.isWindow():
                    AddWidget(child, item)
        except (RuntimeError, ReferenceError, TypeError):
            return

    AddWidget(window)
    tree.expandToDepth(1)
    FindUI()


def FindUI(*args):
    """Filter the existing UI tree using literal Name / Show Text."""
    tree = UI.get("tree")
    search = UI.get("search")
    typeFilter = UI.get("typeFilter")
    if tree is None or search is None or typeFilter is None:
        return

    # Quotes are literal. Never evaluate or parse the user's search string.
    keyword = search.text().strip().casefold()
    selectedType = typeFilter.currentText()
    active_filter = UI.get("activeOnly")
    active_only = active_filter is not None and active_filter.isChecked()
    state_cache = {}
    typeMap = {
        "Button": (QtWidgets.QAbstractButton,),
        "Input": (QtWidgets.QLineEdit, QtWidgets.QTextEdit,
                  QtWidgets.QPlainTextEdit, QtWidgets.QSpinBox,
                  QtWidgets.QDoubleSpinBox),
        "ComboBox": (QtWidgets.QComboBox,),
        "CheckBox": (QtWidgets.QCheckBox,),
        "RadioButton": (QtWidgets.QRadioButton,),
        "Label": (QtWidgets.QLabel,),
    }

    def MatchType(widget):
        if selectedType == "All Widgets":
            return True
        if widget is None:
            return False
        try:
            if selectedType == "Button":
                return (isinstance(widget, QtWidgets.QAbstractButton) and
                        not isinstance(widget, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)))
            if selectedType == "Layout":
                return (isinstance(widget, QtWidgets.QWidget) and
                        any(isinstance(child, QtWidgets.QWidget)
                            for child in widget.children()))
            if selectedType == "Other":
                return not any(isinstance(widget, classes)
                               for classes in typeMap.values())
            return isinstance(widget, typeMap.get(selectedType, ()))
        except (RuntimeError, ReferenceError):
            # Window was closed/rebuilt; its Qt wrapper may be invalid.
            return False

    def MatchesRowLabel(item, widget):
        # A textless icon can be identified by its sibling row caption.
        if not keyword or not isinstance(widget, QtWidgets.QAbstractButton):
            return False
        if item.data(0, QtCore.Qt.UserRole + 1):
            return False
        parent = item.parent()
        if parent is None:
            return False
        for i in range(parent.childCount()):
            sibling = parent.child(i)
            if sibling.data(0, QtCore.Qt.UserRole + 1):
                continue
            if isinstance(sibling.data(0, QtCore.Qt.UserRole), QtWidgets.QLabel):
                text = str(sibling.data(2, QtCore.Qt.UserRole) or sibling.text(2)).casefold()
                if keyword in text:
                    return True
        return False

    def FilterItem(item):
        # Use the cached tree text, not widget.text(), so the filter
        # never calls a potentially deleted widget just to search text.
        try:
            name = item.text(0).casefold()
            display = str(item.data(2, QtCore.Qt.UserRole) or item.text(2)).casefold()
            widget = item.data(0, QtCore.Qt.UserRole)
            key = id(widget)
            if key not in state_cache:
                state_cache[key] = WidgetState(widget)
            state = state_cache[key]
            if not item.data(0, QtCore.Qt.UserRole + 1):
                item.setText(3, state)
            matched = (not keyword or keyword in name or keyword in display or
                       MatchesRowLabel(item, widget))
            matched = matched and MatchType(widget)
            if active_only:
                matched = matched and state == "Visible"

            childMatch = False
            for i in range(item.childCount()):
                if FilterItem(item.child(i)):
                    childMatch = True

            visible = matched or childMatch
            item.setHidden(not visible)
            if childMatch and (keyword or selectedType != "All Widgets"):
                item.setExpanded(True)
            return visible
        except (RuntimeError, ReferenceError):
            return False

    tree.setUpdatesEnabled(False)
    try:
        for i in range(tree.topLevelItemCount()):
            FilterItem(tree.topLevelItem(i))
        current = tree.currentItem()
        if active_only and current is not None and (
                current.isHidden() or WidgetState(current.data(0, QtCore.Qt.UserRole)) != "Visible"):
            tree.setCurrentItem(None)
            tree.clearSelection()
    finally:
        tree.setUpdatesEnabled(True)


def GetRootPath(moduleFile):
    if not moduleFile:
        return ""
    try:
        modulePath = Path(moduleFile).resolve()
    except (OSError, ValueError):
        return ""
    matches = []
    for path in sys.path:
        try:
            root = Path(path or os.getcwd()).resolve()
            if root.is_dir():
                modulePath.relative_to(root)
                matches.append(root)
        except (ValueError, OSError):
            continue
    return str(max(matches, key=lambda p: len(p.parts))) if matches else ""


def InspectUI(*args):
    global UI
    for key in ("showText", "windowName", "module", "moduleFile", "rootPath", "widgetState"):
        field = UI.get(key)
        if field is not None:
            field.clear()

    item = UI["tree"].currentItem()
    if item is None:
        return
    widget = item.data(0, QtCore.Qt.UserRole)
    if widget is None:
        return

    try:
        extra = item.data(0, QtCore.Qt.UserRole + 1)
        state = WidgetState(widget)
        if not extra:
            item.setText(3, state)
        window = widget.window()
        moduleName = type(widget).__module__
        moduleObj = sys.modules.get(moduleName)
        moduleFile = getattr(moduleObj, "__file__", "") or "" if moduleObj else ""

        # Generic PySide widgets are often owned by a Python custom widget.
        # Use the nearest owning Python subclass to locate the source module.
        if not moduleFile or moduleName.startswith(("PySide", "shiboken")):
            owner = widget.parentWidget()
            while owner is not None:
                candidateName = type(owner).__module__
                candidateModule = sys.modules.get(candidateName)
                candidateFile = (getattr(candidateModule, "__file__", "") or ""
                                 if candidateModule else "")
                if (candidateFile and os.path.isfile(candidateFile) and
                        not candidateName.startswith(("PySide", "shiboken"))):
                    moduleName, moduleFile = candidateName, candidateFile
                    break
                owner = owner.parentWidget()

        UI["originalModule"] = moduleName
        values = {
            "showText": extra["text"] if extra else str(GetUIDisplay(widget)),
            "windowName": UI.get("scopeTitle") or (window.windowTitle() if window else ""),
            "module": moduleName,
            "moduleFile": moduleFile,
            "rootPath": GetRootPath(moduleFile),
            "widgetState": state if not extra else "Owner: " + state,
        }
        for key, value in values.items():
            if key in UI:
                UI[key].setText(str(value))
    except (RuntimeError, ReferenceError, AttributeError, TypeError) as error:
        cmds.warning("InspectUI failed: {}".format(error))


def FindSource(*args):
    rootPath = UI["rootPath"].text().strip()
    showText = UI["showText"].text().strip()
    tree = UI["sourceResults"]
    tree.clear()
    UI["sourceMatches"] = []

    if not os.path.isdir(rootPath):
        cmds.warning("FindSource: Invalid Root Path.")
        return []
    if not showText:
        cmds.warning("FindSource: Show Text is empty.")
        return []

    keyword = showText.encode("utf-8")  # case-sensitive bytes search
    matches = []
    scanned = skipped = 0
    skipFolders = {".git", ".svn", ".idea", ".vs", "__pycache__", "node_modules"}

    for folder, dirs, files in os.walk(rootPath):
        dirs[:] = [d for d in dirs if d.casefold() not in skipFolders
                   and not os.path.islink(os.path.join(folder, d))]
        for filename in files:
            path = os.path.join(folder, filename)
            if os.path.islink(path):
                skipped += 1
                continue
            try:
                with open(path, "rb") as stream:
                    scanned += 1
                    for lineNumber, rawLine in enumerate(stream, 1):
                        if keyword not in rawLine:
                            continue
                        binary = b"\x00" in rawLine
                        matches.append({
                            "file": path,
                            "line": None if binary else lineNumber,
                            "text": ("FOUND IN BINARY" if binary else
                                     rawLine.decode("utf-8", errors="replace").strip())
                        })
                        if binary:
                            break
            except (OSError, ValueError):
                skipped += 1

    UI["sourceMatches"] = matches
    # Temporarily suspend UI repaints while loading large result sets.
    tree.setUpdatesEnabled(False)
    try:
        for match in matches:
            path, line, content = match["file"], match["line"], match["text"]
            item = QtWidgets.QTreeWidgetItem(tree, [
                os.path.basename(path),
                str(line) if line is not None else "Binary",
                content[:300]
            ])
            item.setData(0, QtCore.Qt.UserRole, match)
            item.setToolTip(0, path)
            item.setToolTip(2, content)
    finally:
        tree.setUpdatesEnabled(True)

    matchedFiles = len({item["file"] for item in matches})
    print("FindSource: {} matches across {} files (scanned {}, skipped {})".format(
        len(matches), matchedFiles, scanned, skipped
    ))
    return matches


def OpenModuleFolder(*args):
    import subprocess
    moduleFile = UI["moduleFile"].text().strip()
    if not os.path.isfile(moduleFile):
        cmds.warning("Module File not found: {}".format(moduleFile))
        return
    if os.name == "nt":
        subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(moduleFile)])
    else:
        cmds.warning("Open Module Folder currently supports Windows Explorer only.")


def OpenSourceResult(item, column):
    match = item.data(0, QtCore.Qt.UserRole)
    if not match:
        return
    path, line = match["file"], match["line"]
    if not os.path.isfile(path):
        cmds.warning("Source file not found: {}".format(path))
        return
    try:
        NLTA_General.OpenSublime("{}:{}".format(path, line) if line else path)
    except Exception as error:
        cmds.warning("Cannot open source: {}".format(error))


def SourcePathFromText(text):
    """Read a direct source path or Maya's Launching diagnostic as plain text."""
    value = str(text or "").strip()
    if value.startswith("//"):
        value = value[2:].strip()
    if value.lower().startswith("launching:"):
        value = value[len("launching:"):].strip()
    value = value.strip('"').strip("'").strip()
    # A source path is data, never a MEL command or a Python string literal.
    if not value.lower().endswith((".py", ".pyw", ".mel", ".ui")):
        return ""
    value = os.path.expanduser(os.path.expandvars(value))
    if not os.path.isabs(value):
        return ""
    return os.path.normpath(value)


def OpenModuleSource(*args):
    """Open the resolved file without importing or executing it."""
    moduleFile = UI["moduleFile"].text().strip()
    path = SourcePathFromText(moduleFile) or moduleFile
    if not os.path.isfile(path):
        cmds.warning("Source file not found: {}".format(path))
        return
    try:
        NLTA_General.OpenSublime(path)
    except Exception as error:
        cmds.warning("Cannot open source: {}".format(error))


def UpdateModuleFile(*args):
    import sys
    import importlib.machinery
    moduleName = UI["module"].text().strip()
    directPath = SourcePathFromText(moduleName)
    if directPath:
        UI["moduleFile"].setText(directPath)
        if os.path.isfile(directPath):
            UI["rootPath"].setText(GetRootPath(directPath) or os.path.dirname(directPath))
        return
    if moduleName.startswith(("from ", "import ")):
        return  # Import statements are resolved by Locate Import
    UI["moduleFile"].clear()
    if not moduleName:
        return
    # Module already loaded
    moduleObj = sys.modules.get(moduleName)
    moduleFile = getattr(moduleObj, "__file__", "") if moduleObj else ""
    # Resolve without importing customer code
    if not moduleFile:
        try:
            paths = None
            fullname = ""
            for part in moduleName.split("."):
                fullname = part if not fullname else fullname + "." + part
                loaded = sys.modules.get(fullname)
                if loaded is not None and hasattr(loaded, "__path__"):
                    paths = list(loaded.__path__)
                    continue
                spec = importlib.machinery.PathFinder.find_spec(
                    fullname, paths
                )

                if spec is None:
                    break

                if fullname == moduleName:
                    moduleFile = spec.origin or ""

                paths = list(spec.submodule_search_locations or [])

        except (ImportError, ValueError, AttributeError, TypeError):
            pass

    if moduleFile in ("built-in", "frozen"):
        moduleFile = ""

    UI["moduleFile"].setText(moduleFile or "")



def LocateImport(*args):
    """Resolve 'from ..package import SYMBOL' without executing customer code.

    Uses the last selected widget's original module as the relative-import anchor.
    Keeps Root Path unchanged; results are candidates from static source analysis.
    """
    raw = UI["module"].text().strip()
    baseModule = UI.get("originalModule", "")
    resultTree = UI["sourceResults"]
    resultTree.clear()
    UI["sourceMatches"] = []

    try:
        parsed = ast.parse(raw)
        if len(parsed.body) != 1 or not isinstance(parsed.body[0], ast.ImportFrom):
            cmds.warning("Locate Import: enter 'from ... import NAME'.")
            return []
        statement = parsed.body[0]
    except SyntaxError as error:
        cmds.warning("Locate Import: invalid statement: {}".format(error))
        return []

    if not statement.names or any(a.name == "*" for a in statement.names):
        cmds.warning("Locate Import: specify one or more explicit names.")
        return []

    if statement.level:
        if not baseModule:
            cmds.warning("Locate Import: select a UI first to anchor relative imports.")
            return []
        baseObj = sys.modules.get(baseModule)
        package = baseModule if getattr(baseObj, "__path__", None) is not None else baseModule.rpartition(".")[0]
        try:
            moduleName = importlib.util.resolve_name(
                "." * statement.level + (statement.module or ""), package
            )
        except (ImportError, ValueError) as error:
            cmds.warning("Locate Import: {}".format(error))
            return []
    else:
        moduleName = statement.module or ""

    if not moduleName:
        cmds.warning("Locate Import: module name not found.")
        return []

    def find_module(fullname):
        """Return (file, package_paths) from sys.modules/PathFinder, no import."""
        paths = None
        current = ""
        final_file = ""
        for segment in fullname.split("."):
            current = segment if not current else current + "." + segment
            loaded = sys.modules.get(current)
            if loaded is not None:
                loaded_file = getattr(loaded, "__file__", None)
                loaded_paths = getattr(loaded, "__path__", None)
                if loaded_file or loaded_paths is not None:
                    final_file = loaded_file or ""
                    paths = list(loaded_paths) if loaded_paths is not None else None
                    continue
            spec = importlib.machinery.PathFinder.find_spec(current, paths)
            if spec is None:
                return "", None
            final_file = spec.origin or ""
            paths = list(spec.submodule_search_locations) if spec.submodule_search_locations is not None else None
        return final_file, paths

    def definitions(module, symbol, seen=None, depth=0):
        """Return candidate file/line definitions, including simple re-exports."""
        seen = set() if seen is None else seen
        key = (module, symbol)
        if key in seen or depth > 6:
            return []
        seen.add(key)
        file, pkg_paths = find_module(module)
        found = []
        if file and Path(file).suffix.lower() == ".py" and os.path.isfile(file):
            try:
                code = Path(file).read_text(encoding="utf-8-sig", errors="replace")
                tree = ast.parse(code, filename=file)
            except (OSError, SyntaxError, UnicodeError):
                tree = None
            if tree is not None:
                for node in tree.body:
                    match = False
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        match = node.name == symbol
                    elif isinstance(node, ast.Assign):
                        match = any(isinstance(t, ast.Name) and t.id == symbol for t in node.targets)
                    elif isinstance(node, ast.AnnAssign):
                        match = isinstance(node.target, ast.Name) and node.target.id == symbol
                    elif isinstance(node, ast.ImportFrom):
                        for alias in node.names:
                            if (alias.asname or alias.name) != symbol:
                                continue
                            package = module if Path(file).name == "__init__.py" else module.rpartition(".")[0]
                            try:
                                origin = (importlib.util.resolve_name(
                                    "." * node.level + (node.module or ""), package
                                ) if node.level else node.module or "")
                                if origin:
                                    found.extend(definitions(origin, alias.name, seen, depth + 1))
                            except (ImportError, ValueError):
                                pass
                            match = True
                    elif isinstance(node, ast.Import):
                        match = any((a.asname or a.name.split(".")[0]) == symbol for a in node.names)
                    if match:
                        found.append({
                            "file": file, "line": node.lineno,
                            "text": (ast.get_source_segment(code, node) or symbol).splitlines()[0],
                            "status": "candidate"
                        })
        # 'from package import symbol' may refer to package/symbol.py
        if pkg_paths:
            subfile, _ = find_module(module + "." + symbol)
            if subfile and os.path.isfile(subfile):
                found.append({"file": subfile, "line": 1,
                              "text": "Submodule {}.{}".format(module, symbol),
                              "status": "candidate"})
        return found

    try:
        moduleFile, _ = find_module(moduleName)
        if moduleFile and os.path.isfile(moduleFile):
            UI["moduleFile"].setText(moduleFile)
        else:
            UI["moduleFile"].clear()
        # Root Path intentionally stays unchanged.
        matches = []
        for alias in statement.names:
            matches.extend(definitions(moduleName, alias.name))
    except (ImportError, AttributeError, TypeError, ValueError, OSError) as error:
        cmds.warning("Locate Import failed: {}".format(error))
        return []

    unique = []
    seen_matches = set()
    for match in matches:
        key = (match["file"], match["line"], match["text"])
        if key not in seen_matches:
            seen_matches.add(key)
            unique.append(match)
    UI["sourceMatches"] = unique
    for match in unique:
        item = QtWidgets.QTreeWidgetItem(resultTree, [
            os.path.basename(match["file"]), str(match["line"]), match["text"][:300]
        ])
        item.setData(0, QtCore.Qt.UserRole, match)
        item.setToolTip(0, match["file"])
    if not unique:
        cmds.warning("Locate Import: module found or checked, but no static definition identified.")
    return unique

# ============================================================
# UI CODE GENERATOR / SCRIPT WORKSPACE
# ============================================================

def ResearchDataDirectory():
    # <root>/<Research parent>/Research.py -> <root>/Data/Research
    return Path(__file__).resolve().parent.parent / "Data" / "Research"


def ScriptRegistryPath():
    return ResearchDataDirectory() / "script_files.json"


def LoadScriptRegistry():
    path = ScriptRegistryPath()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, str)]
    except (OSError, ValueError, UnicodeError) as error:
        cmds.warning("Cannot read Research script registry: {}".format(error))
    return []


def RegisterScript(path):
    path = str(Path(path).resolve())
    registry = LoadScriptRegistry()
    if path not in registry:
        registry.append(path)
        folder = ResearchDataDirectory()
        folder.mkdir(parents=True, exist_ok=True)
        file = ScriptRegistryPath()
        temporary = file.with_suffix(".tmp")
        temporary.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(file)


def WidgetKind(widget):
    if isinstance(widget, QtWidgets.QLineEdit):
        return "QLineEdit"
    if isinstance(widget, QtWidgets.QTextEdit):
        return "QTextEdit"
    if isinstance(widget, QtWidgets.QPlainTextEdit):
        return "QPlainTextEdit"
    if isinstance(widget, QtWidgets.QComboBox):
        return "QComboBox"
    if isinstance(widget, QtWidgets.QCheckBox):
        return "QCheckBox"
    if isinstance(widget, QtWidgets.QRadioButton):
        return "QRadioButton"
    if isinstance(widget, QtWidgets.QAbstractButton):
        return "QAbstractButton"
    if isinstance(widget, QtWidgets.QLabel):
        return "QLabel"
    if isinstance(widget, QtWidgets.QAbstractSpinBox):
        return "QAbstractSpinBox"
    return "QWidget"


def AdjacentLabel(widget):
    """Best-effort label: buddy, form layout or preceding widget.
    Never claim an ambiguous relationship is certain.
    """
    parent = widget.parentWidget()
    if parent is None:
        return None
    try:
        labels = [w for w in parent.findChildren(QtWidgets.QLabel)
                  if w.buddy() is widget]
        if len(labels) == 1:
            return labels[0]
        layout = parent.layout()
        if isinstance(layout, QtWidgets.QFormLayout):
            for row in range(layout.rowCount()):
                field = layout.itemAt(row, QtWidgets.QFormLayout.FieldRole)
                label = layout.itemAt(row, QtWidgets.QFormLayout.LabelRole)
                if field and field.widget() is widget and label and label.widget():
                    return label.widget()
        if layout:
            for i in range(layout.count()):
                part = layout.itemAt(i)
                if part and part.widget() is widget and i > 0:
                    before = layout.itemAt(i - 1)
                    if before and before.widget():
                        return before.widget()
        siblings = [w for w in parent.children() if isinstance(w, QtWidgets.QWidget)]
        if widget in siblings and siblings.index(widget) > 0:
            return siblings[siblings.index(widget) - 1]
    except (RuntimeError, AttributeError, TypeError):
        pass
    return None


def SelectedTab():
    """Return a selected Tab Text entry, not the currently active tab label."""
    tree = UI.get("tree")
    item = tree.currentItem() if tree is not None else None
    if item is None:
        return None, ""
    widget = item.data(0, QtCore.Qt.UserRole)
    entry = item.data(0, QtCore.Qt.UserRole + 1)
    if (isinstance(widget, QtWidgets.QTabBar) and isinstance(entry, dict)
            and entry.get("type") == "Tab Text"):
        return widget, entry.get("text", "")
    return None, ""


def ClickSelectedTab(*args):
    """Perform only the explicit tab click requested in UI Explorer."""
    try:
        widget, title = SelectedTab()
        if widget is None or not title:
            cmds.warning("Click: select a Tab Text entry in UI Explorer.")
            return
        # Load the shipped helper directly, not a stale script-local copy.
        path = HelperSourcePath()
        spec = importlib.util.spec_from_file_location("_NLTA_ResearchTabHelper", str(path))
        helper = importlib.util.module_from_spec(spec)
        exec(compile(path.read_bytes(), str(path), "exec"), helper.__dict__)
        result = helper.select_tab(widget, title)
        print("NLTA Research: selected tab {!r}.".format(result))
        return result
    except (RuntimeError, ReferenceError, TypeError, ValueError, OSError, ImportError, AttributeError) as error:
        cmds.warning("Click Tab failed: {}".format(error))


def UniqueTargetName(widget):
    """Use objectName only when unique among matching widget types in the window."""
    name = widget.objectName()
    if not name:
        return ""
    window = UI.get("scopeRoot") or widget.window()
    kind = WidgetKind(widget)
    if isinstance(widget, QtWidgets.QTabBar):
        matching = [w for w in window.findChildren(QtWidgets.QTabBar)
                    if w.window() == window.window() and w.objectName() == name]
        if window is widget:
            matching.append(window)
    else:
        matching = [w for w in [window] + window.findChildren(QtWidgets.QWidget)
                    if w.window() == window.window() and w.objectName() == name and WidgetKind(w) == kind]
    return name if len(matching) == 1 else ""


_MUTABLE_GENERATOR_TYPES = {
    "QComboBox", "QLineEdit", "QTextEdit", "QPlainTextEdit", "QAbstractSpinBox",
}


def StableGeneratorAnchor(widget, previous, allow_following=False):
    """Check the exact helper locator before dropping mutable target text."""
    helper = _LoadResearchHelper()
    anchors = []
    if allow_following:
        anchors.extend(("following", label) for label in helper.following_labels(widget))
    anchors.extend(("previous", label) for label in
                   ([previous] if previous is not None else []) + helper.preceding(widget))
    seen = set()
    for side, anchor in anchors:
        if not isinstance(anchor, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
            continue
        anchor_type = WidgetKind(anchor)
        anchor_show = helper.widget_show(anchor)
        key = (anchor_type, anchor_show, side)
        if not anchor_show or key in seen:
            continue
        seen.add(key)
        try:
            found = helper.locate(UI.get("scopeTitle") or widget.window().windowTitle(), WidgetKind(widget),
                                  previous_type=anchor_type, previous_show=anchor_show,
                                  anchor_side=side)
            if found == widget:
                return key
        except RuntimeError:
            continue
    return None


def IconGeneratorLocator(widget, previous, target_show):
    """Build and verify a precise locator for an icon even if several match."""
    helper = _LoadResearchHelper()
    scope = UI.get("scopeTitle") or widget.window().windowTitle()
    parent = widget.parentWidget()
    options = {"target_class": widget.metaObject().className()}
    if parent is not None:
        options["parent_class"] = parent.metaObject().className()
    anchors = []
    for side, finder in (("following", helper.following_labels),
                         ("row", helper.row_labels), ("previous", helper.preceding)):
        try:
            anchors.extend((side, label) for label in finder(widget))
        except (RuntimeError, ReferenceError, TypeError, AttributeError):
            continue
    if previous is not None:
        anchors.append(("previous", previous))

    requests = []
    for side, anchor in anchors:
        if not isinstance(anchor, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
            continue
        show = helper.widget_show(anchor)
        if show:
            requests.append((WidgetKind(anchor), show, side, ""))
    # A tooltip can also provide a name when no adjacent label is available.
    if target_show:
        requests.append(("", "", "previous", target_show))
    # Last resort: exact widget/parent classes in the selected scope.
    if parent is not None:
        requests.append(("", "", "previous", ""))

    fallback = None
    for anchor_type, show, side, target_text in dict.fromkeys(requests):
        args = (scope, WidgetKind(widget), target_text, anchor_type, show)
        try:
            found = helper.find_candidates(*args, anchor_side=side, **options)
        except (RuntimeError, ReferenceError, TypeError, AttributeError, ValueError):
            continue
        if widget not in found:
            continue
        selected_options = dict(options)
        if len(found) > 1 and _ScopeWidgetVisible(widget):
            try:
                filters = {"visible_only": True}
                if widget.isEnabled():
                    filters["enabled_only"] = True
                active = helper.find_candidates(*args, anchor_side=side, **filters, **options)
                if widget in active and len(active) < len(found):
                    found = active
                    selected_options.update(filters)
            except (RuntimeError, ReferenceError, TypeError, AttributeError, ValueError):
                pass
        result = (anchor_type, show, side, target_text, selected_options)
        if len(found) == 1:
            return result
        # Use an explicit occurrence, never silently select the first match.
        selected_options.update(match_index=found.index(widget), match_count=len(found))
        # Prefer a semantic label over an unlabelled class-only fallback.
        rank = (not bool(show or target_text), len(found))
        if fallback is None or rank < fallback[0]:
            fallback = (rank, result)
    if fallback is not None:
        return fallback[1]
    print("Research icon locator: scope={!r}, class={!r}, parent={!r}, labels={!r}".format(
        scope, options["target_class"], options.get("parent_class", ""),
        [show for _, show, _, _ in requests if show][:8]))
    return None


def GeneratorActionValue(widget):
    """Default to the selected value, not an example or a mutable locator."""
    if isinstance(widget, QtWidgets.QComboBox):
        return "Select", widget.currentText()
    if isinstance(widget, QtWidgets.QLineEdit):
        if widget.echoMode() != QtWidgets.QLineEdit.Normal:
            return "Read", ""
        return "Fill", widget.text()
    if isinstance(widget, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
        return "Fill", widget.toPlainText()
    if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
        return "Set Value", str(widget.value())
    if isinstance(widget, QtWidgets.QRadioButton):
        return "Select", ""
    if isinstance(widget, QtWidgets.QAbstractButton):
        label = str(GetUIDisplay(widget)).strip().rstrip(".…").strip().casefold()
        if label == "browse":
            return "Browse File", ""
        if widget.isCheckable():
            return ("Check" if widget.isChecked() else "Uncheck"), ""
        return "Click", ""
    return "Read", ""


def _SetGeneratorAnchorSide(side):
    UI["genAnchorSide"] = side
    prefix = {"following": "Following", "row": "Row Label"}.get(side, "Previous")
    for key, suffix in (("genPrevTypeLabel", "Type"), ("genPrevShowLabel", "Show")):
        if UI.get(key) is not None:
            UI[key].setText(prefix + " " + suffix)


def UpdateGeneratorFromSelection(*args):
    fields = ("genPrevType", "genPrevShow", "genTargetType", "genTargetShow", "genTargetName")
    if not all(UI.get(k) is not None for k in fields):
        return
    item = UI["tree"].currentItem()
    target = item.data(0, QtCore.Qt.UserRole) if item else None
    for key in fields:
        UI[key].clear()
    _SetGeneratorAnchorSide("previous")
    UI["genLocatorOptions"] = {}
    UI["genLocatorSignature"] = None
    UI["genValue"].clear()
    UI["genOptional"].setChecked(False)
    UI["genConfirm"].setChecked(False)
    UI["genConfirmWindow"].clear()
    UI["genConfirmButton"].clear()
    tab, title = SelectedTab()
    if UI.get("click") is not None:
        UI["click"].setEnabled(UI.get("popupTarget") is None and tab is not None and bool(title))
    if target is None:
        return
    if tab is not None and title:
        UI["genTargetType"].setText("QTabBar")
        UI["genTargetShow"].setText(title)
        UI["genTargetName"].setText(UniqueTargetName(tab))
        UI["genMode"].setCurrentText("Get Action")
        UI["genAction"].setCurrentText("Click")
        UpdateGeneratorMode()
        return
    # Other model items and graphics snapshots are not QWidget targets.
    if item.data(0, QtCore.Qt.UserRole + 1):
        return
    try:
        previous = AdjacentLabel(target)
        previous_type = WidgetKind(previous) if previous is not None else ""
        previous_show = str(GetUIDisplay(previous)) if previous is not None else ""
        target_type = WidgetKind(target)
        target_name = UniqueTargetName(target)
        target_show = str(GetUIDisplay(target))
        if isinstance(target, QtWidgets.QLineEdit) and target.echoMode() != QtWidgets.QLineEdit.Normal:
            target_show = target.placeholderText()
        icon_button = isinstance(target, QtWidgets.QAbstractButton) and not target.text().strip()
        if icon_button and not target_name:
            try:
                locator = IconGeneratorLocator(target, previous, target_show)
            except (OSError, ImportError, AttributeError, RuntimeError, TypeError, ValueError) as error:
                locator = None
                cmds.warning("Research: icon locator error: {}".format(error))
            if locator is not None:
                previous_type, previous_show, side, target_show, options = locator
                _SetGeneratorAnchorSide(side)
                UI["genLocatorOptions"] = options
                if "match_index" in options:
                    print("Research: selected match {} / {} for {}.".format(
                        options["match_index"] + 1, options["match_count"], options["target_class"]))
            else:
                previous_type, previous_show = "", ""
                if not target_show:
                    cmds.warning("Research: icon could not be matched in the selected window/dock.")
        elif target_type in _MUTABLE_GENERATOR_TYPES:
            if target_name:
                target_show = ""
            else:
                try:
                    anchor = StableGeneratorAnchor(target, previous)
                except (OSError, ImportError, AttributeError, RuntimeError, TypeError, ValueError):
                    anchor = None
                if anchor is not None:
                    previous_type, previous_show, side = anchor
                    _SetGeneratorAnchorSide(side)
                    target_show = ""
                else:
                    cmds.warning("Research: no unique stable locator; Target Show may change.")
        UI["genPrevType"].setText(previous_type)
        UI["genPrevShow"].setText(previous_show)
        UI["genTargetType"].setText(target_type)
        UI["genTargetShow"].setText(target_show)
        UI["genTargetName"].setText(target_name)
        if UI.get("genLocatorOptions"):
            UI["genLocatorSignature"] = (previous_type, previous_show, target_type, target_show,
                                         target_name, UI.get("genAnchorSide"), UI.get("scopeTitle") or
                                         target.window().windowTitle())
        action, value = GeneratorActionValue(target)
        UI["genMode"].setCurrentText("Get Action")
        UI["genAction"].setCurrentText(action)
        UI["genValue"].setPlainText(value)
        UpdateGeneratorMode()
    except (RuntimeError, TypeError, AttributeError) as error:
        cmds.warning("Research: cannot prepare widget action: {}".format(error))


HELPER_FILENAME = "ResearchUIHelper.py"


def HelperSourcePath():
    # Source helper ships alongside Research.py; fallback to a known installed copy.
    return Path(__file__).resolve().with_name(HELPER_FILENAME)


def InstallScriptHelper(script_path):
    """Install the helper; upgrade only an exact known unmodified old copy."""
    source = HelperSourcePath()
    destination = Path(script_path).resolve().parent / HELPER_FILENAME
    if not source.is_file():
        raise RuntimeError("Missing helper next to Research.py: {}".format(source))
    if source.resolve() != destination.resolve():
        if not destination.exists():
            shutil.copy2(str(source), str(destination))
        else:
            # Git blob hash of the original helper, accounting for checkout EOLs.
            data = destination.read_bytes()
            lf = data.replace(b"\r\n", b"\n")
            old_hashes = {hashlib.sha1(b"blob %d\0" % len(blob) + blob).hexdigest()
                          for blob in (data, lf, lf.replace(b"\n", b"\r\n"))}
            known_helpers = {
                "3436994788312114699ba84830390040eaf6cb71",  # Original
                "66ca7df4434540946d55ff14b893235d40f6f51c",  # Named tabs
                "fc6cbfcf42194754d76eec0a0615b48335c4bf4f",  # Combo activation
                "3c52ffbb34953fc31a7cd5112140c5deca720c07",  # Browse File
                "7ca8a4e3e120230bfff71aa18c125c06849fa355",  # Object Name
                "472dfdcc954b8e131c0b4aa41010ab1f38113345",  # Confirm Dialog
                "507aff333ce77ce31649a73cd54a2a5b86ea0f06",  # Pre-workspace-control helper
                "6cdab2e598102a6ce996579a6202aa072f7d642e",  # Workspace control helper
                "5cc42f52a0f2decfcdb6418962766e68aeaa9501",  # Following-label icon helper
                "d1275796e342f71eaaacfba3a52630dde7995b18",  # Guarded occurrence helper
                "517e61ff2f2dcaa574c601395a5c28f27e0afa96",  # Visibility / enablement helper
                "89392eeb8de1994b1f200ed4a53b10f571bccb36",  # Close Window helper
            }
            if old_hashes & known_helpers:
                shutil.copy2(str(source), str(destination))
    return destination

def GenerateDoubleClickCode(params):
    """Generate self-contained, safe Qt Double Click code.

    Try the existing exact locator first.  When it fails with 0 candidates,
    resolve a subclass of the selected Qt type near the previous QLabel.
    Do not guess if a label/target is ambiguous.
    """
    locate_code = """_research_find = dict(\n{}\n)
_result_error = None
try:
    result = ResearchUIHelper.locate(**_research_find)
except RuntimeError as error:
    # A zero-candidate or multi-candidate result needs a safer Qt fallback.
    if (_research_find.get('target_name') or
            _research_find.get('anchor_side') in ('following', 'row') or
            _research_find.get('target_class') or 'match_index' in _research_find or
            'candidate' not in str(error).lower()):
        raise
    _result_error = str(error)
    result = None
""".format("\n".join(params))

    fallback_code = """
try:
    from PySide6 import QtCore, QtWidgets, QtTest
except ImportError:
    from PySide2 import QtCore, QtWidgets, QtTest


def _research_norm(value):
    return ' '.join(str(value or '').replace('&', '').strip().casefold().split())


def _research_display(widget):
    for name in ('text', 'title', 'windowTitle', 'placeholderText'):
        method = getattr(widget, name, None)
        if callable(method):
            try:
                value = method()
                if value:
                    return str(value)
            except (RuntimeError, TypeError):
                pass
    return ''


def _research_ancestry(widget):
    result = []
    current = widget
    while current is not None:
        result.append(current)
        current = current.parentWidget()
    return result


def _research_center_distance(first, second):
    point1 = first.mapToGlobal(first.rect().center())
    point2 = second.mapToGlobal(second.rect().center())
    return abs(point1.x() - point2.x()) + abs(point1.y() - point2.y())


def _research_window_match(actual, desired):
    a = _research_norm(actual)
    b = _research_norm(desired)
    if a == b:
        return True
    # Maya appends [*] for a dirty scene and changes its file/title suffix.
    strip_dirty = lambda s: s.replace('[*]', '')
    a, b = strip_dirty(a), strip_dirty(b)
    if a == b:
        return True
    # Compare scene name, not a generic "Autodesk Maya" prefix.
    a_scene = a.split(' - autodesk maya', 1)[0]
    b_scene = b.split(' - autodesk maya', 1)[0]
    return bool(a_scene and b_scene and a_scene == b_scene)


def _research_resolve(params):
    app = QtWidgets.QApplication.instance()
    if app is None:
        raise RuntimeError('Double Click: QApplication not running')
    title = params.get('window_title', '')
    if title.startswith('workspaceControl:'):
        root = ResearchUIHelper.window_scope(title)
    else:
        windows = [w for w in app.topLevelWidgets()
                   if w.isVisible() and _research_window_match(w.windowTitle(), title)]
        if not windows:
            titles = [w.windowTitle() for w in app.topLevelWidgets() if w.isVisible()]
            raise RuntimeError('Double Click: Window not found: {!r}. Visible windows: {!r}'.format(
                title, titles[:10]))
        if len(windows) != 1:
            raise RuntimeError('Double Click: {} matching windows; refine Window title'.format(len(windows)))
        root = windows[0]
    target_type = params.get('target_type') or 'QWidget'
    parent_type = params.get('previous_type') or 'QLabel'
    target_cls = getattr(QtWidgets, target_type, None)
    previous_cls = getattr(QtWidgets, parent_type, None)
    if target_cls is None or previous_cls is None:
        raise RuntimeError('Double Click: Unknown Qt class: {} / {}'.format(target_type, parent_type))
    target_text = _research_norm(params.get('target_show'))
    previous_text = _research_norm(params.get('previous_show'))

    def acceptable(widget, klass, desired):
        if not isinstance(widget, klass) or not widget.isVisible() or not widget.isEnabled():
            return False
        return not desired or _research_norm(_research_display(widget)) == desired

    all_widgets = [root] + [w for w in root.findChildren(QtWidgets.QWidget)
                            if w.window() == root.window()]
    targets = [w for w in all_widgets if acceptable(w, target_cls, target_text)]
    if not targets:
        raise RuntimeError('Double Click: No visible {} with Show={!r}'.format(
            target_type, params.get('target_show')))

    if previous_text:
        labels = [w for w in all_widgets if acceptable(w, previous_cls, previous_text)]
        if len(labels) != 1:
            raise RuntimeError('Double Click: expected 1 previous {} {!r}, found {}. '
                               'Specify a more precise label/window.'.format(
                                   parent_type, params.get('previous_show'), len(labels)))
        label = labels[0]
        ancestors = _research_ancestry(label)

        def relation(target):
            chain = _research_ancestry(target)
            # Minimize hops from label to button in the widget hierarchy.
            common = [a for a in ancestors if a in chain]
            if not common:
                return (9999, 9999)
            a = common[0]
            return (ancestors.index(a) + chain.index(a),
                    _research_center_distance(label, target))

        ranked = sorted(((relation(w), i, w) for i, w in enumerate(targets)),
                        key=lambda entry: entry[0])
        best_score, _, best = ranked[0]
        # Require structural proximity (same row or at most a few nested groups).
        if best_score[0] > 4:
            raise RuntimeError('Double Click: found label but no nearby {}. '
                               'Check selected target class and Previous Show.'.format(target_type))
        if len(ranked) > 1:
            second_score = ranked[1][0]
            if second_score[0] == best_score[0] and second_score[1] - best_score[1] < 12:
                raise RuntimeError('Double Click: {} equally close buttons near {!r}; '
                                   'specify Target Show or objectName'.format(
                                       len(targets), params.get('previous_show')))
        return best

    if len(targets) != 1:
        raise RuntimeError('Double Click: {} {} candidates without an anchor; '
                           'specify Target Show / Previous Show'.format(len(targets), target_type))
    return targets[0]


if result is None:
    result = _research_resolve(_research_find)
if result is None:
    raise RuntimeError('Double Click: Target widget was not found')

# A real mouse-double-click event; do not simulate by clicking twice.
widget = result
if isinstance(widget, QtWidgets.QAbstractItemView):
    target = widget.viewport()
    index = widget.currentIndex()
    if not index.isValid():
        selected = widget.selectedIndexes()
        if selected:
            index = selected[0]
    if not index.isValid():
        raise RuntimeError('Double Click: Select an item in the target view first')
    position = widget.visualRect(index).center()
elif isinstance(widget, QtWidgets.QGraphicsView):
    target = widget.viewport()
    position = target.rect().center()
else:
    target = widget
    position = target.rect().center()
if not target.isVisible() or not target.isEnabled():
    raise RuntimeError('Double Click: Target widget is hidden or disabled')
QtTest.QTest.mouseDClick(target, QtCore.Qt.LeftButton, pos=position)
"""
    return locate_code + fallback_code


def GenerateUICode(*args):
    """Generate code using ResearchUIHelper without importing again."""

    windowTitle = UI["windowName"].text().strip()
    prevType = UI["genPrevType"].text().strip()
    prevShow = UI["genPrevShow"].text()
    targetType = UI["genTargetType"].text().strip()
    targetShow = UI["genTargetShow"].text()
    targetName = UI["genTargetName"].text().strip()

    mode = UI["genMode"].currentText()
    action = UI["genAction"].currentText()

    if mode == "Get Action" and action == "Close Window":
        windowTitle = windowTitle or UI.get("scopeTitle", "")
        if not windowTitle:
            cmds.warning("Get Code: select the window or dock to close.")
            return
        params = ["    window_title={!r},".format(windowTitle)]
        if UI["genOptional"].isChecked():
            params.append("    optional=True,")
        source = "result = ResearchUIHelper.close_window(\n{}\n)\n".format("\n".join(params))
        UI["generatedCode"].setPlainText(source)
        print("NLTA Research: generated Close Window code.")
        return source

    if not windowTitle or not targetType:
        cmds.warning("Get Code: select a UI with Window and Target Type first.")
        return

    options = UI.get("genLocatorOptions") or {}
    side = UI.get("genAnchorSide", "previous")
    if options and UI.get("genLocatorSignature") != (
            prevType, prevShow, targetType, targetShow, targetName, side, windowTitle):
        cmds.warning("Get Code: icon locator fields changed; re-select its widget first.")
        return
    if not targetName and not targetShow and not prevShow and not options:
        cmds.warning("Get Code: enter Object Name, Target Show or Previous Show.")
        return

    # Stable objectName replaces mutable display and previous-widget text.
    # Tab labels remain necessary to select the intended page.
    if targetName:
        if targetType not in ("QTabBar", "QTabWidget"):
            targetShow = ""
        prevType, prevShow = "", ""

    # Select helper method
    method = "locate" if mode == "Get Widget" else "interact"
    # Widget identification parameters
    params = [
        "    window_title={!r},".format(windowTitle),
        "    target_type={!r},".format(targetType),
        "    target_show={!r},".format(targetShow),
        "    previous_type={!r},".format(prevType),
        "    previous_show={!r},".format(prevShow),
    ]
    if targetName:
        params.append("    target_name={!r},".format(targetName))
    elif side in ("following", "row") and prevShow:
        params.append("    anchor_side={!r},".format(side))
    for key, value in options.items():
        params.append("    {}={!r},".format(key, value))
    if UI["genOptional"].isChecked() and not (method == "interact" and action == "Double Click"):
        params.append("    optional=True,")
    if method == "interact" and action == "Click" and UI["genConfirm"].isVisible() and UI["genConfirm"].isChecked():
        confirm_window = UI["genConfirmWindow"].text().strip()
        confirm_button = UI["genConfirmButton"].text().strip()
        if not confirm_window or not confirm_button:
            cmds.warning("Get Code: enter Confirm Window and Confirm Button.")
            return
        params.extend([
            "    confirm_window={!r},".format(confirm_window),
            "    confirm_button={!r},".format(confirm_button),
        ])

    # Double Click uses Qt's native mouse-double-click event, because older
    # ResearchUIHelper.interact() versions do not implement this action.
    if method == "interact" and action == "Double Click":
        source = GenerateDoubleClickCode(params)
    else:
        if method == "interact":
            value = None
            if action in ("Fill", "Select", "Set Value", "Browse File"):
                value_text = UI["genValue"].toPlainText()
                if action == "Browse File":
                    value = value_text.strip()
                    if not value:
                        cmds.warning("Get Code: enter File Path for Browse File.")
                        return
                elif action == "Set Value" or (action == "Fill" and targetType == "QAbstractSpinBox"):
                    try:
                        value = int(value_text)
                    except ValueError:
                        try:
                            value = float(value_text)
                            if not math.isfinite(value):
                                raise ValueError("Non-finite value")
                        except ValueError:
                            cmds.warning("Get Code: enter a numeric Value.")
                            return
                elif action == "Select" and targetType == "QRadioButton":
                    value = None
                elif action == "Select" and targetType in ("QTabBar", "QTabWidget"):
                    value = value_text or targetShow
                else:
                    value = value_text
            params.extend([
                "    action={!r},".format(action),
                "    value={!r},".format(value),
            ])
        source = "result = ResearchUIHelper.{}(\n{}\n)\n".format(
            method, "\n".join(params))
    UI["generatedCode"].setPlainText(source)
    print("NLTA Research: generated {} code.".format(mode))
    return source

def UpdateGeneratorMode(*args):
    """Action selector is irrelevant when returning the QWidget itself."""
    is_action = UI["genMode"].currentText() == "Get Action"
    UI["genAction"].setEnabled(is_action)
    action = UI["genAction"].currentText()
    close_window = is_action and action == "Close Window"
    for key in ("genPrevType", "genPrevShow", "genTargetType", "genTargetShow", "genTargetName"):
        UI[key].setEnabled(not close_window)
    has_value = is_action and action in ("Fill", "Select", "Set Value", "Browse File")
    if action == "Select" and UI["genTargetType"].text() == "QRadioButton":
        has_value = False
    UI["genValue"].setVisible(has_value)
    UI["genValueLabel"].setVisible(has_value)
    UI["genValueLabel"].setText("File Path" if action == "Browse File" else "Value")
    UI["genValue"].setPlaceholderText(
        "Absolute path to an existing file" if action == "Browse File" else "Value to apply")
    allow_optional = not (is_action and action == "Double Click")
    UI["genOptional"].setEnabled(allow_optional)
    allow_confirm = is_action and action == "Click" and UI["genTargetType"].text() in (
        "QAbstractButton", "QCheckBox", "QRadioButton")
    UI["genConfirm"].setVisible(allow_confirm)
    show_confirm = allow_confirm and UI["genConfirm"].isChecked()
    for key in ("genConfirmWindowLabel", "genConfirmWindow",
                "genConfirmButtonLabel", "genConfirmButton"):
        UI[key].setVisible(show_confirm)

def CopyGeneratedCode(*args):
    QtWidgets.QApplication.clipboard().setText(UI["generatedCode"].toPlainText())


def RefreshScriptFiles(*args):
    listing = UI["scriptFiles"]
    listing.clear()
    for filename in LoadScriptRegistry():
        path = Path(filename)
        item = QtWidgets.QListWidgetItem(path.name)
        item.setData(QtCore.Qt.UserRole, str(path))
        item.setToolTip(str(path))
        if not path.is_file():
            item.setText("[Missing] " + path.name)
            item.setForeground(QtCore.Qt.gray)
        listing.addItem(item)


def BrowseScriptPath(dialog=None, *args):
    """Choose a destination; Save uses the path shown in scriptPath."""
    if dialog is None:
        dialog = UI.get("scriptDialog")
    if dialog is None:
        return
    current = dialog.scriptPath.text().strip()
    name = dialog.scriptName.text().strip() or "new_script.py"
    initial = current or str(Path.home() / name)
    chosen, _ = QtWidgets.QFileDialog.getSaveFileName(
        dialog, "Choose Python Script Location", initial, "Python Script (*.py)"
    )
    if chosen:
        dest = Path(chosen).expanduser()
        if dest.suffix.lower() != ".py":
            dest = dest.with_suffix(".py")
        dialog.scriptPath.setText(str(dest))
        dialog.scriptName.setText(dest.name)


def OpenScriptLocation(dialog=None, *args):
    import subprocess
    if dialog is None:
        dialog = UI.get("scriptDialog")
    if dialog is None:
        return
    entered = dialog.scriptPath.text().strip()
    if not entered:
        cmds.warning("Set the script path first.")
        return
    path = Path(entered).expanduser()
    location = path if path.is_dir() else path.parent
    if not location.is_dir():
        cmds.warning("Script folder does not exist: {}".format(location))
        return
    try:
        if os.name == "nt":
            if path.is_file():
                subprocess.Popen(["explorer.exe", "/select,", str(path.resolve())])
            else:
                os.startfile(str(location.resolve()))
        else:
            subprocess.Popen(["xdg-open", str(location.resolve())])
    except (OSError, ValueError) as error:
        cmds.warning("Open Location failed: {}".format(error))


def ScriptEditorDialog(path=None):
    """Independent editor. Save always follows the path input."""
    dialog = UI.get("scriptDialog")
    if dialog is not None and dialog.isVisible():
        if path is not None and str(path) != dialog.currentPath:
            if dialog.scriptEditor.document().isModified():
                reply = QtWidgets.QMessageBox.question(
                    dialog, "Unsaved Changes", "Discard unsaved changes and open another script?",
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No)
                if reply != QtWidgets.QMessageBox.Yes:
                    return dialog
            dialog.scriptEditor.setPlainText(Path(path).read_text(encoding="utf-8"))
            dialog.scriptName.setText(Path(path).name)
            dialog.scriptPath.setText(str(Path(path).resolve()))
            dialog.currentPath = str(Path(path).resolve())
            dialog.scriptEditor.document().setModified(False)
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    dialog = QtWidgets.QDialog(UI["widget"])
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.setWindowTitle("NLTA / Script File Editor")
    dialog.resize(1000, 700)
    layout = QtWidgets.QVBoxLayout(dialog)

    name = QtWidgets.QLineEdit()
    name.setPlaceholderText("script_name.py")
    layout.addWidget(QtWidgets.QLabel("Script Name"))
    layout.addWidget(name)

    pathRow = QtWidgets.QHBoxLayout()
    scriptPath = QtWidgets.QLineEdit()
    scriptPath.setPlaceholderText("Full script path (.py) — Browse to choose")
    browse = QtWidgets.QPushButton("Browse...")
    location = QtWidgets.QPushButton("Open Location")
    pathRow.addWidget(scriptPath, 1)
    pathRow.addWidget(browse)
    pathRow.addWidget(location)
    layout.addWidget(QtWidgets.QLabel("Script Path (Save destination)"))
    layout.addLayout(pathRow)

    editor = QtWidgets.QPlainTextEdit()
    editor.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
    layout.addWidget(editor, 1)

    actions = QtWidgets.QHBoxLayout()
    save = QtWidgets.QPushButton("Save")
    saveAs = QtWidgets.QPushButton("Save As...")
    run = QtWidgets.QPushButton("Run in Maya")
    close = QtWidgets.QPushButton("Close")
    for button in (save, saveAs, run, close):
        actions.addWidget(button)
    layout.addLayout(actions)

    dialog.scriptName = name
    dialog.scriptPath = scriptPath
    dialog.scriptEditor = editor
    dialog.currentPath = ""
    UI["scriptDialog"] = dialog

    if path is None:
        name.setText("new_script.py")
        editor.setPlainText("import ResearchUIHelper\n\n# Paste Get Code output here and edit as needed.\n")
    else:
        path = Path(path).resolve()
        editor.setPlainText(path.read_text(encoding="utf-8"))
        name.setText(path.name)
        scriptPath.setText(str(path))
        dialog.currentPath = str(path)
    editor.document().setModified(False)

    browse.clicked.connect(lambda checked=False: BrowseScriptPath(dialog))
    location.clicked.connect(lambda checked=False: OpenScriptLocation(dialog))
    save.clicked.connect(lambda checked=False: SaveScript(dialog))
    saveAs.clicked.connect(lambda checked=False: SaveScriptAs(dialog))
    run.clicked.connect(lambda checked=False: RunScript(dialog))
    close.clicked.connect(dialog.close)
    dialog.finished.connect(lambda result: UI.pop("scriptDialog", None)
                            if UI.get("scriptDialog") is dialog else None)
    dialog.show()
    return dialog


def NewScript(*args):
    existing = UI.get("scriptDialog")
    if existing is not None and existing.isVisible():
        if existing.scriptEditor.document().isModified():
            reply = QtWidgets.QMessageBox.question(
                existing, "Unsaved Changes",
                "Discard unsaved changes and create a new script?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if reply != QtWidgets.QMessageBox.Yes:
                return existing
        existing.scriptName.setText("new_script.py")
        existing.scriptPath.clear()
        existing.scriptEditor.setPlainText(
            "import ResearchUIHelper\n\n# Paste Get Code output here and edit as needed.\n")
        existing.currentPath = ""
        existing.scriptEditor.document().setModified(False)
        existing.raise_()
        existing.activateWindow()
        return existing
    return ScriptEditorDialog()


def SaveScript(dialog=None):
    """Save to the exact path displayed in the editable Script Path field."""
    if dialog is None or isinstance(dialog, bool):
        dialog = UI.get("scriptDialog")
    if dialog is None:
        cmds.warning("Open a Script File Editor first.")
        return False

    entered = dialog.scriptPath.text().strip().strip('"')
    if not entered:
        cmds.warning("Enter Script Path or click Browse before saving.")
        return False
    path = Path(entered).expanduser()
    if not path.is_absolute():
        cmds.warning("Script Path must be an absolute path.")
        return False
    if path.suffix.lower() != ".py":
        cmds.warning("Script Path must end with .py")
        return False
    if path.name.casefold() == HELPER_FILENAME.casefold():
        cmds.warning("Choose a script name different from the helper module.")
        return False

    path = path.resolve()
    try:
        code = dialog.scriptEditor.toPlainText()
        compile(code, str(path), "exec")
        path.parent.mkdir(parents=True, exist_ok=True)
        InstallScriptHelper(path)
        path.write_text(code, encoding="utf-8")
        RegisterScript(path)
    except (OSError, SyntaxError, UnicodeError, RuntimeError, ValueError) as error:
        cmds.warning("Save Script failed: {}".format(error))
        return False

    dialog.currentPath = str(path)
    dialog.scriptPath.setText(str(path))
    dialog.scriptName.setText(path.name)
    dialog.scriptEditor.document().setModified(False)
    RefreshScriptFiles()
    print("Saved script:", path)
    return True


def SaveScriptAs(dialog=None):
    """Choose a new path, then save via the same Script Path field."""
    if dialog is None or isinstance(dialog, bool):
        dialog = UI.get("scriptDialog")
    if dialog is None:
        cmds.warning("Open a Script File Editor first.")
        return False
    before = dialog.scriptPath.text()
    BrowseScriptPath(dialog)
    if dialog.scriptPath.text() == before:
        return False
    return SaveScript(dialog)


def OpenScript(*args):
    item = UI["scriptFiles"].currentItem()
    if item is None:
        return
    path = Path(item.data(QtCore.Qt.UserRole))
    if not path.is_file():
        cmds.warning("Saved script no longer exists: {}".format(path))
        return
    try:
        ScriptEditorDialog(path)
    except (OSError, UnicodeError) as error:
        cmds.warning("Open Script failed: {}".format(error))


def RunScript(dialog=None):
    if dialog is None or isinstance(dialog, bool):
        dialog = UI.get("scriptDialog")
    if dialog is None:
        cmds.warning("Open a Script File Editor first.")
        return
    code = dialog.scriptEditor.toPlainText()
    if not code.strip():
        cmds.warning("Script Editor is empty.")
        return
    try:
        source = dialog.currentPath or "<NLTA_Research_Editor>"
        compiled = compile(code, source, "exec")
        # Saved files use their own folder for ResearchUIHelper imports.
        # Unsaved drafts use the helper beside Research.py.
        helper_path = InstallScriptHelper(source) if dialog.currentPath else HelperSourcePath()
        folder = str(helper_path.parent)
        original_path = list(sys.path)
        try:
            sys.path.insert(0, folder)
            # Refresh the exact helper used by this script. Leave unrelated
            # or customized helper modules in other folders untouched.
            cached = sys.modules.get("ResearchUIHelper")
            cached_path = getattr(cached, "__file__", None)
            if cached_path and Path(cached_path).resolve() == helper_path.resolve():
                exec(compile(helper_path.read_bytes(), str(helper_path), "exec"), cached.__dict__)
            namespace = {"__name__": "__main__", "__file__": source}
            exec(compiled, namespace, namespace)
        finally:
            sys.path[:] = original_path
        print("NLTA Research: Script execution finished.")
    except Exception:
        import traceback
        traceback.print_exc()
        cmds.warning("Run Script failed. See Script Editor traceback.")


def _CopyLastPopupCode(state):
    code = state.get("lastPopupCode", "")
    if code:
        QtWidgets.QApplication.clipboard().setText(code)


def _ClosePopupInspector(record):
    try:
        inspector = record.get("inspector")
        if inspector is not None and inspector.isVisible():
            inspector.close()
    except RuntimeError:
        pass


def _StopPopupMonitor(state):
    timer = state.get("popupTimer")
    try:
        if timer is not None:
            timer.stop()
    except RuntimeError:
        pass
    for record in state.get("popupRecords", []):
        _ClosePopupInspector(record)
    state["popupRecords"] = []
    try:
        button = state.get("inspectPopup")
        if button is not None:
            button.blockSignals(True)
            try:
                button.setChecked(False)
                button.setText("Inspect Popup")
            finally:
                button.blockSignals(False)
    except RuntimeError:
        pass


def _OpenPopupInspector(state, target):
    """Parent the non-modal inspector to the modal target, never alter the target."""
    dialog = QtWidgets.QDialog(target, QtCore.Qt.Tool)
    dialog.setObjectName("NLTA_ResearchPopupInspector")
    dialog.setWindowTitle("NLTA Research / Popup Inspector - " + target.windowTitle())
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.setWindowModality(QtCore.Qt.NonModal)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.setContentsMargins(4, 4, 4, 4)
    popup_state = {"popupTarget": target, "popupMain": state}
    try:
        panel = _WithResearchUI(popup_state, _BuildResearchWidget)
        layout.addWidget(panel)
        row = QtWidgets.QHBoxLayout()
        stop = QtWidgets.QPushButton("Stop Inspect Popup", dialog)
        close = QtWidgets.QPushButton("Close Inspector", dialog)
        stop.clicked.connect(lambda *args: _StopPopupMonitor(state))
        close.clicked.connect(dialog.close)
        row.addWidget(stop)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        _WithResearchUI(popup_state, _RefreshPopupTarget)
        screen = target.screen() if hasattr(target, "screen") else QtWidgets.QApplication.primaryScreen()
        geometry = screen.availableGeometry() if screen is not None else None
        if geometry is not None:
            dialog.resize(min(1200, geometry.width() - 30), min(760, geometry.height() - 50))
            dialog.move(geometry.center() - dialog.rect().center())
        else:
            dialog.resize(1150, 700)
        dialog.show()
        return dialog
    except Exception:
        dialog.close()
        raise


def _PollPopupMonitor(state):
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    records = state.setdefault("popupRecords", [])
    for record in list(records):
        try:
            alive = record["target"].isVisible()
        except RuntimeError:
            alive = False
        if not alive:
            _ClosePopupInspector(record)
            records.remove(record)
    target = app.activeModalWidget()
    if target is None or _IsResearchWindow(target):
        return
    try:
        if not target.isVisible() or any(record["target"] is target for record in records):
            return
        if target is state["widget"].window():
            return
        # Record before showing to avoid reopening on nested event processing.
        record = {"target": target, "inspector": None}
        records.append(record)
        record["inspector"] = _OpenPopupInspector(state, target)
    except (RuntimeError, ReferenceError, TypeError, AttributeError, ValueError) as error:
        cmds.warning("Inspect Popup: {}".format(error))


def _TogglePopupMonitor(state, checked):
    if not checked:
        _StopPopupMonitor(state)
        return
    state["inspectPopup"].setText("Inspect Popup (armed)")
    state["popupTimer"].start()
    _PollPopupMonitor(state)


def _BuildResearchWidget():
    widget = QtWidgets.QWidget()
    widget.setObjectName("NLTA_ResearchWidget")
    popup = UI.get("popupTarget") is not None
    widget.setMinimumWidth(0 if popup else 1350)
    main = QtWidgets.QVBoxLayout(widget)
    main.setContentsMargins(5, 5, 5, 5)
    main.setSpacing(5)

    header = QtWidgets.QHBoxLayout()
    header.addWidget(QtWidgets.QLabel("NLTA / POPUP INSPECTOR" if popup else "NLTA / RESEARCH"))
    header.addStretch()
    main.addLayout(header)

    splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
    main.addWidget(splitter)

    left = QtWidgets.QWidget()
    leftLayout = QtWidgets.QVBoxLayout(left)
    leftLayout.setContentsMargins(3, 3, 3, 3)
    leftLayout.addWidget(QtWidgets.QLabel("UI EXPLORER"))

    windowRow = QtWidgets.QHBoxLayout()
    UI["window"] = QtWidgets.QComboBox()
    UI["window"].addItem("Select Window / Dock", None)
    UI["reload"] = QtWidgets.QPushButton("Reload")
    UI["reload"].setFixedWidth(60)
    windowRow.addWidget(UI["window"], 1)
    windowRow.addWidget(UI["reload"])
    leftLayout.addLayout(windowRow)
    if popup:
        UI["window"].setEnabled(False)
    else:
        UI["inspectPopup"] = QtWidgets.QPushButton("Inspect Popup")
        UI["inspectPopup"].setCheckable(True)
        UI["inspectPopup"].setToolTip("Arm, then open a modal dialog in the target tool.")
        leftLayout.addWidget(UI["inspectPopup"])
        UI["copyPopupCode"] = QtWidgets.QPushButton("Copy Last Popup Code")
        UI["copyPopupCode"].setEnabled(False)
        leftLayout.addWidget(UI["copyPopupCode"])

    searchRow = QtWidgets.QHBoxLayout()
    UI["search"] = QtWidgets.QLineEdit()
    UI["search"].setPlaceholderText("Search UI label or name...")
    UI["find"] = QtWidgets.QPushButton("Find")
    UI["find"].setFixedWidth(60)
    searchRow.addWidget(UI["search"], 1)
    searchRow.addWidget(UI["find"])
    leftLayout.addLayout(searchRow)

    UI["typeFilter"] = QtWidgets.QComboBox()
    UI["typeFilter"].addItems([
        "All Widgets", "Button", "Input", "ComboBox", "CheckBox",
        "RadioButton", "Label", "Layout", "Other"
    ])
    filterRow = QtWidgets.QHBoxLayout()
    filterRow.addWidget(UI["typeFilter"], 1)
    UI["activeOnly"] = QtWidgets.QCheckBox("Visible + Enabled")
    UI["activeOnly"].setChecked(True)
    UI["activeOnly"].setToolTip("Show enabled widgets visible within their window or dock. An inactive dock tab is allowed. Uncheck to inspect inactive widgets.")
    filterRow.addWidget(UI["activeOnly"])
    leftLayout.addLayout(filterRow)

    UI["tree"] = QtWidgets.QTreeWidget()
    UI["tree"].setHeaderLabels(["UI Name", "Type", "Display", "State"])
    UI["tree"].setColumnWidth(0, 190)
    UI["tree"].setColumnWidth(1, 125)
    UI["tree"].setColumnWidth(2, 220)
    UI["tree"].setColumnWidth(3, 85)
    UI["tree"].header().moveSection(3, 2)
    UI["tree"].setAlternatingRowColors(True)
    UI["tree"].setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    leftLayout.addWidget(UI["tree"])
    splitter.addWidget(left)

    right = QtWidgets.QWidget()
    rightLayout = QtWidgets.QVBoxLayout(right)
    rightLayout.setContentsMargins(3, 3, 3, 3)
    rightLayout.addWidget(QtWidgets.QLabel("UI INFORMATION"))
    form = QtWidgets.QFormLayout()
    fields = [
        ("Window", "windowName"),
        ("Show Text", "showText"),
        ("State", "widgetState"),
        ("Root Path", "rootPath"),
        ("Class Module", "module"),
        ("Module File", "moduleFile"),        
    ]
    for label, key in fields:
        field = QtWidgets.QLineEdit()
        #field.setReadOnly(key not in {"showText", "rootPath"})
        if key == "widgetState":
            field.setReadOnly(True)
        UI[key] = field
        form.addRow(label, field)
    UI["module"].setPlaceholderText("Module, absolute source path, or Launching: ...")
    _ConnectResearch(UI["module"].textChanged, UpdateModuleFile)
    rightLayout.addLayout(form)

    rightLayout.addWidget(QtWidgets.QLabel("ACTIONS"))
    actions = QtWidgets.QGridLayout()
    actionNames = [
        ("Pick UI", "pick", None),
        ("Find Source", "findSource", FindSource),
        ("Locate Import", "locateImport", LocateImport),
        ("Open Module Folder", "openModuleFolder", OpenModuleFolder),
        ("Open Source", "openSource", OpenModuleSource),
        ("Read", "read", ReadUIData),
        ("Click", "click", ClickSelectedTab),
        ("Fill", "fill", None),
        ("Add Workflow", "addWorkflow", None),
        ("Run Workflow", "runWorkflow", None),
    ]
    for i, (label, key, function) in enumerate(actionNames):
        button = QtWidgets.QPushButton(label)
        UI[key] = button
        if function is None:
            button.setEnabled(False)
        elif popup and key == "click":
            button.setEnabled(False)
        else:
            _ConnectResearch(button.clicked, function)
        actions.addWidget(button, i // 2, i % 2)
    UI["click"].setEnabled(False)
    rightLayout.addLayout(actions)

    rightLayout.addWidget(QtWidgets.QLabel("SOURCE RESULTS (double-click to open)"))
    UI["sourceResults"] = QtWidgets.QTreeWidget()
    UI["sourceResults"].setHeaderLabels(["File", "Line", "Content"])
    UI["sourceResults"].setColumnWidth(0, 220)
    UI["sourceResults"].setColumnWidth(1, 55)
    UI["sourceResults"].setColumnWidth(2, 300)
    UI["sourceResults"].setAlternatingRowColors(True)
    rightLayout.addWidget(UI["sourceResults"])
    splitter.addWidget(right)

    # THIRD COLUMN - CODE GENERATOR / SCRIPT WORKSPACE
    codePanel = QtWidgets.QWidget()
    codeLayout = QtWidgets.QVBoxLayout(codePanel)
    codeLayout.setContentsMargins(3, 3, 3, 3)
    codeLayout.addWidget(QtWidgets.QLabel("UI CODE GENERATOR"))
    generator = QtWidgets.QFormLayout()
    for label, key in [
        ("Previous Type", "genPrevType"),
        ("Previous Show", "genPrevShow"),
        ("Target Type", "genTargetType"),
        ("Object Name", "genTargetName"),
        ("Target Show", "genTargetShow"),
    ]:
        field = QtWidgets.QLineEdit()
        UI[key] = field
        generator.addRow(label, field)
        if key in ("genPrevType", "genPrevShow"):
            UI[key + "Label"] = generator.labelForField(field)
    UI["genAnchorSide"] = "previous"
    UI["genTargetName"].setPlaceholderText("Unique Qt objectName (preferred)")
    UI["genMode"] = QtWidgets.QComboBox()
    UI["genMode"].addItems(["Get Widget", "Get Action"])
    generator.addRow("Output", UI["genMode"])
    UI["genAction"] = QtWidgets.QComboBox()
    UI["genAction"].addItems([
        "Fill", "Click", "Double Click", "Read", "Check", "Uncheck", "Select", "Set Value",
        "Browse File", "Close Window"
    ])
    generator.addRow("Action", UI["genAction"])
    UI["genValueLabel"] = QtWidgets.QLabel("Value")
    UI["genValue"] = QtWidgets.QPlainTextEdit()
    UI["genValue"].setMaximumHeight(52)
    UI["genValue"].setPlaceholderText("Value to apply")
    generator.addRow(UI["genValueLabel"], UI["genValue"])
    UI["genOptional"] = QtWidgets.QCheckBox("Optional (skip missing)")
    UI["genOptional"].setToolTip("Skip only missing windows/widgets. Ambiguous locators still fail.")
    generator.addRow(UI["genOptional"])
    UI["genConfirm"] = QtWidgets.QCheckBox("Confirm Dialog (if shown)")
    UI["genConfirm"].setToolTip("Click only the explicitly named new confirmation dialog.")
    generator.addRow(UI["genConfirm"])
    for label, key, placeholder in (
            ("Confirm Window", "genConfirmWindow", "Existing Mapping"),
            ("Confirm Button", "genConfirmButton", "Confirm")):
        UI[key + "Label"] = QtWidgets.QLabel(label)
        UI[key] = QtWidgets.QLineEdit()
        UI[key].setPlaceholderText(placeholder)
        generator.addRow(UI[key + "Label"], UI[key])
    _ConnectResearch(UI["genAction"].currentIndexChanged, UpdateGeneratorMode)
    _ConnectResearch(UI["genConfirm"].toggled, UpdateGeneratorMode)
    _ConnectResearch(UI["genTargetType"].textChanged, UpdateGeneratorMode)
    UpdateGeneratorMode()
    codeLayout.addLayout(generator)
    UI["getCode"] = QtWidgets.QPushButton("Get Code")
    codeLayout.addWidget(UI["getCode"])

    codeLayout.addWidget(QtWidgets.QLabel("GENERATED CODE (copy into a script file)"))
    UI["generatedCode"] = QtWidgets.QPlainTextEdit()
    UI["generatedCode"].setReadOnly(True)
    UI["generatedCode"].setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
    codeLayout.addWidget(UI["generatedCode"], 2)
    buttons = QtWidgets.QHBoxLayout()
    UI["copyCode"] = QtWidgets.QPushButton("Copy Code")
    UI["newScript"] = QtWidgets.QPushButton("New File (Editor Window)")
    buttons.addWidget(UI["copyCode"])
    buttons.addWidget(UI["newScript"])
    codeLayout.addLayout(buttons)
    filesTitle = QtWidgets.QHBoxLayout()
    filesTitle.addWidget(QtWidgets.QLabel("SAVED PYTHON FILES"))
    UI["refreshScripts"] = QtWidgets.QPushButton("Refresh")
    filesTitle.addWidget(UI["refreshScripts"])
    codeLayout.addLayout(filesTitle)
    UI["scriptFiles"] = QtWidgets.QListWidget()
    codeLayout.addWidget(UI["scriptFiles"], 1)
    UI["openScript"] = QtWidgets.QPushButton("Open Selected File")
    codeLayout.addWidget(UI["openScript"])
    splitter.addWidget(codePanel)
    splitter.setSizes([350, 320, 420] if popup else [390, 490, 480])
    if popup:
        # Keep modal inspection read-only; generate/copy code but do not run scripts.
        UI["newScript"].hide()
        UI["refreshScripts"].hide()
        UI["scriptFiles"].hide()
        UI["openScript"].hide()
        filesTitle.itemAt(0).widget().hide()

    UI["widget"] = widget
    UI["splitter"] = splitter
    UI["sourceMatches"] = []

    _ConnectResearch(UI["window"].currentIndexChanged, LoadHierarchy)
    _ConnectResearch(UI["reload"].clicked, ReloadWindows)
    _ConnectResearch(UI["search"].returnPressed, FindUI)
    _ConnectResearch(UI["find"].clicked, FindUI)
    _ConnectResearch(UI["typeFilter"].currentIndexChanged, FindUI)
    _ConnectResearch(UI["activeOnly"].toggled, FindUI)
    _ConnectResearch(UI["tree"].currentItemChanged, InspectUI)
    _ConnectResearch(UI["sourceResults"].itemDoubleClicked, OpenSourceResult)
    _ConnectResearch(UI["tree"].currentItemChanged, UpdateGeneratorFromSelection)
    _ConnectResearch(UI["genMode"].currentIndexChanged, UpdateGeneratorMode)
    _ConnectResearch(UI["getCode"].clicked, GenerateUICode)
    _ConnectResearch(UI["newScript"].clicked, NewScript)
    _ConnectResearch(UI["copyCode"].clicked, CopyGeneratedCode)
    _ConnectResearch(UI["refreshScripts"].clicked, RefreshScriptFiles)
    _ConnectResearch(UI["openScript"].clicked, OpenScript)
    _ConnectResearch(UI["scriptFiles"].itemDoubleClicked, OpenScript)

    return widget


def CreateUI(data):
    global UI
    parent = data["parent"]
    module = data["module"]
    layoutFlags = data.get("layoutFlags", {})

    if cmds.layout(module, exists=True):
        cmds.deleteUI(module)
    if UI.get("popupTimer") is not None:
        _StopPopupMonitor(UI)
    UI = {}

    root = cmds.rowColumnLayout(module, numberOfColumns=1, parent=parent)
    if layoutFlags:
        cmds.rowColumnLayout(root, e=True, **layoutFlags)
    host = cmds.columnLayout(adjustableColumn=True, parent=root)

    widget = _BuildResearchWidget()
    UI["root"] = root
    UI["host"] = host

    mayaPointer = omui.MQtUtil.findLayout(host)
    if mayaPointer is None:
        widget.deleteLater()
        raise RuntimeError("Cannot find Maya parent layout")
    qtPointer = int(getCppPointer(widget)[0])
    omui.MQtUtil.addWidgetToMayaLayout(qtPointer, int(mayaPointer))

    UI["popupTimer"] = QtCore.QTimer(widget)
    UI["popupTimer"].setInterval(200)
    state = UI
    UI["popupTimer"].timeout.connect(lambda: _PollPopupMonitor(state))
    UI["inspectPopup"].toggled.connect(lambda checked: _TogglePopupMonitor(state, checked))
    UI["copyPopupCode"].clicked.connect(lambda *args: _CopyLastPopupCode(state))
    ReloadWindows()
    RefreshScriptFiles()
    return root
