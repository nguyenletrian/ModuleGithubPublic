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
    if filePath is None:
        scene = cmds.file(query=True, sceneName=True)
        if not scene:
            raise RuntimeError("Save the Maya scene before using AS Support.")
        filePath = os.path.join(os.path.dirname(scene), "ASData", "FacialGuide.ma")
    path = os.path.abspath(os.fspath(filePath))
    if not path.lower().endswith(".ma"):
        raise ValueError("Facial Guide requires a Maya ASCII (.ma) file.")
    return path


def _readString(guide, attr):
    if not cmds.attributeQuery(attr, node=guide, exists=True):
        return ""
    return (cmds.getAttr(guide + "." + attr) or "").strip()


def _writeString(guide, attr, value):
    if not cmds.attributeQuery(attr, node=guide, exists=True):
        cmds.addAttr(guide, longName=attr, dataType="string")
    cmds.setAttr(guide + "." + attr, value, type="string")


def _findUnique(name, nodeType):
    if not name:
        return None
    matches = cmds.ls(name, long=True, type=nodeType) or []
    if len(matches) > 1:
        raise RuntimeError("Ambiguous AS " + nodeType + ": " + name)
    return matches[0] if matches else None


def syncFacialSkinCluster(guide=None):
    """Resolve the actual Face deformer, or bind using the saved AS name."""
    guide = guide or _guide()
    if not guide:
        raise RuntimeError("FaceFitSkeleton not found.")
    faceName = _readString(guide, "Face")
    savedSkin = _readString(guide, "SkinCluster")
    savedHead = _readString(guide, "HeadJoint")
    if not faceName:
        raise RuntimeError("Face is not defined in FaceFitSkeleton.")
    face = _findUnique(faceName, "transform")
    if not face:
        raise RuntimeError("AS Face object not found: " + faceName)
    shapes = cmds.listRelatives(face, shapes=True, noIntermediate=True,
                               fullPath=True) or []
    if not any(cmds.nodeType(shape) in ("mesh", "nurbsSurface") for shape in shapes):
        raise RuntimeError("AS Face has no renderable mesh or NURBS surface: " + faceName)

    # Match asChooseInput: inspect the selected Face's own deformation history.
    history = cmds.listHistory(face, pruneDagObjects=True, interestLevel=2) or []
    skins = list(dict.fromkeys(node for node in history
                              if cmds.nodeType(node) == "skinCluster"))
    head = _findUnique(savedHead or "Head_M", "joint")
    if skins:
        # Keep the saved deformer when it still belongs to this face;
        # otherwise follow AS and use the last skinCluster in history.
        skin = savedSkin if savedSkin in skins else skins[-1]
        if len(skins) > 1 and savedSkin not in skins:
            cmds.warning("[AS Support] Multiple Face skinClusters; using " + skin)
        influences = cmds.skinCluster(skin, query=True, influence=True) or []
        influencePaths = set(cmds.ls(influences, long=True, type="joint") or [])
        if head not in influencePaths:
            fallback = _findUnique("Head_M", "joint")
            if fallback and fallback in influencePaths:
                head = fallback
            else:
                raise RuntimeError("Saved Head Joint is not an influence of " + skin +
                                   ". Choose the correct Head Joint in AS.")
    else:
        if not head:
            raise RuntimeError("Head Joint not found: " + (savedHead or "Head_M") +
                               ". Cannot create facial skinCluster.")
        desired = savedSkin or "skinCluster1"
        if cmds.objExists(desired):
            raise RuntimeError("Cannot create skinCluster named " + desired +
                               ": that name is already used by another node.")
        skin = cmds.skinCluster(head, face, name=desired,
                                toSelectedBones=True, maximumInfluences=1,
                                dropoffRate=4.0, normalizeWeights=1)[0]
        print("[AS Support] Created facial skinCluster: " + skin)

    # Persist names in the guide; asFaceUpdateInfo 1 reads these into AS UI.
    headName = head.rsplit("|", 1)[-1]
    if len(cmds.ls(headName, long=True, type="joint") or []) != 1:
        headName = head
    _writeString(guide, "SkinCluster", skin)
    _writeString(guide, "HeadJoint", headName)
    if cmds.columnLayout("asColumnLayout", exists=True):
        _asCall("asFaceUpdateInfo 1")
        _asCall("asUpdateButtonEnables")
    print("[AS Support] Face: {} | SkinCluster: {} | Head Joint: {}".format(
        faceName, skin, headName))
    return skin


def exportFacialGuide(filePath=None):
    path = _path(filePath)
    guide = _guide()
    if not guide:
        raise RuntimeError("FaceFitSkeleton not found.")
    selection = cmds.ls(sl=True, long=True) or []
    try:
        if cmds.columnLayout("asColumnLayout", exists=True):
            _asCall("asFaceUpdateInfo 0")
        syncFacialSkinCluster(guide)
        cmds.select(guide, replace=True)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cmds.file(path, force=True, type="mayaAscii", options="v=0;",
                  exportSelected=True, constructionHistory=False,
                  constraints=False, expressions=False, channels=False,
                  shader=True)
    finally:
        cmds.select(selection, replace=True) if selection else cmds.select(clear=True)
    print("[AS Support] Facial Guide exported: " + path)
    return path


def importFacialGuide(filePath=None):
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
        syncFacialSkinCluster(guide)
    finally:
        cmds.namespace(setNamespace=previousNamespace)
        cmds.select(selection, replace=True) if selection else cmds.select(clear=True)
    print("[AS Support] Facial Guide imported: " + path)
    return nodes


def _layout(parent):
    root = cmds.columnLayout(adjustableColumn=True, parent=parent, rowSpacing=4)
    frame = cmds.frameLayout(label="Facial Guide", parent=root, collapsable=False,
                             marginWidth=5, marginHeight=5)
    row = cmds.rowLayout(numberOfColumns=2, adjustableColumn=2, parent=frame)
    cmds.button(label="Export Facial Guide", width=155, height=33, parent=row,
                command=lambda *_: exportFacialGuide())
    cmds.button(label="Import Facial Guide", width=155, height=33, parent=row,
                command=lambda *_: importFacialGuide())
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
