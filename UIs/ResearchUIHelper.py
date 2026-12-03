"""Reusable Qt UI lookup/actions for NLTA Research generated scripts.
No Maya dependency. No automatic action on import.
"""
try:
    from PySide6 import QtWidgets, QtCore
except ImportError:
    from PySide2 import QtWidgets, QtCore


def widget_kind(widget):
    if isinstance(widget, QtWidgets.QLineEdit): return "QLineEdit"
    if isinstance(widget, QtWidgets.QTextEdit): return "QTextEdit"
    if isinstance(widget, QtWidgets.QPlainTextEdit): return "QPlainTextEdit"
    if isinstance(widget, QtWidgets.QComboBox): return "QComboBox"
    if isinstance(widget, QtWidgets.QCheckBox): return "QCheckBox"
    if isinstance(widget, QtWidgets.QRadioButton): return "QRadioButton"
    if isinstance(widget, QtWidgets.QAbstractButton): return "QAbstractButton"
    if isinstance(widget, QtWidgets.QLabel): return "QLabel"
    if isinstance(widget, QtWidgets.QAbstractSpinBox): return "QAbstractSpinBox"
    return "QWidget"


def widget_show(widget):
    if isinstance(widget, QtWidgets.QLineEdit):
        return widget.placeholderText() or widget.text()
    if isinstance(widget, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
        return widget.placeholderText() or widget.toPlainText()
    if isinstance(widget, QtWidgets.QComboBox): return widget.currentText()
    if isinstance(widget, QtWidgets.QAbstractButton): return widget.text()
    if isinstance(widget, QtWidgets.QLabel): return widget.text()
    if isinstance(widget, QtWidgets.QGroupBox): return widget.title()
    if isinstance(widget, QtWidgets.QAbstractSpinBox): return widget.text()
    return widget.windowTitle()


def preceding(widget):
    parent = widget.parentWidget()
    if parent is None: return []
    results = []
    results.extend(w for w in parent.findChildren(QtWidgets.QLabel) if w.buddy() is widget)
    layout = parent.layout()
    if isinstance(layout, QtWidgets.QFormLayout):
        for row in range(layout.rowCount()):
            field = layout.itemAt(row, QtWidgets.QFormLayout.FieldRole)
            label = layout.itemAt(row, QtWidgets.QFormLayout.LabelRole)
            if field and field.widget() is widget and label and label.widget():
                results.append(label.widget())
    if layout:
        for i in range(1, layout.count()):
            part = layout.itemAt(i)
            if part and part.widget() is widget:
                before = layout.itemAt(i - 1)
                if before and before.widget(): results.append(before.widget())
    siblings = [w for w in parent.children() if isinstance(w, QtWidgets.QWidget)]
    if widget in siblings and siblings.index(widget) > 0:
        results.append(siblings[siblings.index(widget) - 1])
    return results


def tab_indices(widget, title):
    """Find tabs by their label (or tooltip for an untitled tab), not index."""
    if not isinstance(widget, (QtWidgets.QTabBar, QtWidgets.QTabWidget)):
        return []
    return [i for i in range(widget.count())
            if (widget.tabText(i) or widget.tabToolTip(i)) == title]


def select_tab(widget, title):
    """Select one enabled, visible tab; never guess between duplicate names."""
    indices = tab_indices(widget, title)
    if len(indices) != 1:
        raise RuntimeError("Tab {!r}: expected one match, found {}".format(title, len(indices)))
    index = indices[0]
    bar = widget.tabBar() if isinstance(widget, QtWidgets.QTabWidget) else widget
    if not bar.isVisible() or not bar.isEnabled() or not bar.isTabEnabled(index):
        raise RuntimeError("Tab is hidden or disabled: {!r}".format(title))
    if hasattr(bar, "isTabVisible") and not bar.isTabVisible(index):
        raise RuntimeError("Tab is hidden: {!r}".format(title))
    # Use the owning tab widget when available to synchronize its page.
    owner = bar.parentWidget()
    if isinstance(owner, QtWidgets.QTabWidget) and owner.tabBar() is bar:
        owner.setCurrentIndex(index)
    else:
        widget.setCurrentIndex(index)
    if widget.currentIndex() != index:
        raise RuntimeError("Could not select tab: {!r}".format(title))
    return widget.tabText(index) or widget.tabToolTip(index)


def locate(window_title, target_type, target_show="", previous_type="", previous_show=""):
    app = QtWidgets.QApplication.instance()
    if app is None: raise RuntimeError("Qt application is not running")
    windows = [w for w in app.topLevelWidgets()
               if w.isVisible() and w.windowTitle() == window_title]
    if len(windows) != 1:
        raise RuntimeError("Expected one window {!r}, found {}".format(window_title, len(windows)))
    widgets = [windows[0]] + windows[0].findChildren(QtWidgets.QWidget)
    candidates = []
    for widget in widgets:
        try:
            if target_type in ("QTabBar", "QTabWidget"):
                if not isinstance(widget, getattr(QtWidgets, target_type)):
                    continue
                if target_show and not tab_indices(widget, target_show):
                    continue
            else:
                if widget_kind(widget) != target_type: continue
                if target_show and widget_show(widget) != target_show: continue
            if previous_type or previous_show:
                if not any((not previous_type or widget_kind(prev) == previous_type) and
                           (not previous_show or widget_show(prev) == previous_show)
                           for prev in preceding(widget)):
                    continue
            candidates.append(widget)
        except (RuntimeError, TypeError):
            continue
    if len(candidates) != 1:
        raise RuntimeError("UI locator found {} candidates; expected exactly one".format(len(candidates)))
    return candidates[0]


def select_combo(widget, value):
    """Choose an option and notify callbacks connected to user activation."""
    if isinstance(value, int) and not isinstance(value, bool):
        index = value
    else:
        index = widget.findText(str(value))
    if not 0 <= index < widget.count():
        raise ValueError("ComboBox option not found: {!r}".format(value))
    if not widget.isEnabled() or widget.signalsBlocked():
        raise RuntimeError("ComboBox is disabled or its signals are blocked")
    model_index = widget.model().index(index, widget.modelColumn(), widget.rootModelIndex())
    if not model_index.isValid():
        raise RuntimeError("ComboBox option is not valid: {!r}".format(value))
    # Qt5 and Qt6 expose the flags with different enum layouts.
    flags = widget.model().flags(model_index)
    enabled_flag = QtCore.Qt.ItemIsEnabled
    if not flags & enabled_flag:
        raise RuntimeError("ComboBox option is disabled: {!r}".format(value))

    expected_text = widget.itemText(index)
    # This emits currentIndexChanged/currentTextChanged naturally on a change.
    widget.setCurrentIndex(index)
    if widget.currentIndex() != index or widget.currentText() != expected_text:
        raise RuntimeError("ComboBox selection changed during update: {!r}".format(value))

    # Unlike a user click, setCurrentIndex never emits activated. Emit each
    # supported activation signature once, even for the already-selected item.
    widget.activated[int].emit(index)
    try:
        legacy_text_signal = widget.activated[str]
    except (IndexError, KeyError, TypeError, AttributeError):
        legacy_text_signal = None
    if legacy_text_signal is not None:
        legacy_text_signal.emit(expected_text)
    text_signal = getattr(widget, "textActivated", None)
    if text_signal is not None:
        text_signal.emit(expected_text)
    if widget.currentIndex() != index or widget.currentText() != expected_text:
        raise RuntimeError("ComboBox selection changed during activation: {!r}".format(value))
    return widget.currentText()


def interact(window_title, target_type, target_show="", previous_type="", previous_show="",
             action="Read", value=None):
    """Find exactly one widget and perform an action.

    Supported: Read, Click, Fill (legacy), Check, Uncheck, Select, Set Value.
    Check/Uncheck are idempotent; Click toggles checkboxes.
    Qt widgets must be accessed from Maya's main UI thread.
    """
    widget = locate(window_title, target_type, target_show, previous_type, previous_show)
    action = str(action).strip().casefold().replace("_", " ")

    if isinstance(widget, (QtWidgets.QTabBar, QtWidgets.QTabWidget)):
        if action in ("click", "select"):
            return select_tab(widget, target_show if value is None else str(value))
        if action == "read":
            index = widget.currentIndex()
            return widget.tabText(index) if index >= 0 else ""

    if action == "read":
        if isinstance(widget, QtWidgets.QLineEdit):
            return widget.text()
        if isinstance(widget, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            return widget.toPlainText()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentText()
        if isinstance(widget, QtWidgets.QAbstractButton) and widget.isCheckable():
            return widget.isChecked()
        if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
            return widget.value()
        if isinstance(widget, QtWidgets.QAbstractSpinBox):
            return widget.text()
        return widget_show(widget)

    if action == "click":
        if not isinstance(widget, QtWidgets.QAbstractButton):
            raise TypeError("Click requires an AbstractButton")
        widget.click()
        return True

    if action in ("check", "uncheck"):
        if not isinstance(widget, QtWidgets.QAbstractButton) or not widget.isCheckable():
            raise TypeError("Check/Uncheck requires a checkable button")
        desired = action == "check"
        # Use click when a transition is necessary: emits clicked and toggled,
        # like a user interaction. No change on repeated calls.
        if widget.isChecked() != desired:
            widget.click()
        if widget.isChecked() != desired:
            raise RuntimeError("Could not change check state (widget may be disabled or tri-state)")
        return widget.isChecked()

    if action == "select":
        if isinstance(widget, QtWidgets.QComboBox):
            return select_combo(widget, value)
        if isinstance(widget, QtWidgets.QRadioButton):
            if not widget.isChecked():
                widget.click()
            if not widget.isChecked():
                raise RuntimeError("Could not select radio button")
            return True
        raise TypeError("Select supports QComboBox or QRadioButton")

    if action in ("set value", "setvalue"):
        if isinstance(widget, QtWidgets.QSpinBox):
            widget.setValue(int(value))
            return widget.value()
        if isinstance(widget, QtWidgets.QDoubleSpinBox):
            widget.setValue(float(value))
            return widget.value()
        raise TypeError("Set Value requires QSpinBox or QDoubleSpinBox")

    if action == "fill":
        # Compatibility with scripts generated by older Research versions.
        if isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(str(value))
        elif isinstance(widget, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            widget.setPlainText(str(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            select_combo(widget, value)
        elif isinstance(widget, QtWidgets.QAbstractButton) and widget.isCheckable():
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QSpinBox):
            widget.setValue(int(value))
        elif isinstance(widget, QtWidgets.QDoubleSpinBox):
            widget.setValue(float(value))
        else:
            raise TypeError("This widget type does not support Fill")
        return True

    raise ValueError("Unknown action: {!r}".format(action))
