import maya.cmds as cmds
import pymel.core as pm
import maya.mel as mel
import importlib


import NLTA_General, NLTA_Mesh, NLTA_Skinning, NLTA_GraphSkinning
for module in [NLTA_General, NLTA_Mesh, NLTA_Skinning, NLTA_GraphSkinning]:
    importlib.reload(module)


def loadUi(*arr):
    """Restore the legacy brush settings without activating a Maya tool."""
    mel.eval('setObjectPickMask "Joint" false;')
    if not cmds.artAttrSkinPaintCtx("artAttrSkinContext", exists=True):
        return False
    mel.eval('artAttrSkinPaintCtx -e -minvalue -1 -useColorRamp 1 -colorRamp "1,0,0,1,1,1,0.5,0,0.8,1,1,0.7,0,0.6,1,0,.5,0,0.4,1,0,0,1,0,1"  -rampMaxColor .57 .57 .57  artAttrSkinContext;')
    cmds.artAttrSkinPaintCtx("artAttrSkinContext", e=True, opacity=1)
    return True


def ChangeOpacity(ui,*arr):
    value = cmds.floatSliderGrp(ui,query=True,value=True)
    ctx = cmds.currentCtx()
    try:
        cmds.artAttrSkinPaintCtx(ctx, e=True, opacity=value)
    except:pass

def ChangeOpacityValue(ui,value,*arr):
    cmds.floatSliderGrp(ui,edit=True,value=value)
    ChangeOpacity(ui)      
    
def _skinPaintContext():
    """Use the existing Artisan paint context without opening Tool Settings."""
    context = "artAttrSkinContext"
    if not cmds.artAttrSkinPaintCtx(context, exists=True):
        cmds.warning("Skinning: open Paint Skin Weights manually first.")
        return None
    return context


def _setBrushValue(value, operation):
    """Configure the Paint Skin brush; do not edit selected vertex weights."""
    context = _skinPaintContext()
    if not context:
        return False
    cmds.artAttrSkinPaintCtx(
        context, edit=True, selectedattroper=operation, stampProfile="solid",
        minvalue=-1.0, value=float(value), opacity=1.0)
    return True


def ReplaceWeight(value, *arr):
    """Set the absolute Paint Skin brush Value (Set 0 / Set 1)."""
    return _setBrushValue(value, "absolute")


def AddWeight(value, *arr):
    """Set Paint Skin Add operation and Value, without changing mesh weights."""
    return _setBrushValue(value, "additive")


def smooth(value, *arr):
    context = _skinPaintContext()
    if context:
        cmds.artAttrSkinPaintCtx(context, edit=True, stampProfile=value, selectedattroper="smooth")


def pickValue(*arr):
    context = _skinPaintContext()
    if context and cmds.currentCtx() != context:
        cmds.warning("Skinning: enter Paint Skin Weights manually to pick a value.")
        return
    if context:
        cmds.artAttrSkinPaintCtx(context, edit=True, selectedattroper="absolute",
                                 pickValue=True, opacity=1)


def flood(*arr):
    context = _skinPaintContext()
    if context and cmds.currentCtx() != context:
        cmds.warning("Skinning: enter Paint Skin Weights manually to flood.")
        return
    if context:
        cmds.artAttrSkinPaintCtx(context, edit=True, clear=True)


def CopyWeight(*arr, registerRepeat=True):
    """Copy the first selected vertex to the remaining vertices."""
    vertices = cmds.ls(orderedSelection=True, flatten=True, long=True) or []
    count = NLTA_Skinning.CopyVertexWeights(vertices)
    if count and registerRepeat:
        # Maya cannot add a repeatLast command while executing Repeat Last.
        # The G callback must copy weights only, not register itself again.
        try:
            cmds.repeatLast(
                addCommand='python("import NLTA_Brush; NLTA_Brush.CopyWeight(registerRepeat=False)")',
                addCommandLabel="Copy Vertex Weight")
        except RuntimeError as exc:
            cmds.warning("Copy Weight succeeded; Repeat Last registration failed: " + str(exc))
    return count


def SwitchBrush(*arr):
    """Toggle the current brush value sign, keeping the Add operation."""
    ctx = _skinPaintContext()
    if not ctx:
        return False
    value = cmds.artAttrSkinPaintCtx(ctx, query=True, value=True)
    return _setBrushValue(-float(value), "additive")

def CopyRatio(*arr):
    sels = cmds.ls(orderedSelection=True,flatten=True)
    if len(sels) >= 2:
        vertSource = sels[0]
        vertTarget = sels[1:]
        mesh = NLTA_Mesh.GetMesh()[0]        
        skinData = NLTA_General.GetSkinData(mesh)
        jointsWeight = NLTA_Skinning.GetJointsWeight({
            "skinCluster":skinData["skinCluster"],
            "vert":vertSource,
            "joints":skinData["jointsUnlock"]
        })
        ratios = []
        for jointUnlock in skinData["jointsUnlock"]:
            ratios.append(jointsWeight[jointUnlock]["ratio"])
        for vertTemp in vertTarget:
            NLTA_GraphSkinning.WeightFromRatio({
                "skinCluster":skinData["skinCluster"],
                "vert":vertTemp,
                "joints":skinData["jointsUnlock"],
                "ratios":ratios
            })
        cmds.skinCluster(skinData["skinCluster"], e=True, forceNormalizeWeights=True)
        NLTA_GraphSkinning.UpdateView()

