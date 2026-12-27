"""Build the bilateral leg IK/FK and reverse-foot rig in Maya.

Expected bind joint chains by default:
    L_thigh -> L_knee -> L_ankle -> L_ball -> L_toe
    R_thigh -> R_knee -> R_ankle -> R_ball -> R_toe

Run inside Maya's Python Script Editor with prepared bind joints and skin weights.
"""
import maya.cmds as cmds
import maya.api.OpenMaya as om

SIDES = ("L", "R")
LEG_PARTS = ("thigh", "knee", "ankle", "ball", "toe")
LEG_SOURCE_NAMES = {
    "thigh": "thigh",
    "knee": "knee",
    "ankle": "ankle",
    "ball": "ball",
    "toe": "toe",
}
SWITCH_ATTRIBUTE = "fk2ik"
FOOT_CONTROL_FORWARD_OFFSET_RATIO = 0.125
CONTROL_COLORS = {"FK": (0.60, 0.36, 0.18), "IK": (0.85, 0.60, 0.38)}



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


def leg_node(side, part, role):
    return "{}_{}_{}".format(side, part, role)


def leg_joint(side, part):
    return "{}_{}".format(side, LEG_SOURCE_NAMES[part])


def leg_group(side, role):
    return "{}_leg_{}".format(side, role)


def require_nodes(names):
    missing = [name for name in names if not cmds.objExists(name)]
    if missing:
        raise RuntimeError("Required scene nodes are missing: {}".format(", ".join(missing)))


def ensure_names_free(names):
    collisions = [name for name in names if cmds.objExists(name)]
    if collisions:
        raise RuntimeError(
            "These output nodes already exist: {}. Use a clean scene or remove the previous generated leg rig.".format(
                ", ".join(collisions)
            )
        )


def require_source_leg(side):
    require_nodes([leg_joint(side, part) for part in LEG_PARTS])


def world_position(node):
    return cmds.xform(node, query=True, worldSpace=True, translation=True)


def align_by_temporary_constraints(driver, driven):
    point = cmds.pointConstraint(driver, driven, maintainOffset=False)[0]
    orient = cmds.orientConstraint(driver, driven, maintainOffset=False)[0]
    cmds.delete(point, orient)


def make_zeroed_control(side, part, role, target, radius, normal=(1, 0, 0)):
    prefix = role + "_" if role else ""
    control = leg_node(side, part, prefix + "CTRL")
    zero = leg_node(side, part, prefix + "ZERO")
    ensure_names_free([control, zero])
    control = cmds.circle(
        name=control,
        normal=normal,
        radius=radius,
        constructionHistory=False
    )[0]
    align_by_temporary_constraints(target, control)
    set_control_color(control, CONTROL_COLORS.get(role, CONTROL_COLORS["IK"]))
    zero = cmds.group(empty=True, name=zero)
    align_by_temporary_constraints(target, zero)
    cmds.parent(control, zero, absolute=True)
    return control, zero



def make_ground_offset_foot_control(side, ankle_joint, width, length):
    """Create a ground-level oval foot control offset toward the toe."""
    control_name = leg_node(side, "foot", "CTRL")
    zero_name = leg_node(side, "foot", "ZERO")
    ensure_names_free([control_name, zero_name])

    ankle_position = world_position(ankle_joint)
    toe_position = world_position(leg_joint(side, "toe"))
    up_axis = cmds.upAxis(query=True, axis=True).lower()
    axis_index = 1 if up_axis == "y" else 2
    normal = (0, 1, 0) if axis_index == 1 else (0, 0, 1)

    # Project ankle-to-toe onto the ground plane for the oval's long axis.
    forward = [toe_position[i] - ankle_position[i] for i in range(3)]
    forward[axis_index] = 0.0
    forward_length = sum(component * component for component in forward) ** 0.5
    if forward_length < 1e-8:
        forward = [1.0, 0.0, 0.0]
    else:
        forward = [component / forward_length for component in forward]
    up = [0.0, 0.0, 0.0]
    up[axis_index] = 1.0
    across = [
        forward[1] * up[2] - forward[2] * up[1],
        forward[2] * up[0] - forward[0] * up[2],
        forward[0] * up[1] - forward[1] * up[0],
    ]
    across_length = sum(component * component for component in across) ** 0.5
    across = [component / across_length for component in across]

    control = cmds.circle(
        name=control_name,
        normal=normal,
        radius=1.0,
        constructionHistory=False
    )[0]
    set_control_color(control, CONTROL_COLORS["IK"])
    zero = cmds.group(empty=True, name=zero_name)
    cmds.xform(zero, worldSpace=True, translation=ankle_position)
    # Keep the controller transform at the ankle. Only shape CVs receive the
    # ground, forward, and oval adjustments, so reverse-foot pivots stay aligned.
    cmds.parent(control, zero, relative=True)
    forward_offset = length * FOOT_CONTROL_FORWARD_OFFSET_RATIO
    for cv in cmds.ls(control + ".cv[*]", flatten=True) or []:
        point = cmds.xform(cv, query=True, objectSpace=True, translation=True)
        along_forward = sum(point[i] * forward[i] for i in range(3))
        across_forward = sum(point[i] * across[i] for i in range(3))
        adjusted = [
            forward[i] * (along_forward * length * 0.5 + forward_offset)
            + across[i] * across_forward * width * 0.5
            for i in range(3)
        ]
        adjusted[axis_index] -= ankle_position[axis_index]
        cmds.xform(cv, objectSpace=True, translation=adjusted)
    return control, zero

def lock_hide_channels(node, channels):
    for channel in channels:
        plug = node + "." + channel
        if cmds.objExists(plug):
            cmds.setAttr(plug, lock=True, keyable=False, channelBox=False)


def leg_step1_names(side, modes):
    names = []
    for mode in modes:
        names.extend(leg_node(side, part, mode + "_JNT") for part in LEG_PARTS)
        names.append(leg_group(side, mode + "_JOINTS_GRP"))
    names.extend(leg_node(side, part, "IKFK_ORIENT_CNS") for part in LEG_PARTS)
    return names


def leg_step2_names(side):
    names = [leg_group(side, "CONTROLS_GRP")]
    for part in LEG_PARTS:
        names.extend((
            leg_node(side, part, "FK_CTRL"),
            leg_node(side, part, "FK_ZERO"),
            leg_node(side, part, "FK_CTRL_ORIENT_CNS"),
        ))
    return names


def leg_step3_names(side, stretchy=False):
    names = [
        leg_node(side, "foot", "CTRL"),
        leg_node(side, "foot", "ZERO"),
        leg_node(side, "heel", "PIVOT"),
        leg_node(side, "toeTip", "PIVOT"),
        leg_node(side, "ball", "PIVOT"),
        leg_node(side, "heel", "PIVOT_GRP"),
        leg_node(side, "toeTip", "PIVOT_GRP"),
        leg_node(side, "ball", "PIVOT_GRP"),
        leg_node(side, "knee", "PV_CTRL"),
        leg_node(side, "knee", "PV_ZERO"),
        leg_node(side, "leg", "IK_HANDLE"),
        leg_node(side, "leg", "IK_EFFECTOR"),
        leg_node(side, "ball", "IK_HANDLE"),
        leg_node(side, "ball", "IK_EFFECTOR"),
        leg_node(side, "toe", "IK_HANDLE"),
        leg_node(side, "toe", "IK_EFFECTOR"),
        leg_node(side, "leg", "PV_CNS"),
    ]
    if not cmds.objExists(leg_group(side, "CONTROLS_GRP")):
        names.append(leg_group(side, "CONTROLS_GRP"))
    if stretchy:
        names.extend([
            leg_node(side, "leg", "STRETCH_START_LOC"),
            leg_node(side, "leg", "STRETCH_END_LOC"),
            leg_node(side, "leg", "STRETCH_START_CNS"),
            leg_node(side, "leg", "STRETCH_END_CNS"),
            leg_node(side, "leg", "STRETCH_DB"),
            leg_node(side, "leg", "STRETCH_CONDITION"),
            leg_node(side, "leg", "STRETCH_MD"),
            leg_node(side, "leg", "VOLUME_MD"),
            leg_node(side, "leg", "BIND_STRETCH_BLEND"),
        ])
    return names


def leg_step4_names(side, drive_ankle_orientation=False):
    names = [
        leg_node(side, "leg", "IKFK_REMAP"),
        leg_node(side, "leg", "IKFK_REVERSE"),
    ]
    if drive_ankle_orientation:
        names.append(leg_node(side, "ankle", "IK_ANKLE_ORIENT_CNS"))
    return names


def leg_all_output_names(side, modes, stretchy, drive_ankle_orientation=False):
    names = leg_step1_names(side, modes)
    if "FK" in modes:
        names.extend(leg_step2_names(side))
    if "IK" in modes:
        names.extend(leg_step3_names(side, stretchy))
    if len(modes) == 2:
        names.extend(leg_step4_names(side, drive_ankle_orientation))
    return list(dict.fromkeys(names))


def duplicate_leg_chain(side, mode, group):
    result = {}
    parent = group
    for part in LEG_PARTS:
        joint = cmds.duplicate(
            leg_joint(side, part),
            parentOnly=True,
            name=leg_node(side, part, mode + "_JNT")
        )[0]
        cmds.parent(joint, parent, absolute=True)
        result[part] = joint
        parent = joint
    return result


def build_leg_joint_chains(side, modes=("IK", "FK")):
    if not modes:
        raise RuntimeError("Choose IK, FK, or both joint chains")
    require_source_leg(side)
    ensure_names_free(leg_step1_names(side, modes))
    thigh_parents = cmds.listRelatives(leg_joint(side, "thigh"), parent=True, fullPath=True) or []
    for mode in modes:
        group = cmds.group(empty=True, name=leg_group(side, mode + "_JOINTS_GRP"))
        # Keep duplicate chains within the skeleton hierarchy without parenting them
        # under bind thigh, which would create a cycle once the bind thigh is constrained.
        if thigh_parents:
            cmds.parent(group, thigh_parents[0], absolute=True)
        duplicate_leg_chain(side, mode, group)
    for part in LEG_PARTS:
        targets = [leg_node(side, part, mode + "_JNT") for mode in modes]
        constraint = cmds.orientConstraint(
            *(targets + [leg_joint(side, part)]),
            maintainOffset=False,
            name=leg_node(side, part, "IKFK_ORIENT_CNS")
        )[0]
        if len(modes) == 2:
            aliases = cmds.orientConstraint(constraint, query=True, weightAliasList=True)
            cmds.setAttr(constraint + "." + aliases[0], 0.5)
            cmds.setAttr(constraint + "." + aliases[1], 0.5)
    print("{}: leg {} joint chain(s) built".format(side, "/".join(modes)))


def build_controls_group(side):
    name = leg_group(side, "CONTROLS_GRP")
    if not cmds.objExists(name):
        cmds.group(empty=True, name=name)
    return name


def build_leg_fk_controls(side, radius=8.0, thigh_radius=12.0):
    require_nodes([leg_node(side, part, "FK_JNT") for part in LEG_PARTS])
    ensure_names_free(leg_step2_names(side))
    group = build_controls_group(side)
    controls, zeros = {}, {}
    for part in LEG_PARTS:
        target = leg_node(side, part, "FK_JNT")
        controls[part], zeros[part] = make_zeroed_control(
            side, part, "FK", target,
            thigh_radius if part == "thigh" else radius,
            normal=(1, 0, 0)
        )
        cmds.orientConstraint(
            controls[part], target, maintainOffset=False,
            name=leg_node(side, part, "FK_CTRL_ORIENT_CNS")
        )
    cmds.parent(zeros[LEG_PARTS[0]], group, absolute=True)
    for parent_part, child_part in zip(LEG_PARTS[:-1], LEG_PARTS[1:]):
        cmds.parent(zeros[child_part], controls[parent_part], absolute=True)
    for control in controls.values():
        lock_hide_channels(control, ("tx", "ty", "tz", "sx", "sy", "sz"))
    print("{}: leg FK controls built".format(side))


def as_vector(values):
    return om.MVector(values[0], values[1], values[2])


def unit_vector(vector):
    if vector.length() < 1e-8:
        return None
    return vector.normal()


def calculate_knee_pv_position(side, distance_scale=1.5):
    thigh = as_vector(world_position(leg_joint(side, "thigh")))
    knee = as_vector(world_position(leg_joint(side, "knee")))
    ankle = as_vector(world_position(leg_joint(side, "ankle")))
    line = ankle - thigh
    if line.length() < 1e-8:
        raise RuntimeError("thigh and ankle are too close to place a Pole Vector")
    projection = thigh + line * (((knee - thigh) * line) / (line * line))
    direction = unit_vector(knee - projection)
    if direction is None:
        direction = unit_vector(line ^ om.MVector(0, 0, 1))
        if direction is None:
            direction = unit_vector(line ^ om.MVector(0, 1, 0))
        if direction is None:
            direction = om.MVector(1, 0, 0)
    upper_length = (knee - thigh).length()
    position = knee + direction * max(upper_length, 1.0) * distance_scale
    return [position.x, position.y, position.z]


def make_pivot_locator(name, position, parent, forward, axis_index):
    """Create a zeroed pivot locator aligned to the foot, like the
    reference setup: an oriented group (local X across the foot = pitch
    axis, Y up, Z toward the toe) holds the locator, so the locator's
    own rotation stays zero and rotateX pitches / rotateY yaws in foot
    space regardless of which way the character faces."""
    up = [0.0, 0.0, 0.0]
    up[axis_index] = 1.0
    across = [
        up[1] * forward[2] - up[2] * forward[1],
        up[2] * forward[0] - up[0] * forward[2],
        up[0] * forward[1] - up[1] * forward[0],
    ]
    across_length = sum(component * component for component in across) ** 0.5
    if across_length < 1e-8:
        across = [1.0, 0.0, 0.0]
    else:
        across = [component / across_length for component in across]
    group = cmds.group(empty=True, name=name + "_GRP")
    matrix = (
        across + [0.0]
        + up + [0.0]
        + list(forward) + [0.0]
        + list(position) + [1.0]
    )
    cmds.xform(group, worldSpace=True, matrix=matrix)
    cmds.parent(group, parent, absolute=True)
    locator = cmds.spaceLocator(name=name)[0]
    cmds.parent(locator, group, relative=True)
    return locator


def add_foot_roll_attributes(foot_control, pivots):
    # These animator-facing attributes follow the assignment's reverse-foot mapping.
    mapping = {
        "heelPeel": (pivots["heel"], "rotateX"),
        "toeTap": (pivots["ball"], "rotateX"),
        "toeTwist": (pivots["toeTip"], "rotateY"),
        "toeTip": (pivots["toeTip"], "rotateX"),
    }
    for attribute, (pivot, channel) in mapping.items():
        cmds.addAttr(foot_control, longName=attribute, attributeType="double", keyable=True)
        cmds.connectAttr(
            "{}.{}".format(foot_control, attribute),
            "{}.{}".format(pivot, channel),
            force=True
        )


def detect_length_axis(parent_joint, child_joint):
    parent_matrix = om.MMatrix(cmds.xform(parent_joint, query=True, worldSpace=True, matrix=True))
    child_world = world_position(child_joint)
    local = om.MPoint(child_world[0], child_world[1], child_world[2], 1.0) * parent_matrix.inverse()
    components = (local.x, local.y, local.z)
    index = max(range(3), key=lambda i: abs(components[i]))
    if abs(components[index]) < 1e-8:
        raise RuntimeError("Could not detect a length axis for {}".format(parent_joint))
    return ("X", "Y", "Z")[index]


def connect_stretch_scales(joint, child_joint, length_plug, inverse_plug):
    axis = detect_length_axis(joint, child_joint)
    other = [candidate for candidate in "XYZ" if candidate != axis]
    cmds.connectAttr(length_plug, joint + ".scale" + axis, force=True)
    for candidate, source in zip(other, inverse_plug):
        cmds.connectAttr(source, joint + ".scale" + candidate, force=True)


def ensure_switch_attribute(control):
    if not cmds.attributeQuery(SWITCH_ATTRIBUTE, node=control, exists=True):
        cmds.addAttr(
            control,
            longName=SWITCH_ATTRIBUTE,
            niceName="FK to IK",
            attributeType="double",
            minValue=0,
            maxValue=1,
            defaultValue=0,
            keyable=True
        )
    return control + "." + SWITCH_ATTRIBUTE


def build_stretchy_leg(side, foot_control, rest_length, use_switch):
    thigh_ik = leg_node(side, "thigh", "IK_JNT")
    knee_ik = leg_node(side, "knee", "IK_JNT")
    ankle_ik = leg_node(side, "ankle", "IK_JNT")
    thigh_bind = leg_joint(side, "thigh")
    knee_bind = leg_joint(side, "knee")
    ankle_bind = leg_joint(side, "ankle")

    start_loc = cmds.spaceLocator(name=leg_node(side, "leg", "STRETCH_START_LOC"))[0]
    end_loc = cmds.spaceLocator(name=leg_node(side, "leg", "STRETCH_END_LOC"))[0]
    cmds.xform(start_loc, worldSpace=True, translation=world_position(thigh_ik))
    cmds.xform(end_loc, worldSpace=True, translation=world_position(foot_control))
    cmds.pointConstraint(
        thigh_ik, start_loc, maintainOffset=False,
        name=leg_node(side, "leg", "STRETCH_START_CNS")
    )
    cmds.pointConstraint(
        foot_control, end_loc, maintainOffset=False,
        name=leg_node(side, "leg", "STRETCH_END_CNS")
    )
    cmds.setAttr(start_loc + ".visibility", 0)
    cmds.setAttr(end_loc + ".visibility", 0)

    distance = cmds.createNode("distanceBetween", name=leg_node(side, "leg", "STRETCH_DB"))
    cmds.connectAttr(start_loc + ".worldPosition[0]", distance + ".point1", force=True)
    cmds.connectAttr(end_loc + ".worldPosition[0]", distance + ".point2", force=True)

    condition = cmds.createNode("condition", name=leg_node(side, "leg", "STRETCH_CONDITION"))
    cmds.setAttr(condition + ".operation", 2)
    cmds.connectAttr(distance + ".distance", condition + ".firstTerm", force=True)
    cmds.setAttr(condition + ".secondTerm", rest_length)
    cmds.connectAttr(distance + ".distance", condition + ".colorIfTrueR", force=True)
    cmds.setAttr(condition + ".colorIfFalseR", rest_length)

    stretch = cmds.createNode("multiplyDivide", name=leg_node(side, "leg", "STRETCH_MD"))
    cmds.setAttr(stretch + ".operation", 2)
    cmds.connectAttr(condition + ".outColorR", stretch + ".input1X", force=True)
    cmds.setAttr(stretch + ".input2X", rest_length)

    volume = cmds.createNode("multiplyDivide", name=leg_node(side, "leg", "VOLUME_MD"))
    cmds.setAttr(volume + ".operation", 2)
    cmds.setAttr(volume + ".input1X", 1)
    cmds.connectAttr(stretch + ".outputX", volume + ".input2X", force=True)

    for joint, child in ((thigh_ik, knee_ik), (knee_ik, ankle_ik)):
        connect_stretch_scales(joint, child, stretch + ".outputX", (volume + ".outputX", volume + ".outputX"))

    blend = cmds.createNode("blendColors", name=leg_node(side, "leg", "BIND_STRETCH_BLEND"))
    # Maya blendColors = color1 * blender + color2 * (1 - blender).
    cmds.connectAttr(stretch + ".outputX", blend + ".color1R", force=True)
    cmds.connectAttr(volume + ".outputX", blend + ".color1G", force=True)
    cmds.connectAttr(volume + ".outputX", blend + ".color1B", force=True)
    cmds.setAttr(blend + ".color2R", 1)
    cmds.setAttr(blend + ".color2G", 1)
    cmds.setAttr(blend + ".color2B", 1)
    if not use_switch:
        cmds.setAttr(blend + ".blender", 1)
    for joint, child in ((thigh_bind, knee_bind), (knee_bind, ankle_bind)):
        connect_stretch_scales(joint, child, blend + ".outputR", (blend + ".outputG", blend + ".outputB"))


def build_leg_ik_controls(side, foot_width=24.0, foot_length=32.0, stretchy=False, use_switch=False):
    require_nodes([leg_node(side, part, "IK_JNT") for part in LEG_PARTS])
    rest_positions = [world_position(leg_node(side, part, "IK_JNT")) for part in ("thigh", "knee", "ankle")]
    rest_ankle_position = rest_positions[2]
    rest_length = sum(
        (as_vector(rest_positions[i + 1]) - as_vector(rest_positions[i])).length()
        for i in range(2)
    )
    if rest_length < 1e-8:
        raise RuntimeError("Cannot build stretchy leg: rest length is zero")
    ensure_names_free(leg_step3_names(side, stretchy))
    group = build_controls_group(side)

    foot_control, foot_zero = make_ground_offset_foot_control(
        side, leg_node(side, "ankle", "IK_JNT"), foot_width, foot_length
    )
    cmds.parent(foot_zero, group, absolute=True)

    ankle_position = world_position(leg_node(side, "ankle", "IK_JNT"))
    toe_position = world_position(leg_node(side, "toe", "IK_JNT"))
    up_axis = cmds.upAxis(query=True, axis=True).lower()
    axis_index = 1 if up_axis == "y" else 2
    forward = [toe_position[i] - ankle_position[i] for i in range(3)]
    forward[axis_index] = 0.0
    forward_length = sum(component * component for component in forward) ** 0.5
    if forward_length < 1e-8:
        forward = [1.0, 0.0, 0.0]
    else:
        forward = [component / forward_length for component in forward]
    # Heel pivot sits on the ankle (heel) joint itself.
    heel_position = ankle_position
    # Reverse-foot hierarchy from the reference setup: the toe pivot
    # parents both the heel and ball pivots, so toeTip/toeTwist rotate
    # the whole foot at the toe, while heelPeel (heel pivot, leg IK
    # handle only) lifts the heel with ball/toe planted and toeTap
    # (ball pivot, ball + toe IK handles) taps the toe at the ball.
    toe_pivot = make_pivot_locator(
        leg_node(side, "toeTip", "PIVOT"), toe_position, foot_control,
        forward, axis_index
    )
    heel_pivot = make_pivot_locator(
        leg_node(side, "heel", "PIVOT"), heel_position, toe_pivot,
        forward, axis_index
    )
    ball_position = world_position(leg_node(side, "ball", "IK_JNT"))
    ball_pivot = make_pivot_locator(
        leg_node(side, "ball", "PIVOT"), ball_position, toe_pivot,
        forward, axis_index
    )
    # Heel locator stays on the ankle (heel) joint, but its rotate
    # pivot sits at the ball locator, so heelPeel arcs the leg IK
    # handle around the ball and lifts the heel with ball/toe planted.
    # rotatePivot is in the locator's local (foot-aligned) space.
    up = [0.0, 0.0, 0.0]
    up[axis_index] = 1.0
    across = [
        up[1] * forward[2] - up[2] * forward[1],
        up[2] * forward[0] - up[0] * forward[2],
        up[0] * forward[1] - up[1] * forward[0],
    ]
    delta = [ball_position[i] - ankle_position[i] for i in range(3)]
    rotate_pivot = [
        sum(delta[i] * basis[i] for i in range(3))
        for basis in (across, up, forward)
    ]
    cmds.xform(heel_pivot, rotatePivot=rotate_pivot)
    pivots = {"heel": heel_pivot, "toeTip": toe_pivot, "ball": ball_pivot}
    add_foot_roll_attributes(foot_control, pivots)

    pv_name = leg_node(side, "knee", "PV_CTRL")
    pv_zero_name = leg_node(side, "knee", "PV_ZERO")
    pole_position = calculate_knee_pv_position(side)
    pv_control = cmds.curve(
        name=pv_name,
        degree=1,
        point=[(-1, 0, -1), (0, 0, 1), (1, 0, -1), (-1, 0, -1)]
    )
    set_control_color(pv_control, CONTROL_COLORS["IK"])
    cmds.scale(2.5, 2.5, 2.5, pv_control + ".cv[*]", relative=True, objectSpace=True)
    cmds.xform(pv_control, centerPivots=True)
    pv_zero = cmds.group(empty=True, name=pv_zero_name)
    cmds.xform(pv_zero, worldSpace=True, translation=pole_position)
    cmds.parent(pv_control, pv_zero, relative=True)
    cmds.parent(pv_zero, group, absolute=True)

    # Store the duplicated IK chain's current pose as its preferred IK pose.
    # This gives the RP solver a stable bend direction when its handle is made.
    for part in LEG_PARTS:
        cmds.joint(
            leg_node(side, part, "IK_JNT"),
            edit=True,
            setPreferredAngles=True
        )

    # The main leg uses a Rotate-Plane solver from thigh to ankle.
    leg_handle, leg_effector = cmds.ikHandle(
        name=leg_node(side, "leg", "IK_HANDLE"),
        startJoint=leg_node(side, "thigh", "IK_JNT"),
        endEffector=leg_node(side, "ankle", "IK_JNT"),
        solver="ikRPsolver"
    )
    cmds.rename(leg_effector, leg_node(side, "leg", "IK_EFFECTOR"))
    # Constrain the RP plane immediately, before creating the foot SC handles.
    cmds.poleVectorConstraint(pv_control, leg_handle, name=leg_node(side, "leg", "PV_CNS"))

    # The foot segments use Single-Chain solvers: ankle to ball, then ball to toe.
    ball_handle, ball_effector = cmds.ikHandle(
        name=leg_node(side, "ball", "IK_HANDLE"),
        startJoint=leg_node(side, "ankle", "IK_JNT"),
        endEffector=leg_node(side, "ball", "IK_JNT"),
        solver="ikSCsolver"
    )
    cmds.rename(ball_effector, leg_node(side, "ball", "IK_EFFECTOR"))
    toe_handle, toe_effector = cmds.ikHandle(
        name=leg_node(side, "toe", "IK_HANDLE"),
        startJoint=leg_node(side, "ball", "IK_JNT"),
        endEffector=leg_node(side, "toe", "IK_JNT"),
        solver="ikSCsolver"
    )
    cmds.rename(toe_effector, leg_node(side, "toe", "IK_EFFECTOR"))

    # Heel pivot drives the leg IK handle only; ball pivot drives the
    # ball and toe IK handles. Both pivots sit under the toe pivot.
    cmds.parent(leg_handle, heel_pivot, absolute=True)
    cmds.parent(ball_handle, ball_pivot, absolute=True)
    cmds.parent(toe_handle, ball_pivot, absolute=True)
    # Keep the RP handle target at the ankle's pre-IK world position. Creating
    # the handle can change the initial bend solution; the PV then restores the
    # knee plane, so re-anchor the endpoint after both operations.
    cmds.xform(leg_handle, worldSpace=True, translation=rest_ankle_position)

    lock_hide_channels(foot_control, ("sx", "sy", "sz"))
    lock_hide_channels(pv_control, ("rx", "ry", "rz", "sx", "sy", "sz"))
    if stretchy:
        build_stretchy_leg(side, foot_control, rest_length, use_switch)
    print("{}: reverse-foot IK controls built".format(side))


def build_leg_switch(side, drive_ankle_orientation=False):
    require_nodes([leg_node(side, part, "IK_JNT") for part in LEG_PARTS])
    require_nodes([leg_node(side, part, "FK_JNT") for part in LEG_PARTS])
    require_nodes([leg_node(side, part, "FK_CTRL") for part in LEG_PARTS])
    foot_control = leg_node(side, "foot", "CTRL")
    pv_control = leg_node(side, "knee", "PV_CTRL")
    require_nodes([foot_control, pv_control, leg_group(side, "CONTROLS_GRP")])
    ensure_names_free(leg_step4_names(side, drive_ankle_orientation))

    switch_control = leg_node(side, "thigh", "FK_CTRL")
    driver = ensure_switch_attribute(switch_control)

    # Match the Arm Builder: fk2ik = 0 selects FK and 1 selects IK.
    # Remap Value preserves the 0-1 range; Reverse provides the complementary FK value.
    remap = cmds.createNode("remapValue", name=leg_node(side, "leg", "IKFK_REMAP"))
    cmds.setAttr(remap + ".inputMin", 0)
    cmds.setAttr(remap + ".inputMax", 1)
    cmds.setAttr(remap + ".outputMin", 0)
    cmds.setAttr(remap + ".outputMax", 1)
    cmds.connectAttr(driver, remap + ".inputValue", force=True)
    reverse = cmds.createNode("reverse", name=leg_node(side, "leg", "IKFK_REVERSE"))
    cmds.connectAttr(remap + ".outValue", reverse + ".inputX", force=True)

    for part in LEG_PARTS:
        constraint = leg_node(side, part, "IKFK_ORIENT_CNS")
        require_nodes([constraint])
        aliases = cmds.orientConstraint(constraint, query=True, weightAliasList=True)
        targets = cmds.orientConstraint(constraint, query=True, targetList=True)
        ik_alias = fk_alias = None
        for alias, target in zip(aliases, targets):
            short_target = cmds.ls(target, shortNames=True)[0]
            if short_target == leg_node(side, part, "IK_JNT"):
                ik_alias = alias
            elif short_target == leg_node(side, part, "FK_JNT"):
                fk_alias = alias
        if ik_alias is None or fk_alias is None:
            raise RuntimeError("Could not map IK/FK constraint targets for {}".format(part))
        cmds.connectAttr(reverse + ".outputX", constraint + "." + fk_alias, force=True)
        cmds.connectAttr(remap + ".outValue", constraint + "." + ik_alias, force=True)

    if drive_ankle_orientation:
        ankle_constraint = cmds.orientConstraint(
            leg_node(side, "ankle", "FK_CTRL"),
            leg_node(side, "ankle", "IK_JNT"),
            maintainOffset=True,
            name=leg_node(side, "ankle", "IK_ANKLE_ORIENT_CNS")
        )[0]
        ankle_alias = cmds.orientConstraint(ankle_constraint, query=True, weightAliasList=True)[0]
        cmds.connectAttr(remap + ".outValue", ankle_constraint + "." + ankle_alias, force=True)

    fk_controls = [leg_node(side, part, "FK_CTRL") for part in LEG_PARTS]
    ik_controls = [foot_control, pv_control] + [
        leg_node(side, part, "PIVOT") for part in ("heel", "toeTip", "ball")
    ]
    for control in fk_controls:
        if control == switch_control:
            continue
        cmds.connectAttr(reverse + ".outputX", control + ".visibility", force=True)
    for control in ik_controls:
        cmds.connectAttr(remap + ".outValue", control + ".visibility", force=True)

    blend = leg_node(side, "leg", "BIND_STRETCH_BLEND")
    if cmds.objExists(blend):
        cmds.connectAttr(remap + ".outValue", blend + ".blender", force=True)
    cmds.setAttr(driver, 0)
    print("{}: fk2ik remap/reverse switch created (0 = FK, 1 = IK)".format(side))


def _set_window_minimum_size(window_name, width, height):
    """Lock the window minimum size so all standalone builders match
    (460 wide, like the spine/combined windows)."""
    from maya import OpenMayaUI

    try:
        from PySide6 import QtWidgets
        from shiboken6 import wrapInstance
    except ImportError:
        from PySide2 import QtWidgets
        from shiboken2 import wrapInstance
    pointer = OpenMayaUI.MQtUtil.findWindow(window_name)
    if not pointer:
        raise RuntimeError("Could not find the rig builder window")
    widget = wrapInstance(int(pointer), QtWidgets.QWidget)
    widget.setMinimumSize(width, height)


def show_leg_rig_ui():
    window_name = "legIkFkReverseFootWindow"
    if cmds.window(window_name, exists=True):
        cmds.deleteUI(window_name)
    # Same size/minimum as the arm/spine/combined windows; long
    # description texts wrap instead of forcing a wider minimum.
    window = cmds.window(
        window_name, title="Leg + Foot IK/FK Control Builder",
        sizeable=True, widthHeight=(460, 820),
    )
    cmds.scrollLayout(childResizable=True)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=8, columnAttach=("both", 10))

    def set_side_mode(mode_index):
        values = (mode_index == 1, mode_index == 2, mode_index == 3)
        cmds.checkBoxGrp(side_ui, edit=True, valueArray3=values)

    def ensure_side_mode_selected():
        values = cmds.checkBoxGrp(side_ui, query=True, valueArray3=True)
        if not any(values):
            set_side_mode(1)

    def set_build_mode(mode_index):
        values = (mode_index == 1, mode_index == 2, mode_index == 3)
        cmds.checkBoxGrp(build_mode_ui, edit=True, valueArray3=values)
        update_build_mode_ui()

    def ensure_build_mode_selected():
        values = cmds.checkBoxGrp(build_mode_ui, query=True, valueArray3=True)
        if not any(values):
            set_build_mode(1)

    all_button = cmds.button(
        label="Build All Steps for Selected",
        height=32,
        backgroundColor=(0.85, 0.60, 0.38)  # leg orange
    )
    cmds.separator(height=8, style="in")

    side_ui = cmds.checkBoxGrp(
        numberOfCheckBoxes=3,
        label="Build sides",
        labelArray3=("Both", "Left", "Right"),
        value1=True,
        value2=False,
        value3=False,
        onCommand1=lambda *_: set_side_mode(1),
        onCommand2=lambda *_: set_side_mode(2),
        onCommand3=lambda *_: set_side_mode(3),
        offCommand1=lambda *_: ensure_side_mode_selected(),
        offCommand2=lambda *_: ensure_side_mode_selected(),
        offCommand3=lambda *_: ensure_side_mode_selected()
    )
    build_mode_ui = cmds.checkBoxGrp(
        numberOfCheckBoxes=3,
        label="Build mode",
        labelArray3=("Both IK/FK", "FK only", "IK only"),
        value1=True,
        value2=False,
        value3=False,
        onCommand1=lambda *_: set_build_mode(1),
        onCommand2=lambda *_: set_build_mode(2),
        onCommand3=lambda *_: set_build_mode(3),
        offCommand1=lambda *_: ensure_build_mode_selected(),
        offCommand2=lambda *_: ensure_build_mode_selected(),
        offCommand3=lambda *_: ensure_build_mode_selected()
    )

    cmds.text(label="Bind joint names (side prefix is added from Build sides)", align="left")
    name_fields = {
        part: cmds.textFieldGrp(label=part.title(), text=LEG_SOURCE_NAMES[part])
        for part in LEG_PARTS
    }

    cmds.separator(height=8, style="in")
    step1_title = cmds.text(label="Step 1 — Joint Chains", align="left", font="boldLabelFont")
    step1_description = cmds.text(
        label="Duplicate the selected IK/FK leg chains and constrain the bind joints.",
        align="left", wordWrap=True, width=420
    )
    step1_button = cmds.button(label="Build Joint Chains", backgroundColor=(0.60, 0.36, 0.18))

    cmds.separator(height=6, style="in")
    fk_title = cmds.text(label="Step 2 — FK Controls", align="left", font="boldLabelFont")
    fk_description = cmds.text(
        label="Create aligned FK controls, zero groups and the leg hierarchy.",
        align="left", wordWrap=True, width=420
    )
    fk_radius_ui = cmds.floatFieldGrp(
        numberOfFields=1, label="FK circle radius", value1=8.0, precision=2
    )
    thigh_radius_ui = cmds.floatFieldGrp(
        numberOfFields=1, label="Thigh circle radius", value1=12.0, precision=2
    )
    fk_button = cmds.button(label="Build FK Controls", backgroundColor=(0.60, 0.36, 0.18))

    cmds.separator(height=6, style="in")
    ik_title = cmds.text(label="Step 3 — IK + Reverse Foot", align="left", font="boldLabelFont")
    ik_description = cmds.text(
        label="RP thigh-to-ankle IK; SC ankle-to-ball and ball-to-toe IK; ground-offset oval foot control and reverse foot.",
        align="left", wordWrap=True, width=420
    )
    cmds.rowLayout(numberOfColumns=2, adjustableColumn=2, columnWidth2=(150, 100))
    foot_width_label = cmds.text(label="Foot control width", align="left")
    foot_width_ui = cmds.floatField(value=24.0, precision=2)
    cmds.setParent("..")
    cmds.rowLayout(numberOfColumns=2, adjustableColumn=2, columnWidth2=(150, 100))
    foot_length_label = cmds.text(label="Foot control length", align="left")
    foot_length_ui = cmds.floatField(value=32.0, precision=2)
    cmds.setParent("..")
    stretchy_ui = cmds.checkBox(label="Enable stretchy leg (auto-detect joint length axes)", value=False)
    ik_button = cmds.button(label="Build IK Controls", backgroundColor=(0.60, 0.36, 0.18))

    cmds.separator(height=6, style="in")
    switch_title = cmds.text(label="Step 4 — IK/FK Switch", align="left", font="boldLabelFont")
    switch_description = cmds.text(
        label="Both mode: fk2ik is on the Thigh FK control (0 = FK, 1 = IK); Remap Value and Reverse drive bind weights and visibility.",
        align="left", wordWrap=True, width=420
    )
    switch_button = cmds.button(label="Build IK/FK Switch", backgroundColor=(0.60, 0.36, 0.18))
    ankle_orientation_ui = cmds.checkBox(
        label="Drive IK ankle orientation from the FK ankle control", value=False
    )

    def selected_sides():
        both_on, left_on, right_on = cmds.checkBoxGrp(side_ui, query=True, valueArray3=True)
        if both_on or (left_on and right_on):
            return ["L", "R"]
        if left_on:
            return ["L"]
        if right_on:
            return ["R"]
        return ["L", "R"]

    def selected_modes():
        values = cmds.checkBoxGrp(build_mode_ui, query=True, valueArray3=True)
        selected = next((i + 1 for i, checked in enumerate(values) if checked), 1)
        return ("IK", "FK") if selected == 1 else (("FK",) if selected == 2 else ("IK",))

    def current_build_mode_index():
        values = cmds.checkBoxGrp(build_mode_ui, query=True, valueArray3=True)
        return next((i + 1 for i, checked in enumerate(values) if checked), 1)

    def update_build_mode_ui(*_):
        mode_index = current_build_mode_index()
        fk_enabled = mode_index != 3
        ik_enabled = mode_index != 2
        switch_enabled = mode_index == 1
        for control in (fk_title, fk_description, fk_radius_ui, fk_button):
            cmds.control(control, edit=True, enable=fk_enabled)
        for control in (
            ik_title, ik_description, foot_width_label, foot_width_ui,
            foot_length_label, foot_length_ui, stretchy_ui, ik_button
        ):
            cmds.control(control, edit=True, enable=ik_enabled)
        cmds.control(ankle_orientation_ui, edit=True, enable=switch_enabled)
        for control in (switch_title, switch_description, switch_button):
            cmds.control(control, edit=True, enable=switch_enabled)
        cmds.control(thigh_radius_ui, edit=True, enable=fk_enabled)

    def read_settings():
        for part, field in name_fields.items():
            LEG_SOURCE_NAMES[part] = cmds.textFieldGrp(field, query=True, text=True).strip()
        if any(not value or value.startswith(("L_", "R_")) for value in LEG_SOURCE_NAMES.values()):
            raise RuntimeError("Enter joint name suffixes without a side prefix")
        return {
            "sides": selected_sides(),
            "modes": selected_modes(),
            "fk_radius": cmds.floatFieldGrp(fk_radius_ui, query=True, value1=True),
            "thigh_radius": cmds.floatFieldGrp(thigh_radius_ui, query=True, value1=True),
            "foot_width": cmds.floatField(foot_width_ui, query=True, value=True),
            "foot_length": cmds.floatField(foot_length_ui, query=True, value=True),
            "stretchy": cmds.checkBox(stretchy_ui, query=True, value=True),
            "ankle_orientation": cmds.checkBox(ankle_orientation_ui, query=True, value=True),
        }

    def preflight(sides, modes, action, stretchy, drive_ankle_orientation):
        for side in sides:
            require_source_leg(side)
            if action == 1:
                names = leg_step1_names(side, modes)
            elif action == 2:
                require_nodes([leg_node(side, part, "FK_JNT") for part in LEG_PARTS])
                names = leg_step2_names(side)
            elif action == 3:
                require_nodes([leg_node(side, part, "IK_JNT") for part in LEG_PARTS])
                names = leg_step3_names(side, stretchy)
            elif action == 4:
                if len(modes) != 2:
                    raise RuntimeError("The IK/FK switch is available only in Both IK/FK mode")
                require_nodes([leg_node(side, part, "IK_JNT") for part in LEG_PARTS])
                require_nodes([leg_node(side, part, "FK_JNT") for part in LEG_PARTS])
                names = leg_step4_names(side, drive_ankle_orientation)
            else:
                names = leg_all_output_names(side, modes, stretchy, drive_ankle_orientation)
            ensure_names_free(names)

    def run_action(label, action):
        try:
            settings = read_settings()
            sides, modes = settings["sides"], settings["modes"]
            if min(
                settings["fk_radius"], settings["thigh_radius"],
                settings["foot_width"], settings["foot_length"],
            ) <= 0:
                raise RuntimeError("Control sizes must be greater than zero")
            if action == 2 and "FK" not in modes:
                raise RuntimeError("FK Controls are disabled in IK-only mode")
            if action == 3 and "IK" not in modes:
                raise RuntimeError("IK Controls are disabled in FK-only mode")
            if action == 4 and len(modes) != 2:
                raise RuntimeError("The switch is available only in Both IK/FK mode")
            preflight(sides, modes, action, settings["stretchy"], settings["ankle_orientation"])
            if action == "all":
                for side in sides:
                    build_leg_joint_chains(side, modes)
                    if "FK" in modes:
                        build_leg_fk_controls(
                            side, settings["fk_radius"], settings["thigh_radius"]
                        )
                    if "IK" in modes:
                        build_leg_ik_controls(
                            side, settings["foot_width"], settings["foot_length"], settings["stretchy"],
                            use_switch=(len(modes) == 2)
                        )
                    if len(modes) == 2:
                        build_leg_switch(side, settings["ankle_orientation"])
            else:
                for side in sides:
                    if action == 1:
                        build_leg_joint_chains(side, modes)
                    elif action == 2:
                        build_leg_fk_controls(
                            side, settings["fk_radius"], settings["thigh_radius"]
                        )
                    elif action == 3:
                        build_leg_ik_controls(
                            side, settings["foot_width"], settings["foot_length"], settings["stretchy"],
                            use_switch=(len(modes) == 2)
                        )
                    elif action == 4:
                        build_leg_switch(side, settings["ankle_orientation"])
            cmds.inViewMessage(statusMessage="{} complete".format(label), position="topCenter", fade=True)
        except Exception as exc:
            cmds.warning("{} failed: {}".format(label, exc))
            cmds.confirmDialog(title="Leg IK/FK + Reverse Foot Builder", message=str(exc), button=["OK"])

    cmds.button(all_button, edit=True, command=lambda *_: run_action("Build All Steps for Selected", "all"))
    cmds.button(step1_button, edit=True, command=lambda *_: run_action("Step 1", 1))
    cmds.button(fk_button, edit=True, command=lambda *_: run_action("Step 2", 2))
    cmds.button(ik_button, edit=True, command=lambda *_: run_action("Step 3", 3))
    cmds.button(switch_button, edit=True, command=lambda *_: run_action("Step 4", 4))

    update_build_mode_ui()
    cmds.setParent("..")  # column layout
    cmds.setParent("..")  # scroll layout
    cmds.showWindow(window)
    _set_window_minimum_size(window, 460, 480)
    return window


if __name__ == "__main__":
    show_leg_rig_ui()
