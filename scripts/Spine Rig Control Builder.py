"""
Run in Maya's Python Script Editor with an existing bind skeleton in the
scene. By default the builder creates the hip/thorax controls itself
(circle control + zero group aligned to the hip / top spine joint); enable
"Use pre-created hip / thorax controls" to reuse controls already in the
scene instead.

Expected scene setup (names are editable in the UI):

    root_CTRL
    |-- hip_CTRL
    `-- spine_CTRL          (mid-spine control)
        `-- thorax_CTRL

    hip
    `-- spine1
        `-- spine2
            `-- spine3      (3-6 spine joints; joints above keep following bind)

Like the arm/leg builders, Step 1 duplicates hip..spineN into an IK chain
(reoriented with the joint X axis along the spine, whatever the bind
joints' own axis convention or the character's posture -- upright biped or
quadruped). Step 2 solves that chain with a spline IK handle, clusters the
curve CVs to the hip/thorax controls, and drives the bind joints with
maintain-offset parent constraints. Optional steps add hip/thorax twist
compensation (roll / twist on the IK handle) and stretchy scale driven by the
spline curve length.

Build with the controls in their rest pose: the stretch rest length is
captured from the curve at build time. Twist rest-pose rotation offsets are
compensated automatically, so the controls do not need zero rotate values.
"""
import maya.cmds as cmds
import maya.api.OpenMaya as om

# Spine joint count is customizable (3-6). Bind joints are named
# <spine prefix>1..<spine prefix>N above the hip joint, so changing the
# count does not need a name field per joint.
SPINE_JOINT_COUNT = 3
SPINE_PREFIX = "spine"
# Curve spans stay fixed at 3 by default, independent of the joint count, so
# the two end clusters (3 CVs each) cover the curve without leaving middle
# CVs uncontrolled when more spine joints are used.
DEFAULT_NUM_SPANS = 3
DEFAULT_CONTROL_RADIUS = 15.0
CONTROL_COLOR = (0.68, 0.52, 0.80)
SOURCE_NAMES = {"hip": "hip", "spine1": "spine1",
                "spine2": "spine2", "spine3": "spine3"}

CONTROL_NAMES = {
    "root": "root_CTRL",
    "hip": "hip_CTRL",
    "spine": "spine_CTRL",
    "thorax": "thorax_CTRL",
}

SPINE_PARTS = ("hip", "spine1", "spine2", "spine3")
# Joints that own a segment to the next joint; the end joint has no segment
# to stretch.
STRETCH_PARTS = SPINE_PARTS[:-1]


def configure_spine_joints(count, hip_name, spine_prefix):
    """Set the spine joint count (3-6) and rebuild the bind name mapping."""
    global SPINE_JOINT_COUNT, SPINE_PREFIX, SPINE_PARTS, STRETCH_PARTS
    count = int(count)
    if not 3 <= count <= 6:
        raise RuntimeError("Spine joint count must be between 3 and 6")
    hip_name = (hip_name or "").strip()
    spine_prefix = (spine_prefix or "").strip()
    if not hip_name or not spine_prefix:
        raise RuntimeError("Enter the hip joint name and spine joint prefix")
    SPINE_JOINT_COUNT = count
    SPINE_PREFIX = spine_prefix
    SPINE_PARTS = ("hip",) + tuple(
        "spine{}".format(index) for index in range(1, count + 1)
    )
    STRETCH_PARTS = SPINE_PARTS[:-1]
    SOURCE_NAMES.clear()
    SOURCE_NAMES["hip"] = hip_name
    for index in range(1, count + 1):
        SOURCE_NAMES["spine{}".format(index)] = "{}{}".format(spine_prefix, index)

TWIST_TYPES = {
    "Ease In-Out": "easeInOut",
    "Linear": "linear",
    "Ease In": "easeIn",
    "Ease Out": "easeOut",
}



def set_control_color(control, color):
    """Color a control's curve shape(s) with an exact RGB override.
    Best-effort: a locked or connected display attribute warns instead
    of aborting the build."""
    shapes = cmds.listRelatives(control, shapes=True, fullPath=True) or [control]
    for shape in shapes:
        try:
            cmds.setAttr(shape + ".overrideEnabled", 1)
            cmds.setAttr(shape + ".overrideRGBColors", 1)
            cmds.setAttr(shape + ".overrideColorR", color[0])
            cmds.setAttr(shape + ".overrideColorG", color[1])
            cmds.setAttr(shape + ".overrideColorB", color[2])
        except Exception as exc:
            cmds.warning("Could not color {}: {}".format(shape, exc))


def ik_joint_name(part):
    return part + "_IK_JNT"


def generated_name(role):
    return "spine_" + role


def require_nodes(names):
    missing = [name for name in names if not cmds.objExists(name)]
    if missing:
        raise RuntimeError("Required scene nodes are missing: {}".format(", ".join(missing)))


def require_source_joints():
    require_nodes([SOURCE_NAMES[part] for part in SPINE_PARTS])


def require_controls():
    require_nodes([CONTROL_NAMES["hip"], CONTROL_NAMES["thorax"]])


def ensure_names_free(names):
    collisions = [name for name in names if cmds.objExists(name)]
    if collisions:
        raise RuntimeError(
            "These output nodes already exist: {}. Use a clean scene or remove "
            "the previous generated rig before rebuilding.".format(", ".join(collisions))
        )


def control_zero_name(control_name):
    """Zero-group name for a control: hip_CTRL -> hip_ZERO."""
    if control_name.endswith("_CTRL"):
        return control_name[:-len("_CTRL")] + "_ZERO"
    return control_name + "_ZERO"


def missing_spine_controls():
    return [
        role for role in ("hip", "thorax")
        if not cmds.objExists(CONTROL_NAMES[role])
    ]


def controls_to_create(use_existing_controls):
    """Roles whose controls the builder will create.

    Default mode creates both hip and thorax controls. With
    use_existing_controls on, pre-created controls are reused and only the
    missing one (if any) is created.
    """
    if use_existing_controls:
        return missing_spine_controls()
    return ["hip", "thorax"]


def check_control_creation(use_existing_controls, control_radius):
    """Validate the control names the builder is about to create are free."""
    roles = controls_to_create(use_existing_controls)
    if roles and control_radius <= 0:
        raise RuntimeError("Hip / thorax control radius must be greater than zero")
    names = []
    for role in roles:
        names.append(CONTROL_NAMES[role])
        names.append(control_zero_name(CONTROL_NAMES[role]))
    collisions = [name for name in names if cmds.objExists(name)]
    if collisions:
        raise RuntimeError(
            "These hip/thorax control nodes already exist: {}. Enable "
            "'Use pre-created hip / thorax controls' to reuse existing "
            "controls, or rename/remove them before building.".format(
                ", ".join(collisions)
            )
        )


def _ancestor_names(node):
    ancestors = cmds.listRelatives(node, allParents=True, fullPath=True) or []
    return set(path.rsplit("|", 1)[-1] for path in ancestors)


def _align_by_temporary_constraints(driver, driven):
    point_cns = cmds.pointConstraint(driver, driven, maintainOffset=False)[0]
    orient_cns = cmds.orientConstraint(driver, driven, maintainOffset=False)[0]
    cmds.delete(point_cns, orient_cns)


def _control_parent_candidate(role):
    """Existing control to parent a newly created zero group under, if safe."""
    candidates = ("root",) if role == "hip" else ("spine", "root")
    bind_names = set(SOURCE_NAMES[part] for part in SPINE_PARTS)
    for candidate_role in candidates:
        candidate = CONTROL_NAMES[candidate_role]
        if not candidate or not cmds.objExists(candidate):
            continue
        if candidate in bind_names or bind_names & _ancestor_names(candidate):
            cmds.warning(
                "{} is inside the bind skeleton; leaving the new {} control "
                "at world level instead of parenting it there.".format(
                    candidate, role
                )
            )
            return None
        return candidate
    return None


def create_spine_controls(control_radius=DEFAULT_CONTROL_RADIUS,
                          twist_axis="X", use_existing_controls=False):
    """Create circle controls + zero groups for the hip/thorax controls.

    By default both controls are created. With use_existing_controls on,
    pre-created controls are reused untouched and only a missing one is
    created. New controls are aligned to the
    hip bind joint / top spine bind joint, with the circle normal along the
    selected twist axis, and parented under the existing root/spine control
    when one is available.
    """
    normals = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
    targets = {
        "hip": SOURCE_NAMES["hip"],
        "thorax": SOURCE_NAMES[SPINE_PARTS[-1]],
    }
    created = {}
    for role in controls_to_create(use_existing_controls):
        control_name = CONTROL_NAMES[role]
        zero_name = control_zero_name(control_name)
        ensure_names_free([control_name, zero_name])
        control = cmds.circle(
            name=control_name,
            normal=normals[twist_axis.upper()],
            radius=control_radius,
            constructionHistory=False,
        )[0]
        _align_by_temporary_constraints(targets[role], control)
        set_control_color(control, CONTROL_COLOR)
        zero = cmds.group(empty=True, name=zero_name)
        _align_by_temporary_constraints(targets[role], zero)
        cmds.parent(control, zero, absolute=True)
        parent = _control_parent_candidate(role)
        if parent:
            cmds.parent(zero, parent, absolute=True)
        created[role] = (control, zero)
        print("Created {} control {} ({})".format(role, control, zero))
    return created


def require_plugs_free(plugs, context):
    """Stop instead of breaking an existing connection with force=True."""
    connected = []
    for plug in plugs:
        sources = cmds.listConnections(plug, source=True, destination=False) or []
        if sources:
            connected.append("{} (from {})".format(plug, ", ".join(sources)))
    if connected:
        raise RuntimeError(
            "{} already has incoming connections: {}. Remove the existing "
            "constraint/connection before building.".format(context, "; ".join(connected))
        )


def validate_scene_names():
    bind_names = [SOURCE_NAMES[part] for part in SPINE_PARTS]
    if len(set(bind_names)) != len(bind_names):
        raise RuntimeError("Bind joint names must all be different")
    control_names = [name for name in CONTROL_NAMES.values() if name]
    if len(set(control_names)) != len(control_names):
        raise RuntimeError("Control names must all be different")
    overlap = sorted(set(bind_names) & set(control_names))
    if overlap:
        raise RuntimeError(
            "Bind joints and controls cannot share names: {}".format(", ".join(overlap))
        )


def check_control_cycles():
    """A control parented under a bind spine joint would create a cycle:
    control -> cluster -> curve -> IK chain -> bind joint -> control."""
    bind_names = set(SOURCE_NAMES[part] for part in SPINE_PARTS)
    for role in ("hip", "thorax"):
        control = CONTROL_NAMES[role]
        if not cmds.objExists(control):
            continue
        ancestor_names = _ancestor_names(control)
        cycle = sorted(bind_names & ancestor_names)
        if cycle:
            raise RuntimeError(
                "{} is parented under bind joint(s) {}, which would create a "
                "dependency cycle with the spline IK.".format(control, ", ".join(cycle))
            )


def check_bind_joints_free():
    for part in SPINE_PARTS:
        joint = SOURCE_NAMES[part]
        require_plugs_free(
            [joint + ".translate", joint + ".rotate"],
            "Bind joint {}".format(joint),
        )


def output_names_step1():
    """Step 1 (IK joint chain) output names."""
    names = [
        generated_name("IK_JOINTS_GRP"),
        generated_name("IK_LAYER"),
    ]
    names.extend(ik_joint_name(part) for part in SPINE_PARTS)
    return names


def output_names_step2():
    """Step 2 (spline IK + clusters) output names."""
    names = [
        generated_name("IK_HANDLE"),
        generated_name("IK_EFFECTOR"),
        generated_name("IK_CURVE"),
        generated_name("IK_CURVE") + "Shape",
        "hip_CLUSTER",
        "hip_CLUSTER_HANDLE",
        "thorax_CLUSTER",
        "thorax_CLUSTER_HANDLE",
        "hip_CLUSTER_PARENT_CNS",
        "thorax_CLUSTER_PARENT_CNS",
    ]
    names.extend(part + "_BIND_PARENT_CNS" for part in SPINE_PARTS)
    return names


def output_names_step3():
    """Step 3 (twist compensation) output names."""
    return [
        generated_name("ROLL_PMA"),
        generated_name("TWIST_NEGATE_MD"),
        generated_name("TWIST_PMA"),
    ]


def output_names_step4():
    """Step 4 (stretchy scale) output names."""
    return [
        generated_name("CURVE_INFO"),
        generated_name("STRETCH_MD"),
        generated_name("VOLUME_MD"),
    ]


def world_position(node):
    return cmds.xform(node, query=True, worldSpace=True, translation=True)


def segment_lengths(joint_names):
    positions = [om.MVector(*world_position(name)) for name in joint_names]
    return [
        (positions[index + 1] - positions[index]).length()
        for index in range(len(positions) - 1)
    ]


def set_attr_if_writable(plug, value):
    """Best-effort setAttr for cosmetic / inherited attributes.

    Duplicated joints can inherit locked or connected attributes from the
    bind skeleton (for example overrideEnabled from a display layer or a
    locked template joint). Those must not abort the whole build.
    """
    if cmds.getAttr(plug, lock=True):
        cmds.warning("{} is locked; leaving it unchanged".format(plug))
        return False
    sources = cmds.listConnections(plug, source=True, destination=False) or []
    if sources:
        cmds.warning(
            "{} is connected to {}; leaving it unchanged".format(
                plug, ", ".join(sources)
            )
        )
        return False
    try:
        cmds.setAttr(plug, value)
    except RuntimeError as exc:
        cmds.warning("Could not set {}: {}".format(plug, exc))
        return False
    return True


def lock_hide_channels(node, channels):
    for channel in channels:
        plug = node + "." + channel
        if not cmds.objExists(plug) or cmds.getAttr(plug, lock=True):
            continue
        sources = cmds.listConnections(plug, source=True, destination=False) or []
        if sources:
            cmds.warning(
                "{} is connected to {}; skipping scale lock".format(
                    plug, ", ".join(sources)
                )
            )
            continue
        try:
            cmds.setAttr(plug, lock=True, keyable=False, channelBox=False)
        except RuntimeError as exc:
            cmds.warning("Could not lock {}: {}".format(plug, exc))


def force_set_attr(plug, *values):
    """Set an attribute on a node this builder just created.

    Duplicated joints can inherit locked or connected transform attributes
    from the bind skeleton; on our own duplicate it is safe to unlock /
    disconnect them so the IK frame can be written.
    """
    if cmds.getAttr(plug, lock=True):
        cmds.setAttr(plug, lock=False)
    for source in cmds.listConnections(plug, source=True, destination=False) or []:
        cmds.disconnectAttr(source, plug)
    cmds.setAttr(plug, *values, type="double3")


def _matrix_basis_vector(matrix, axis_index):
    return om.MVector(
        matrix.getElement(axis_index, 0),
        matrix.getElement(axis_index, 1),
        matrix.getElement(axis_index, 2),
    )


def duplicate_spine_ik_chain():
    """Step 1: duplicate hip..spineN into an IK chain, X along the spine.

    Same first step as the arm/leg builders: the bind chain only skins,
    the duplicated IK chain is what the solver drives. One adjustment is
    spine-specific: the spline solver always points the joint X axis along
    the curve, so a plain duplicate of bind joints whose length axis is Y
    or Z (common in game skeletons) would twist 90 degrees when solved.
    Each duplicate is therefore reoriented -- X toward the next joint, Y
    taken from the bind joint's own perpendicular axis -- which keeps the
    rest orientation for any bind axis convention and any spine direction:
    vertical for an upright biped, horizontal for a quadruped. The bind
    joints are driven in Step 2 with maintain-offset parent constraints,
    which absorb the axis difference between the IK and bind frames.
    """
    import math

    group = cmds.group(empty=True, name=generated_name("IK_JOINTS_GRP"))
    positions = [
        om.MVector(*world_position(SOURCE_NAMES[part])) for part in SPINE_PARTS
    ]

    # Desired world orientation per IK joint.
    desired_matrices = []
    for index, part in enumerate(SPINE_PARTS):
        if index < len(SPINE_PARTS) - 1:
            direction = positions[index + 1] - positions[index]
            length_axis = detect_length_axis(
                SOURCE_NAMES[part], SOURCE_NAMES[SPINE_PARTS[index + 1]]
            )
        else:
            direction = positions[index] - positions[index - 1]
            length_axis = detect_length_axis(
                SOURCE_NAMES[SPINE_PARTS[index - 1]], SOURCE_NAMES[part]
            )
        x_axis = direction.normal()
        axis_index = ("X", "Y", "Z").index(length_axis)
        bind_matrix = om.MMatrix(
            cmds.xform(
                SOURCE_NAMES[part], query=True, worldSpace=True, matrix=True
            )
        )
        # Y from the bind joint's next axis after its length axis (cyclic,
        # so handedness is preserved), projected perpendicular to X.
        y_axis = None
        for offset in (1, 2):
            reference = _matrix_basis_vector(
                bind_matrix, (axis_index + offset) % 3
            )
            projected = reference - x_axis * (reference * x_axis)
            if projected.length() > 1e-6:
                y_axis = projected.normal()
                break
        if y_axis is None:
            raise RuntimeError(
                "Could not orient IK joint for {}".format(SOURCE_NAMES[part])
            )
        z_axis = x_axis ^ y_axis
        pos = positions[index]
        desired_matrices.append(
            om.MMatrix(
                [
                    x_axis.x, x_axis.y, x_axis.z, 0.0,
                    y_axis.x, y_axis.y, y_axis.z, 0.0,
                    z_axis.x, z_axis.y, z_axis.z, 0.0,
                    pos.x, pos.y, pos.z, 1.0,
                ]
            )
        )

    ik_joints = {}
    parent = group
    parent_matrix = om.MMatrix()  # identity; the group stays at world level
    for index, part in enumerate(SPINE_PARTS):
        joint = cmds.duplicate(
            SOURCE_NAMES[part],
            parentOnly=True,
            name=ik_joint_name(part),
        )[0]
        if joint != ik_joint_name(part):
            raise RuntimeError(
                "Duplicating {} produced unexpected name {}".format(
                    SOURCE_NAMES[part], joint
                )
            )
        # The group stays at world level: parenting the IK chain under the
        # bind skeleton would create a dependency cycle once Step 2
        # constrains the bind joints to it.
        cmds.parent(joint, parent, absolute=True)
        local_matrix = desired_matrices[index] * parent_matrix.inverse()
        euler = om.MTransformationMatrix(local_matrix).rotation()
        force_set_attr(
            joint + ".translate",
            local_matrix.getElement(3, 0),
            local_matrix.getElement(3, 1),
            local_matrix.getElement(3, 2),
        )
        # Orientation lives in jointOrient with rotate zeroed: the spline
        # solver drives rotate, so the rest frame must not be stored there.
        force_set_attr(
            joint + ".jointOrient",
            math.degrees(euler.x),
            math.degrees(euler.y),
            math.degrees(euler.z),
        )
        force_set_attr(joint + ".rotate", 0.0, 0.0, 0.0)
        ik_joints[part] = joint
        parent = joint
        parent_matrix = desired_matrices[index]

    # Make the IK chain easy to tell apart from the bind skeleton.
    for part in SPINE_PARTS:
        joint = ik_joints[part]
        radius = cmds.getAttr(SOURCE_NAMES[part] + ".radius")
        if radius > 0:
            set_attr_if_writable(joint + ".radius", radius * 0.7)
        set_attr_if_writable(joint + ".overrideEnabled", 1)
        set_attr_if_writable(joint + ".overrideColor", 6)  # blue

    layer = cmds.createDisplayLayer(name=generated_name("IK_LAYER"), empty=True)
    cmds.editDisplayLayerMembers(
        layer, [ik_joints[part] for part in SPINE_PARTS]
    )
    return ik_joints


def make_end_cluster(curve, cv_indices, cluster_name, handle_name):
    cvs = ["{}.cv[{}]".format(curve, index) for index in cv_indices]
    cluster_node, cluster_handle = cmds.cluster(
        cvs, name=cluster_name, relative=True
    )
    if cluster_handle != handle_name:
        cluster_handle = cmds.rename(cluster_handle, handle_name)
    cmds.setAttr(cluster_handle + ".visibility", 0)
    return cluster_node, cluster_handle


def build_ik_chain():
    """Step 1: duplicate the IK joint chain (see duplicate_spine_ik_chain)."""
    validate_scene_names()
    require_source_joints()
    ensure_names_free(output_names_step1())
    lengths = segment_lengths([SOURCE_NAMES[part] for part in SPINE_PARTS])
    if min(lengths) < 1e-8:
        raise RuntimeError("Spine bind joints must not share the same position")
    ik_joints = duplicate_spine_ik_chain()
    print("Spine IK joint chain duplicated")
    return {"joints": ik_joints}


def build_spline_ik(num_spans=DEFAULT_NUM_SPANS, twist_type="Ease In-Out", cvs_per_end=3,
                    top_follows_thorax=False, lock_control_scale=True,
                    use_existing_controls=False,
                    control_radius=DEFAULT_CONTROL_RADIUS,
                    control_twist_axis="X"):
    """Step 2: controls (if missing), spline handle, clusters, and bind
    constraints. Requires the Step 1 IK chain."""
    validate_scene_names()
    require_source_joints()
    require_nodes([ik_joint_name(part) for part in SPINE_PARTS])
    check_control_creation(use_existing_controls, control_radius)
    check_control_cycles()
    check_bind_joints_free()
    ensure_names_free(output_names_step2())
    if num_spans < 1:
        raise RuntimeError("Number of spans must be at least 1")
    if cvs_per_end < 1:
        raise RuntimeError("CVs per end cluster must be at least 1")

    created_controls = create_spine_controls(
        control_radius=control_radius, twist_axis=control_twist_axis,
        use_existing_controls=use_existing_controls,
    )

    ik_joints = {part: ik_joint_name(part) for part in SPINE_PARTS}

    # With ikSplineSolver + createCurve, Maya returns
    # [handle, effector, curve] (three values, unlike RP/SC solvers).
    ik_result = cmds.ikHandle(
        name=generated_name("IK_HANDLE"),
        startJoint=ik_joints["hip"],
        endEffector=ik_joints[SPINE_PARTS[-1]],
        solver="ikSplineSolver",
        createCurve=True,
        parentCurve=False,
        simplifyCurve=True,
        rootOnCurve=True,
        rootTwistMode=True,
        numSpans=num_spans,
        twistType=TWIST_TYPES[twist_type],
    )
    handle, effector = ik_result[0], ik_result[1]
    cmds.rename(effector, generated_name("IK_EFFECTOR"))

    if len(ik_result) > 2:
        curve = ik_result[2]
    else:
        curve = cmds.ikHandle(handle, query=True, curve=True)
        if isinstance(curve, (list, tuple)):
            curve = curve[0]
    # The returned curve is normally the transform; if a shape comes back,
    # rename its parent transform instead.
    if cmds.nodeType(curve) == "nurbsCurve":
        parents = cmds.listRelatives(curve, parent=True) or []
        if parents:
            curve = parents[0]
    curve = cmds.rename(curve, generated_name("IK_CURVE"))
    shapes = cmds.listRelatives(curve, shapes=True) or []
    if shapes and shapes[0] != curve + "Shape":
        cmds.rename(shapes[0], curve + "Shape")
    cmds.setAttr(handle + ".visibility", 0)
    cmds.setAttr(curve + ".visibility", 0)

    cv_count = len(cmds.ls(curve + ".cv[*]", flatten=True) or [])
    if cv_count < 2:
        raise RuntimeError("Spline curve {} has too few CVs to cluster".format(curve))
    # Simplify Curve can reduce the CV count on a straight spine; clamp the
    # cluster size instead of failing halfway through the build.
    cluster_size = min(cvs_per_end, cv_count // 2)
    if cluster_size < cvs_per_end:
        cmds.warning(
            "Curve has {} CVs; using {} CVs per end cluster instead of {}".format(
                cv_count, cluster_size, cvs_per_end
            )
        )
    _hip_cluster, hip_handle = make_end_cluster(
        curve, range(cluster_size), "hip_CLUSTER", "hip_CLUSTER_HANDLE"
    )
    _thorax_cluster, thorax_handle = make_end_cluster(
        curve,
        range(cv_count - cluster_size, cv_count),
        "thorax_CLUSTER",
        "thorax_CLUSTER_HANDLE",
    )

    # Parent constraints instead of parenting the clusters under the
    # controls; maintainOffset keeps the curve exactly where it was built.
    cmds.parentConstraint(
        CONTROL_NAMES["hip"], hip_handle,
        maintainOffset=True, name="hip_CLUSTER_PARENT_CNS",
    )
    cmds.parentConstraint(
        CONTROL_NAMES["thorax"], thorax_handle,
        maintainOffset=True, name="thorax_CLUSTER_PARENT_CNS",
    )

    for part in SPINE_PARTS:
        if part == SPINE_PARTS[-1] and top_follows_thorax:
            driver = CONTROL_NAMES["thorax"]
            # The thorax control is aligned to the top bind joint, so no
            # offset is kept (see the Step 2 option notes).
            maintain_offset = False
        else:
            driver = ik_joints[part]
            # The IK frame (X along the spine) may differ from the bind
            # frame; the offset absorbs that difference at rest.
            maintain_offset = True
        cmds.parentConstraint(
            driver, SOURCE_NAMES[part],
            maintainOffset=maintain_offset, name=part + "_BIND_PARENT_CNS",
        )

    if lock_control_scale:
        for role in ("root", "hip", "spine", "thorax"):
            control = CONTROL_NAMES[role]
            if not control:
                continue
            if cmds.objExists(control):
                lock_hide_channels(control, ("sx", "sy", "sz"))
            else:
                cmds.warning(
                    "Control {} not found; skipping scale lock".format(control)
                )

    print("Spine spline IK handle, clusters and bind constraints created")
    return {
        "handle": handle,
        "curve": curve,
        "joints": ik_joints,
        "hip_cluster_handle": hip_handle,
        "thorax_cluster_handle": thorax_handle,
        "created_controls": created_controls,
    }


def build_twist(twist_axis="X"):
    """Step 3: roll from the hip, compensated twist from the thorax.

        roll  = hip.rotate<axis> - restHip
        twist = (thorax.rotate<axis> - restThorax) - (hip.rotate<axis> - restHip)

    Subtracting the hip value back out of the thorax value prevents the
    hip rotation from being counted twice. The rest offsets are captured at
    build time, so controls with non-zero rest rotation do not make the
    spine jump.
    """
    validate_scene_names()
    require_controls()
    handle = generated_name("IK_HANDLE")
    require_nodes([handle])
    ensure_names_free(output_names_step3())
    require_plugs_free(
        [handle + ".roll", handle + ".twist"], "IK handle {}".format(handle)
    )

    axis = twist_axis.upper()
    hip_plug = "{}.rotate{}".format(CONTROL_NAMES["hip"], axis)
    thorax_plug = "{}.rotate{}".format(CONTROL_NAMES["thorax"], axis)
    rest_hip = cmds.getAttr(hip_plug)
    rest_thorax = cmds.getAttr(thorax_plug)

    roll_pma = cmds.createNode("plusMinusAverage", name=generated_name("ROLL_PMA"))
    cmds.setAttr(roll_pma + ".operation", 1)  # Sum
    cmds.connectAttr(hip_plug, roll_pma + ".input1D[0]", force=True)
    cmds.setAttr(roll_pma + ".input1D[1]", -rest_hip)
    cmds.connectAttr(roll_pma + ".output1D", handle + ".roll", force=True)

    negate = cmds.createNode(
        "multiplyDivide", name=generated_name("TWIST_NEGATE_MD")
    )
    cmds.setAttr(negate + ".operation", 1)  # Multiply
    cmds.connectAttr(hip_plug, negate + ".input1X", force=True)
    cmds.setAttr(negate + ".input2X", -1)

    twist_pma = cmds.createNode(
        "plusMinusAverage", name=generated_name("TWIST_PMA")
    )
    cmds.setAttr(twist_pma + ".operation", 1)  # Sum
    cmds.connectAttr(thorax_plug, twist_pma + ".input1D[0]", force=True)
    cmds.connectAttr(negate + ".outputX", twist_pma + ".input1D[1]", force=True)
    cmds.setAttr(twist_pma + ".input1D[2]", rest_hip - rest_thorax)
    cmds.connectAttr(twist_pma + ".output1D", handle + ".twist", force=True)

    print("Spine twist compensation created ({} axis)".format(axis))
    return {"roll_pma": roll_pma, "negate": negate, "twist_pma": twist_pma}


def detect_length_axis(parent_joint, child_joint):
    """Return the joint-local axis most aligned with the child-joint direction."""
    child_world = world_position(child_joint)
    parent_world_matrix = om.MMatrix(
        cmds.xform(parent_joint, query=True, worldSpace=True, matrix=True)
    )
    child_local = om.MPoint(
        child_world[0], child_world[1], child_world[2], 1.0
    ) * parent_world_matrix.inverse()
    components = (child_local.x, child_local.y, child_local.z)
    axis_index = max(range(3), key=lambda index: abs(components[index]))
    if abs(components[axis_index]) < 1e-8:
        raise RuntimeError(
            "Could not detect a length axis for {}".format(parent_joint)
        )
    return ("X", "Y", "Z")[axis_index]


def bind_volume_scale_plugs(length_axes=None):
    """Perpendicular scale plugs on the bind segment joints.

    Only the axes across the bone are driven: the bind joint positions are
    already stretched by the parent constraints to the IK chain, so driving
    the length axis too would double-stretch the skin along the bone.
    """
    plugs = []
    for index, part in enumerate(STRETCH_PARTS):
        if length_axes is not None:
            length_axis = length_axes[part]
        else:
            length_axis = detect_length_axis(
                SOURCE_NAMES[part], SOURCE_NAMES[SPINE_PARTS[index + 1]]
            )
        plugs.extend(
            SOURCE_NAMES[part] + ".scale" + axis
            for axis in "XYZ" if axis != length_axis
        )
    return plugs


def build_stretch():
    """Step 4: scale the IK joints by current/rest spline curve length.

    Volume compensation is always on, matching the arm/leg stretch: the
    inverse ratio drives the perpendicular scale axes of both the IK joints
    and the bind joints, so the skin cross-section actually compensates.
    """
    curve = generated_name("IK_CURVE")
    require_nodes([curve] + [ik_joint_name(part) for part in SPINE_PARTS])
    require_nodes([SOURCE_NAMES[part] for part in STRETCH_PARTS])
    ensure_names_free(output_names_step4())

    rest_length = cmds.arclen(curve)
    if rest_length < 1e-8:
        raise RuntimeError("Cannot build stretchy spine: curve length is zero")

    # Detect axes and check scale plugs before creating any nodes.
    # IK and bind axes are detected separately: Step 1 reorients the IK
    # chain X-forward for the spline solver, while the bind chain keeps
    # its own length axis (often Y or Z). Reusing the IK axis for the
    # bind joints would drive volume on the bind length axis and leave
    # one true perpendicular axis uncompensated.
    ik_length_axes = {}
    bind_length_axes = {}
    scale_plugs = []
    for index, part in enumerate(STRETCH_PARTS):
        joint = ik_joint_name(part)
        child = ik_joint_name(SPINE_PARTS[index + 1])
        ik_length_axes[part] = detect_length_axis(joint, child)
        bind_length_axes[part] = detect_length_axis(
            SOURCE_NAMES[part], SOURCE_NAMES[SPINE_PARTS[index + 1]]
        )
        scale_plugs.append(joint + ".scale" + ik_length_axes[part])
        scale_plugs.extend(
            joint + ".scale" + axis
            for axis in "XYZ" if axis != ik_length_axes[part]
        )
    require_plugs_free(scale_plugs, "IK joint scale")
    require_plugs_free(
        bind_volume_scale_plugs(bind_length_axes), "Bind joint volume scale"
    )

    curve_info = cmds.createNode("curveInfo", name=generated_name("CURVE_INFO"))
    cmds.connectAttr(
        curve + "Shape.worldSpace[0]", curve_info + ".inputCurve", force=True
    )

    stretch = cmds.createNode("multiplyDivide", name=generated_name("STRETCH_MD"))
    cmds.setAttr(stretch + ".operation", 2)  # Divide
    cmds.connectAttr(curve_info + ".arcLength", stretch + ".input1X", force=True)
    # Rest length snapshot: rebuild or update input2X if the curve/joints move.
    cmds.setAttr(stretch + ".input2X", rest_length)

    volume_node = cmds.createNode(
        "multiplyDivide", name=generated_name("VOLUME_MD")
    )
    cmds.setAttr(volume_node + ".operation", 2)  # Divide
    cmds.setAttr(volume_node + ".input1X", 1)
    cmds.connectAttr(
        stretch + ".outputX", volume_node + ".input2X", force=True
    )

    for part in STRETCH_PARTS:
        joint = ik_joint_name(part)
        ik_length_axis = ik_length_axes[part]
        bind_length_axis = bind_length_axes[part]
        cmds.connectAttr(
            stretch + ".outputX", joint + ".scale" + ik_length_axis, force=True
        )
        for axis in "XYZ":
            if axis != ik_length_axis:
                cmds.connectAttr(
                    volume_node + ".outputX",
                    joint + ".scale" + axis,
                    force=True,
                )
            if axis != bind_length_axis:
                # Same compensation on the bind joint's own perpendicular
                # axes, so the skin cross-section shrinks/grows with the
                # stretch without driving the bind length axis.
                cmds.connectAttr(
                    volume_node + ".outputX",
                    SOURCE_NAMES[part] + ".scale" + axis,
                    force=True,
                )
        print(
            "{}: IK length axis {}, bind length axis {}".format(
                joint, ik_length_axis, bind_length_axis
            )
        )

    # segmentScaleCompensate makes each child joint cancel its parent's
    # scale via inverseScale, so the bind volume scale applies per
    # segment instead of accumulating up the chain into the joints above.
    for part in SPINE_PARTS[1:]:
        plug = SOURCE_NAMES[part] + ".segmentScaleCompensate"
        if cmds.objExists(plug):
            set_attr_if_writable(plug, 1)
    print("Bind joint volume compensation connected")

    print(
        "Stretchy spine created (rest curve length {:.4f})".format(rest_length)
    )
    return {"curve_info": curve_info, "stretch": stretch, "volume": volume_node}


def preflight_all(settings):
    """Check everything Build All needs before creating a single node."""
    validate_scene_names()
    require_source_joints()
    check_control_creation(
        settings.get("use_existing_controls", False),
        settings.get("control_radius", DEFAULT_CONTROL_RADIUS),
    )
    check_control_cycles()
    check_bind_joints_free()
    if settings["num_spans"] < 1:
        raise RuntimeError("Number of spans must be at least 1")
    if settings["cvs_per_end"] < 1:
        raise RuntimeError("CVs per end cluster must be at least 1")
    lengths = segment_lengths([SOURCE_NAMES[part] for part in SPINE_PARTS])
    if min(lengths) < 1e-8:
        raise RuntimeError("Spine bind joints must not share the same position")
    names = output_names_step1() + output_names_step2()
    if settings["twist"]:
        names += output_names_step3()
    if settings["stretch"]:
        names += output_names_step4()
        require_plugs_free(
            bind_volume_scale_plugs(), "Bind joint volume scale"
        )
    ensure_names_free(names)


def build_all(settings):
    preflight_all(settings)
    result = build_ik_chain()
    result.update(build_spline_ik(
        num_spans=settings["num_spans"],
        twist_type=settings["twist_type"],
        cvs_per_end=settings["cvs_per_end"],
        top_follows_thorax=settings["top_follows_thorax"],
        lock_control_scale=settings["lock_control_scale"],
        use_existing_controls=settings.get("use_existing_controls", False),
        control_radius=settings.get("control_radius", DEFAULT_CONTROL_RADIUS),
        control_twist_axis=settings.get("twist_axis", "X"),
    ))
    if settings["twist"]:
        result.update(build_twist(settings["twist_axis"]))
    if settings["stretch"]:
        result.update(build_stretch())
    return result


def make_twist_axis_selector():
    """Exclusive X/Y/Z checkboxes for the control twist axis (default X)."""
    control_ref = {}

    def set_axis(index):
        values = tuple(i == index for i in range(3))
        cmds.checkBoxGrp(control_ref["control"], edit=True, valueArray3=values)

    def ensure_axis_selected():
        values = cmds.checkBoxGrp(
            control_ref["control"], query=True, valueArray3=True
        )
        if not any(values):
            set_axis(0)

    control_ref["control"] = cmds.checkBoxGrp(
        numberOfCheckBoxes=3,
        label="Control twist axis",
        columnAlign=(1, "left"),
        labelArray3=("X", "Y", "Z"),
        value1=True, value2=False, value3=False,
        onCommand1=lambda *_: set_axis(0),
        onCommand2=lambda *_: set_axis(1),
        onCommand3=lambda *_: set_axis(2),
        offCommand1=lambda *_: ensure_axis_selected(),
        offCommand2=lambda *_: ensure_axis_selected(),
        offCommand3=lambda *_: ensure_axis_selected(),
    )
    return control_ref["control"]


def read_twist_axis(control):
    values = cmds.checkBoxGrp(control, query=True, valueArray3=True)
    return next(
        (axis for axis, selected in zip("XYZ", values) if selected), "X"
    )


def _set_window_minimum_size(window_name, width, height):
    """Lock the window minimum size, like the arm/leg windows' natural
    content minimum (the scroll layout would otherwise let the spine
    window shrink until controls are cut off)."""
    from maya import OpenMayaUI

    try:
        from PySide6 import QtWidgets
        from shiboken6 import wrapInstance
    except ImportError:
        from PySide2 import QtWidgets
        from shiboken2 import wrapInstance
    pointer = OpenMayaUI.MQtUtil.findWindow(window_name)
    if not pointer:
        raise RuntimeError("Could not find the spine rig builder window")
    widget = wrapInstance(int(pointer), QtWidgets.QWidget)
    widget.setMinimumSize(width, height)


def show_rigging_ui():
    window_name = "spineSplineIkWindow"
    if cmds.window(window_name, exists=True):
        cmds.deleteUI(window_name)

    # Same size as the arm/leg builder windows; the scroll layout keeps
    # everything reachable when the window is shrunk. Long description
    # texts wrap (wordWrap + fixed width) instead of forcing the window
    # wider than the arm/leg ones.
    window = cmds.window(
        window_name, title="Spine Spline IK Rig Builder",
        sizeable=True, widthHeight=(460, 820),
    )
    cmds.scrollLayout(childResizable=True)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=8, columnAttach=("both", 10))

    cmds.button(
        label="Build All Steps",
        command=lambda *_: run_action("Build All Steps", "all"),
        height=32,
        backgroundColor=(0.68, 0.52, 0.80),  # spine purple
    )
    cmds.text(
        label="Build with the controls in their rest pose (stretch rest length is captured at build time).",
        align="left", wordWrap=True, width=420,
    )
    cmds.separator(height=8, style="in")

    cmds.text(label="Bind joint names", align="left", font="boldLabelFont")
    hip_joint_ui = cmds.textFieldGrp(label="Hip", text=SOURCE_NAMES["hip"])
    spine_prefix_ui = cmds.textFieldGrp(
        label="Spine joint prefix", text=SPINE_PREFIX
    )

    spine_count_ui = cmds.intFieldGrp(
        numberOfFields=1, label="Spine joint count (3-6)",
        value1=SPINE_JOINT_COUNT,
    )
    cmds.text(
        label="Bind joints are <prefix>1 .. <prefix>N above hip (default spine1..spine3).",
        align="left", wordWrap=True, width=420,
    )

    cmds.text(label="Control names", align="left", font="boldLabelFont")
    root_ctrl_ui = cmds.textFieldGrp(label="Root control", text=CONTROL_NAMES["root"])
    hip_ctrl_ui = cmds.textFieldGrp(label="Hip control", text=CONTROL_NAMES["hip"])
    spine_ctrl_ui = cmds.textFieldGrp(label="Spine control", text=CONTROL_NAMES["spine"])
    thorax_ctrl_ui = cmds.textFieldGrp(label="Thorax control", text=CONTROL_NAMES["thorax"])
    existing_controls_ui = cmds.checkBox(
        label="Use pre-created hip / thorax controls",
        value=False,
    )
    control_radius_ui = cmds.floatFieldGrp(
        numberOfFields=1, label="Hip / thorax circle radius",
        value1=DEFAULT_CONTROL_RADIUS, precision=2,
    )
    cmds.separator(height=6, style="in")

    def read_ui_settings():
        configure_spine_joints(
            cmds.intFieldGrp(spine_count_ui, query=True, value1=True),
            cmds.textFieldGrp(hip_joint_ui, query=True, text=True),
            cmds.textFieldGrp(spine_prefix_ui, query=True, text=True),
        )
        CONTROL_NAMES.update({
            "root": cmds.textFieldGrp(root_ctrl_ui, query=True, text=True).strip(),
            "hip": cmds.textFieldGrp(hip_ctrl_ui, query=True, text=True).strip(),
            "spine": cmds.textFieldGrp(spine_ctrl_ui, query=True, text=True).strip(),
            "thorax": cmds.textFieldGrp(thorax_ctrl_ui, query=True, text=True).strip(),
        })
        if not CONTROL_NAMES["hip"] or not CONTROL_NAMES["thorax"]:
            raise RuntimeError("Enter the hip and thorax control names")
        return {
            "num_spans": cmds.intFieldGrp(num_spans_ui, query=True, value1=True),
            "twist_type": cmds.optionMenu(twist_type_ui, query=True, value=True),
            "cvs_per_end": cmds.intFieldGrp(cvs_per_end_ui, query=True, value1=True),
            "top_follows_thorax": cmds.checkBox(top_follows_ui, query=True, value=True),
            "lock_control_scale": cmds.checkBox(lock_scale_ui, query=True, value=True),
            "use_existing_controls": cmds.checkBox(existing_controls_ui, query=True, value=True),
            "control_radius": cmds.floatFieldGrp(control_radius_ui, query=True, value1=True),
            "twist": cmds.checkBox(twist_ui, query=True, value=True),
            "twist_axis": read_twist_axis(twist_axis_ui),
            "stretch": cmds.checkBox(stretch_ui, query=True, value=True),
        }

    def run_action(label, action):
        cmds.undoInfo(openChunk=True, chunkName="Spine Spline IK Builder")
        try:
            settings = read_ui_settings()
            if action == "all":
                build_all(settings)
            elif action == 1:
                build_ik_chain()
            elif action == 2:
                build_spline_ik(
                    num_spans=settings["num_spans"],
                    twist_type=settings["twist_type"],
                    cvs_per_end=settings["cvs_per_end"],
                    top_follows_thorax=settings["top_follows_thorax"],
                    lock_control_scale=settings["lock_control_scale"],
                    use_existing_controls=settings["use_existing_controls"],
                    control_radius=settings["control_radius"],
                    control_twist_axis=settings["twist_axis"],
                )
            elif action == 3:
                build_twist(settings["twist_axis"])
            elif action == 4:
                build_stretch()
            cmds.inViewMessage(
                statusMessage="{} complete".format(label),
                position="topCenter",
                fade=True,
            )
        except Exception as exc:
            cmds.warning("{} failed: {}".format(label, exc))
            cmds.confirmDialog(
                title="Spine Spline IK Rig Builder",
                message=str(exc),
                button=["OK"],
            )
        finally:
            cmds.undoInfo(closeChunk=True)

    cmds.text(label="Step 1 — IK Joint Chain", align="left", font="boldLabelFont")
    cmds.text(
        label="Duplicate hip..spineN into an IK chain, like the arm/leg builders. No FK chain.",
        align="left", wordWrap=True, width=420,
    )
    cmds.button(
        label="Build IK Chain",
        backgroundColor=(0.45, 0.26, 0.55),
        command=lambda *_: run_action("Step 1", 1),
    )

    cmds.separator(height=6, style="in")
    cmds.text(label="Step 2 — Spline IK + Clusters", align="left", font="boldLabelFont")
    cmds.text(
        label="Create the hip/thorax controls, spline handle and clusters; constrain the bind joints.",
        align="left", wordWrap=True, width=420,
    )
    num_spans_ui = cmds.intFieldGrp(
        numberOfFields=1, label="Number of spans", value1=DEFAULT_NUM_SPANS
    )
    twist_type_ui = cmds.optionMenu(label="Twist type")
    for label in ("Ease In-Out", "Linear", "Ease In", "Ease Out"):
        cmds.menuItem(label=label)
    cvs_per_end_ui = cmds.intFieldGrp(
        numberOfFields=1, label="CVs per end cluster", value1=3
    )
    top_follows_ui = cmds.checkBox(
        label="Top bind joint follows thorax control directly",
        value=False,
    )
    lock_scale_ui = cmds.checkBox(
        label="Lock and hide scale on spine controls",
        value=True,
    )
    cmds.button(
        label="Build Spline IK",
        backgroundColor=(0.45, 0.26, 0.55),
        command=lambda *_: run_action("Step 2", 2),
    )

    cmds.separator(height=6, style="in")
    cmds.text(label="Step 3 — Twist Compensation", align="left", font="boldLabelFont")
    cmds.text(
        label="roll = hip rotation; twist = thorax rotation - hip rotation.",
        align="left", wordWrap=True, width=420,
    )
    twist_ui = cmds.checkBox(label="Include twist in Build All", value=True)
    twist_axis_ui = make_twist_axis_selector()
    cmds.button(
        label="Build Twist",
        backgroundColor=(0.45, 0.26, 0.55),
        command=lambda *_: run_action("Step 3", 3),
    )

    cmds.separator(height=6, style="in")
    cmds.text(label="Step 4 — Stretchy Scale", align="left", font="boldLabelFont")
    cmds.text(
        label="Scale the IK joints by current/rest curve length.",
        align="left", wordWrap=True, width=420,
    )
    stretch_ui = cmds.checkBox(label="Include stretch in Build All", value=True)
    cmds.button(
        label="Build Stretch",
        backgroundColor=(0.45, 0.26, 0.55),
        command=lambda *_: run_action("Step 4", 4),
    )

    cmds.setParent("..")  # column layout
    cmds.setParent("..")  # scroll layout
    cmds.showWindow(window)
    # Width stops at 460 like the arm/leg windows; height may shrink
    # further, with the scroll layout keeping everything reachable.
    _set_window_minimum_size(window, 460, 480)
    return window


if __name__ == "__main__":
    show_rigging_ui()
