import json
import importlib
import maya.cmds as cmds
import maya.mel as mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma


import NLTA_General,NLTA_Mesh,NLTA_Axis,NLTA_OpenMaya
for module in [NLTA_General,NLTA_Mesh,NLTA_Axis]:
    try:
        importlib.reload(module)
    except:
        reload(module)
        

session = {}
def _createProxyMesh(axis=None):
    """Build a proxy from explicit components without switching Maya tools."""
    selection = cmds.ls(selection=True, long=True, flatten=True) or []
    if not selection:
        cmds.warning("Select the source mesh components.")
        return
    faces = cmds.ls(cmds.polyListComponentConversion(selection, toFace=True) or [],
                    flatten=True, long=True) or []
    if not faces:
        cmds.warning("No source faces found.")
        return

    def transform(node):
        if cmds.nodeType(node) == "mesh":
            return cmds.listRelatives(node, parent=True, fullPath=True)[0]
        return node

    source = transform(faces[0].split(".f[", 1)[0])
    if any(transform(face.split(".f[", 1)[0]) != source for face in faces):
        cmds.warning("Create Proxy requires components from one mesh.")
        return
    history = cmds.listHistory(source, pruneDagObjects=True) or []
    skins = cmds.ls(history, type="skinCluster") if history else []
    sourceSkin = skins[0] if skins else None
    influences = _proxyInfluencePaths(sourceSkin) if sourceSkin else []
    faceIds = {int(face.rsplit(".f[", 1)[1].rstrip("]")) for face in faces}

    try:
        proxy = cmds.ls(cmds.duplicate(source, returnRootsOnly=True)[0], long=True)[0]
        keep = [proxy + ".f[{}]".format(i) for i in sorted(faceIds)]
        if axis is not None:
            # Use the cluster center, without creating/selecting temporary joints.
            cluster, handle = cmds.cluster(keep)
            try:
                center = cmds.xform(handle, query=True, worldSpace=True, rotatePivot=True)
                direction = 1 if center["xyz".index(axis)] > 0 else 0
            finally:
                cmds.delete(cluster, handle)
        remove = [proxy + ".f[{}]".format(i)
                  for i in range(cmds.polyEvaluate(proxy, face=True))
                  if i not in faceIds]
        if remove:
            cmds.delete(remove)
        if axis is not None:
            cmds.polyMirrorFace(proxy, cutMesh=True, axis="xyz".index(axis),
                                axisDirection=direction, mergeMode=0)
        cmds.delete(proxy, constructionHistory=True)
        if sourceSkin:
            targetSkin = cmds.skinCluster(
                influences, proxy, toSelectedBones=True, bindMethod=3,
                normalizeWeights=1, weightDistribution=0,
                maximumInfluences=4, dropoffRate=4, removeUnusedInfluence=False)[0]
            cmds.copySkinWeights(
                sourceSkin=sourceSkin, destinationSkin=targetSkin, noMirror=True,
                surfaceAssociation="closestComponent" if axis else "closestPoint",
                influenceAssociation=["name", "closestJoint"])
        # Store the new proxy directly; Copy Proxy would change selection.
        session["mesh"] = proxy
        session["vertex"] = cmds.ls(proxy + ".vtx[*]", flatten=True, long=True) or []
        print("[NLTA] Created Proxy: " + proxy)
        return proxy
    finally:
        # Some Maya creation commands change selection implicitly.
        cmds.select(selection, replace=True)


def singleProxy(*arr):
    return _createProxyMesh()


def createProxy(axis, *arr):
    return _createProxyMesh(axis)


def copyProxy(*arr):
    selection = cmds.ls(selection=True, long=True) or []
    if not selection:
        cmds.warning("Select a proxy mesh or components.")
        return
    converted = cmds.polyListComponentConversion(selection, toVertex=True) or []
    vertices = cmds.ls(converted, flatten=True, long=True) if converted else []
    if not vertices:
        cmds.warning("No proxy vertices found.")
        return
    mesh = vertices[0].split(".vtx[", 1)[0]
    if any(v.split(".vtx[", 1)[0] != mesh for v in vertices):
        cmds.warning("Copy Proxy requires vertices from one mesh.")
        return
    session["vertex"] = vertices
    session["mesh"] = mesh


"""
def pastProxy(*arr):
    selection = cmds.ls(selection=True)
    if cmds.objectType(selection[0]) == "mesh":
        mel.eval('ConvertSelectionToVertices;')
        vertex = cmds.ls(selection=True)
        parentName = selection[0].split(".")[0]
        cmds.select(session["vertex"])
        cmds.select(vertex,add=True)
        mel.eval('copySkinWeights  -noMirror -surfaceAssociation closestPoint -influenceAssociation closestJoint -influenceAssociation oneToOne -selectedComponents;')
    elif cmds.objectType(selection[0]) == "transform":
        for aSelect in selection:
            vertex = cmds.ls(aSelect+".vtx[*]")            
            cmds.select(clear=True)
            cmds.select(session["vertex"])
            cmds.select(vertex,add=True)
            sourceSkinCluster = mel.eval('findRelatedSkinCluster '+session["mesh"])            
            targetSkinCluster = mel.eval('findRelatedSkinCluster '+aSelect)
            mel.eval('copySkinWeights  -ss '+sourceSkinCluster+' -ds '+targetSkinCluster+'  -noMirror -surfaceAssociation closestPoint -influenceAssociation closestJoint -influenceAssociation oneToOne;')
    cmds.select(selection)
    cmds.warning("Done!!!")
"""
def _getSkin(mesh):
    history = cmds.listHistory(mesh) or []
    skins = cmds.ls(history, type="skinCluster") or []
    if not skins:
        raise RuntimeError("SkinCluster not found: " + mesh)
    return skins[0]


def _proxyInfluencePaths(skin):
    selection = om.MSelectionList()
    selection.add(skin)
    skinFn = oma.MFnSkinCluster(selection.getDependNode(0))
    return [dag.fullPathName() for dag in skinFn.influenceObjects()]


def _ensureProxyInfluences(sourceSkin, targetSkin):
    """Add every missing source influence, with zero initial weight."""
    sourceJoints = _proxyInfluencePaths(sourceSkin)
    targetJoints = set(_proxyInfluencePaths(targetSkin))
    missing = [joint for joint in sourceJoints if joint not in targetJoints]
    for joint in missing:
        # Influence lock is shared by skins using the same joint.
        plug = joint + ".liw"
        locked = bool(cmds.getAttr(plug)) if cmds.objExists(plug) else False
        cmds.skinCluster(targetSkin, edit=True, addInfluence=joint,
                         weight=0.0, lockWeights=locked)
    if missing:
        print("[NLTA] Paste Proxy: added {} influences to {}".format(
            len(missing), targetSkin))
    return missing


def _copySkinSelected(sourceSkin, targetSkin, targetMesh, vertices):
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma

    if sourceSkin == targetSkin:
        raise RuntimeError(
            "Source and target use the same skinCluster. "
            "This copy method requires two different skinClusters."
        )

    def getSkinTransform(skin):
        geometries = cmds.skinCluster(
            skin, query=True, geometry=True
        ) or []

        if not geometries:
            raise RuntimeError(
                "No geometry connected to: " + skin
            )

        geometry = cmds.ls(geometries[0], long=True)[0]

        if cmds.nodeType(geometry) == "transform":
            return geometry

        parents = cmds.listRelatives(
            geometry, parent=True, fullPath=True
        ) or []

        if not parents:
            raise RuntimeError(
                "Cannot find mesh transform: " + geometry
            )

        return parents[0]

    sourceTransform = getSkinTransform(sourceSkin)
    targetTransform = getSkinTransform(targetSkin)

    # Kiểm tra vertex thuộc đúng mesh đích.
    selectedTarget = cmds.ls(targetMesh, long=True)[0]

    if cmds.nodeType(selectedTarget) == "mesh":
        selectedTarget = cmds.listRelatives(
            selectedTarget, parent=True, fullPath=True
        )[0]

    if selectedTarget != targetTransform:
        raise RuntimeError(
            "Selected vertices do not belong to target skin."
        )

    # Lấy mesh đích.
    meshSelection = om.MSelectionList()
    meshSelection.add(targetTransform)
    meshPath = meshSelection.getDagPath(0)

    if meshPath.node().hasFn(om.MFn.kTransform):
        meshPath.extendToShape()

    meshFn = om.MFnMesh(meshPath)

    # Danh sách vertex sẽ nhận weight mới.
    selectedIds = set()

    for vertex in cmds.ls(vertices, flatten=True) or []:
        index = int(
            vertex.rsplit(".vtx[", 1)[1].rstrip("]")
        )
        selectedIds.add(index)

    if not selectedIds:
        raise RuntimeError("No selected vertices.")

    if min(selectedIds) < 0 or max(selectedIds) >= meshFn.numVertices:
        raise RuntimeError("Vertex index out of range.")

    # Add influences BEFORE taking the backup: its column count must
    # include the new influences (zero weight outside the selected region).
    _ensureProxyInfluences(sourceSkin, targetSkin)
    skinSelection = om.MSelectionList()
    skinSelection.add(targetSkin)
    skinFn = oma.MFnSkinCluster(skinSelection.getDependNode(0))

    # Những vertex cần giữ nguyên skin weight.
    excludedIds = [
        i for i in range(meshFn.numVertices)
        if i not in selectedIds
    ]

    backup = None

    if excludedIds:
        componentFn = om.MFnSingleIndexedComponent()
        component = componentFn.create(
            om.MFn.kMeshVertComponent
        )
        componentFn.addElements(excludedIds)

        # Lưu tất cả skin weights cũ.
        oldWeights, influenceCount = skinFn.getWeights(
            meshPath, component
        )

        # Lưu blend weights cũ.
        oldBlendWeights = skinFn.getBlendWeights(
            meshPath, component
        )

        backup = (
            component,
            oldWeights,
            oldBlendWeights,
            influenceCount
        )

    try:
        # Explicit skinClusters: no object-mode selection required.
        # Copy skin weight thông thường.
        # Không sử dụng selectedComponents.
        cmds.copySkinWeights(
            sourceSkin=sourceSkin,
            destinationSkin=targetSkin,
            noMirror=True,
            surfaceAssociation="closestPoint",
            influenceAssociation=[
                "name",
                "closestJoint",
                "oneToOne"
            ]
        )

    finally:
        # Khôi phục weight của các vertex không được chọn.
        if backup:
            component, weights, blendWeights, count = backup

            # MFnSkinCluster.setWeights dùng physical indices.

            NLTA_OpenMaya.SetSkinWeightsUndoable(meshPath, skinFn, component, weights)

            NLTA_OpenMaya.SetBlendWeightsUndoable(meshPath, skinFn, component, blendWeights)

    print(
        "Paste Proxy completed: {} vertices".format(
            len(selectedIds)
        )
    )



def pastProxy(*arr):

    selection = cmds.ls(selection=True, long=True) or []

    if not selection:
        cmds.warning("Nothing selected.")
        return

    try:
        first = selection[0]

        sourceMesh = session["mesh"]
        sourceSkin = _getSkin(sourceMesh)

        # Chọn component hoặc mesh shape.
        if "." in first or cmds.nodeType(first) == "mesh":

            converted = cmds.polyListComponentConversion(
                selection,
                toVertex=True
            )

            vertices = cmds.ls(
                converted,
                flatten=True,
                long=True
            ) or []

            if not vertices:
                raise RuntimeError("No vertices found.")

            targetMesh = vertices[0].split(".vtx[")[0]
            targetSkin = _getSkin(targetMesh)

            _copySkinSelected(
                sourceSkin,
                targetSkin,
                targetMesh,
                vertices
            )

        # Chọn transform: copy toàn bộ skin weights.
        elif cmds.nodeType(first) == "transform":

            for targetMesh in selection:

                targetSkin = _getSkin(targetMesh)
                _ensureProxyInfluences(sourceSkin, targetSkin)

                cmds.copySkinWeights(
                    sourceSkin=sourceSkin,
                    destinationSkin=targetSkin,
                    noMirror=True,
                    surfaceAssociation="closestPoint",
                    influenceAssociation=[
                        "name",
                        "closestJoint",
                        "oneToOne"
                    ]
                )

        else:
            raise RuntimeError("Unsupported selection type.")

        cmds.warning("Done!!!")

    finally:
        # Khôi phục selection ban đầu.
        cmds.select(selection, replace=True)


def SelectClosetFaces(*arr):
    def get_mesh_shape(obj):
        if cmds.nodeType(obj) == "mesh":
            return obj if not cmds.getAttr(obj + ".intermediateObject") else None
        shapes = cmds.listRelatives(obj, s=True, ni=True, f=True, type="mesh") or []
        return shapes[0] if len(shapes) == 1 else None

    def get_face_centroids(mesh):
        sel = om.MSelectionList()
        sel.add(mesh)
        fn = om.MFnMesh(sel.getDagPath(0))
        points = fn.getPoints(om.MSpace.kWorld)
        centroids = {}
        for i in range(fn.numPolygons):
            ids = fn.getPolygonVertices(i)
            centroids[i] = sum((om.MVector(points[v]) for v in ids), om.MVector()) / len(ids)
        return centroids

    objs = cmds.ls(sl=True, l=True, o=True) or []
    if len(objs) < 2:
        cmds.warning("Select source mesh first, then target mesh(es).")
        return
    shapes = [get_mesh_shape(obj) for obj in objs]
    if any(shape is None for shape in shapes):
        cmds.warning("Closest Faces: select mesh shapes or transforms with one visible mesh: " +
                     ", ".join(obj for obj, shape in zip(objs, shapes) if shape is None))
        return

    centA = get_face_centroids(shapes[0])
    tolerance = 0.001
    faces = []
    for target, shape in zip(objs[1:], shapes[1:]):
        if shape == shapes[0]:
            continue
        centB = get_face_centroids(shape)
        for fB, cB in centB.items():
            if any((cA - cB).length() < tolerance for cA in centA.values()):
                faces.append("%s.f[%s]" % (target, fB))
    cmds.select(faces, r=True)
    if not faces:
        cmds.warning("Closest Faces: no matching face centers.")


#### RETOPOLOGY
loftAttr = 'NLTA_LoftData'

def GetPositions(objs):
    return([om.MVector(cmds.pointPosition(v, w=True)) for v in objs])

def GetCenter(objs):
    positions = GetPositions(objs)
    center = sum(positions, om.MVector(0, 0, 0)) / len(positions)
    return(center)

def GetFarthest(objs):
    positions = GetPositions(objs)
    center = GetCenter(objs)
    farIndex, farDist = 0,0
    for i, pos in enumerate(positions):
        dist = (pos - center).length()
        if dist > farDist:
            farIndex,farDist = i,dist
    vertexVector = positions[farIndex]
    vectorFromCenter = (vertexVector - center).normalize()
    return({
        'vertexVector':vertexVector,
        'obj':objs[farIndex],
        'distance':farDist,
        'vectorFromCenter':vectorFromCenter,
    })

def EdgesToCurve(*args):
    sel = cmds.filterExpand(sm=32)
    if not sel:
        cmds.warning("Please select edges.")
        return
    curve = cmds.polyToCurve(form=2,degree=3,conformToSmoothMeshPreview=True)[0]
    cvs = cmds.ls(curve + ".cv[*]", fl=True)
    cvWorldPos = [cmds.pointPosition(cv, w=True) for cv in cvs]
    mesh = sel[0].split(".")[0]
    vertIndices = set()
    for edge in sel:
        ids = cmds.polyInfo(edge, edgeToVertex=True)[0].split()[2:]
        vertIndices.update(map(int, ids))
    avgPos = om.MVector()
    avgNormal = om.MVector()
    selList = om.MSelectionList()
    selList.add(mesh)
    dag = selList.getDagPath(0)
    fnMesh = om.MFnMesh(dag)
    for index in vertIndices:
        p = om.MVector(fnMesh.getPoint(index, om.MSpace.kWorld))
        n = om.MVector(fnMesh.getVertexNormal(index, True, om.MSpace.kWorld))
        avgPos += p
        avgNormal += n
    count = len(vertIndices)
    avgPos /= count
    if avgNormal.length() < 1e-6:
        avgNormal = om.MVector(0, 1, 0)
    else:
        avgNormal.normalize()
    zAxis = avgNormal
    up = om.MVector(0, 1, 0)
    if abs(zAxis * up) > 0.999:
        up = om.MVector(1, 0, 0)
    xAxis = up ^ zAxis
    xAxis.normalize()
    yAxis = zAxis ^ xAxis
    yAxis.normalize()
    matrix = [
        xAxis.x, xAxis.y, xAxis.z, 0,
        yAxis.x, yAxis.y, yAxis.z, 0,
        zAxis.x, zAxis.y, zAxis.z, 0,
        avgPos.x, avgPos.y, avgPos.z, 1
    ]
    cmds.xform(curve, ws=True, matrix=matrix)
    for cv, pos in zip(cvs, cvWorldPos):
        cmds.xform(cv, ws=True, t=pos)
    return curve

def _verts_curve_cubic_data(positions):
    """Centripetal Hermite interpolation with three-point endpoint tangents."""
    points = [tuple(positions[0])]
    for position in positions[1:]:
        position = tuple(position)
        if sum((a - b) ** 2 for a, b in zip(position, points[-1])) > 1e-20:
            points.append(position)
    if len(points) < 2:
        return 0, [], []
    if len(points) == 2:
        return 1, points, [0.0, 1.0]

    # Centripetal parameter intervals reduce overshoot at uneven vertex spacing.
    intervals = [
        sum((a - b) ** 2 for a, b in zip(p, q)) ** 0.25
        for p, q in zip(points, points[1:])
    ]
    slopes = [
        tuple((b - a) / h for a, b in zip(p, q))
        for p, q, h in zip(points, points[1:], intervals)
    ]
    # One-sided quadratic derivatives give the first and last spans curvature.
    h0, h1 = intervals[:2]
    tangents = [tuple(a + h0 / (h0 + h1) * (a - b)
                      for a, b in zip(slopes[0], slopes[1]))]
    for i in range(1, len(points) - 1):
        left, right = intervals[i - 1:i + 1]
        tangents.append(tuple((right * a + left * b) / (left + right)
                              for a, b in zip(slopes[i - 1], slopes[i])))
    h0, h1 = intervals[-2:]
    tangents.append(tuple(b + h1 / (h0 + h1) * (b - a)
                          for a, b in zip(slopes[-2], slopes[-1])))

    # Each Hermite span is an exact cubic Bezier span of one NURBS curve.
    cvs = [points[0]]
    knots = [0.0] * 3
    parameter = 0.0
    for i, h in enumerate(intervals):
        p, q = points[i:i + 2]
        cvs.extend([
            tuple(a + h * t / 3.0 for a, t in zip(p, tangents[i])),
            tuple(b - h * t / 3.0 for b, t in zip(q, tangents[i + 1])),
            q,
        ])
        parameter += h
        knots.extend([parameter] * 3)
    return 3, cvs, knots


def VertsToCurve(*args):
    # Maya can only recover click order if tracking was enabled before selection.
    if not cmds.selectPref(q=True, trackSelectionOrder=True):
        cmds.selectPref(trackSelectionOrder=True)
        cmds.warning("Selection order tracking enabled. Clear and reselect vertices in order, then retry.")
        return
    selection = cmds.ls(orderedSelection=True, flatten=True, long=True) or []
    # Filter in place: do not regroup components or sort by vertex index.
    verts = [v for v in selection if ".vtx[" in v and v.endswith("]")]
    if not verts or len(verts) < 2:
        cmds.warning("Please select at least two vertices.")
        return
    positions = []
    avgPos = om.MVector()
    avgNormal = om.MVector()
    for v in verts:
        pos = cmds.pointPosition(v, w=True)
        positions.append(pos)
        selList = om.MSelectionList()
        selList.add(v)
        dagPath, comp = selList.getComponent(0)
        it = om.MItMeshVertex(dagPath, comp)
        avgPos += om.MVector(it.position(om.MSpace.kWorld))
        avgNormal += om.MVector(it.getNormal(om.MSpace.kWorld))
    avgPos /= len(verts)
    if avgNormal.length() < 1e-6:
        avgNormal = om.MVector(0, 1, 0)
    else:
        avgNormal.normalize()
    degree, points, knots = _verts_curve_cubic_data(positions)
    if not degree:
        cmds.warning("Select vertices at two or more different positions.")
        return
    curve = cmds.curve(d=degree, p=points, k=knots, ws=True)
    cvs = cmds.ls(curve + ".cv[*]", fl=True)
    cvWorldPos = [cmds.pointPosition(cv, w=True) for cv in cvs]
    zAxis = avgNormal
    worldUp = om.MVector(0, 1, 0)
    if abs(zAxis * worldUp) > 0.999:
        worldUp = om.MVector(1, 0, 0)
    xAxis = worldUp ^ zAxis
    xAxis.normalize()
    yAxis = zAxis ^ xAxis
    yAxis.normalize()
    matrix = [
        xAxis.x, xAxis.y, xAxis.z, 0,
        yAxis.x, yAxis.y, yAxis.z, 0,
        zAxis.x, zAxis.y, zAxis.z, 0,
        avgPos.x, avgPos.y, avgPos.z, 1
    ]
    cmds.xform(curve,ws=True,matrix=matrix)
    for cv, pos in zip(cvs, cvWorldPos):
        cmds.xform(cv,ws=True,t=pos)
    cmds.select(curve)
    return curve

def DrawCurve(*arr):
    mel.eval(r'''
        global string $ctx = "myCurveEPContext";
        if (!`contextInfo -exists $ctx`)
        {
            curveEPCtx -name $ctx -d 3 -bez false;
        }
        else
        {
            curveEPCtx -e -d 3 -bez false $ctx;
        }
        setToolTo $ctx;
    ''')


def FlipLoftNormal(*arr):
    objs = cmds.ls(selection=True)
    if objs:
        lofData = GetLoftData(objs[0])
        cmds.reverseSurface(cmds.ls(lofData['loft'])[0], direction=0, ch=1)

def FlipCurveNormal(*arr):
    objs= cmds.ls(selection=True)
    if objs:
        for obj in objs:
            cmds.reverseCurve(obj, ch=False, rpo=True)
    cmds.select(objs)

def RotateCVsPositive(*arr):
    objs = cmds.ls(selection=True)
    if objs:
        obj = objs[0]
        cvs = cmds.ls(obj+".cv[*]", fl=True)
        count = len(cvs)
        originPos = [cmds.xform(cv, worldSpace=True,query=True, translation=True) for cv in cvs]
        for i in range(count):
            cmds.xform(cvs[i], ws=True, t=originPos[i-1])

def RotateCVsNegative(*arr):
    objs = cmds.ls(selection=True)
    if objs:
        obj = objs[0]
        cvs = cmds.ls(obj+".cv[*]", fl=True)
        count = len(cvs) 
        originPos = [cmds.xform(cv, worldSpace=True,query=True, translation=True) for cv in cvs]
        for i in range(len(originPos)):
            increaseI = i + 1
            if increaseI !=  len(originPos):
                cvIndex = i
                posIndex = increaseI
            else:
                cvIndex = i
                posIndex = 0
            cmds.xform(cvs[cvIndex], ws=True, t=originPos[posIndex])

def CloseCurve(*arr):
    objs = cmds.ls(selection=True)
    for obj in objs:
        dup = cmds.duplicate(obj, rr=True)[0]
        closed = cmds.closeCurve(dup, ch=False, replaceOriginal=True, preserveShape=False)[0]
        new_shape = cmds.listRelatives(closed, s=True, f=True)[0]
        old_shapes = cmds.listRelatives(obj, s=True, f=True) or []
        cmds.parent(new_shape, obj, shape=True, relative=True)
        for s in old_shapes:
            cmds.delete(s)
        if closed != obj:
            cmds.delete(closed)
    cmds.select(objs)

def RebuildCurves(curves):
    spans=16
    for c in curves:
        cmds.delete(c, ch=True) 
        cmds.rebuildCurve(c, ch=False, rpo=True, rt=0,
                          end=1, kr=0, kcp=0, kep=1, d=3, s=spans)
def AlignCurvesDirection(curves):
    def get_tangent(curve):
        p0 = om.MVector(cmds.pointPosition("%s.cv[0]" % curve, w=True))
        p1 = om.MVector(cmds.pointPosition("%s.cv[1]" % curve, w=True))
        return (p1 - p0).normalize()
    base_vec = get_tangent(curves[0])
    for c in curves[1:]:
        this_vec = get_tangent(c)
        dot = base_vec * this_vec
        if dot < 0:
            cmds.reverseCurve(c, ch=False, rpo=True)

def CleanCurve(curves):
    RebuildCurves(curves)
    AlignCurvesDirection(curves)

def SetLoftData(obj,data):
    data = {
        'curves':cmds.ls(data['curves'],uuid=True),
        'loft':cmds.ls(data['loft'],uuid=True)[0],
        'poly':cmds.ls(data['poly'],uuid=True)[0],
    }
    dataStr = json.dumps(data)
    if not cmds.attributeQuery(loftAttr, node=obj, exists=True):
        cmds.addAttr(obj, longName=loftAttr, dataType="string")
    cmds.setAttr(obj+"."+loftAttr, dataStr, type="string")

def GetLoftData(obj):
    if cmds.attributeQuery(loftAttr, node=obj, exists=True):
        raw = cmds.getAttr(obj+"."+loftAttr)
        data = json.loads(raw)
        return(data)
    return(None)

def ClearLoftData(obj):
    if cmds.attributeQuery(loftAttr, node=obj, exists=True):
        cmds.deleteAttr(obj+"."+loftAttr)
        shapes = cmds.listRelatives(obj, shapes=True, fullPath=True) or []
        for shape in shapes:
            if cmds.objectType(shape) == "nurbsCurve":
                cmds.setAttr(obj + ".overrideColor",0)
                cmds.setAttr(obj+".overrideDisplayType",0)
                break

def ClearAllLoft(*arr):
    objs = cmds.ls(type='loft')
    for obj in objs:
        if cmds.attributeQuery(loftAttr, node=obj, exists=True):
            data = GetLoftData(obj)
            if cmds.ls(data['poly']) == []:
                cmds.delete(cmds.ls(data['loft'])[0])
                for curve in data['curves']:
                    if cmds.ls(curve):
                        ClearLoftData(cmds.ls(curve)[0])
            else:
                loft = cmds.ls(data['loft'])[0]
                poly = cmds.ls(data['poly'])[0] 
                curves = GetLoftInputCurves(loft)
                for objTemp in  [loft]+[poly]+curves:
                    SetLoftData(objTemp,{
                        'loft':loft,
                        'poly':poly,
                        'curves':curves
                    })

def GetLoftNode(loft):
    history = cmds.listHistory(loft)
    node = next((h for h in history if cmds.nodeType(h) == "loft"), None)
    if node:
        return(node)
    return(None)

def GetLoftInputCurves(loft):
    node = GetLoftNode(loft)
    if node:
        curves = []
        i = 0
        while True:
            plug = node+".inputCurve["+str(i)+"]"
            conn = cmds.connectionInfo(plug,sfd=True)       
            if conn:
                shapeName = conn.split('.')[0]
                transformName = cmds.listRelatives(shapeName,parent=True)[0]
                curves.append(transformName)
            else:
                break
            i += 1
        return(curves)
    return(None)

def ChangeOutlinerOrder(*arr):
    sel = cmds.ls(long=True, orderedSelection=True)
    if len(sel) < 2:
        cmds.warning("Select at least two sibling objects.")
        return
    parents = []
    for obj in sel:
        p = cmds.listRelatives(obj, p=True, fullPath=True)
        parents.append(p[0] if p else "")
    if len(set(parents)) != 1:
        cmds.warning("Selected objects must have the same parent.")
        return
    for obj in sel:
        cmds.reorder(obj, back=True)


def CreateLoft(*arr):
    ChangeOutlinerOrder()    
    ClearAllLoft()
    curves = cmds.ls(selection=True, type='transform')
    objsSave = curves.copy()
    if len(curves) < 2:
        cmds.warning("Select at least 2 curve.")
        return
    CleanCurve(curves)
    result = cmds.loft(curves,ch=True,u=False,c=False,ar=False,d=3,ss=1,rn=False,po=0)
    surface = result[0]
    cmds.setAttr(surface+".hiddenInOutliner", 1)
    cmds.setAttr(surface+".visibility",0)
    objsSave.extend(result)
    poly = cmds.nurbsToPoly(surface,mnd=1,ch=1,f=2,pt=1,pc=200,chr=0.99,ft=1,mel=1,d=1,ut=1,un=20,vt=1,
        vn=20,uch=0,ucr=0,cht=0.2,es=0,ntr=0,mrt=0,uss=1)[0]
    objsSave.append(poly) 
    data = {
        'curves':curves,
        'loft':surface,
        'poly':poly,
    }
    for curve in curves:
        cmds.setAttr(curve + ".overrideColor",17)
    for obj in objsSave:
        SetLoftData(obj,data)

    return(poly)

def AddLoftCurve(*arr):
    ChangeOutlinerOrder()
    ClearAllLoft()    
    objs = cmds.ls(selection=True,ap=True)
    if objs:
        curveReference = None
        for obj in objs:
            if cmds.attributeQuery(loftAttr, node=obj, exists=True):
                curveReference = obj
                data = GetLoftData(curveReference)
                break
        if curveReference:
            loft = cmds.ls(data['loft'])[0]
            poly = cmds.ls(data['poly'])[0]
            curves = cmds.ls(data['curves'])
            loftNode = GetLoftNode(loft)
            
            currentIndex = objs.index(curveReference)
            oldIndex = curves.index(curveReference)             
            if currentIndex == 0:
                oldIndex = curves.index(curveReference) + 1
                addObjs = objs[1:]
            elif currentIndex == (len(objs)-1):
                oldIndex = curves.index(curveReference)
                addObjs = objs[:-1]
                if oldIndex <= 0:
                    oldIndex = 0
            CleanCurve(addObjs)
            finalOrder = curves[:oldIndex] + addObjs + curves[oldIndex:]
            i = 0
            for curve in finalOrder:
                shape = cmds.listRelatives(curve,children=True,f=True)[0]
                cmds.connectAttr(shape+'.worldSpace[0]',loftNode+'.inputCurve['+str(i)+']',f=True)
                i += 1
            data['curves'] = finalOrder
            for obj in (finalOrder+[loft]+[poly]):
                SetLoftData(obj,{
                    'curves':finalOrder,
                    'poly':poly,
                    'loft':loft
                })

def ClearAllLoft(*arr):
    objs = cmds.ls(type='loft')
    for obj in objs:
        if cmds.attributeQuery(loftAttr, node=obj, exists=True):
            data = GetLoftData(obj)
            if cmds.ls(data['poly']) == []:
                cmds.delete(cmds.ls(data['loft'])[0])
                for curve in data['curves']:
                    if cmds.ls(curve):
                        ClearLoftData(cmds.ls(curve)[0])
            else:
                loft = cmds.ls(data['loft'])[0]
                poly = cmds.ls(data['poly'])[0] 
                curves = GetLoftInputCurves(loft)
                for objTemp in  [loft]+[poly]+curves:
                    SetLoftData(objTemp,{
                        'loft':loft,
                        'poly':poly,
                        'curves':curves
                    })


#### SKIN FINGURE SOLUTION
def CreateCircle(*args):
    sel = cmds.ls(sl=True, fl=True)
    if not sel:
        return cmds.circle(nr=(0, 1, 0), r=1)[0]
    obj = sel[0]
    if cmds.nodeType(obj) == "joint":
        children = cmds.listRelatives(obj, c=True, type="joint") or []
        circle = cmds.circle(n=obj + "_Proxy",nr=(1, 0, 0),r=1)[0]
        cmds.delete(cmds.parentConstraint(obj, circle))
        if children:
            cmds.delete(cmds.aimConstraint(children[0],circle,aimVector=(1, 0, 0),upVector=(0, 1, 0),worldUpType="objectrotation",worldUpObject=obj))
        return circle

    if ".vtx[" in obj:
        pos = cmds.pointPosition(obj, w=True)
        selList = om.MSelectionList()
        selList.add(obj)
        dag, comp = selList.getComponent(0)
        it = om.MItMeshVertex(dag, comp)
        normal = om.MVector(it.getNormal(om.MSpace.kWorld))
        normal.normalize()
        circle = cmds.circle(n="Vertex_Proxy#",nr=(1, 0, 0),r=1)[0]
        cmds.xform(circle, ws=True, t=pos)
        quat = om.MVector(1, 0, 0).rotateTo(normal)
        euler = quat.asEulerRotation()
        cmds.xform(circle,ws=True,rotation=(om.MAngle(euler.x).asDegrees(),om.MAngle(euler.y).asDegrees(),om.MAngle(euler.z).asDegrees()))
        return circle

    if ".e[" in obj:
        cmds.select(obj)
        cluster = cmds.cluster()[1]
        circle = cmds.circle(n="Edge_Proxy#",nr=(1, 0, 0),r=1)[0]
        cmds.delete(cmds.parentConstraint(cluster, circle))
        cmds.delete(cluster)
        return circle

    if cmds.objExists(obj):
        circle = cmds.circle(n=obj + "_Proxy",nr=(1, 0, 0),r=1)[0]
        cmds.matchTransform(circle, obj)
        return circle

def FitCurveToMesh(mode="surface", *args):
    objs = cmds.ls(sl=True)
    if len(objs) < 2:
        cmds.warning("Select a curve, then a mesh.")
        return
    curve = objs[0]
    mesh = objs[1]
    sel = om.MSelectionList()
    sel.add(mesh)
    dag = sel.getDagPath(0)
    fnMesh = om.MFnMesh(dag)
    center = om.MPoint(cmds.xform(curve, q=True, ws=True, rp=True))
    cvs = cmds.ls(curve + ".cv[*]", fl=True)
    meshVerts = None
    if mode == "vertex":
        meshVerts = fnMesh.getPoints(om.MSpace.kWorld)
    for cv in cvs:
        cvPos = om.MPoint(cmds.xform(cv, q=True, ws=True, t=True))
        if mode == "surface":
            point, normal, faceId = fnMesh.getClosestPointAndNormal(cvPos,om.MSpace.kWorld)
            cmds.xform(cv,ws=True,t=(point.x, point.y, point.z))
        elif mode == "vertex":
            closest = None
            closestDist = 1e20
            for p in meshVerts:
                dist = (om.MVector(p) - om.MVector(cvPos)).length()
                if dist < closestDist:
                    closestDist = dist
                    closest = p
            if closest:
                cmds.xform(cv,ws=True,t=(closest.x, closest.y, closest.z))
        elif mode == "ray":
            rayDir = cvPos - center
            if rayDir.length() < 1e-8:
                continue
            rayDir.normalize()
            hit = fnMesh.closestIntersection(om.MFloatPoint(center),om.MFloatVector(rayDir),om.MSpace.kWorld,999999,False)
            if hit:
                p = hit[0]
                cmds.xform(cv,ws=True,t=(p.x, p.y, p.z))
        else:
            cmds.warning("Unknown mode : {}".format(mode))
            return