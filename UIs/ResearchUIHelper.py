"""Reusable Qt UI lookup/actions for NLTA Research generated scripts.
Maya is only required for workspace-control lookup. No automatic action on import.
"""
import os
import time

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
    if isinstance(widget, QtWidgets.QAbstractButton):
        return (widget.text() or widget.toolTip() or
                widget.accessibleName() or widget.whatsThis())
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


def following_labels(widget):
    """Return immediately following text labels in the same widget parent."""
    parent = widget.parentWidget()
    if parent is None:
        return []
    results = []

    def add(candidate):
        if (isinstance(candidate, QtWidgets.QLabel) and
                candidate.parentWidget() == parent and candidate.text().strip() and
                candidate not in results):
            results.append(candidate)

    layout = parent.layout()
    if layout:
        for i in range(layout.count() - 1):
            part = layout.itemAt(i)
            if part and part.widget() is widget:
                # A spacer may separate the icon and its caption.
                for j in range(i + 1, layout.count()):
                    after = layout.itemAt(j)
                    if after and after.widget():
                        add(after.widget())
                        break
                    if after and after.layout():
                        break
                break
    siblings = [w for w in parent.children() if isinstance(w, QtWidgets.QWidget)]
    if widget in siblings and siblings.index(widget) + 1 < len(siblings):
        add(siblings[siblings.index(widget) + 1])
    return results


def row_labels(widget):
    """Text labels belonging to the same direct widget parent."""
    parent = widget.parentWidget()
    if parent is None:
        return []
    return [child for child in parent.children()
            if isinstance(child, QtWidgets.QLabel) and child.text().strip()]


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


def matches_show(widget, desired):
    """Legacy display lookup accepts either actual text or placeholder."""
    if not desired:
        return True
    if isinstance(widget, QtWidgets.QLineEdit):
        if widget.echoMode() == QtWidgets.QLineEdit.Password:
            return widget.placeholderText() == desired
        return desired in (widget.text(), widget.placeholderText())
    return widget_show(widget) == desired


WORKSPACE_PREFIX = "workspaceControl:"


def workspace_control_widget(name, activate=False):
    """Resolve a Maya dock by control name without opening it by default."""
    import maya.cmds as cmds
    import maya.OpenMayaUI as omui
    try:
        from shiboken6 import wrapInstance
    except ImportError:
        from shiboken2 import wrapInstance
    if not cmds.workspaceControl(name, exists=True):
        return None
    if activate:
        cmds.workspaceControl(name, edit=True, restore=True)
    pointer = omui.MQtUtil.findControl(name)
    if not pointer:
        pointer = omui.MQtUtil.findLayout(name)
    return wrapInstance(int(pointer), QtWidgets.QWidget) if pointer else None


def window_scope(window_title, optional=False):
    """Resolve a normal window or an explicit workspaceControl:NAME scope."""
    if window_title.startswith(WORKSPACE_PREFIX):
        try:
            root = workspace_control_widget(window_title[len(WORKSPACE_PREFIX):])
        except ImportError:
            root = None
        if root is None and not optional:
            raise RuntimeError("Workspace control not loaded: {!r}".format(window_title))
        return root
    app = QtWidgets.QApplication.instance()
    if app is None:
        raise RuntimeError("Qt application is not running")
    windows = [w for w in app.topLevelWidgets()
               if w.isVisible() and w.windowTitle() == window_title]
    if not windows and optional:
        return None
    if len(windows) != 1:
        raise RuntimeError("Expected one window {!r}, found {}".format(window_title, len(windows)))
    return windows[0]


def close_window(window_title, optional=False):
    """Close the exact tool window or Maya dock, using its native close event."""
    if window_title.startswith(WORKSPACE_PREFIX):
        import maya.cmds as cmds
        name = window_title[len(WORKSPACE_PREFIX):]
        if not cmds.workspaceControl(name, exists=True):
            if optional:
                return None
            raise RuntimeError("Workspace control not found: {!r}".format(name))
        cmds.workspaceControl(name, edit=True, close=True)
        if (cmds.workspaceControl(name, exists=True) and
                cmds.workspaceControl(name, query=True, visible=True)):
            raise RuntimeError("Workspace control did not close: {!r}".format(name))
        return True

    window = window_scope(window_title, optional=optional)
    if window is None:
        return None

    # Close a tool window, not the entire Maya application.
    try:
        import maya.OpenMayaUI as omui
        try:
            from shiboken6 import getCppPointer
        except ImportError:
            from shiboken2 import getCppPointer
        main_pointer = omui.MQtUtil.mainWindow()
        if main_pointer and int(getCppPointer(window)[0]) == int(main_pointer):
            raise RuntimeError("Close Window: cannot close the Maya main window.")
    except ImportError:
        pass

    if not window.close():
        raise RuntimeError("Window declined Close: {!r}".format(window_title))
    return True


def scope_widgets(root):
    # A dock is a child of Maya's main window, not its own top-level window.
    # Exclude separate dialogs, and never search sibling docks.
    return [root] + [w for w in root.findChildren(QtWidgets.QWidget)
                     if w.window() == root.window()]


def widget_visible(widget, dock_root=None):
    """Check whether a widget is locally visible, ignoring only dock visibility.

    A button explicitly hidden inside the dock remains ineligible. An inactive
    dock tab alone must not prevent a programmatic click on its enabled button.
    """
    if dock_root is None:
        return widget.isVisible()
    return (widget == dock_root or
            (dock_root.isAncestorOf(widget) and widget.isVisibleTo(dock_root)))


def find_candidates(window_title, target_type, target_show="", previous_type="", previous_show="",
                    target_name="", optional=False, anchor_side="previous",
                    target_class="", parent_class="", visible_only=False, enabled_only=False):
    """Return matching widgets in Qt hierarchy order without performing actions."""
    if anchor_side not in ("previous", "following", "row"):
        raise ValueError("Unknown anchor side: {!r}".format(anchor_side))
    if anchor_side in ("following", "row") and (not previous_show or target_name):
        raise ValueError("A label locator requires a label and no objectName.")
    root = window_scope(window_title, optional=optional)
    if root is None:
        return []
    widgets = scope_widgets(root)
    dock_root = root if window_title.startswith(WORKSPACE_PREFIX) else None
    candidates = []
    for widget in widgets:
        try:
            is_tab = target_type in ("QTabBar", "QTabWidget")
            if is_tab:
                if not isinstance(widget, getattr(QtWidgets, target_type)):
                    continue
            elif widget_kind(widget) != target_type:
                continue
            if target_class and widget.metaObject().className() != target_class:
                continue
            if parent_class:
                parent = widget.parentWidget()
                if parent is None or parent.metaObject().className() != parent_class:
                    continue
            if visible_only and not widget_visible(widget, dock_root):
                continue
            if enabled_only and not widget.isEnabled():
                continue
            if target_name:
                if widget.objectName() != target_name:
                    continue
                # A tab label identifies a page, not mutable widget text.
                if is_tab and target_show and not tab_indices(widget, target_show):
                    continue
            else:
                if is_tab:
                    if target_show and not tab_indices(widget, target_show):
                        continue
                elif not matches_show(widget, target_show):
                    continue
                if previous_type or previous_show:
                    anchors = {"following": following_labels, "row": row_labels,
                               "previous": preceding}[anchor_side](widget)
                    if not any((not previous_type or widget_kind(prev) == previous_type) and
                               matches_show(prev, previous_show)
                               for prev in anchors):
                        continue
            candidates.append(widget)
        except (RuntimeError, ReferenceError, TypeError, AttributeError):
            continue
    return candidates


def locate(window_title, target_type, target_show="", previous_type="", previous_show="",
           target_name="", optional=False, anchor_side="previous", target_class="",
           parent_class="", visible_only=False, match_index=None, match_count=None,
           enabled_only=False):
    """Resolve a unique widget or an explicitly indexed, count-guarded match."""
    if match_index is not None or match_count is not None:
        if (type(match_index) is not int or type(match_count) is not int or
                not 0 <= match_index < match_count):
            raise ValueError("Indexed locator requires a valid match_index and match_count.")
    candidates = find_candidates(
        window_title, target_type, target_show, previous_type, previous_show,
        target_name=target_name, optional=optional, anchor_side=anchor_side,
        target_class=target_class, parent_class=parent_class, visible_only=visible_only,
        enabled_only=enabled_only)
    if not candidates and optional:
        return None
    if match_index is not None:
        if len(candidates) != match_count:
            raise RuntimeError("Indexed UI locator found {} candidates; expected {}. "
                               "Re-select the widget in Research.".format(len(candidates), match_count))
        return candidates[match_index]
    if len(candidates) != 1:
        raise RuntimeError(
            "UI locator found {} candidates; expected exactly one | window={!r}, "
            "type={!r}, objectName={!r}, show={!r}, previous_type={!r}, previous_show={!r}"
            .format(len(candidates), window_title, target_type, target_name,
                    target_show, previous_type, previous_show))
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


def browse_file(widget, value, timeout_ms=5000, dock_root=None):
    """Click Browse and accept one existing file through a newly opened Qt dialog.

    Uses the main Qt thread and a timer, which also runs inside modal exec().
    Temporarily requests non-native dialogs; no OS-wide keyboard automation.
    """
    if not isinstance(widget, QtWidgets.QAbstractButton):
        raise TypeError("Browse File requires an AbstractButton")
    if not widget_visible(widget, dock_root) or not widget.isEnabled():
        raise RuntimeError("Browse File button is hidden within its scope or disabled")
    if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
        raise ValueError("Browse File requires an existing file path")
    path = os.path.abspath(os.path.expanduser(os.path.expandvars(os.fspath(value))))
    if not os.path.isfile(path):
        raise ValueError("Browse File: file does not exist: " + path)

    app = QtWidgets.QApplication.instance()
    if app is None or QtCore.QThread.currentThread() != app.thread():
        raise RuntimeError("Browse File must run in the Qt main thread")
    if app.activeModalWidget() not in (None, widget.window()):
        raise RuntimeError("Browse File: another modal window is already active")
    owner = widget.window()
    existing = [w for w in app.topLevelWidgets()
                if isinstance(w, QtWidgets.QFileDialog) and w.isVisible()]
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setInterval(40)
    deadline = time.monotonic() + max(1, timeout_ms) / 1000.0
    state = {"dialog": None, "result": None, "error": None}
    native_flag = getattr(QtCore.Qt, "AA_DontUseNativeDialogs", None)
    if native_flag is None:
        native_flag = QtCore.Qt.ApplicationAttribute.AA_DontUseNativeDialogs
    old_native = app.testAttribute(native_flag)

    def finish(error=None, result=None):
        state["error"], state["result"] = error, result
        timer.stop()
        if loop.isRunning():
            loop.quit()

    def same_file(a, b):
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

    def belongs(dialog):
        parent = dialog.parentWidget()
        if parent is None:
            return app.activeModalWidget() is dialog
        while parent is not None:
            if parent is owner:
                return True
            parent = parent.parentWidget()
        return False

    def poll():
        if state["result"] is not None or state["error"] is not None:
            return
        try:
            dialog = state["dialog"]
            if dialog is None:
                candidates = [w for w in app.topLevelWidgets()
                              if isinstance(w, QtWidgets.QFileDialog)
                              and w.isVisible() and w not in existing and belongs(w)]
                if len(candidates) > 1:
                    finish(RuntimeError("Browse File: multiple matching dialogs; choose manually"))
                    return
                if not candidates:
                    if time.monotonic() >= deadline:
                        finish(RuntimeError("Browse File: no supported Qt file dialog found"))
                    return
                dialog = state["dialog"] = candidates[0]

                def accepted():
                    try:
                        files = dialog.selectedFiles()
                        if len(files) != 1 or not same_file(files[0], path):
                            finish(RuntimeError("Browse File: accepted path did not match requested file"))
                        else:
                            finish(result=path)
                    except (RuntimeError, TypeError, OSError) as exc:
                        finish(exc)

                def rejected():
                    if state["error"] is None and state["result"] is None:
                        finish(RuntimeError("Browse File: dialog was cancelled"))

                dialog.accepted.connect(accepted)
                dialog.rejected.connect(rejected)
                if (dialog.acceptMode() != QtWidgets.QFileDialog.AcceptOpen
                        or dialog.fileMode() == QtWidgets.QFileDialog.Directory):
                    finish(RuntimeError("Browse File: expected an Open File dialog, not Save or Folder"))
                    # Only close the dialog opened by this action.
                    dialog.reject()
                    return
                dialog.setDirectory(os.path.dirname(path))
                dialog.selectFile(path)
                files = dialog.selectedFiles()
                if len(files) != 1 or not same_file(files[0], path):
                    finish(RuntimeError("Browse File: Qt did not select the requested file"))
                    dialog.reject()
                    return
                # QFileDialog validates selection and emits its normal accepted
                # signal, allowing getOpenFileName() and tool callbacks to run.
                dialog.accept()
            if state["result"] is None and state["error"] is None and time.monotonic() >= deadline:
                finish(RuntimeError("Browse File: dialog did not accept the selected file"))
                if dialog.isVisible():
                    dialog.reject()
        except (RuntimeError, TypeError, ValueError, OSError, AttributeError) as exc:
            finish(exc)
            dialog = state["dialog"]
            if dialog is not None:
                try:
                    if dialog.isVisible():
                        dialog.reject()
                except RuntimeError:
                    pass

    try:
        # Native Windows dialogs may not pump Qt timers. Request the Qt widget
        # dialog before the click and restore the app attribute afterwards.
        app.setAttribute(native_flag, True)
        timer.timeout.connect(poll)
        timer.start()
        widget.click()
        if state["result"] is None and state["error"] is None:
            if hasattr(loop, "exec"):
                loop.exec()
            else:
                loop.exec_()
        if state["error"] is not None:
            raise state["error"]
        if state["result"] is None:
            raise RuntimeError("Browse File: file selection was not confirmed")
        return state["result"]
    finally:
        timer.stop()
        app.setAttribute(native_flag, old_native)


def click_with_confirmation(widget, confirm_window, confirm_button, confirm_timeout_ms=1500,
                            dock_root=None):
    """Click once, accepting at most one newly opened, explicitly named dialog.

    A QTimer runs inside nested Qt modal event loops. If no matching dialog
    appears, continue after a bounded grace period. Unknown dialogs are never
    clicked or dismissed; a blocking modal may require manual dismissal.
    """
    app = QtWidgets.QApplication.instance()
    if app is None or QtCore.QThread.currentThread() != app.thread():
        raise RuntimeError("Confirm Dialog must run in the Qt main thread")
    if not isinstance(widget, QtWidgets.QAbstractButton):
        raise TypeError("Confirm Dialog requires an AbstractButton")
    if not widget_visible(widget, dock_root) or not widget.isEnabled():
        raise RuntimeError("Click button is hidden within its scope or disabled")
    if not confirm_window or not confirm_button:
        raise ValueError("Specify both Confirm Window and Confirm Button")
    timeout = int(confirm_timeout_ms)
    if timeout < 1:
        raise ValueError("Confirm timeout must be positive")
    owner = widget.window()
    if app.activeModalWidget() not in (None, owner):
        raise RuntimeError("Confirm Dialog: another modal window is already active")

    def matching_windows():
        return [w for w in app.topLevelWidgets()
                if isinstance(w, QtWidgets.QDialog) and w.isVisible()
                and w.windowTitle() == confirm_window]

    if matching_windows():
        raise RuntimeError("Confirm Dialog: matching window already open; handle it explicitly first")

    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setInterval(40)
    state = {"error": None, "clicked": False, "done": False,
             "dialog": None, "trigger_returned": False,
             "deadline": time.monotonic() + timeout / 1000.0}

    def finish(error=None):
        state["error"] = error
        state["done"] = True
        timer.stop()
        if loop.isRunning():
            loop.quit()

    def belongs(dialog):
        parent = dialog.parentWidget()
        if parent is None:
            return app.activeModalWidget() is dialog
        while parent is not None:
            if parent is owner:
                return True
            parent = parent.parentWidget()
        return False

    def poll():
        if state["done"]:
            return
        try:
            if state["clicked"]:
                dialog = state["dialog"]
                try:
                    visible = dialog.isVisible()
                except RuntimeError:
                    visible = False
                if not visible:
                    finish()
                elif time.monotonic() >= state["deadline"]:
                    finish(RuntimeError("Confirm Dialog: button clicked but dialog remains open; handle manually"))
                return

            dialogs = matching_windows()
            if len(dialogs) > 1:
                finish(RuntimeError("Confirm Dialog: multiple matching windows; handle manually"))
                return
            if dialogs:
                dialog = dialogs[0]
                if not belongs(dialog):
                    finish(RuntimeError("Confirm Dialog: matching window is not owned by the trigger; handle manually"))
                    return
                if app.activeModalWidget() not in (None, dialog, owner):
                    finish(RuntimeError("Confirm Dialog: another modal is active; handle manually"))
                    return
                buttons = [b for b in dialog.findChildren(QtWidgets.QAbstractButton)
                           if b.window() == dialog and b.isVisible() and b.text() == confirm_button]
                if len(buttons) > 1:
                    finish(RuntimeError("Confirm Dialog: multiple matching buttons; handle manually"))
                    return
                if len(buttons) == 1 and buttons[0].isEnabled():
                    # Set the guard before clicking: the callback may itself
                    # enter a nested Qt event loop.
                    state["dialog"] = dialog
                    state["clicked"] = True
                    state["deadline"] = time.monotonic() + timeout / 1000.0
                    buttons[0].click()
                    if not state["done"]:
                        poll()
                    return
                if time.monotonic() >= state["deadline"]:
                    finish(RuntimeError("Confirm Dialog: named button is missing or disabled; handle manually"))
                return

            modal = app.activeModalWidget()
            if modal is not None and modal is not owner:
                finish(RuntimeError("Confirm Dialog: unexpected modal {!r}; handle manually".format(
                    modal.windowTitle())))
                return
            # Do not time out while the original synchronous callback is
            # executing without a popup. The grace period starts on return.
            if state["trigger_returned"] and time.monotonic() >= state["deadline"]:
                finish()
        except (RuntimeError, TypeError, ValueError, AttributeError) as exc:
            finish(exc)

    try:
        timer.timeout.connect(poll)
        timer.start()
        widget.click()
        state["trigger_returned"] = True
        if not state["clicked"]:
            state["deadline"] = time.monotonic() + timeout / 1000.0
        if not state["done"]:
            poll()
        if not state["done"]:
            if hasattr(loop, "exec"):
                loop.exec()
            else:
                loop.exec_()
        if state["error"] is not None:
            raise state["error"]
        return True
    finally:
        timer.stop()


def interact(window_title, target_type, target_show="", previous_type="", previous_show="",
             action="Read", value=None, target_name="", optional=False,
             confirm_window="", confirm_button="", confirm_timeout_ms=1500,
             anchor_side="previous", target_class="", parent_class="", visible_only=False,
             match_index=None, match_count=None, enabled_only=False):
    """Find exactly one widget and perform an action.

    Supported: Read, Click, Fill (legacy), Check, Uncheck, Select, Set Value, Browse File.
    Check/Uncheck are idempotent; Click toggles checkboxes.
    Qt widgets must be accessed from Maya's main UI thread.
    """
    action = str(action).strip().casefold().replace("_", " ")
    if confirm_window or confirm_button:
        if action != "click" or not (confirm_window and confirm_button):
            raise ValueError("Confirm Dialog requires Click and both window/button names")
    widget = locate(window_title, target_type, target_show, previous_type, previous_show,
                    target_name=target_name, optional=optional, anchor_side=anchor_side,
                    target_class=target_class, parent_class=parent_class, visible_only=visible_only,
                    match_index=match_index, match_count=match_count, enabled_only=enabled_only)
    if widget is None:
        return None
    # Resolve without restore/raise. The dock can stay behind another tab.
    dock_root = None
    if (action in ("click", "browse file") and
            window_title.startswith(WORKSPACE_PREFIX)):
        dock_root = window_scope(window_title)
    if confirm_window:
        return click_with_confirmation(widget, confirm_window, confirm_button, confirm_timeout_ms,
                                       dock_root=dock_root)

    if isinstance(widget, (QtWidgets.QTabBar, QtWidgets.QTabWidget)):
        if action in ("click", "select"):
            return select_tab(widget, target_show if value is None else str(value))
        if action == "read":
            index = widget.currentIndex()
            return widget.tabText(index) if index >= 0 else ""

    if action == "browse file":
        return browse_file(widget, value, dock_root=dock_root)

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
        if not widget_visible(widget, dock_root):
            raise RuntimeError("Click button is hidden within its scope. In Research, select a Visible + Enabled widget.")
        if not widget.isEnabled():
            raise RuntimeError("Click button is disabled.")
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
