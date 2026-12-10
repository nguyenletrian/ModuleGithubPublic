import os
import re
import shutil
import importlib
import maya.cmds as cmds
import maya.mel as mel
import pymel.core as pm
import xml.dom.minidom as xd
from xml.parsers.expat import ExpatError
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

########### SCRIPT JOB

import NLTA_General, NLTA_Mesh, NLTA_OpenMaya
for module in [NLTA_General, NLTA_Mesh, NLTA_OpenMaya]:
    try:
        importlib.reload(module)
    except:
        reload(module)



skinSession = {
    "mesh": None,
    "skinCluster": None,
    "joints": [],
}


def _SkinInfluencePaths(skin):
    """Actual bound joint DAG paths from the skinCluster API."""
    if not skin or not cmds.objExists(skin):
        return []
    selection = om.MSelectionList()
    selection.add(skin)
    fn = oma.MFnSkinCluster(selection.getDependNode(0))
    return [dag.fullPathName() for dag in fn.influenceObjects()
            if dag.hasFn(om.MFn.kJoint)]


def _BoundJoint(skin, joint, influences=None):
    """Resolve a joint by DAG identity; never guess between duplicate names."""
    if not joint:
        return None
    if isinstance(joint, (list, tuple)):
        if len(joint) != 1:
            return None
        joint = joint[0]
    if not isinstance(joint, str):
        return None
    bound = _SkinInfluencePaths(skin) if influences is None else influences
    if joint in bound:
        return joint
    matches = cmds.ls(joint, long=True, type="joint") or []
    candidates = [name for name in bound if name in matches]
    return candidates[0] if len(candidates) == 1 else None


def ResetSkinSession():
    skinSession.update({"mesh": None, "skinCluster": None, "joints": []})
    return skinSession


def _SetSkinSession(mesh, skin):
    if not mesh or not skin or not cmds.objExists(skin):
        return None
    skinSession.update({
        "mesh": mesh,
        "skinCluster": skin,
        "joints": _SkinInfluencePaths(skin),
    })
    return skinSession


def GetSkinData(node=None):
    if node is None:
        selection = cmds.ls(sl=True, fl=True) or []
        node = selection[0] if selection else None

    if not node:
        return {"mesh": None, "skinCluster": None, "joints": []}

    node = node.split(".")[0]
    if not cmds.objExists(node) or cmds.nodeType(node) == "joint":
        return {"mesh": None, "skinCluster": None, "joints": []}

    nodeType = cmds.nodeType(node)
    if nodeType == "mesh":
        shape = node
        parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        mesh = parents[0] if parents else node
    else:
        mesh = node
        shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, fullPath=True) or []
        shape = next((item for item in shapes if cmds.nodeType(item) == "mesh"), None)

    if not shape:
        return {"mesh": None, "skinCluster": None, "joints": []}

    skins = cmds.ls(cmds.listHistory(shape, pruneDagObjects=True) or [], type="skinCluster") or []
    if not skins:
        return {"mesh": None, "skinCluster": None, "joints": []}

    skin = skins[0]
    return {
        "mesh": mesh,
        "skinCluster": skin,
        "joints": _SkinInfluencePaths(skin),
    }


def _FindPaintSkinSession():
    for skin in cmds.ls(type="skinCluster") or []:
        source = cmds.connectionInfo(skin + ".paintTrans", sourceFromDestination=True) or ""
        if not source:
            continue

        geometries = cmds.skinCluster(skin, q=True, geometry=True) or []
        if not geometries:
            continue

        geo = geometries[0]
        if cmds.nodeType(geo) == "mesh":
            parents = cmds.listRelatives(geo, parent=True, fullPath=True) or []
            mesh = parents[0] if parents else geo
        else:
            mesh = geo
        return _SetSkinSession(mesh, skin)
    return None


def EnsureSkinSession(node=None, warn=True):
    data = GetSkinData(node)
    if data["skinCluster"]:
        return _SetSkinSession(data["mesh"], data["skinCluster"])

    cachedSkin = skinSession.get("skinCluster")
    if cachedSkin and cmds.objExists(cachedSkin):
        mesh = skinSession.get("mesh")
        return _SetSkinSession(mesh, cachedSkin)

    session = _FindPaintSkinSession()
    if session:
        return session

    ResetSkinSession()
    if warn:
        cmds.warning("No active skinCluster found. Select a skinned mesh first.")
    return None


def EnsurePaintContext(mesh=None):
    """Check the active Paint Skin context without changing tool or submode."""
    context = "artAttrSkinContext"
    return bool(cmds.currentCtx() == context
                and cmds.artAttrSkinPaintCtx(context, exists=True)
                and cmds.artAttrSkinPaintCtx(context, query=True,
                                             whichTool=True) == "skinWeights")


def _SelectNativePaintInfluence(joint):
    """Replace, never append, the active row in Maya's Paint Skin tree."""
    try:
        # MEL cannot evaluate a bare global variable as a command. Assign it
        # to a typed temporary variable so maya.mel.eval returns the string.
        tree = mel.eval(
            'global string $gArtSkinInfluencesList; '
            'string $nltaPaintTree = $gArtSkinInfluencesList;')
        if not tree or not cmds.treeView(tree, exists=True):
            return None  # Tool Settings is not showing the native influence tree.
        items = cmds.treeView(tree, query=True, children="") or []
        matches = []
        for item in items:
            paths = cmds.ls(item, long=True, type="joint") or []
            if joint in paths or item == joint or item.lstrip("|") == joint.lstrip("|"):
                matches.append(item)
        if len(matches) != 1:
            cmds.warning(
                "Paint Skin: cannot uniquely locate {} in Maya's influence tree."
                .format(joint))
            return False
        # Setting influence alone leaves old rows selected in Maya. Explicitly
        # clear all native rows before selecting the single intended joint.
        cmds.treeView(tree, edit=True, clearSelection=True)
        cmds.treeView(tree, edit=True, selectItem=(matches[0], True))
        selected = cmds.treeView(tree, query=True, selectItem=True) or []
        if selected != [matches[0]]:
            cmds.warning("Paint Skin: expected only {}, got {}."
                         .format(matches[0], selected))
            return False

        # Programmatic treeView selection does not fire the same callbacks as
        # clicking an influence row in Maya Tool Settings. The native Paint
        # Skin callback updates Artisan's displayed weights, not just the
        # highlighted tree row or skinCluster.paintTrans connection.
        item_name = matches[0].replace("\\", "\\\\").replace('"', '\\"')
        mel.eval('artSkinInflListChanging "{}" 0;'.format(item_name))
        mel.eval('artSkinInflListChanging "{}" 1;'.format(item_name))
        mel.eval('artSkinInflListChanged artAttrSkinPaintCtx;')
        return True
    except (RuntimeError, TypeError, ValueError) as exc:
        cmds.warning("Cannot update Maya Paint Skin influence tree: {}"
                     .format(exc))
        return False


def _RefreshPaintInfluenceDisplay():
    """Reveal the current influence's weights without selecting the joint DAG."""
    context = "artAttrSkinContext"
    try:
        cmds.artAttrSkinPaintCtx(
            context, edit=True, colorfeedback=True, xrayJoints=True)

        # Color feedback needs shaded display; wireframe-only model panels
        # show the skeleton/edges but not the joint's painted weight map.
        model_panels = cmds.getPanel(type="modelPanel") or []
        panel = cmds.getPanel(withFocus=True)
        if panel not in model_panels:
            visible = set(cmds.getPanel(visiblePanels=True) or [])
            panel = next((name for name in model_panels if name in visible), None)
        if panel and cmds.modelEditor(
                panel, query=True, displayAppearance=True) == "wireframe":
            cmds.modelEditor(
                panel, edit=True, displayAppearance="smoothShaded")
        cmds.refresh(force=True)
        return True
    except (RuntimeError, ValueError, TypeError) as exc:
        cmds.warning("Paint Skin display refresh skipped: {}".format(exc))
        return False


def SelectPaintInfluence(mesh, joint):
    """Select exactly one influence in the custom and Maya native skin lists."""
    data = GetSkinData(mesh)
    skin = data["skinCluster"]
    bound = _BoundJoint(skin, joint, data["joints"]) if skin else None
    if not bound:
        cmds.warning("{} is not a bound influence of {}."
                     .format(joint, skin or mesh))
        return False
    if not EnsurePaintContext(mesh):
        # Outside Paint Skin, update the active influence without opening it.
        return ActiveJoint(mesh, bound)

    # Use Maya's influence setter, but not artSkinRevealSelected: the latter
    # can leave several native influence rows highlighted.
    mel_name = bound.replace("\\", "\\\\").replace('"', '\\"')
    try:
        mel.eval('setSmoothSkinInfluence "{}";'.format(mel_name))
    except RuntimeError:
        # Maya can omit this MEL proc when Tool Settings is closed.
        # The skinCluster connection and context influence still work.
        pass

    # Finalize the skinCluster and context FIRST; Maya's native selection
    # callback should be the last influence-changing action, otherwise the
    # weight feedback it just rebuilt can become stale/black.
    if not ActiveJoint(mesh, bound):
        return False
    cmds.artAttrSkinPaintCtx(
        "artAttrSkinContext", edit=True, influence=bound)
    selected = _SelectNativePaintInfluence(bound)
    if selected is False:
        return False
    _RefreshPaintInfluenceDisplay()
    return True


def GetActivePaintJoint(skinCluster=None):
    if skinCluster is None:
        session = EnsureSkinSession(warn=False)
        skinCluster = session["skinCluster"] if session else None
    if not skinCluster or not cmds.objExists(skinCluster):
        return None

    source = cmds.connectionInfo(
        skinCluster + ".paintTrans", sourceFromDestination=True) or ""
    return _BoundJoint(skinCluster, source.split(".", 1)[0]) if source else None


def GetSkinApi(mesh, skinCluster=None):
    skinCluster = skinCluster or GetSkinCluster(mesh)
    if not skinCluster:
        return None, None, None

    dagPath = NLTA_OpenMaya.GetDagPath(mesh)
    sel = om.MSelectionList()
    sel.add(skinCluster)
    return dagPath, oma.MFnSkinCluster(sel.getDependNode(0)), skinCluster


def CreateVertexComponent(vertexIds):
    compFn = om.MFnSingleIndexedComponent()
    comp = compFn.create(om.MFn.kMeshVertComponent)
    compFn.addElements(vertexIds)
    return comp


def DetectCurrentSkin(*args):
    selection = cmds.ls(sl=True, fl=True) or []
    for item in selection:
        data = GetSkinData(item)
        if data["skinCluster"]:
            _SetSkinSession(data["mesh"], data["skinCluster"])
            return data["skinCluster"]

    # Do not clear a valid session when the user selects a joint while painting.
    cachedSkin = skinSession.get("skinCluster")
    if cachedSkin and cmds.objExists(cachedSkin):
        return cachedSkin

    session = _FindPaintSkinSession()
    return session["skinCluster"] if session else None

def OpenSkinToolListen():
    for job in cmds.scriptJob(listJobs=True) or []:
        if "DetectCurrentSkin" in job:
            try:
                cmds.scriptJob(kill=int(job.split(":", 1)[0]), force=True)
            except (TypeError, ValueError, RuntimeError):
                pass

    cmds.scriptJob(event=["ToolChanged", DetectCurrentSkin], protected=True)
    cmds.scriptJob(event=["SelectionChanged", DetectCurrentSkin], protected=True)
    DetectCurrentSkin()
OpenSkinToolListen()


def GetSkinCluster(node):
    if not node or not cmds.objExists(node.split(".")[0]):
        return None
    return GetSkinData(node)["skinCluster"]


def getSkinClusterFn(skinCluster):
    if not skinCluster or not cmds.objExists(skinCluster):
        return None
    sel = om.MSelectionList()
    sel.add(skinCluster)
    return oma.MFnSkinCluster(sel.getDependNode(0))

def GetVertexWeights(skinCluster, vert):
    if not skinCluster or not cmds.objExists(skinCluster):
        return {}
    # Query by full DAG path: mapping by short joint names can overwrite
    # entries when several bound joints share a leaf name (e.g. joint2).
    influences = _SkinInfluencePaths(skinCluster)
    return {joint: cmds.skinPercent(
        skinCluster, vert, q=True, transform=joint)
        for joint in influences}

def SetVertexWeights(skinCluster, vert, weightDict):
    if not skinCluster or not weightDict:
        return
    cmds.skinPercent(skinCluster, vert, transformValue=list(weightDict.items()))

def CopyVertexWeights(vertices):
    """Copy exact vertex weights across skinClusters without paint clipboard."""
    vertices = list(dict.fromkeys(vertices or []))
    if len(vertices) < 2 or any(not re.search(r"\.vtx\[\d+\]$", v) for v in vertices):
        cmds.warning("Select one source vertex and one or more destination vertices.")
        return 0

    # Resolve each mesh independently; never use the cached paint session.
    meshes = {}
    for vertex in vertices:
        mesh = vertex.split(".", 1)[0]
        if mesh not in meshes:
            skin = GetSkinCluster(mesh)
            if not skin:
                cmds.warning("Copy Weight: no skinCluster on " + mesh)
                return 0
            meshes[mesh] = skin

    source = vertices[0]
    sourceSkin = meshes[source.split(".", 1)[0]]
    def influences(skin):
        return [dag.fullPathName()
                for dag in getSkinClusterFn(skin).influenceObjects()]

    sourceWeights = {
        joint: cmds.skinPercent(sourceSkin, source, query=True, transform=joint)
        for joint in influences(sourceSkin)
    }
    if not sourceWeights or sum(sourceWeights.values()) <= 0:
        cmds.warning("Copy Weight: source vertex has no positive skin weights.")
        return 0

    destinations = {}
    for vertex in vertices[1:]:
        skin = meshes[vertex.split(".", 1)[0]]
        destinations.setdefault(skin, []).append(vertex)

    # Validate every destination before writing any weights.
    plans = {}
    settings = {}
    for skin, targets in destinations.items():
        bound = influences(skin)
        missing = [joint for joint, value in sourceWeights.items()
                   if value > 0 and joint not in bound]
        for joint in missing:
            if cmds.nodeType(joint) != "joint":
                cmds.warning("Copy Weight: missing non-joint influence " + joint)
                return 0
        plans[skin] = (targets, missing)
        for plug in (skin + ".maintainMaxInfluences", skin + ".normalizeWeights"):
            settings[plug] = cmds.getAttr(plug)
        for joint in bound + missing:
            plug = joint + ".liw"
            if cmds.objExists(plug):
                settings[plug] = cmds.getAttr(plug)

    for plug, old in settings.items():
        if old and not cmds.getAttr(plug, settable=True):
            cmds.warning("Copy Weight: cannot temporarily unlock " + plug)
            return 0

    # Use undoable Maya commands and preserve all influence lock/skin settings.
    changed = []
    cmds.undoInfo(openChunk=True, chunkName="Copy Vertex Weight")
    try:
        for plug, old in settings.items():
            if old:
                cmds.setAttr(plug, 0)
                changed.append(plug)
        for skin, (targets, missing) in plans.items():
            for joint in missing:
                cmds.skinCluster(skin, edit=True, addInfluence=joint,
                                 weight=0.0, lockWeights=False)
            values = [(joint, sourceWeights.get(joint, 0.0))
                      for joint in influences(skin)]
            cmds.skinPercent(skin, targets, transformValue=values,
                             normalize=False)
    finally:
        try:
            for plug in reversed(changed):
                cmds.setAttr(plug, settings[plug])
        finally:
            cmds.undoInfo(closeChunk=True)

    print("[NLTA] Copied vertex weights to {} vertex(es) on {} skinCluster(s).".format(
        len(vertices) - 1, len(destinations)))
    return len(vertices) - 1


def GetJointsWeight(data):
    skinCluster = data["skinCluster"]
    vert = data["vert"]
    joints = data["joints"]
    if not joints:
        return {}
    values = [
        cmds.skinPercent(skinCluster, vert, q=True, transform=j)
        for j in joints
    ]
    total = sum(values)
    result = {}
    for j, w in zip(joints, values):
        ratio = (w / total) if total != 0 else 0.0
        result[j] = {
            "weight": w,
            "ratio": ratio
        }
    return result

def GetJointsTotalWeight(skinCluster, vert, joints):
    if not joints:
        return 0.0
    values = cmds.skinPercent(
        skinCluster,
        vert,
        q=True,
        transformValue=joints
    )
    if not isinstance(values, (list, tuple)):
        values = [values]
    return sum(values)

def ActiveSkin(mesh,*arr):
    skinData = NLTA_General.GetSkinData(mesh)
    skinCluster = skinData["skinCluster"]
    if skinCluster:
        cmds.setAttr(skinCluster + ".envelope",1)

def DeactiveSkin(mesh,*arr):
    skinData = NLTA_General.GetSkinData(mesh)
    skinCluster = skinData["skinCluster"]
    if skinCluster:
        cmds.setAttr(skinCluster + ".envelope",0)

def component(*arr):    
    mel.eval("ComponentEditor;")
    
def pruneSmallWeights(*arr):
    """Prune with temporarily unlocked influences; restore every original lock."""
    current = EnsureSkinSession(warn=False)
    if not current:
        cmds.warning("Prune requires a skinned mesh.")
        return
    skin = current["skinCluster"]
    locks = {}
    for joint in _SkinInfluencePaths(skin):
        plug = joint + ".liw"
        if cmds.objExists(plug):
            locks[joint] = bool(cmds.getAttr(plug))
    try:
        # Preserve the legacy prune-all behavior without invoking MEL lock
        # controls that change the native Paint Skin Weights tool's UI state.
        for joint, locked in locks.items():
            if locked:
                cmds.setAttr(joint + ".liw", 0)
        mel.eval("PruneSmallWeights;")
    finally:
        for joint, locked in locks.items():
            plug = joint + ".liw"
            if cmds.objExists(plug) and bool(cmds.getAttr(plug)) != locked:
                cmds.setAttr(plug, int(locked))


def unlockAll(*arr):
    mel.eval("artSkinInvLockInf artAttrSkinPaintCtx 0;")
    mel.eval("artSkinLockInf artAttrSkinPaintCtx 0;")

def lockAll(*arr):
    mel.eval("artSkinInvLockInf artAttrSkinPaintCtx 1;")
    mel.eval("artSkinLockInf artAttrSkinPaintCtx 1;")

def singleUnlock(objs, *arr):
    session = EnsureSkinSession()
    if not session:
        return []

    skin = session["skinCluster"]
    joints = _SkinInfluencePaths(skin)
    unlock_set = {joint for name in (objs or [])
                  for joint in [_BoundJoint(skin, name, joints)] if joint}
    if not unlock_set:
        cmds.warning("None of the requested joints are influences of {}."
                     .format(skin))
        return []
    for joint in joints:
        if cmds.objExists(joint + ".liw"):
            cmds.setAttr(joint + ".liw", 0 if joint in unlock_set else 1)
    return [joint for joint in joints if joint in unlock_set]

def UnlockObjectSelection():
    # Explicit object-mode joint + mesh selection takes precedence.
    if not cmds.selectMode(q=True, o=True):
        return None
    selected = cmds.ls(sl=True, l=True) or []
    joints = cmds.ls(selected, type="joint", l=True) if selected else []
    if not joints:
        return None
    meshes = {}
    for obj in selected:
        if obj in joints or "." in obj:
            continue
        data = GetSkinData(obj)
        if data["skinCluster"]:
            meshes[data["mesh"]] = data
    if not meshes:
        return None
    if len(meshes) != 1:
        cmds.warning("Unlock: select one skinned mesh and its joints.")
        return False
    data = next(iter(meshes.values()))
    skin = data["skinCluster"]
    bound = data["joints"]
    selectedBound = {joint for joint in joints if joint in bound}
    if not selectedBound:
        cmds.warning("Unlock: none of the selected joints are bound to " + data["mesh"])
        return False

    changes = []
    for joint in bound:
        attr = joint + ".liw"
        if not cmds.objExists(attr):
            continue
        value = int(joint not in selectedBound)
        if cmds.getAttr(attr) != value:
            if not cmds.getAttr(attr, settable=True):
                cmds.warning("Unlock: cannot change " + attr)
                return False
            changes.append((attr, value))

    cmds.undoInfo(openChunk=True, chunkName="NLTA Unlock Selected Joints")
    try:
        for attr, value in changes:
            cmds.setAttr(attr, value)
        _SetSkinSession(data["mesh"], skin)
    finally:
        cmds.undoInfo(closeChunk=True)
    return True


def unlock(*arr):
    result = UnlockObjectSelection()
    if result is not None:
        return result
    selected_joints = cmds.ls(sl=True, type="joint", long=True) or []
    session = EnsureSkinSession()
    if not session:
        return

    if not selected_joints:
        mel.eval("artSkinLockInf artAttrSkinPaintCtx 0;")
        mel.eval("artSkinInvLockInf artAttrSkinPaintCtx 1;")
        return

    joints = [joint for joint in
              (_BoundJoint(session["skinCluster"], name) for name in selected_joints)
              if joint]
    if not joints:
        cmds.warning("Selected joints are not influences of the active skinCluster.")
        return

    singleUnlock(joints)
    SelectPaintInfluence(session["mesh"], joints[0])

def UnlockJoints(mesh, jnts):
    skin = GetSkinCluster(mesh)
    if not skin:
        return
    joints = _SkinInfluencePaths(skin)
    targets = {joint for name in (jnts or [])
               for joint in [_BoundJoint(skin, name, joints)] if joint}
    if not targets:
        return
    for joint in joints:
        if cmds.objExists(joint + ".liw"):
            cmds.setAttr(joint + ".liw", 0 if joint in targets else 1)

def addUnlock(*arr):
    mel.eval("artSkinLockInf artAttrSkinPaintCtx 0;")    

def addUnlockUp(*arr):
    session = EnsureSkinSession()
    if not session:
        return

    jointActive = GetActivePaintJoint(session["skinCluster"])
    if not jointActive:
        cmds.warning("No active paint influence found.")
        return

    parents = cmds.listRelatives(
        jointActive, parent=True, type="joint", fullPath=True) or []
    if not parents:
        cmds.warning("{} has no parent joint.".format(jointActive))
        return

    parentJoint = _BoundJoint(session["skinCluster"], parents[0])
    if not parentJoint:
        cmds.warning("Parent {} is not bound to {}."
                     .format(parents[0], session["skinCluster"]))
        return

    singleUnlock([jointActive, parentJoint])
    SelectPaintInfluence(session["mesh"], parentJoint)

def _PaintAfterVertexUnlock(mesh, joint):
    """Use Maya's native Select -> Paint callback only for vertex unlocks."""
    context = "artAttrSkinContext"
    if not EnsurePaintContext(mesh):
        cmds.selectMode(object=True)
        cmds.select(mesh, replace=True)
        mel.eval("ArtPaintSkinWeightsTool;")
    if not EnsurePaintContext(mesh):
        cmds.warning("NLTA: Paint Skin Weights context did not initialize.")
        return False

    # The native Paint radio button runs this MEL procedure, not merely
    # artAttrSkinPaintCtx -e -skinPaintMode 1. It also updates selection
    # state, Artisan feedback and the Tool Settings controls.
    try:
        if not mel.eval('exists "artAttrSkinSetPaintMode"'):
            mel.eval('source "artAttrSkinProperties.mel";')
        mel.eval("artAttrSkinSetPaintMode 1;")
    except RuntimeError as exc:
        cmds.warning("NLTA: native Paint mode callback failed: {}".format(exc))
        return False

    result = SelectPaintInfluence(mesh, joint)
    if cmds.artAttrSkinPaintCtx(context, query=True, skinPaintMode=True) != 1:
        mel.eval("artAttrSkinSetPaintMode 1;")
    print("[NLTA] Vertex Unlock: native Paint mode applied.")
    return result


def UnlockTwoJoints(*arr):
    selection = cmds.ls(sl=True, fl=True) or []
    if not selection or ".vtx[" not in selection[0]:
        cmds.warning("Please select one vertex.")
        return

    vertex = selection[0]
    mesh = vertex.split(".")[0]
    skin = GetSkinCluster(mesh)
    if not skin:
        cmds.warning("No skinCluster found.")
        return

    weights = GetVertexWeights(skin, vertex)
    data = sorted(
        ((joint, weight) for joint, weight in weights.items() if weight > 0.0),
        key=lambda item: item[1],
        reverse=True
    )
    if len(data) < 2:
        cmds.warning("Vertex has fewer than two influences.")
        return

    jointA, jointB = data[0][0], data[1][0]
    session = _SetSkinSession(mesh, skin)
    if not session:
        return
    joints = singleUnlock([jointA, jointB])
    if len(joints) != 2:
        return
    jointA = _BoundJoint(skin, jointA, joints)
    jointB = _BoundJoint(skin, jointB, joints)
    _PaintAfterVertexUnlock(mesh, jointB)
    return jointA, jointB

def UnlockInfluenceJoints(*arr):
    """Unlock the union of influences with nonzero weight on selected vertices."""
    selection = cmds.ls(sl=True, fl=True) or []
    vertices = [item for item in selection if ".vtx[" in item]
    if not vertices:
        cmds.warning("Please select one or more vertices.")
        return

    mesh = vertices[0].split(".vtx[", 1)[0]
    if any(vertex.split(".vtx[", 1)[0] != mesh for vertex in vertices):
        cmds.warning("Select vertices from one skinned mesh.")
        return
    skin = GetSkinCluster(mesh)
    if not skin:
        cmds.warning("No skinCluster found.")
        return

    # Aggregate positive weights across the full vertex selection.
    weights = {}
    for vertex in dict.fromkeys(vertices):
        for joint, value in GetVertexWeights(skin, vertex).items():
            if value > 0.0:
                weights[joint] = weights.get(joint, 0.0) + value
    if not weights:
        cmds.warning("Selected vertices have no influences.")
        return

    joints = sorted(weights, key=weights.get, reverse=True)
    if not _SetSkinSession(mesh, skin):
        return

    unlocked = singleUnlock(joints)
    if not unlocked:
        return
    active = _BoundJoint(skin, joints[0], unlocked)
    if not active:
        return

    _PaintAfterVertexUnlock(mesh, active)
    return unlocked

def addUnlockDown(*arr):
    session = EnsureSkinSession()
    if not session:
        return

    jointActive = GetActivePaintJoint(session["skinCluster"])
    if not jointActive:
        cmds.warning("No active paint influence found.")
        return

    children = cmds.listRelatives(
        jointActive, children=True, type="joint", fullPath=True) or []
    if not children:
        cmds.warning("{} has no child joint.".format(jointActive))
        return

    childJoint = next((path for child in children
                       for path in [_BoundJoint(session["skinCluster"], child)]
                       if path), None)
    if not childJoint:
        cmds.warning("No child of {} is bound to {}."
                     .format(jointActive, session["skinCluster"]))
        return

    singleUnlock([jointActive, childJoint])
    SelectPaintInfluence(session["mesh"], childJoint)

def ActiveJoint(mesh, joint, *arr):
    data = GetSkinData(mesh)
    skinCluster = data["skinCluster"]
    if not skinCluster:
        cmds.warning("No skinCluster found on {}.".format(mesh))
        return False
    bound = _BoundJoint(skinCluster, joint, data["joints"])
    if not bound:
        cmds.warning("{} is not an unambiguous influence of {}."
                     .format(joint, skinCluster))
        return False
    cmds.connectAttr(
        bound + ".message", skinCluster + ".paintTrans", force=True)
    skinSession.update(data)
    return True

def switchJoint(*arr):
    selection = cmds.ls(sl=True, fl=True) or []
    if not selection:
        cmds.warning("Select a skinned mesh or component.")
        return

    data = GetSkinData(selection[0])
    skinName = data["skinCluster"]
    if not skinName:
        cmds.warning("No skinCluster found.")
        return

    joints = _SkinInfluencePaths(skinName)
    unlocked = [joint for joint in joints
                if cmds.objExists(joint + ".liw")
                and not cmds.getAttr(joint + ".liw")]
    if not unlocked:
        cmds.warning("No unlocked influences found.")
        return

    jointActive = GetActivePaintJoint(skinName)
    index = (unlocked.index(jointActive) + 1) % len(unlocked) if jointActive in unlocked else 0
    SelectPaintInfluence(data["mesh"], unlocked[index])

def goToBindPose(*arr):
    mel.eval('GoToBindPose;')
    
def GetJointVertexs(mesh, joints, threshold=0.0001):
    dagPath, skinFn, skin = GetSkinApi(mesh)
    if skinFn is None:
        return []

    jointSet = set(joints or [])
    if not jointSet:
        return []

    influences = skinFn.influenceObjects()
    influenceIndices = []
    for i, influence in enumerate(influences):
        name = influence.partialPathName()
        full = influence.fullPathName()
        if name in jointSet or full in jointSet:
            influenceIndices.append(i)

    if not influenceIndices:
        return []

    meshFn = om.MFnMesh(dagPath)
    vertexIds = list(range(meshFn.numVertices))
    component = CreateVertexComponent(vertexIds)
    weights, influenceCount = skinFn.getWeights(dagPath, component)

    result = []
    for row, vertexId in enumerate(vertexIds):
        offset = row * influenceCount
        if any(weights[offset + influenceId] > threshold for influenceId in influenceIndices):
            result.append("{}.vtx[{}]".format(mesh, vertexId))
    return result

_NLTA_ISOLATE_PANEL = None


def IsolateEffectVertex(*args, **kwargs):
    """Isolate vertices of the explicit clicked influence or legacy active one."""
    mesh = kwargs.get("mesh")
    jointActive = kwargs.get("joint")
    if mesh is not None or jointActive is not None:
        skin = GetSkinCluster(mesh) if mesh else None
        jointActive = _BoundJoint(skin, jointActive) if skin and jointActive else None
        if not jointActive:
            cmds.warning("Isolate: clicked joint is not bound to this mesh.")
            return
    else:
        selection = cmds.ls(selection=True)
        if not selection:
            return
        mesh = selection[0].split(".", 1)[0]
        currentData = NLTA_General.GetSkinData(mesh)
        jointActive = currentData["jointActive"]
    if not jointActive:
        cmds.warning("Isolate: select an influence joint.")
        return
    vertexs = GetJointVertexs(mesh, [jointActive])
    if not vertexs:
        cmds.warning("Isolate: no vertices weighted to {}.".format(jointActive))
        return
    selection = cmds.ls(selection=True, long=True) or []
    try:
        cmds.select(vertexs, replace=True)
        panelCurrent = cmds.getPanel(withFocus=True)
        if not panelCurrent:
            cmds.warning("Isolate: no active model panel.")
            return
        state = cmds.isolateSelect(panelCurrent, q=True, state=True)
        if state == 1:
            mel.eval("ToggleIsolateSelect;")
            mel.eval("ToggleIsolateSelect;")
        else:
            mel.eval("ToggleIsolateSelect;")
        global _NLTA_ISOLATE_PANEL
        _NLTA_ISOLATE_PANEL = panelCurrent
    finally:
        if selection:
            cmds.select(selection, replace=True)
        else:
            cmds.select(clear=True)


def UnIsolateEffectVertex(*args, **kwargs):
    """Turn off Isolate Select in the same model panel as the last Isolate.

    Does not change skin weights, influence locks, selection or Paint UI.
    The fallback supports module reloads that clear the cached panel name.
    """
    global _NLTA_ISOLATE_PANEL
    model_panels = cmds.getPanel(type="modelPanel") or []
    if not model_panels:
        return False
    focused = cmds.getPanel(withFocus=True)
    candidates = []
    for panel in (_NLTA_ISOLATE_PANEL, focused):
        if panel in model_panels and panel not in candidates:
            candidates.append(panel)
    candidates.extend(p for p in model_panels if p not in candidates)
    for panel in candidates:
        if cmds.isolateSelect(panel, query=True, state=True):
            cmds.isolateSelect(panel, state=False)
            _NLTA_ISOLATE_PANEL = None
            return True
    return False


def clearMesh(*arr):
    for mesh in cmds.ls(selection=True):
        cmds.select(mesh)
        mel.eval('DeleteHistory;')
        cmds.setAttr(mesh+".translate",e=True,lock=0)
        cmds.setAttr(mesh+".rotate",e=True,lock=0)
        cmds.setAttr(mesh+".scale",e=True,lock=0)
        cmds.setAttr(mesh+".visibility",e=True,lock=0)
        mel.eval('makeIdentity -apply true -t 1 -r 1 -s 1 -n 0 -pn 1;')
        mel.eval('ResetTransformations;')




def ClearWeight(JointActive=None):
    verts = NLTA_Mesh.GetVertexsSelected() or []
    if not verts:
        return

    mesh = verts[0].split(".")[0]
    verts = [vert for vert in verts if vert.split(".")[0] == mesh]
    dagPath, skinFn, skin = GetSkinApi(mesh)
    if skinFn is None:
        cmds.warning("Haven't skinCluster")
        return

    jointActive = JointActive or GetActivePaintJoint(skin)
    if not jointActive:
        cmds.warning("No active paint influence found.")
        return

    influences = skinFn.influenceObjects()
    names = [influence.partialPathName() for influence in influences]
    fullNames = [influence.fullPathName() for influence in influences]
    sourceIndex = names.index(jointActive) if jointActive in names else (
        fullNames.index(jointActive) if jointActive in fullNames else -1
    )
    if sourceIndex < 0:
        cmds.warning("{} is not an influence of {}.".format(jointActive, skin))
        return

    vertexIds = [int(vert.rsplit("[", 1)[1].rstrip("]")) for vert in verts]
    component = CreateVertexComponent(vertexIds)
    weights, influenceCount = skinFn.getWeights(dagPath, component)
    newWeights = om.MDoubleArray(weights)
    changed = False

    for row in range(len(vertexIds)):
        offset = row * influenceCount
        sourceWeight = weights[offset + sourceIndex]
        if sourceWeight <= 0.0:
            continue

        dominantIndex = max(
            (i for i in range(influenceCount) if i != sourceIndex),
            key=lambda i: weights[offset + i],
            default=None
        )
        if dominantIndex is None:
            continue

        newWeights[offset + dominantIndex] += sourceWeight
        newWeights[offset + sourceIndex] = 0.0
        changed = True

    if changed:
        NLTA_OpenMaya.SetSkinWeightsUndoable(dagPath, skinFn, component, newWeights)
        cmds.skinCluster(skin, e=True, forceNormalizeWeights=True)

    return changed

def setMiddleWeight(*arr):
    cmds.currentTime(0)
    selection = cmds.ls(os=True, fl=True) or []
    joints = cmds.ls(selection, type="joint") or []
    vertices = [item for item in selection if ".vtx[" in item]

    if not joints or not vertices:
        cmds.warning("Select the middle joint, optional extra joints, and vertices.")
        return

    mesh = vertices[0].split(".")[0]
    vertices = [vertex for vertex in vertices if vertex.split(".")[0] == mesh]
    skinCluster = GetSkinCluster(mesh)
    if not skinCluster:
        cmds.warning("No skinCluster found on {}.".format(mesh))
        return
    bound = _SkinInfluencePaths(skinCluster)
    resolved = [_BoundJoint(skinCluster, joint, bound) for joint in joints]
    if any(joint is None for joint in resolved):
        cmds.warning("Selected joints must be influences of {}.".format(skinCluster))
        return
    middleJoint, jointArray = resolved[0], resolved[1:]

    skinJoints = bound
    lockState = {joint: cmds.getAttr(joint + ".liw") for joint in skinJoints if cmds.objExists(joint + ".liw")}

    try:
        for joint in skinJoints:
            if cmds.objExists(joint + ".liw"):
                cmds.setAttr(joint + ".liw", 0)

        averageWeight = 1.0 / float(len(jointArray) + 1)
        values = [(middleJoint, averageWeight)] + [(joint, averageWeight) for joint in jointArray]
        for vertex in vertices:
            cmds.skinPercent(skinCluster, vertex, transformValue=values, normalize=True)
    finally:
        for joint, state in lockState.items():
            if cmds.objExists(joint + ".liw"):
                cmds.setAttr(joint + ".liw", state)

    cmds.select(jointArray or [middleJoint], r=True)
    component()
    cmds.select(vertices, r=True)


def _MirrorTopologyPairs(points, faces, axisIndex):
    """Build a reversible vertex map from geometric seeds and face topology."""
    from collections import defaultdict, deque

    def edge(a, b):
        return (min(a, b), max(a, b))

    edges = defaultdict(list)
    neighbours = defaultdict(set)
    faceEdges = []
    for fid, face in enumerate(faces):
        loop = []
        for a, b in zip(face, face[1:] + face[:1]):
            key = edge(a, b)
            edges[key].append(fid)
            neighbours[a].add(b)
            neighbours[b].add(a)
            loop.append(key)
        faceEdges.append(loop)

    # Exact/near-exact positions are only seeds, never final vertex partners.
    # Scale the tolerance with the mesh, not Maya's UI linear unit.
    spans = [max(p[k] for p in points) - min(p[k] for p in points) for k in range(3)]
    tolerance = max(max(spans) * 0.0001, 1e-7)
    grid = defaultdict(list)

    def cell(p):
        return tuple(int(round(p[k] / tolerance)) for k in range(3))

    for i, p in enumerate(points):
        grid[cell(p)].append(i)
    nearest = {}
    limit = tolerance * tolerance
    for i, p in enumerate(points):
        reflected = list(p)
        reflected[axisIndex] *= -1.0
        x, y, z = cell(reflected)
        hits = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((x + dx, y + dy, z + dz), ()):
                        if len(neighbours[i]) != len(neighbours[j]):
                            continue
                        d = sum((points[j][k] - reflected[k]) ** 2 for k in range(3))
                        if d <= limit:
                            hits.append((d, j))
        hits.sort()
        if hits and (len(hits) == 1 or hits[1][0] - hits[0][0] > limit * 0.01):
            nearest[i] = hits[0][1]
    anchors = {i: j for i, j in nearest.items() if nearest.get(j) == i}

    def walk(a, b, va, vb):
        # Reflection reverses face winding. Walk both shells across matching edges.
        vertexMap, faceMap = {}, {}
        queue = deque([(a, b, va, vb)])
        while queue:
            fa, fb, u, v = queue.popleft()
            if fa in faceMap or fb in faceMap:
                if faceMap.get(fa) != fb or faceMap.get(fb) != fa or vertexMap.get(u) != v:
                    return None
                continue
            aa, bb = faces[fa], faces[fb]
            if len(aa) != len(bb) or len(aa) < 3:
                return None
            ia, ib = aa.index(u), bb.index(v)
            pairs = [(aa[(ia + k) % len(aa)], bb[(ib - k) % len(bb)]) for k in range(len(aa))]
            faceMap[fa], faceMap[fb] = fb, fa
            for i, j in pairs:
                if vertexMap.get(i, j) != j or vertexMap.get(j, i) != i:
                    return None
                vertexMap[i], vertexMap[j] = j, i
            for (i, j), (ni, nj) in zip(pairs, pairs[1:] + pairs[:1]):
                ea, eb = edges[edge(i, ni)], edges[edge(j, nj)]
                if len(ea) != len(eb) or len(ea) > 2:
                    return None
                if len(ea) == 2:
                    na = ea[1] if ea[0] == fa else ea[0]
                    nb = eb[1] if eb[0] == fb else eb[0]
                    queue.append((na, nb, i, j))
        return vertexMap

    # Group connected faces so disconnected mirrored shells are supported.
    remaining = set(range(len(faces)))
    shells = []
    while remaining:
        first = min(remaining)
        remaining.remove(first)
        shell, queue = [first], deque([first])
        while queue:
            fid = queue.popleft()
            for e in faceEdges[fid]:
                for other in edges[e]:
                    if other in remaining:
                        remaining.remove(other)
                        shell.append(other)
                        queue.append(other)
        shells.append(shell)

    mapping = {}
    for shell in shells:
        if any(v in mapping for v in faces[shell[0]]):
            continue
        seeds = []
        for fa in shell:
            face = faces[fa]
            for u, n in zip(face, face[1:] + face[:1]):
                v, m = anchors.get(u), anchors.get(n)
                if v is None or m is None or v == m:
                    continue
                for fb in edges.get(edge(v, m), ()):
                    other = faces[fb]
                    if len(other) != len(face) or other[(other.index(v) - 1) % len(other)] != m:
                        continue
                    # Prefer seeds supported by more anchors and a real center seam.
                    start, end = face.index(u), other.index(v)
                    support = sum(anchors.get(face[(start + k) % len(face)]) ==
                                  other[(end - k) % len(other)] for k in range(len(face)))
                    seam = int(u == v and n == m)
                    seeds.append((-support, -seam, fa, fb, u, v))
        best, bestScore, ambiguous = None, -1, False
        tested = set()
        for _, _, fa, fb, u, v in sorted(seeds):
            key = (fa, fb, u, v)
            if key in tested:
                continue
            if best is not None and best.get(u) == v:
                # A matching anchor alone is not enough to skip a distinct face alignment.
                other = faces[fb]
                if all(best.get(a) == other[(other.index(v) - k) % len(other)]
                       for k, a in enumerate(faces[fa][faces[fa].index(u):] + faces[fa][:faces[fa].index(u)])):
                    continue
            tested.add(key)
            candidate = walk(fa, fb, u, v)
            if candidate is not None and not any(i in mapping for i in candidate):
                score = sum(anchors.get(i) == j for i, j in candidate.items())
                if score > bestScore:
                    best, bestScore, ambiguous = candidate, score, False
                elif score == bestScore and candidate != best:
                    ambiguous = True
            if len(tested) >= 16:
                break
        if best is not None and not ambiguous:
            mapping.update(best)

    # Cut the topological center seam. Determine direction once per paired
    # region, so individual crossing vertices never change their logical side.
    remaining = {i for i, j in mapping.items() if i != j}
    regions, regionOf = [], {}
    while remaining:
        first = min(remaining)
        remaining.remove(first)
        region, queue = [], deque([first])
        rid = len(regions)
        while queue:
            i = queue.popleft()
            region.append(i)
            regionOf[i] = rid
            for j in neighbours[i]:
                if j in remaining and mapping[i] != j:
                    remaining.remove(j)
                    queue.append(j)
        regions.append(region)

    pairs = []
    for rid, region in enumerate(regions):
        opposite = {regionOf[mapping[i]] for i in region}
        if len(opposite) != 1:
            continue
        other = next(iter(opposite))
        if other == rid or other < rid or len(regions[other]) != len(region):
            continue
        if any(regionOf[mapping[i]] != rid for i in regions[other]):
            continue
        vote = 0
        for i in region:
            delta = points[i][axisIndex] - points[mapping[i]][axisIndex]
            vote += int(delta > tolerance) - int(delta < -tolerance)
        if not vote:
            continue
        pairs.extend((i, mapping[i]) if vote > 0 else (mapping[i], i) for i in region)
    return pairs, mapping


def _MirrorInfluenceIndices(skinFn):
    influences = [dag.fullPathName() for dag in skinFn.influenceObjects()]
    leaves = [name.rsplit("|", 1)[-1] for name in influences]
    labels = []
    for name in influences:
        if cmds.nodeType(name) == "joint":
            side = cmds.getAttr(name + ".side")
            typ = cmds.getAttr(name + ".type")
            label = cmds.getAttr(name + ".otherType") if typ == 18 else ""
            labels.append((side, typ, label))
        else:
            labels.append((0, 0, ""))
    mapping = []
    for i, leaf in enumerate(leaves):
        namespace, sep, base = leaf.rpartition(":")
        mirrored = NLTA_General.GetMirrorName(base)
        candidates = []
        if mirrored != base:
            target = namespace + sep + mirrored
            candidates = [j for j, name in enumerate(leaves) if name == target]
        side, typ, label = labels[i]
        if not candidates and side in (1, 2) and typ:
            candidates = [j for j, value in enumerate(labels)
                          if value == (3 - side, typ, label)
                          and leaves[j].rpartition(":")[0] == namespace]
        if len(candidates) == 1:
            mapping.append(candidates[0])
        elif mirrored != base or side in (1, 2):
            mapping.append(None)
        else:
            mapping.append(i)
    for i, j in enumerate(tuple(mapping)):
        if j is not None and mapping[j] != i:
            mapping[i] = None
    return influences, mapping


def _MirrorInfluenceSides(skinFn, skin, influenceMap, axisIndex, direction):
    """Orient influence pairs in the geometry's bind space."""
    geometryMatrix = om.MMatrix(cmds.getAttr(skin + ".geomMatrix"))
    inverse = geometryMatrix.inverse()
    positions = []
    for dag in skinFn.influenceObjects():
        index = skinFn.indexForInfluenceObject(dag)
        bind = om.MMatrix(cmds.getAttr("{}.bindPreMatrix[{}]".format(skin, index))).inverse()
        point = om.MPoint(bind[12], bind[13], bind[14]) * inverse
        positions.append(point[axisIndex])
    pairs = []
    for i, j in enumerate(influenceMap):
        if j is None or j <= i:
            continue
        delta = positions[i] - positions[j]
        if abs(delta) <= 1e-8:
            continue
        positive, negative = (i, j) if delta > 0 else (j, i)
        pairs.append((positive, negative) if direction == "+" else (negative, positive))
    return pairs


def _MirrorInfluenceRow(original, reflected, pairs, neutral, maxInfluences=0):
    """Keep source influences fixed and replace only their mirrored partners."""
    tolerance = 1e-8
    if abs(sum(original) - 1.0) > tolerance or abs(sum(reflected) - 1.0) > tolerance:
        return None
    values = list(original)
    for src, dst in pairs:
        values[dst] = reflected[src]

    # Only non-protected influences can absorb the remaining budget.
    # Never normalize a protected source influence down.
    fixed = sum(value for i, value in enumerate(values) if i not in neutral)
    remaining = 1.0 - fixed
    if remaining < -tolerance:
        return None
    remaining = max(0.0, remaining)
    if neutral:
        total = sum(original[i] for i in neutral)
        if total > tolerance:
            for i in neutral:
                values[i] = remaining * original[i] / total
        elif remaining > tolerance:
            total = sum(reflected[i] for i in neutral)
            if total <= tolerance:
                return None
            for i in neutral:
                values[i] = remaining * reflected[i] / total
        else:
            for i in neutral:
                values[i] = 0.0
    elif remaining > tolerance:
        return None
    if maxInfluences and sum(v > tolerance for v in values) > maxInfluences:
        return None
    if abs(sum(values) - 1.0) > tolerance:
        return None
    return values


def _SmartClosestTriangle(point, a, b, c):
    """Closest point on a triangle, including degenerate triangles."""
    def dot(u, v):
        return sum(x * y for x, y in zip(u, v))

    def sub(u, v):
        return tuple(x - y for x, y in zip(u, v))

    ab, ac, ap = sub(b, a), sub(c, a), sub(point, a)
    aa, bb, cc = dot(ab, ab), dot(ab, ac), dot(ac, ac)
    denominator = aa * cc - bb * bb
    candidates = []
    if denominator > max(aa * cc * 1e-14, 0.0):
        d, e = dot(ap, ab), dot(ap, ac)
        u = (cc * d - bb * e) / denominator
        v = (aa * e - bb * d) / denominator
        if u >= 0.0 and v >= 0.0 and u + v <= 1.0:
            candidates.append((1.0 - u - v, u, v))
    corners = (a, b, c)
    for i, j in ((0, 1), (1, 2), (2, 0)):
        edge = sub(corners[j], corners[i])
        length = dot(edge, edge)
        t = max(0.0, min(1.0, dot(sub(point, corners[i]), edge) / length)) if length else 0.0
        weights = [0.0, 0.0, 0.0]
        weights[i], weights[j] = 1.0 - t, t
        candidates.append(tuple(weights))

    def distance(weights):
        return sum((sum(weights[i] * corners[i][k] for i in range(3)) - point[k]) ** 2
                   for k in range(3))

    weights = min(candidates, key=distance)
    return distance(weights), weights


def _SmartTriangleTree(points, triangles):
    """AABB hierarchy over the original triangles, no scene nodes needed."""
    bounds = []
    for triangle in triangles:
        corners = [points[i] for i in triangle]
        low = tuple(min(p[k] for p in corners) for k in range(3))
        high = tuple(max(p[k] for p in corners) for k in range(3))
        bounds.append((low, high))

    def build(indices):
        low = tuple(min(bounds[i][0][k] for i in indices) for k in range(3))
        high = tuple(max(bounds[i][1][k] for i in indices) for k in range(3))
        if len(indices) <= 8:
            return low, high, indices, None
        axis = max(range(3), key=lambda k: high[k] - low[k])
        indices.sort(key=lambda i: bounds[i][0][axis] + bounds[i][1][axis])
        mid = len(indices) // 2
        return low, high, build(indices[:mid]), build(indices[mid:])

    return build(list(range(len(triangles)))) if triangles else None


def _SmartClosestSurface(point, points, triangles, tree, limit):
    """Return the closest triangle vertex IDs and interpolation coefficients."""
    if tree is None:
        return None
    bestDistance = limit * limit
    best = None
    ambiguous = False
    epsilon = max(bestDistance * 1e-10, 1e-20)

    def boxDistance(node):
        low, high = node[:2]
        return sum(max(low[k] - point[k], point[k] - high[k], 0.0) ** 2
                   for k in range(3))

    def visit(node):
        nonlocal bestDistance, best, ambiguous
        if boxDistance(node) > bestDistance + epsilon:
            return
        low, high, left, right = node
        if right is not None:
            for child in sorted((left, right), key=boxDistance):
                visit(child)
            return
        for index in left:
            ids = triangles[index]
            distance, weights = _SmartClosestTriangle(point, *(points[i] for i in ids))
            if distance > bestDistance + epsilon or distance > limit * limit:
                continue
            candidate = {i: w for i, w in zip(ids, weights) if w > 1e-7}
            if best is None or distance < bestDistance - epsilon:
                bestDistance, best, ambiguous = distance, candidate, False
            elif any(abs(candidate.get(i, 0.0) - best.get(i, 0.0)) > 1e-6
                     for i in set(candidate) | set(best)):
                ambiguous = True

    visit(tree)
    return list(best.items()) if best and not ambiguous else None


def _SmartMirrorSamples(inputMesh, points, faces, selected, axisIndex):
    """Sample the reflected selection on the original mesh surface."""
    from collections import defaultdict
    from math import sqrt

    spans = [max(p[k] for p in points) - min(p[k] for p in points) for k in range(3)]
    tolerance = max(max(spans) * 0.00001, 1e-7)
    grid = defaultdict(list)
    edgeSize = [0.0] * len(points)

    def cell(point):
        return tuple(int(round(value / tolerance)) for value in point)

    for i, point in enumerate(points):
        grid[cell(point)].append(i)
    for face in faces:
        for a, b in zip(face, face[1:] + face[:1]):
            length = sqrt(sum((points[a][k] - points[b][k]) ** 2 for k in range(3)))
            edgeSize[a] = max(edgeSize[a], length)
            edgeSize[b] = max(edgeSize[b], length)

    low = [min(points[i][k] for i in selected) for k in range(3)]
    high = [max(points[i][k] for i in selected) for k in range(3)]
    _, triangleIds = inputMesh.getTriangles()
    triangles = [tuple(triangleIds[i:i + 3]) for i in range(0, len(triangleIds), 3)]
    tree = _SmartTriangleTree(points, triangles)
    samples = {}
    for vertex, point in enumerate(points):
        reflected = list(point)
        reflected[axisIndex] *= -1.0
        # Do not project distant parts of the mesh onto the selected patch.
        limit = max(tolerance, edgeSize[vertex] * 0.5)
        if any(reflected[k] < low[k] - tolerance or reflected[k] > high[k] + tolerance
               for k in range(3)):
            continue
        x, y, z = cell(reflected)
        hits = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for i in grid.get((x + dx, y + dy, z + dz), ()):
                        d2 = sum((points[i][k] - reflected[k]) ** 2 for k in range(3))
                        if d2 <= tolerance * tolerance:
                            hits.append((d2, i))
        hits.sort()
        if hits:
            # A coincident unselected vertex or ambiguous shell must not receive
            # an arbitrary source value.
            if len(hits) > 1 and hits[1][0] - hits[0][0] <= tolerance * tolerance * 0.01:
                continue
            source = hits[0][1]
            if source in selected:
                samples[vertex] = [(source, 1.0)]
            continue
        contributors = _SmartClosestSurface(reflected, points, triangles, tree, limit)
        if not contributors or any(i not in selected for i, _ in contributors):
            continue
        total = sum(value for _, value in contributors)
        samples[vertex] = [(i, value / total) for i, value in contributors]
    return samples


def _SmartMirrorPlan(samples, selected, rows, influenceMap, influencePairs, maxInfluences=0):
    """Copy only active source influence fields to their opposite columns."""
    active = [(src, dst) for src, dst in influencePairs
              if any(rows[i][src] > 1e-8 for i in selected)]
    if not active:
        return {}, set(), 0
    # Preserve all directional source columns and unresolved influences.
    protected = {src for src, _ in influencePairs} | {
        i for i, j in enumerate(influenceMap) if j is None}
    destinations = {dst for _, dst in active}
    neutral = set(range(len(influenceMap))) - protected - destinations
    changes, conflicts = {}, set()
    for vertex, contributors in sorted(samples.items()):
        original = rows[vertex]
        reflected = [sum(rows[i][j] * coefficient for i, coefficient in contributors)
                     for j in range(len(original))]
        values = _MirrorInfluenceRow(original, reflected, active, neutral, maxInfluences)
        if values is None:
            conflicts.add(vertex)
        elif any(abs(a - b) > 1e-10 for a, b in zip(original, values)):
            changes[vertex] = values
    return changes, conflicts, len(active)


def _MirrorSkinTopology(mesh, skin, axis, direction, components, paintSkin):
    if not components:
        cmds.warning("Smart Mirror: select source vertices first.")
        return False
    dag = NLTA_OpenMaya.GetDagPath(_SkinGeometryShape(mesh))
    skinFn = getSkinClusterFn(skin)
    meshFn = om.MFnMesh(dag)
    # Use the actual skinCluster input, not the currently posed output mesh.
    dep = om.MFnDependencyNode(skinFn.object())
    index = skinFn.indexForOutputShape(dag.node())
    inputPlug = dep.findPlug("input", False).elementByLogicalIndex(index)
    inputMesh = om.MFnMesh(inputPlug.child(dep.attribute("inputGeometry")).asMObject())
    counts, ids = inputMesh.getVertices()
    outCounts, outIds = meshFn.getVertices()
    if list(counts) != list(outCounts) or list(ids) != list(outIds):
        cmds.warning("Mirror Skin: skin input/output topology differs. No weights changed.")
        return False
    points = [(p.x, p.y, p.z) for p in inputMesh.getPoints(om.MSpace.kObject)]
    if not points:
        return False
    faces, cursor = [], 0
    for count in counts:
        faces.append(list(ids[cursor:cursor + count]))
        cursor += count

    axisIndex = {"x": 0, "y": 1, "z": 2}[axis]
    selected = {int(item.rsplit("[", 1)[1][:-1]) for item in components}
    if not selected or any(i < 0 or i >= len(points) for i in selected):
        cmds.warning("Smart Mirror: invalid vertex selection.")
        return False
    # Reflect the complete selected field, including vertices beyond the plane.
    samples = _SmartMirrorSamples(inputMesh, points, faces, selected, axisIndex)
    if not samples:
        cmds.warning("Smart Mirror: no reflected surface samples. No weights changed.")
        return False
    influences, influenceMap = _MirrorInfluenceIndices(skinFn)
    influencePairs = _MirrorInfluenceSides(skinFn, skin, influenceMap, axisIndex, direction)
    if not influencePairs:
        cmds.warning("Smart Mirror: no reliable directional influence pairs. No weights changed.")
        return False
    readIds = sorted(selected | set(samples))
    comp = CreateVertexComponent(readIds)
    weights, influenceCount = skinFn.getWeights(dag, comp)
    rows = {i: list(weights[row * influenceCount:(row + 1) * influenceCount])
            for row, i in enumerate(readIds)}
    maintain = cmds.getAttr(skin + ".maintainMaxInfluences")
    maximum = cmds.getAttr(skin + ".maxInfluences") if maintain else 0
    plan, conflicts, activeCount = _SmartMirrorPlan(samples, selected, rows, influenceMap,
                                                    influencePairs, maximum)
    if not activeCount:
        cmds.warning("Smart Mirror: selection has no weights on the chosen source influences.")
        return False
    changes = sorted(plan.items())
    if conflicts:
        cmds.warning("Smart Mirror: {} vertices have insufficient weight budget, unnormalized "
                     "weights or exceed Max Influences. Left unchanged.".format(len(conflicts)))
    if not changes:
        print("[Smart Mirror] No weights changed.")
        return not conflicts

    # Native commands keep Undo working. Read all source weights before writes.
    locks = {name: cmds.getAttr(name + ".liw") for name in influences
             if cmds.objExists(name + ".liw") and cmds.getAttr(name + ".liw")}
    normalize = cmds.getAttr(skin + ".normalizeWeights")
    cmds.undoInfo(openChunk=True, chunkName="NLTA Mirror Skin Influence")
    try:
        for name in locks:
            cmds.setAttr(name + ".liw", 0)
        cmds.setAttr(skin + ".normalizeWeights", 0)
        cmds.setAttr(skin + ".maintainMaxInfluences", 0)
        groups = {}
        for vertex, values in changes:
            groups.setdefault(tuple(values), []).append("{}.vtx[{}]".format(mesh, vertex))
        for values, targets in groups.items():
            cmds.skinPercent(skin, targets, tv=list(zip(influences, values)), normalize=False)
    finally:
        try:
            cmds.setAttr(skin + ".normalizeWeights", normalize)
            cmds.setAttr(skin + ".maintainMaxInfluences", maintain)
            for name, value in locks.items():
                cmds.setAttr(name + ".liw", value)
        finally:
            cmds.undoInfo(closeChunk=True)
    # Keep the original selection for repeatable Smart Mirror operations.
    print("[Smart Mirror Field] {} | {} selected | {} reflected | {} active pairs | {} changed | {} conflicts".format(
        direction + axis.upper(), len(selected), len(samples), activeCount, len(changes), len(conflicts)))
    return True


def smartMirrorSkin(*arr):
    direction = cmds.confirmDialog(
        title="Smart Mirror",
        message="Choose source direction",
        button=["+X", "-X", "Cancel"],
        defaultButton="+X", cancelButton="Cancel", dismissString="Cancel")
    if direction in ("+X", "-X"):
        return mirrorSkin("x", direction[0], smart=True)
    return False


def mirrorSkin(axis, neg_pos, *arr, smart=False):
    """Mirror selected vertices, or the whole skinned mesh when none are selected.

    Resolve Paint Skin components even when Maya includes their mesh or
    returns shape and transform DAG paths. Keep Paint Skin active.
    Vertices outside an explicitly selected region retain their weights.
    """
    selection = cmds.ls(sl=True, fl=True, long=True) or []
    context = cmds.currentCtx()
    try:
        context_type = cmds.contextInfo(context, c=True) or ""
    except RuntimeError:
        context_type = ""
    paint_skin = "artAttrSkin" in (context + " " + context_type)

    def mesh_transform(item):
        node = item.split(".", 1)[0]
        if cmds.nodeType(node) == "mesh":
            return (cmds.listRelatives(node, parent=True, fullPath=True) or [node])[0]
        return (cmds.ls(node, long=True) or [node])[0]

    # Vertex components take precedence over mesh or joint selections.
    components = [item for item in selection if ".vtx[" in item]
    if paint_skin and not components:
        active = om.MGlobal.getActiveSelectionList()
        for index in range(active.length()):
            try:
                dag, component = active.getComponent(index)
            except (RuntimeError, TypeError, ValueError):
                continue
            if component.apiType() == om.MFn.kMeshVertComponent:
                components.extend("{}.vtx[{}]".format(dag.fullPathName(), vertex)
                                  for vertex in om.MFnSingleIndexedComponent(component).getElements())
    if not selection and not components and not paint_skin:
        cmds.warning("Select a skinned mesh or some of its vertices.")
        return False

    axis = str(axis).lower()
    faces = {"x": "YZ", "y": "XZ", "z": "XY"}
    if axis not in faces or neg_pos not in ("-", "+"):
        cmds.warning("mirrorSkin expects axis x/y/z and direction +/-.")
        return False

    if components:
        meshes = {mesh_transform(item) for item in components}
        if len(meshes) != 1:
            cmds.warning("Mirror Skin requires vertices from one mesh: {}.".format(", ".join(sorted(meshes))))
            return False
        mesh = next(iter(meshes))
    else:
        # Object selection means mirror the entire mesh, even while Paint Skin
        # is active. Maya may leave only a joint (or no DAG selection) while
        # painting; in that case use the active skin session's mesh.
        mesh = None
        for item in selection:
            candidate = mesh_transform(item)
            if GetSkinCluster(candidate):
                mesh = candidate
                break
        if mesh is None and paint_skin:
            session = EnsureSkinSession(warn=False)
            if session:
                mesh = session["mesh"]
        if mesh is None:
            cmds.warning("Select a skinned mesh or activate Paint Skin Weights.")
            return False
    skin = GetSkinCluster(mesh)
    if not skin:
        cmds.warning("No skinCluster found on {}.".format(mesh))
        return False

    if smart:
        if not components:
            cmds.warning("Smart Mirror: select source vertices first.")
            return False
        return _MirrorSkinTopology(mesh, skin, axis, neg_pos, components, paint_skin)

    options = dict(sourceSkin=skin, destinationSkin=skin,
                   mirrorMode=faces[axis], mirrorInverse=(neg_pos == "-"),
                   surfaceAssociation="closestPoint",
                   influenceAssociation=["closestJoint", "oneToOne"])

    # No explicit vertices: mirror the full mesh in or out of Paint Skin.
    if not components:
        cmds.copySkinWeights(**options)
        return True

    # Paint Skin selection must stay in its own context; symmetry selection
    # commands can clear the component selection when Artisan is active.
    sourceIds = {int(match.group(1)) for item in components
                 for match in [re.search(r"\.vtx\[(\d+)\]$", item)] if match}
    expanded = set(sourceIds)
    reflected_selection = []
    if not paint_skin:
        try:
            mel.eval("reflectionSetMode object{};".format(axis))
            reflected_selection += cmds.ls(sl=True, fl=True, long=True) or []
        finally:
            mel.eval("reflectionSetMode none;")
        reflected_selection += cmds.ls(sl=True, fl=True, long=True) or []

    for item in reflected_selection:
        if ".vtx[" not in item or mesh_transform(item) != mesh:
            continue
        match = re.search(r"\.vtx\[(\d+)\]$", item)
        if match:
            expanded.add(int(match.group(1)))

    dagPath, skinFn, _ = GetSkinApi(mesh, skin)
    meshFn = om.MFnMesh(dagPath)
    count = meshFn.numVertices
    if any(i >= count for i in expanded):
        cmds.warning("Vertex selection does not match the current mesh.")
        return False

    # Some Maya scenes do not expand an EXISTING selection when reflection
    # is switched on. Find the opposite vertices by object-space position in
    # that case, using Maya's current symmetry tolerance.
    partnerFound = expanded != sourceIds
    if expanded == sourceIds:
        points = meshFn.getPoints(om.MSpace.kObject)
        tolerance = float(cmds.symmetricModelling(q=True, tolerance=True) or 0.001)
        tolerance = max(tolerance, 1e-6)
        axisIndex = {"x": 0, "y": 1, "z": 2}[axis]
        grid = {}
        for i, p in enumerate(points):
            key = tuple(int(round(p[k] / tolerance)) for k in range(3))
            grid.setdefault(key, []).append(i)

        for sourceId in sourceIds:
            p = points[sourceId]
            target = [p[0], p[1], p[2]]
            target[axisIndex] = -target[axisIndex]
            key = tuple(int(round(target[k] / tolerance)) for k in range(3))
            nearest, distance2 = None, tolerance * tolerance
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for i in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                            candidate = points[i]
                            diff2 = sum((candidate[k] - target[k]) ** 2 for k in range(3))
                            if diff2 <= distance2:
                                nearest, distance2 = i, diff2
            if nearest is not None:
                expanded.add(nearest)
                if nearest != sourceId:
                    partnerFound = True

    # Avoid modifying unrelated weights if symmetry did not find any opposite
    # vertices (unless the selection is entirely on the symmetry seam).
    if not partnerFound:
        points = meshFn.getPoints(om.MSpace.kObject)
        axisIndex = {"x": 0, "y": 1, "z": 2}[axis]
        if any(abs(points[i][axisIndex]) > 1e-6 for i in sourceIds):
            cmds.warning("Could not find mirrored vertices. Skin weights were not changed.")
            return False

    # Unlike the old -selectedComponents flag, this works on Maya 2019-2024:
    # mirror normally, then restore all vertices outside the local mirrored area.
    untouched = [i for i in range(count) if i not in expanded]
    untouchedComp = CreateVertexComponent(untouched) if untouched else None
    originalWeights = None
    originalBlendWeights = None
    influenceCount = 0
    if untouchedComp is not None:
        originalWeights, influenceCount = skinFn.getWeights(dagPath, untouchedComp)
        originalBlendWeights = skinFn.getBlendWeights(dagPath, untouchedComp)

    cmds.undoInfo(openChunk=True, chunkName="NLTA Mirror Skin")
    try:
        try:
            cmds.copySkinWeights(**options)
        finally:
            if untouchedComp is not None:
                NLTA_OpenMaya.SetSkinWeightsUndoable(dagPath, skinFn, untouchedComp, originalWeights)
                NLTA_OpenMaya.SetBlendWeightsUndoable(dagPath, skinFn, untouchedComp, originalBlendWeights)
        # Keep the Paint Skin tool and its current vertex selection untouched.
        if not paint_skin:
            cmds.select(["{}.vtx[{}]".format(mesh, i) for i in sorted(expanded)], r=True)
        return True
    finally:
        cmds.undoInfo(closeChunk=True)


def _SkinGeometryShape(node):
    node = node.split(".", 1)[0]
    if not cmds.objExists(node):
        return None
    if cmds.nodeType(node) in ("mesh", "nurbsSurface"):
        return None if cmds.getAttr(node + ".intermediateObject") else node
    for shape in cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True) or []:
        if cmds.nodeType(shape) in ("mesh", "nurbsSurface"):
            return shape
    return None


def _SkinGeometryTransforms(selection=None):
    if selection is None:
        selection = cmds.ls(sl=True) or []
        if not selection:
            selection = (cmds.ls(type="mesh", long=True) or []) + (cmds.ls(type="nurbsSurface", long=True) or [])
    result, seen = [], set()
    for item in selection:
        shape = _SkinGeometryShape(item)
        if not shape:
            continue
        transform = (cmds.listRelatives(shape, parent=True, fullPath=True) or [shape])[0]
        transform = (cmds.ls(transform) or [transform])[0]
        if transform not in seen:
            result.append(transform)
            seen.add(transform)
    return result


def _SkinGeometryCluster(transform):
    shape = _SkinGeometryShape(transform)
    if not shape:
        return None
    return (cmds.ls(cmds.listHistory(shape, pruneDagObjects=True) or [], type="skinCluster") or [None])[0]


def ExportAllSkinUrl(folder, *arr):
    jsonData = {}
    jsonPath = os.path.join(folder, "skinData.json")
    version = cmds.about(version=True)
    for transform in _SkinGeometryTransforms():
        skin = _SkinGeometryCluster(transform)
        if not skin:
            continue
        transformName = transform.replace("|", "&").replace(":", "%")
        jsonData[transformName] = {"skinName": skin}
        options = dict(export=True, deformer=skin, path=folder,
                       weightPrecision=12, weightTolerance=0.0)
        if version != "2018":
            options["format"] = "XML"
        cmds.deformerWeights(transformName + ".xml", **options)
    NLTA_General.writeJsonFile(jsonPath, jsonData)
    return jsonData


def ExportAllSkin(*arr):
    folder_temp = os.path.dirname(pm.sceneName())
    if not folder_temp:
        folder_temp = mel.eval("SaveSceneAs;")
    folder_temp = os.path.dirname(pm.sceneName())
    if folder_temp:
        folder_temp = os.path.join(os.path.dirname(pm.sceneName()), 'bnlta_all_skins_export')
        folder_temp = cmds.encodeString(folder_temp)
        if os.path.exists(folder_temp):
            shutil.rmtree(folder_temp)
        if not os.path.exists(folder_temp):
            os.makedirs(folder_temp)
        ExportAllSkinUrl(folder_temp)
        cmds.warning("Done!!!")

def ExportFolderSkinSingle(url, *arr):
    if not url:
        return False

    meshes = _SkinGeometryTransforms()
    if not meshes:
        cmds.warning("Select one or more meshes or NURBS surfaces.")
        return False

    if not os.path.isdir(url):
        os.makedirs(url)

    data = {}
    originalSelection = cmds.ls(sl=True, long=True) or []

    try:
        for mesh in meshes:
            uuid = (cmds.ls(mesh, uuid=True) or [None])[0]
            if not uuid:
                continue

            parent = cmds.listRelatives(mesh, parent=True, fullPath=True) or []
            shortName = mesh.split("|")[-1]
            tempName = shortName if "NLTA_" in shortName else "NLTA_" + shortName

            data[uuid] = {
                "originalName": shortName,
                "parent": parent[0] if parent else None,
                "tempName": tempName
            }

            if parent:
                mesh = cmds.parent(mesh, world=True)[0]
            if mesh.split("|")[-1] != tempName:
                cmds.rename(mesh, tempName)

        targets = [node for uuid in data for node in (cmds.ls(uuid) or [])]
        meshesToExport = [node for node in targets if cmds.nodeType(_SkinGeometryShape(node)) == "mesh"]
        surfacesToExport = [node for node in targets if cmds.nodeType(_SkinGeometryShape(node)) == "nurbsSurface"]
        if not targets:
            cmds.warning("No valid geometry to export.")
            return False
        if meshesToExport:
            cmds.select(meshesToExport, r=True)
            cmds.file(
                os.path.join(url, "mesh.obj"),
                force=True,
                options="groups=1;ptgroups=0;materials=0;smoothing=0;normals=1",
                type="OBJexport",
                exportSelected=True
            )
        if surfacesToExport:
            cmds.select(surfacesToExport, r=True)
            cmds.file(os.path.join(url, "surfaces.ma"), force=True, type="mayaAscii",
                      options="v=0;", exportSelected=True, constructionHistory=False,
                      channels=False, constraints=False, expressions=False)
        cmds.select(targets, r=True)
        ExportAllSkinUrl(url)
        return True

    finally:
        for uuid, item in data.items():
            nodes = cmds.ls(uuid, long=True) or []
            if not nodes:
                continue
            node = nodes[0]
            if node.split("|")[-1] != item["originalName"]:
                node = cmds.rename(node, item["originalName"])
            if item["parent"] and cmds.objExists(item["parent"]):
                try:
                    cmds.parent(node, item["parent"])
                except RuntimeError:
                    pass

        existing = [node for node in originalSelection if cmds.objExists(node)]
        if existing:
            cmds.select(existing, r=True)

def ExportFolderSkin(*arr):
    result = cmds.fileDialog2(dialogStyle=2, fileMode=3, caption="Select Folder") or []
    if result:
        ExportFolderSkinSingle(result[0])

def ExportFolderSkinQuick(*arr):
    scenePath = cmds.file(q=True, sn=True)
    if not scenePath:
        cmds.warning("Please save scene first")
        return
    sceneFolder = os.path.dirname(scenePath)
    exportFolder = os.path.join(
        sceneFolder,
        "NLTA_Data",
        "MeshExport"
    )
    exportFolder = exportFolder.replace("\\", "/")
    if not os.path.exists(exportFolder):
        os.makedirs(exportFolder)
    ExportFolderSkinSingle(exportFolder)
    cmds.warning("Done!!!")

def _SkinXmlData(fileLink):
    root = xd.parse(fileLink)
    shapes = root.getElementsByTagName("shape")
    if len(shapes) != 1:
        raise ValueError("Expected one geometry in skin XML.")
    count = int(shapes[0].getAttribute("size"))
    if count <= 0:
        raise ValueError("Invalid component count in skin XML.")
    joints = list(dict.fromkeys(element.getAttribute("source")
                               for element in root.getElementsByTagName("weights")
                               if element.getAttribute("source")))
    if not joints:
        raise ValueError("No influences in skin XML.")
    return count, joints


def _SkinComponentCount(shape):
    if cmds.nodeType(shape) == "mesh":
        return cmds.polyEvaluate(shape, vertex=True)
    return len(cmds.ls(shape + ".cv[*][*]", flatten=True) or [])


def _ImportSkinWeights(folder, transformName, transform, skinName, influences, extraInfluences):
    # Prevent intermediate normalization and influence limits from changing XML weights.
    saved = {}
    changes = [(skinName + ".maintainMaxInfluences", 0),
               (skinName + ".normalizeWeights", 0)]
    for joint in influences:
        plug = joint + ".liw"
        if cmds.objExists(plug):
            changes.append((plug, 0))
    # Validate all required setting changes before touching the weight data.
    for plug, value in changes:
        old = cmds.getAttr(plug)
        if old != value:
            if not cmds.getAttr(plug, settable=True):
                raise RuntimeError("Cannot temporarily change " + plug)
            saved[plug] = old
    modified = []
    try:
        for plug, value in changes:
            if plug in saved:
                cmds.setAttr(plug, value)
                modified.append(plug)
        result = cmds.deformerWeights(transformName + ".xml", im=True, method="index",
                                      deformer=skinName, path=folder)
        if not result:
            raise RuntimeError("Skin weight import failed: " + transformName)
        if extraInfluences:
            shape = _SkinGeometryShape(transform)
            components = shape + (".vtx[*]" if cmds.nodeType(shape) == "mesh" else ".cv[*][*]")
            cmds.skinPercent(skinName, components,
                             transformValue=[(joint, 0.0) for joint in extraInfluences],
                             normalize=False)
        # Match the legacy and native Maya default final normalization pass.
        cmds.skinCluster(skinName, edit=True, forceNormalizeWeights=True)
    finally:
        for plug in reversed(modified):
            cmds.setAttr(plug, saved[plug])


def _UnlockSkinImportTransforms(transform, saved):
    # Unlock compound attributes first; a locked parent can prevent Maya
    # from freezing its individual XYZ channels even after unlocking them.
    plugs = [transform + "." + channel for channel in ("translate", "rotate", "scale")]
    plugs += [transform + "." + channel + axis
              for channel in ("translate", "rotate", "scale") for axis in "XYZ"]
    # Capture the original lock states before changing anything.
    saved.update((plug, bool(cmds.getAttr(plug, lock=True))) for plug in plugs)
    for plug in plugs:
        if cmds.getAttr(plug, lock=True):
            cmds.setAttr(plug, lock=False)


def _RestoreSkinImportTransforms(saved):
    # Restore children before their compound parents so parent locks do not
    # prevent individual channels from returning to their original state.
    failed = []
    for plug, locked in reversed(list(saved.items())):
        try:
            if bool(cmds.getAttr(plug, lock=True)) != locked:
                cmds.setAttr(plug, lock=locked)
        except RuntimeError as error:
            failed.append("{}: {}".format(plug, error))
    if failed:
        cmds.warning("Could not restore skin import transform locks: " + "; ".join(failed))


def ImportAllSkinUrl(folder, keepHistory, *arr, geometry=None):
    if not os.path.isdir(folder):
        cmds.warning("Skin data folder not found: " + folder)
        return False
    jsonPath = os.path.join(folder, "skinData.json")
    jsonData = NLTA_General.readJsonFile(jsonPath) if os.path.exists(jsonPath) else {}
    targets = _SkinGeometryTransforms(geometry)
    if not targets:
        cmds.warning("No geometry to import skin weights onto.")
        return False

    planned = []
    skipped = 0
    for transform in targets:
        transformName = transform.replace("|", "&").replace(":", "%")
        fileLink = os.path.join(folder, transformName + ".xml")
        if not os.path.isfile(fileLink):
            cmds.warning("No skin XML for " + transform)
            skipped += 1
            continue
        try:
            count, joints = _SkinXmlData(fileLink)
        except (ValueError, OSError, ExpatError) as error:
            cmds.warning("Invalid skin XML for {}: {}".format(transform, error))
            skipped += 1
            continue
        shape = _SkinGeometryShape(transform)
        if _SkinComponentCount(shape) != count:
            cmds.warning("Component count differs from skin XML: " + transform)
            skipped += 1
            continue
        existing = _SkinGeometryCluster(transform)
        isSurface = cmds.nodeType(shape) == "nurbsSurface"
        validJoints = []
        ambiguous = False
        missingJoints = []
        for joint in joints:
            matches = cmds.ls(joint, long=True) or []
            matches = [node for node in matches if cmds.nodeType(node) in ("joint", "transform")]
            if not matches:
                cmds.warning("Skipping missing skin influence: " + joint)
                missingJoints.append(joint)
            elif len(matches) > 1:
                cmds.warning("Ambiguous skin influence: " + joint)
                ambiguous = True
            else:
                validJoints.append(matches[0])
        if ambiguous or not validJoints or len(set(validJoints)) != len(validJoints):
            cmds.warning("No unambiguous skin import for " + transform)
            skipped += 1
            continue
        if missingJoints:
            cmds.warning("{}: {} missing influence(s); remaining weights will be normalized."
                         .format(transform, len(missingJoints)))
        extraInfluences = []
        if keepHistory or (isSurface and existing):
            if not existing:
                cmds.warning("No existing skinCluster on " + transform)
                skipped += 1
                continue
            bound = cmds.skinCluster(existing, query=True, influence=True) or []
            bound = set(cmds.ls(bound, long=True) or [])
            if not set(validJoints).issubset(bound):
                cmds.warning("Existing skin is missing XML influences: " + transform)
                skipped += 1
                continue
            extraInfluences = sorted(bound - set(validJoints))
        planned.append((transform, transformName, validJoints, existing, isSurface, extraInfluences))

    if not planned:
        cmds.warning("No skin weights imported.")
        return False
    cmds.currentTime(0)
    imported = 0
    for transform, transformName, validJoints, existing, isSurface, extraInfluences in planned:
        transformLocks = {}
        try:
            # Keep Surface construction history and existing skin connections intact.
            if not keepHistory and not isSurface:
                _UnlockSkinImportTransforms(transform, transformLocks)
                cmds.delete(transform, constructionHistory=True)
                cmds.makeIdentity(transform, apply=True, translate=True, rotate=True, scale=True, normal=False)
                cmds.xform(transform, zeroTransformPivots=True)
            shapes = [shape for shape in cmds.listRelatives(transform, shapes=True, noIntermediate=True, fullPath=True) or []
                      if cmds.nodeType(shape) in ("mesh", "nurbsSurface")]
            connections = []
            visibility = {shape: cmds.getAttr(shape + ".visibility") for shape in shapes}
            for shape in shapes:
                plug = shape + ".visibility"
                source = cmds.connectionInfo(plug, sourceFromDestination=True)
                if source:
                    connections.append((source, plug))
            try:
                for source, plug in connections:
                    cmds.disconnectAttr(source, plug)
                for shape in shapes:
                    try:
                        cmds.setAttr(shape + ".visibility", 1)
                    except RuntimeError:
                        pass
                if keepHistory or (isSurface and existing):
                    skinName = existing
                else:
                    skinName = cmds.skinCluster(validJoints + [transform], toSelectedBones=True,
                                                bindMethod=0, skinMethod=0, normalizeWeights=1,
                                                maximumInfluences=1, obeyMaxInfluences=False)[0]
                _ImportSkinWeights(folder, transformName, transform, skinName,
                                   validJoints + extraInfluences, extraInfluences)
                if transformName in jsonData:
                    desired = jsonData[transformName]["skinName"]
                    if desired != skinName and not cmds.objExists(desired):
                        cmds.rename(skinName, desired)
                imported += 1
            finally:
                for shape, value in visibility.items():
                    try:
                        cmds.setAttr(shape + ".visibility", value)
                    except RuntimeError:
                        pass
                for source, plug in connections:
                    cmds.connectAttr(source, plug, force=True)
        finally:
            _RestoreSkinImportTransforms(transformLocks)
    if skipped:
        cmds.warning("Imported {} skin(s); skipped {} geometry item(s).".format(imported, skipped))
    elif imported:
        cmds.warning("Imported {} skin(s).".format(imported))
    return bool(imported) and not skipped


def ImportAllSkin(*arr):
    scene = cmds.file(query=True, sceneName=True)
    if not scene:
        cmds.warning("Please save scene first")
        return False
    return ImportAllSkinUrl(os.path.join(os.path.dirname(scene), "bnlta_all_skins_export"), False)


def ImportAllSkinExist(*arr):
    scene = cmds.file(query=True, sceneName=True)
    if not scene:
        cmds.warning("Please save scene first")
        return False
    return ImportAllSkinUrl(os.path.join(os.path.dirname(scene), "bnlta_all_skins_export"), True)


def ImportFolderSkinSingle(url, *arr):
    if not url or not os.path.isdir(url):
        cmds.warning("Import folder not found.")
        return False

    importedNodes = []
    for file_ in sorted(os.listdir(url)):
        if not file_.lower().endswith(".obj") or not os.path.isfile(os.path.join(url, file_)):
            continue
        importedNodes.extend(cmds.file(
            os.path.join(url, file_), i=True, type="OBJ", ignoreVersion=True, ra=True,
            mergeNamespacesOnClash=False, namespace=":", options="mo=1",
            pr=True, returnNewNodes=True
        ) or [])
    surfaceFile = os.path.join(url, "surfaces.ma")
    if os.path.isfile(surfaceFile):
        importedNodes.extend(cmds.file(
            surfaceFile, i=True, type="mayaAscii", ignoreVersion=True, ra=True,
            mergeNamespacesOnClash=False, namespace=":", options="v=0;",
            pr=True, returnNewNodes=True
        ) or [])
    importedGeometry = _SkinGeometryTransforms(importedNodes)
    if not importedGeometry:
        cmds.warning("No geometry imported from folder: " + url)
        return False
    cmds.select(importedGeometry, r=True)
    return ImportAllSkinUrl(url, False, geometry=importedGeometry)


def ImportFolderSkin(*arr):
    result = cmds.fileDialog2(dialogStyle=2, fileMode=3, caption="Select Folder") or []
    if result:
        return ImportFolderSkinSingle(result[0])
    return False


def ImportFolderSkinQuick(*arr):
    scenePath = cmds.file(q=True, sn=True)
    if not scenePath:
        cmds.warning("Please save scene first")
        return False
    importFolder = os.path.join(os.path.dirname(scenePath), "NLTA_Data", "MeshExport")
    return ImportFolderSkinSingle(importFolder.replace("\\", "/"))


def fixMaxInfluence(*arr, maxInfluence=None):
    if maxInfluence is None:
        if not cmds.intField("maxInfluent", exists=True):
            cmds.warning('UI field "maxInfluent" was not found.')
            return
        maxInfluence = cmds.intField("maxInfluent", q=True, value=True)
    maxInfluence = int(maxInfluence)
    if maxInfluence < 1:
        cmds.warning("maxInfluence must be at least 1.")
        return

    shapes = cmds.ls(sl=True, dag=True, type="mesh", noIntermediate=True) or []
    if not shapes:
        shapes = cmds.ls(type="mesh", noIntermediate=True) or []

    for shape in shapes:
        mesh = (cmds.listRelatives(shape, parent=True, fullPath=True) or [shape])[0]
        dagPath, skinFn, skin = GetSkinApi(mesh)
        if skinFn is None:
            continue

        vertexCount = om.MFnMesh(dagPath).numVertices
        component = CreateVertexComponent(range(vertexCount))
        weights, influenceCount = skinFn.getWeights(dagPath, component)
        newWeights = om.MDoubleArray(weights)
        changed = False

        for vertexIndex in range(vertexCount):
            offset = vertexIndex * influenceCount
            weighted = [(i, weights[offset + i]) for i in range(influenceCount) if weights[offset + i] > 0.0]
            if len(weighted) <= maxInfluence:
                continue

            weighted.sort(key=lambda item: item[1], reverse=True)
            keep = {index for index, _ in weighted[:maxInfluence]}
            total = sum(weights[offset + i] for i in keep)
            if total <= 0.0:
                continue

            for i in range(influenceCount):
                newWeights[offset + i] = weights[offset + i] / total if i in keep else 0.0
            changed = True

        if changed:
            NLTA_OpenMaya.SetSkinWeightsUndoable(dagPath, skinFn, component, newWeights)

    cmds.warning("Done (OpenMaya)!!!")


def fixMaxInfluenceAll(maxValue,*arr):
    cmds.select(clear=True)
    for a in cmds.ls(type="mesh"):
        if a.endswith("Orig")!=True:
            for b in cmds.listHistory(a) or []:
                if cmds.objExists(b) and cmds.objectType(b) == "skinCluster":
                    cmds.select(cmds.listRelatives(a,parent=True)[0],add=True)
    fixMaxInfluence(maxValue)
    cmds.warning("Done!!!")

def checkMaxInfluentNumber(val, *arr):
    return checkMaxInfluenceNumber(val)


def checkMaxInfluenceNumber(maxValue, *args):
    selection = cmds.ls(sl=True, fl=True) or []
    if not selection:
        cmds.warning("No object selected")
        return []

    mesh = selection[0].split(".")[0]
    dagPath, skinFn, skin = GetSkinApi(mesh)
    if skinFn is None:
        cmds.warning("No skinCluster found")
        return []

    vertexCount = om.MFnMesh(dagPath).numVertices
    component = CreateVertexComponent(list(range(vertexCount)))
    weights, influenceCount = skinFn.getWeights(dagPath, component)

    result = []
    for vertexIndex in range(vertexCount):
        offset = vertexIndex * influenceCount
        count = sum(1 for i in range(influenceCount) if weights[offset + i] > 0.0001)
        if count > maxValue:
            result.append("{}.vtx[{}]".format(mesh, vertexIndex))

    if cmds.objExists("vertexOverMaxInfluence"):
        cmds.delete("vertexOverMaxInfluence")

    if result:
        cmds.select(result, r=True)
        cmds.sets(result, name="vertexOverMaxInfluence")
    else:
        cmds.select(clear=True)

    cmds.warning("Done!!!")
    return result


def checkMaxInfluent(*arr, maxValue=None):
    if not cmds.ls(sl=True):
        cmds.warning("No object selected")
        return []
    if maxValue is None:
        maxValue = cmds.intField("maxInfluent", q=True, value=True)
    return checkMaxInfluenceNumber(int(maxValue))


def TransferTopWeight(vertex=None):
    if not vertex:
        selection = cmds.ls(sl=True, fl=True) or []
        if not selection:
            cmds.warning("Select one vertex.")
            return False
        vertex = selection[0]

    if ".vtx[" not in vertex:
        cmds.warning("Select one vertex.")
        return False

    amount = cmds.artAttrSkinPaintCtx("artAttrSkinContext", q=True, value=True)
    mesh = vertex.split(".")[0]
    skin = GetSkinCluster(mesh)
    if not skin:
        raise RuntimeError("No skinCluster found.")

    influences = cmds.skinCluster(skin, q=True, influence=True) or []
    weights = cmds.skinPercent(skin, vertex, q=True, value=True) or []
    data = sorted(zip(influences, weights), key=lambda item: item[1], reverse=True)

    if len(data) < 2:
        cmds.warning("Vertex has fewer than two influences.")
        return False

    jointA, weightA = data[0]
    jointB, weightB = data[1]
    if weightA <= 0.0:
        return False

    transfer = min(amount, weightA)
    newWeightA = weightA - transfer
    newWeightB = weightB + transfer

    normalize = cmds.getAttr(skin + ".normalizeWeights")
    cmds.setAttr(skin + ".normalizeWeights", 0)
    try:
        cmds.skinPercent(
            skin,
            vertex,
            transformValue=[(jointA, newWeightA), (jointB, newWeightB)],
            normalize=False
        )
    finally:
        cmds.setAttr(skin + ".normalizeWeights", normalize)

    return jointA, jointB, newWeightA, newWeightB
        


def clearSkin(*arr):
    """Unbind skinClusters on every mesh and NURBS surface in the scene.

    Only skin deformers are removed. Deleting an entire surface's
    constructionHistory would also destroy its loft/rebuild/other rig inputs.
    Like the original Clear Skins button, this acts on the whole scene, not
    just the current selection.
    """
    shapes = (cmds.ls(type="mesh", noIntermediate=True, long=True) or [])
    shapes += cmds.ls(type="nurbsSurface", noIntermediate=True, long=True) or []

    clusters = []
    seen = set()
    for shape in shapes:
        history = cmds.listHistory(shape, pruneDagObjects=True) or []
        for skin in cmds.ls(history, type="skinCluster") or []:
            if skin not in seen:
                seen.add(skin)
                clusters.append(skin)

    removed = 0
    failures = []
    cmds.undoInfo(openChunk=True, chunkName="NLTA Clear Skins")
    try:
        for skin in clusters:
            try:
                cmds.skinCluster(skin, edit=True, unbind=True)
                removed += 1
            except RuntimeError as error:
                failures.append("{}: {}".format(skin, error))
    finally:
        cmds.undoInfo(closeChunk=True)

    if failures:
        cmds.warning("Clear Skins: {} skinCluster(s) could not be removed: {}"
                     .format(len(failures), "; ".join(failures)))
    cmds.warning("Clear Skins: removed {} skinCluster(s) from Mesh/NURBS Surface."
                 .format(removed))
    return removed

def removeUnneedJoint(*arr):
    cmds.currentTime(0)
    selection = cmds.ls(sl=True, long=True) or []
    if selection:
        transforms = list(dict.fromkeys(item.split(".")[0] for item in selection))
    else:
        transforms = cmds.listRelatives(cmds.ls(type="mesh", noIntermediate=True), parent=True, fullPath=True) or []
        transforms = list(dict.fromkeys(transforms))

    removed = {}
    for transform in transforms:
        dagPath, skinFn, skin = GetSkinApi(transform)
        if skinFn is None:
            continue

        influences = skinFn.influenceObjects()
        if len(influences) <= 1:
            continue

        vertexCount = om.MFnMesh(dagPath).numVertices
        component = CreateVertexComponent(list(range(vertexCount)))
        weights, influenceCount = skinFn.getWeights(dagPath, component)

        used = [False] * influenceCount
        for vertexIndex in range(vertexCount):
            offset = vertexIndex * influenceCount
            for influenceIndex in range(influenceCount):
                if not used[influenceIndex] and weights[offset + influenceIndex] > 0.0:
                    used[influenceIndex] = True

        removeJoints = [
            influences[i].fullPathName()
            for i, isUsed in enumerate(used)
            if not isUsed
        ]

        # Keep at least one influence.
        if len(removeJoints) >= len(influences):
            removeJoints = removeJoints[:-1]

        for joint in removeJoints:
            if cmds.objExists(joint):
                cmds.skinCluster(skin, e=True, removeInfluence=joint)

        if removeJoints:
            removed[transform] = removeJoints
            print("Remove Joint " + " - ".join(removeJoints))

    if transforms:
        existing = [transform for transform in transforms if cmds.objExists(transform)]
        if existing:
            cmds.select(existing, r=True)

    cmds.warning("Done!!!")
    return removed

def AddMeshJoint(*arr):
    cmds.currentTime(0)
    selection = cmds.ls(sl=True, long=True) or []
    if len(selection) < 2:
        cmds.warning("Select source mesh then destination mesh(es).")
        return

    source = selection[0]
    destinations = selection[1:]
    sourceSkin = GetSkinCluster(source)
    if not sourceSkin:
        cmds.warning("Source has no skinCluster.")
        return

    sourceJoints = set(_SkinInfluencePaths(sourceSkin))
    for destination in destinations:
        destinationSkin = GetSkinCluster(destination)
        if not destinationSkin:
            continue

        destinationJoints = set(_SkinInfluencePaths(destinationSkin))
        jointsAdd = sorted(sourceJoints - destinationJoints)
        if jointsAdd:
            cmds.skinCluster(destinationSkin, e=True, addInfluence=jointsAdd, weight=0)
            print("Add Joint " + " - ".join(jointsAdd))

    cmds.warning("Done!!!")

def AddJoint(*arr):
    cmds.currentTime(0)
    selection = cmds.ls(sl=True, long=True) or []
    if len(selection) < 2:
        cmds.warning("Select joint(s) and mesh(es).")
        return

    joints = cmds.ls(selection, type="joint", long=True) or []
    if not joints:
        cmds.warning("No joints selected.")
        return

    meshes = []
    for item in selection:
        if item in joints:
            continue
        shape = (cmds.listRelatives(item, shapes=True, noIntermediate=True, type="mesh", fullPath=True) or [])
        if shape:
            meshes.append(item)

    for mesh in list(dict.fromkeys(meshes)):
        skin = GetSkinCluster(mesh)
        if not skin:
            continue
        existing = set(_SkinInfluencePaths(skin))
        jointsAdd = [joint for joint in joints if joint not in existing]
        if jointsAdd:
            cmds.skinCluster(skin, e=True, addInfluence=jointsAdd, weight=0)
            print("Add Joint " + " - ".join(jointsAdd))

    cmds.warning("Done!!!")

def RemoveJoint(*args):
    cmds.currentTime(0)
    selection = cmds.ls(sl=True, long=True) or []
    if len(selection) < 2:
        cmds.warning("Select one or more joints and one or more meshes.")
        return

    joints = cmds.ls(selection, type="joint", long=True) or []
    if not joints:
        cmds.warning("No joints selected.")
        return

    # Remove descendants before selected ancestors, regardless of selection order.
    joints = sorted(set(joints), key=lambda joint: (-joint.count("|"), joint))

    meshes = []
    for item in selection:
        if item in joints:
            continue
        if cmds.listRelatives(item, shapes=True, noIntermediate=True, type="mesh"):
            meshes.append(item)

    for mesh in list(dict.fromkeys(meshes)):
        skin = GetSkinCluster(mesh)
        if not skin:
            continue

        for joint in joints:
            influences = _SkinInfluencePaths(skin)
            sourceName = _BoundJoint(skin, joint, influences)
            if sourceName is None:
                continue
            if len(influences) <= 1:
                cmds.warning("{} only has one influence.".format(mesh))
                break

            parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
            if not parent:
                cmds.warning("{} has no parent. Skip.".format(joint))
                continue

            parent = parent[0]
            if _BoundJoint(skin, parent, influences) is None:
                cmds.skinCluster(
                    skin, e=True, addInfluence=parent, lockWeights=False, weight=0)
            parentName = _BoundJoint(skin, parent)

            dagPath, skinFn, _ = GetSkinApi(mesh, skin)
            influencesApi = skinFn.influenceObjects()
            fullNames = [item.fullPathName() for item in influencesApi]
            sourceIndex = (fullNames.index(sourceName)
                           if sourceName in fullNames else -1)
            parentIndex = (fullNames.index(parentName)
                           if parentName in fullNames else -1)
            if sourceIndex < 0 or parentIndex < 0:
                continue

            vertexCount = om.MFnMesh(dagPath).numVertices
            component = CreateVertexComponent(list(range(vertexCount)))
            weights, influenceCount = skinFn.getWeights(dagPath, component)
            newWeights = om.MDoubleArray(weights)

            for vertexIndex in range(vertexCount):
                offset = vertexIndex * influenceCount
                sourceWeight = newWeights[offset + sourceIndex]
                if sourceWeight > 0.0:
                    newWeights[offset + parentIndex] += sourceWeight
                    newWeights[offset + sourceIndex] = 0.0

            NLTA_OpenMaya.SetSkinWeightsUndoable(dagPath, skinFn, component, newWeights)
            cmds.skinCluster(skin, e=True, removeInfluence=sourceName)

    cmds.select(clear=True)
    cmds.warning("Done!")
def ExportSkinFbx(*arr):
    objects = cmds.ls(sl=True, long=True) or []
    if not objects:
        cmds.warning("Nothing is selected.")
        return None

    scenePath = cmds.file(q=True, sn=True)
    if not scenePath:
        cmds.warning("Please save the scene first.")
        return None

    originalSelection = cmds.ls(sl=True, long=True) or []
    disconnected = []
    attrStates = {}
    layerStates = {}

    def ForceVisible(node):
        attr = node + ".visibility"
        if not cmds.objExists(attr):
            return
        if attr not in attrStates:
            attrStates[attr] = cmds.getAttr(attr)
        sources = cmds.listConnections(attr, source=True, destination=False, plugs=True) or []
        for source in sources:
            disconnected.append((source, attr))
            cmds.disconnectAttr(source, attr)
        if not cmds.getAttr(attr, lock=True):
            cmds.setAttr(attr, 1)

    try:
        for obj in objects:
            shapes = cmds.listRelatives(obj, ad=True, type="mesh", fullPath=True) or []
            transforms = set()
            for shape in shapes:
                ForceVisible(shape)
                parent = cmds.listRelatives(shape, parent=True, fullPath=True) or []
                if parent:
                    transforms.add(parent[0])
            for transform in transforms:
                ForceVisible(transform)

        for layer in cmds.ls(type="displayLayer") or []:
            if layer == "defaultLayer":
                continue
            layerStates[layer] = (
                cmds.getAttr(layer + ".visibility"),
                cmds.getAttr(layer + ".displayType")
            )
            cmds.setAttr(layer + ".visibility", 1)
            cmds.setAttr(layer + ".displayType", 0)

        sceneDir = os.path.dirname(scenePath)
        sceneName = os.path.splitext(os.path.basename(scenePath))[0]
        exportPath = os.path.join(sceneDir, sceneName + "_SkinFbx.fbx").replace("\\", "/")

        if not cmds.pluginInfo("fbxmaya", q=True, loaded=True):
            cmds.loadPlugin("fbxmaya", quiet=True)

        mel.eval("FBXExportShapes -v false")
        mel.eval("FBXExportInputConnections -v false")
        mel.eval("FBXExportEmbeddedTextures -v false")
        mel.eval("FBXExportSkins -v true")
        mel.eval("FBXExportSmoothMesh -v true")
        mel.eval("FBXExportSmoothingGroups -v true")
        mel.eval("FBXExportConstraints -v false")
        mel.eval('FBXExport -f "{}" -s'.format(exportPath))
        return exportPath

    finally:
        for layer, (visibility, displayType) in layerStates.items():
            if cmds.objExists(layer):
                cmds.setAttr(layer + ".visibility", visibility)
                cmds.setAttr(layer + ".displayType", displayType)

        for attr, value in attrStates.items():
            if cmds.objExists(attr) and not cmds.getAttr(attr, lock=True):
                try:
                    cmds.setAttr(attr, value)
                except RuntimeError:
                    pass

        for source, destination in disconnected:
            if cmds.objExists(source) and cmds.objExists(destination):
                if not cmds.isConnected(source, destination):
                    try:
                        cmds.connectAttr(source, destination, force=True)
                    except RuntimeError:
                        pass

        existing = [node for node in originalSelection if cmds.objExists(node)]
        if existing:
            cmds.select(existing, r=True)

def ObjToNewScene(*arr):
    objs = cmds.ls(selection=True)
    if objs:
        result = cmds.promptDialog(
            title='New scene name',
            message='Input new sence name:',
            button=['OK', 'Cancel'],
            defaultButton='OK',
            cancelButton='Cancel',
            dismissString='Cancel'
        )
        if result != 'OK':            
            return
        ExportSkinFbx()
        scenePath = cmds.file(q=True, sn=True)
        sceneDir = os.path.dirname(scenePath)
        sceneName = os.path.splitext(os.path.basename(scenePath))[0]
        exportPath = sceneDir+'/'+sceneName+"_SkinFbx.fbx"
        newSceneName = cmds.promptDialog(query=True, text=True)
        if not newSceneName.strip():
            cmds.error("Scene name not correct.")
        newScenePath = sceneDir+'/'+newSceneName+'.ma'
        cmds.file(new=True, force=True)
        cmds.file(rename=newScenePath)
        cmds.file(save=True, type='mayaAscii')
        cmds.file(exportPath, i=True, type="FBX", ignoreVersion=True, options="fbx", ra=True, mergeNamespacesOnClash=False)
    else:
        print('Nothing is selected')


