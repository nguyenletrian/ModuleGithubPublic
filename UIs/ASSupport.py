"""NLTA support utilities for AdvancedSkeleton."""
import os
import maya.cmds as cmds
import maya.mel as mel

WINDOW = "NLTA_ASSupport"
GUIDE = "FaceFitSkeleton"


def _asCall(command):
    proc = command.split()[0]
    if mel.eval('exists "{}"'.format(proc)):
        mel.eval(command)
        return True
    return False


def _guide():
    guides = cmds.ls(GUIDE, long=True, type="transform") or []
    if len(guides) > 1:
        raise RuntimeError("Multiple FaceFitSkeleton groups found.")
    return guides[0] if guides else None


def _path(filePath):
    path = os.path.abspath(os.fspath(filePath))
    if not path.lower().endswith(".ma"):
        raise ValueError("Facial Guide requires a Maya ASCII (.ma) file.")
    return path


def exportFacialGuide(filePath):
    path = _path(filePath)
    guide = _guide()
    if not guide:
        raise RuntimeError("FaceFitSkeleton not found.")
    selection = cmds.ls(sl=True, long=True) or []
    try:
        if cmds.columnLayout("asColumnLayout", exists=True):
            _asCall("asFaceUpdateInfo 0")
        cmds.select(guide, replace=True)
        cmds.file(path, force=True, type="mayaAscii", options="v=0;",
                  exportSelected=True, inputConnections=False)
    finally:
        cmds.select(selection, replace=True) if selection else cmds.select(clear=True)
    print("[AS Support] Facial Guide exported: " + path)
    return path


def importFacialGuide(filePath):
    path = _path(filePath)
    if _guide():
        raise RuntimeError("FaceFitSkeleton already exists. Existing guide was not changed.")
    if not os.path.isfile(path):
        raise RuntimeError("Facial Guide file not found: " + path)
    groups = cmds.ls("FaceGroup", long=True, type="transform") or []
    if len(groups) > 1:
        raise RuntimeError("Multiple FaceGroup groups found.")
    selection = cmds.ls(sl=True, long=True) or []
    previousNamespace = cmds.namespaceInfo(currentNamespace=True)
    try:
        cmds.namespace(setNamespace=":")
        nodes = cmds.file(path, i=True, type="mayaAscii", namespace=":",
                          mergeNamespacesOnClash=True, returnNewNodes=True,
                          executeScriptNodes=False, options="v=0;")
        guide = _guide()
        if not guide:
            raise RuntimeError("Imported file has no FaceFitSkeleton. Review imported nodes.")
        parents = cmds.listRelatives(guide, parent=True, fullPath=True) or []
        groups = cmds.ls("FaceGroup", long=True, type="transform") or []
        if len(groups) > 1:
            raise RuntimeError("Import produced ambiguous FaceGroup. Review imported nodes.")
        if groups:
            group = groups[0]
        else:
            group = cmds.createNode("transform", name="FaceGroup")
            if cmds.objExists("|Group"):
                group = cmds.parent(group, "|Group", relative=True)[0]
            group = cmds.ls(group, long=True)[0]
        if parents != [group]:
            # Maya's relative parent keeps the imported guide's local transform.
            guide = cmds.parent(guide, group, relative=True)[0]
        if not _asCall("asLockAttr FaceGroup 1 1 1 0"):
            cmds.warning("[AS Support] Load AdvancedSkeleton to refresh its guide UI.")
        _asCall("asLockAttr FaceFitSkeleton 1 1 1 0")
        if cmds.columnLayout("asColumnLayout", exists=True):
            _asCall("asFaceUpdateInfo 1")
            _asCall("asUpdateButtonEnables")
    finally:
        cmds.namespace(setNamespace=previousNamespace)
        cmds.select(selection, replace=True) if selection else cmds.select(clear=True)
    print("[AS Support] Facial Guide imported: " + path)
    return nodes


def _browse(export):
    paths = cmds.fileDialog2(fileMode=0 if export else 1, dialogStyle=2,
                            caption="Export Facial Guide" if export else "Import Facial Guide",
                            fileFilter="Maya ASCII (*.ma)") or []
    if not paths:
        return
    path = paths[0]
    if export and not path.lower().endswith(".ma"):
        path += ".ma"
    if export:
        exportFacialGuide(path)
    else:
        importFacialGuide(path)


def _layout(parent):
    root = cmds.columnLayout(adjustableColumn=True, parent=parent, rowSpacing=4)
    frame = cmds.frameLayout(label="Facial Guide", parent=root, collapsable=False,
                             marginWidth=5, marginHeight=5)
    row = cmds.rowLayout(numberOfColumns=2, adjustableColumn=2, parent=frame)
    cmds.button(label="Export Facial Guide", width=155, height=33, parent=row,
                command=lambda *_: _browse(True))
    cmds.button(label="Import Facial Guide", width=155, height=33, parent=row,
                command=lambda *_: _browse(False))
    return root


def OpenWindow(*args):
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    window = cmds.window(WINDOW, title="NLTA - AS Support", sizeable=True,
                         widthHeight=(330, 86))
    _layout(window)
    cmds.showWindow(window)
    return window


def CreateUI(data):
    return OpenWindow()
