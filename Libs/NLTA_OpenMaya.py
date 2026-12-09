import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

def GetDagPath(obj):
    sel = om.MSelectionList()
    sel.add(obj)
    return sel.getDagPath(0)


def SetSkinWeightsUndoable(dag, skinFn, component, weights):
    # API reads are fast; native plug writes participate in Maya Undo/Redo.
    skin = om.MFnDependencyNode(skinFn.object()).name()
    vertices = list(om.MFnSingleIndexedComponent(component).getElements())
    influences = list(skinFn.influenceObjects())
    logical = [skinFn.indexForInfluenceObject(dagPath) for dagPath in influences]
    old, count = skinFn.getWeights(dag, component)
    if count != len(logical) or len(weights) != len(vertices) * count:
        raise ValueError("Invalid skin weight array.")
    changes = []
    for row, vertex in enumerate(vertices):
        for i, index in enumerate(logical):
            offset = row * count + i
            if old[offset] != weights[offset]:
                changes.append(("{}.weightList[{}].weights[{}]".format(skin, vertex, index),
                                float(weights[offset])))
    if not changes:
        return
    flags = {skin + ".normalizeWeights": cmds.getAttr(skin + ".normalizeWeights"),
             skin + ".maintainMaxInfluences": cmds.getAttr(skin + ".maintainMaxInfluences")}
    cmds.undoInfo(openChunk=True, chunkName="NLTA Skin Weights")
    try:
        for attr, value in flags.items():
            if value:
                cmds.setAttr(attr, 0)
        for attr, value in changes:
            cmds.setAttr(attr, value)
    finally:
        try:
            for attr, value in flags.items():
                if value:
                    cmds.setAttr(attr, value)
        finally:
            cmds.undoInfo(closeChunk=True)


def SetBlendWeightsUndoable(dag, skinFn, component, weights):
    skin = om.MFnDependencyNode(skinFn.object()).name()
    vertices = list(om.MFnSingleIndexedComponent(component).getElements())
    old = skinFn.getBlendWeights(dag, component)
    if len(weights) != len(vertices):
        raise ValueError("Invalid blend weight array.")
    cmds.undoInfo(openChunk=True, chunkName="NLTA Blend Weights")
    try:
        for i, vertex in enumerate(vertices):
            if old[i] != weights[i]:
                cmds.setAttr("{}.blendWeights[{}]".format(skin, vertex), float(weights[i]))
    finally:
        cmds.undoInfo(closeChunk=True)


def SetMeshPointsUndoable(meshFn, points, space):
    # MFnMesh returns centimeters; xform expects current Maya UI units.
    old = meshFn.getPoints(space)
    if len(old) != len(points):
        raise ValueError("Invalid vertex position array.")
    mesh = meshFn.fullPathName()
    cmds.undoInfo(openChunk=True, chunkName="NLTA Vertex Positions")
    try:
        for i, point in enumerate(points):
            if point != old[i]:
                position = [om.MDistance.internalToUI(value) for value in (point.x, point.y, point.z)]
                cmds.xform("{}.vtx[{}]".format(mesh, i), ws=space == om.MSpace.kWorld,
                           os=space == om.MSpace.kObject, t=position)
    finally:
        cmds.undoInfo(closeChunk=True)
