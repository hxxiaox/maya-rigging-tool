"""Combined Rig Control Builder: Arm, Leg, and Spine rig builder UI for Maya.

This UI reuses the standalone builders in this folder. The arm and leg
tabs each have their own side selection, build mode, joint suffixes,
control sizes, and rig options. The spine tab builds the stretchy spline
IK spine (twist compensation and curve-length stretch included). Build All
preflights all three systems before creating a single node, then builds
spine, arm, and leg in that order.

Run this file from Maya's Python Script Editor.
"""
import importlib.util
import inspect
import os
import sys
import maya.cmds as cmds

ARM_BUILDER_FILE = "Arm Rig Control Builder.py"
LEG_BUILDER_FILE = "Leg Rig Control Builder.py"
SPINE_BUILDER_FILE = "Spine Rig Control Builder.py"
BUILDER_FILES = (ARM_BUILDER_FILE, LEG_BUILDER_FILE, SPINE_BUILDER_FILE)


def _find_builder_directory():
    candidates = []
    script_file = globals().get("__file__")
    if script_file:
        candidates.append(os.path.dirname(os.path.abspath(script_file)))

    candidates.append(os.getcwd())
    candidates.extend(sys.path)
    candidates.extend(os.environ.get("MAYA_SCRIPT_PATH", "").split(os.pathsep))

    workspace = cmds.workspace(query=True, rootDirectory=True)
    if workspace:
        candidates.append(os.path.join(workspace, "scripts"))

    for directory in candidates:
        if directory and all(
            os.path.isfile(os.path.join(directory, file_name))
            for file_name in BUILDER_FILES
        ):
            return directory

    raise ImportError(
        "Could not locate the arm, leg, and spine builder scripts. Keep all "
        "three standalone builders in one folder and add that folder to "
        "Maya's Python or script path."
    )


def _load_builder(module_name, file_name):
    path = os.path.join(_find_builder_directory(), file_name)
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError("Unable to load rig builder: {}".format(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


arm = _load_builder("arm_builder", ARM_BUILDER_FILE)
leg = _load_builder("leg_builder", LEG_BUILDER_FILE)
spine = _load_builder("spine_builder", SPINE_BUILDER_FILE)

WINDOW = "armLegCombinedBuilderWindow"


def _set_window_minimum_size(window_name, width, height):
    from maya import OpenMayaUI

    try:
        from PySide6 import QtWidgets
        from shiboken6 import wrapInstance
    except ImportError:
        from PySide2 import QtWidgets
        from shiboken2 import wrapInstance

    pointer = OpenMayaUI.MQtUtil.findWindow(window_name)
    if not pointer:
        raise RuntimeError("Could not find the combined rig builder window")
    widget = wrapInstance(int(pointer), QtWidgets.QWidget)
    widget.setMinimumSize(width, height)


def _make_side_selector():
    control_ref = {}

    def ensure_side_selected():
        values = cmds.checkBoxGrp(control_ref["control"], query=True, valueArray3=True)
        if not any(values):
            _set_exclusive_side(control_ref["control"], 0)

    control_ref["control"] = cmds.checkBoxGrp(
        numberOfCheckBoxes=3,
        label="Build sides",
        columnAlign=(1, "left"),
        labelArray3=("Both", "Left", "Right"),
        value1=True, value2=False, value3=False,
        onCommand1=lambda *_: _set_exclusive_side(control_ref["control"], 0),
        onCommand2=lambda *_: _set_exclusive_side(control_ref["control"], 1),
        onCommand3=lambda *_: _set_exclusive_side(control_ref["control"], 2),
        offCommand1=lambda *_: ensure_side_selected(),
        offCommand2=lambda *_: ensure_side_selected(),
        offCommand3=lambda *_: ensure_side_selected(),
    )
    return control_ref["control"]


def _set_exclusive_side(control, index):
    values = tuple(i == index for i in range(3))
    cmds.checkBoxGrp(control, edit=True, valueArray3=values)


def _read_sides(control):
    both, left, right = cmds.checkBoxGrp(control, query=True, valueArray3=True)
    if both or (left and right):
        return ("L", "R")
    if left:
        return ("L",)
    if right:
        return ("R",)
    return ("L", "R")


def _add_mode_selector(on_change):
    control_ref = {}

    def set_mode(index):
        values = tuple(i == index for i in range(3))
        cmds.checkBoxGrp(control_ref["control"], edit=True, valueArray3=values)
        on_change()

    def ensure_mode_selected():
        values = cmds.checkBoxGrp(control_ref["control"], query=True, valueArray3=True)
        if not any(values):
            set_mode(0)

    control_ref["control"] = cmds.checkBoxGrp(
        numberOfCheckBoxes=3,
        label="Build mode",
        columnAlign=(1, "left"),
        labelArray3=("Both IK/FK", "FK only", "IK only"),
        value1=True, value2=False, value3=False,
        onCommand1=lambda *_: set_mode(0),
        onCommand2=lambda *_: set_mode(1),
        onCommand3=lambda *_: set_mode(2),
        offCommand1=lambda *_: ensure_mode_selected(),
        offCommand2=lambda *_: ensure_mode_selected(),
        offCommand3=lambda *_: ensure_mode_selected(),
    )
    return control_ref["control"]


def _mode_index(control):
    values = cmds.checkBoxGrp(control, query=True, valueArray3=True)
    return next((i for i, selected in enumerate(values) if selected), 0)


def _read_mode(control):
    index = _mode_index(control)
    if index == 1:
        return ("FK",), "FK only"
    if index == 2:
        return ("IK",), "IK only"
    return ("IK", "FK"), "Both (IK/FK)"


def _read_suffixes(fields, definitions, prefix_text):
    values = {}
    for key, field in fields.items():
        value = cmds.textFieldGrp(field, query=True, text=True).strip()
        if not value or value.startswith(("L_", "R_")):
            raise RuntimeError("Enter {} suffixes only, without L_ or R_".format(prefix_text))
        values[key] = value
    definitions.update(values)


def _read_positive(values):
    if min(values) <= 0:
        raise RuntimeError("All control sizes must be greater than zero")


def _arm_settings(ui):
    name_fields = dict(ui["names"])
    if "shoulder" in name_fields:
        name_fields["shoulder"] = name_fields.pop("shoulder")
    _read_suffixes(name_fields, arm.SOURCE_NAMES, "arm joint name")
    sides = _read_sides(ui["sides"])
    modes, mode_label = _read_mode(ui["mode"])
    radii = [
        cmds.floatFieldGrp(ui[key], query=True, value1=True)
        for key in ("fk_radius", "ik_radius", "shoulder_radius")
    ]
    _read_positive(radii)
    return {
        "sides": sides, "modes": modes, "mode_label": mode_label,
        "fk_radius": radii[0], "ik_radius": radii[1], "shoulder_radius": radii[2],
        "stretchy": cmds.checkBox(ui["stretchy"], query=True, value=True),
        "wrist_orientation": cmds.checkBox(ui["orientation"], query=True, value=True),
    }


def _leg_settings(ui):
    _read_suffixes(ui["names"], leg.LEG_SOURCE_NAMES, "leg joint name")
    sides = _read_sides(ui["sides"])
    modes, mode_label = _read_mode(ui["mode"])
    fk_radius = cmds.floatFieldGrp(ui["fk_radius"], query=True, value1=True)
    thigh_radius = cmds.floatFieldGrp(ui["thigh_radius"], query=True, value1=True)
    foot_width = cmds.floatField(ui["foot_width"], query=True, value=True)
    foot_length = cmds.floatField(ui["foot_length"], query=True, value=True)
    _read_positive((fk_radius, thigh_radius, foot_width, foot_length))
    return {
        "sides": sides, "modes": modes, "mode_label": mode_label,
        "fk_radius": fk_radius, "thigh_radius": thigh_radius,
        "foot_width": foot_width, "foot_length": foot_length,
        "stretchy": cmds.checkBox(ui["stretchy"], query=True, value=True),
        "ankle_orientation": cmds.checkBox(ui["orientation"], query=True, value=True),
    }


def _spine_settings(ui):
    # Spine names are full node names, not side-prefixed suffixes.
    spine.configure_spine_joints(
        cmds.intFieldGrp(ui["spine_count"], query=True, value1=True),
        cmds.textFieldGrp(ui["hip_name"], query=True, text=True),
        cmds.textFieldGrp(ui["spine_prefix"], query=True, text=True),
    )
    spine.CONTROL_NAMES.update({
        key: cmds.textFieldGrp(field, query=True, text=True).strip()
        for key, field in ui["controls"].items()
    })
    if not spine.CONTROL_NAMES["hip"] or not spine.CONTROL_NAMES["thorax"]:
        raise RuntimeError("Enter the hip and thorax control names")
    return {
        "num_spans": cmds.intFieldGrp(ui["num_spans"], query=True, value1=True),
        "twist_type": cmds.optionMenu(ui["twist_type"], query=True, value=True),
        "cvs_per_end": cmds.intFieldGrp(ui["cvs_per_end"], query=True, value1=True),
        "top_follows_thorax": cmds.checkBox(ui["top_follows"], query=True, value=True),
        "lock_control_scale": cmds.checkBox(ui["lock_scale"], query=True, value=True),
        "use_existing_controls": cmds.checkBox(ui["existing_controls"], query=True, value=True),
        "control_radius": cmds.floatFieldGrp(ui["control_radius"], query=True, value1=True),
        "twist": cmds.checkBox(ui["twist"], query=True, value=True),
        "twist_axis": spine.read_twist_axis(ui["twist_axis"]),
        "stretch": cmds.checkBox(ui["stretch"], query=True, value=True),
    }


def _preflight_arm(settings):
    for side in settings["sides"]:
        arm.require_source_joints(side)
        arm.ensure_names_free(arm.all_output_names(
            side,
            settings["wrist_orientation"],
            settings["mode_label"],
            settings["stretchy"],
        ))


def _preflight_leg(settings):
    switch_parameters = inspect.signature(leg.build_leg_switch).parameters
    if "switch_radius" in switch_parameters:
        raise RuntimeError(
            "The Leg builder loaded from {} still creates a separate switch control. "
            "Reload the updated Leg Rig Control Builder.py."
            .format(getattr(leg, "__file__", "an unknown path"))
        )
    supports_ankle_orientation = "drive_ankle_orientation" in switch_parameters
    if (
        settings["ankle_orientation"]
        and len(settings["modes"]) == 2
        and not supports_ankle_orientation
    ):
        raise RuntimeError(
            "The Leg builder loaded from {} does not support driving IK ankle "
            "orientation. Update the loaded Leg Rig Control Builder.py."
            .format(getattr(leg, "__file__", "an unknown path"))
        )

    for side in settings["sides"]:
        leg.require_source_leg(side)
        output_names = list(
            leg.leg_all_output_names(side, settings["modes"], settings["stretchy"])
        )
        if settings["ankle_orientation"] and len(settings["modes"]) == 2:
            output_names.append("{}_ankle_IK_ANKLE_ORIENT_CNS".format(side))
        leg.ensure_names_free(output_names)


def _preflight_spine(settings):
    spine.preflight_all(settings)


def _build_arm_rigs(settings):
    for side in settings["sides"]:
        arm.build_all_for_side(
            side,
            settings["wrist_orientation"],
            settings["fk_radius"],
            settings["ik_radius"],
            settings["shoulder_radius"],
            settings["mode_label"],
            settings["stretchy"],
        )


def _build_leg_rigs(settings):
    for side in settings["sides"]:
        leg.build_leg_joint_chains(side, settings["modes"])
        if "FK" in settings["modes"]:
            leg.build_leg_fk_controls(
                side, settings["fk_radius"], settings["thigh_radius"]
            )
        if "IK" in settings["modes"]:
            leg.build_leg_ik_controls(
                side,
                settings["foot_width"],
                settings["foot_length"],
                settings["stretchy"],
                use_switch=(len(settings["modes"]) == 2),
            )
        if len(settings["modes"]) == 2:
            leg.build_leg_switch(
                side,
                drive_ankle_orientation=settings["ankle_orientation"],
            )


def _build_spine_rigs(settings):
    # Call the steps directly instead of spine.build_all(): the combined
    # preflight already checked all three systems before any build started.
    spine.build_ik_chain()
    spine.build_spline_ik(
        num_spans=settings["num_spans"],
        twist_type=settings["twist_type"],
        cvs_per_end=settings["cvs_per_end"],
        top_follows_thorax=settings["top_follows_thorax"],
        lock_control_scale=settings["lock_control_scale"],
        use_existing_controls=settings["use_existing_controls"],
        control_radius=settings["control_radius"],
        control_twist_axis=settings["twist_axis"],
    )
    if settings["twist"]:
        spine.build_twist(settings["twist_axis"])
    if settings["stretch"]:
        spine.build_stretch()


def _build_arm(ui):
    settings = _arm_settings(ui)
    _preflight_arm(settings)
    _build_arm_rigs(settings)
    cmds.inViewMessage(statusMessage="Arm rig build complete", position="topCenter", fade=True)


def _build_leg(ui):
    settings = _leg_settings(ui)
    _preflight_leg(settings)
    _build_leg_rigs(settings)
    cmds.inViewMessage(statusMessage="Leg rig build complete", position="topCenter", fade=True)


def _build_spine(ui):
    settings = _spine_settings(ui)
    _preflight_spine(settings)
    _build_spine_rigs(settings)
    cmds.inViewMessage(statusMessage="Spine rig build complete", position="topCenter", fade=True)


def _build_all(ui):
    arm_settings = _arm_settings(ui["arm"])
    leg_settings = _leg_settings(ui["leg"])
    spine_settings = _spine_settings(ui["spine"])

    # Preflight everything before building anything, then build the body
    # core (spine) before the limbs.
    _preflight_spine(spine_settings)
    _preflight_arm(arm_settings)
    _preflight_leg(leg_settings)
    _build_spine_rigs(spine_settings)
    _build_arm_rigs(arm_settings)
    _build_leg_rigs(leg_settings)
    cmds.inViewMessage(statusMessage="Spine, arm and leg rigs build complete", position="topCenter", fade=True)


def _run_build(label, builder, ui):
    # One undo chunk per build, so a failed or unwanted build is a single
    # Ctrl+Z instead of hundreds of individual node creations.
    cmds.undoInfo(openChunk=True, chunkName="Combined Rig Builder")
    try:
        builder(ui)
    except Exception as exc:
        cmds.warning("{} failed: {}".format(label, exc))
        cmds.confirmDialog(title="Arm + Leg + Spine Rig Builder", message=str(exc), button=["OK"])
    finally:
        cmds.undoInfo(closeChunk=True)


def _update_arm_mode_ui(ui):
    mode_index = _mode_index(ui["mode"])
    fk_enabled = mode_index != 2
    ik_enabled = mode_index != 1
    switch_enabled = mode_index == 0
    for control in (ui["fk_description"], ui["fk_radius"], ui["shoulder_radius"]):
        cmds.control(control, edit=True, enable=fk_enabled)
    for control in (ui["ik_description"], ui["ik_radius"], ui["stretchy"]):
        cmds.control(control, edit=True, enable=ik_enabled)
    for control in (ui["switch_description"], ui["orientation"]):
        cmds.control(control, edit=True, enable=switch_enabled)


def _update_leg_mode_ui(ui):
    mode_index = _mode_index(ui["mode"])
    fk_enabled = mode_index != 2
    ik_enabled = mode_index != 1
    switch_enabled = mode_index == 0
    for control in (ui["fk_description"], ui["fk_radius"], ui["thigh_radius"]):
        cmds.control(control, edit=True, enable=fk_enabled)
    for control in (
        ui["ik_description"], ui["foot_width_label"],
        ui["foot_width"], ui["foot_length_label"], ui["foot_length"],
        ui["stretchy"],
    ):
        cmds.control(control, edit=True, enable=ik_enabled)
    for control in (
        ui["switch_description"], ui["orientation"],
    ):
        cmds.control(control, edit=True, enable=switch_enabled)


def _begin_collapsible_section(label):
    section = cmds.frameLayout(
        label=label,
        collapsable=True,
        collapse=False,
        marginWidth=6,
        marginHeight=4,
    )
    cmds.columnLayout(adjustableColumn=True, rowSpacing=3)
    return section


def _end_collapsible_section():
    cmds.setParent("..")
    cmds.setParent("..")


def _make_arm_column():
    ui = {}
    ui["frame"] = cmds.frameLayout(label="ARM", labelVisible=False, collapsable=False, marginWidth=8, marginHeight=0)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=5)
    cmds.button(
        label="Build Arm",
        command=lambda *_: _run_build("Arm", _build_arm, ui),
        height=32,
        backgroundColor=(0.45, 0.62, 0.80),
    )
    cmds.separator(height=2, style="in")
    ui["sides"] = _make_side_selector()
    ui["mode"] = _add_mode_selector(lambda: _update_arm_mode_ui(ui))
    ui["names_section"] = _begin_collapsible_section("Bind joint names")
    cmds.text(
        label="Bind joint names (side prefix is added from Build sides)",
        align="left",
        wordWrap=True,
        height=36,
    )
    ui["names"] = {
        key: cmds.textFieldGrp(
            label=key if key == "shoulder" else key.title(),
            text=arm.SOURCE_NAMES[key],
        )
        for key in ("shoulder", "arm", "elbow", "wrist")
    }
    _end_collapsible_section()


    ui["chain_title"] = _begin_collapsible_section("Step 1 — Joint Chains")
    ui["chain_description"] = cmds.text(
        label="Duplicate the selected IK/FK joint chains and constrain the bind joints.",
        align="left",
        wordWrap=True,
        height=40,
    )
    _end_collapsible_section()

    ui["fk_title"] = _begin_collapsible_section("Step 2 — FK Controls")
    ui["fk_description"] = cmds.text(
        label="Create aligned FK controls, zero groups and the FK hierarchy.",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["fk_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="FK circle radius", value1=8.0, precision=2
    )
    ui["shoulder_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="shoulder circle radius", value1=12.0, precision=2
    )
    _end_collapsible_section()

    ui["ik_title"] = _begin_collapsible_section("Step 3 — IK Controls")
    ui["ik_description"] = cmds.text(
        label="Create IK handle, wrist control and Pole Vector control.",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["ik_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="IK wrist circle radius", value1=12.0, precision=2
    )
    ui["stretchy"] = cmds.checkBox(
        label="Enable stretchy IK (auto-detect joint length axes)",
        value=False,
    )
    _end_collapsible_section()

    ui["switch_title"] = _begin_collapsible_section("Step 4 — IK/FK Switch")
    ui["switch_description"] = cmds.text(
        label="Available only in Both (IK/FK) mode; connect fk2ik to bind weights and control visibility.",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["orientation"] = cmds.checkBox(
        label="Drive IK wrist orientation from FK wrist control",
        value=False,
    )
    _end_collapsible_section()
    _update_arm_mode_ui(ui)
    cmds.setParent("..")
    cmds.setParent("..")
    return ui


def _make_leg_column():
    ui = {}
    ui["frame"] = cmds.frameLayout(label="LEG", labelVisible=False, collapsable=False, marginWidth=8, marginHeight=0)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=5)
    cmds.button(
        label="Build Leg",
        command=lambda *_: _run_build("Leg", _build_leg, ui),
        height=32,
        backgroundColor=(0.85, 0.60, 0.38),
    )
    cmds.separator(height=2, style="in")
    ui["sides"] = _make_side_selector()
    ui["mode"] = _add_mode_selector(lambda: _update_leg_mode_ui(ui))
    ui["names_section"] = _begin_collapsible_section("Bind joint names")
    cmds.text(
        label="Bind joint names (side prefix is added from Build sides)",
        align="left",
        wordWrap=True,
        height=36,
    )
    ui["names"] = {
        part: cmds.textFieldGrp(label=part.title(), text=leg.LEG_SOURCE_NAMES[part])
        for part in leg.LEG_PARTS
    }
    _end_collapsible_section()

    ui["chain_title"] = _begin_collapsible_section("Step 1 — Joint Chains")
    ui["chain_description"] = cmds.text(
        label="Duplicate the selected IK/FK leg chains and constrain the bind joints.",
        align="left",
        wordWrap=True,
        height=40,
    )
    _end_collapsible_section()

    ui["fk_title"] = _begin_collapsible_section("Step 2 — FK Controls")
    ui["fk_description"] = cmds.text(
        label="Create aligned FK controls, zero groups and the leg hierarchy.",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["fk_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="FK circle radius", value1=8.0, precision=2
    )
    ui["thigh_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="Thigh circle radius", value1=12.0, precision=2
    )
    _end_collapsible_section()

    ui["ik_title"] = _begin_collapsible_section("Step 3 — IK + Reverse Foot")
    ui["ik_description"] = cmds.text(
        label="RP thigh-to-ankle IK; SC ankle-to-ball and ball-to-toe IK; ground-offset oval foot control and reverse foot.",
        align="left",
        wordWrap=True,
        height=56,
    )
    ui["foot_width_row"] = cmds.rowLayout(
        numberOfColumns=2, columnWidth2=(150, 100)
    )
    ui["foot_width_label"] = cmds.text(label="Foot control width", align="left")
    ui["foot_width"] = cmds.floatField(value=24.0, precision=2, width=100)
    cmds.setParent("..")
    ui["foot_length_row"] = cmds.rowLayout(
        numberOfColumns=2, columnWidth2=(150, 100)
    )
    ui["foot_length_label"] = cmds.text(label="Foot control length", align="left")
    ui["foot_length"] = cmds.floatField(value=32.0, precision=2, width=100)
    cmds.setParent("..")
    ui["stretchy"] = cmds.checkBox(
        label="Enable stretchy leg (auto-detect joint length axes)",
        value=False,
    )
    _end_collapsible_section()

    ui["switch_title"] = _begin_collapsible_section("Step 4 — IK/FK Switch")
    ui["switch_description"] = cmds.text(
        label="Both mode: fk2ik is on the Thigh FK control (0 = FK, 1 = IK); Remap Value and Reverse drive bind weights and visibility.",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["orientation"] = cmds.checkBox(
        label="Drive IK ankle orientation from FK ankle control",
        value=False,
    )
    _end_collapsible_section()
    _update_leg_mode_ui(ui)
    cmds.setParent("..")
    cmds.setParent("..")
    return ui


def _make_spine_column():
    ui = {}
    ui["frame"] = cmds.frameLayout(label="SPINE", labelVisible=False, collapsable=False, marginWidth=8, marginHeight=0)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=5)
    cmds.button(
        label="Build Spine",
        command=lambda *_: _run_build("Spine", _build_spine, ui),
        height=32,
        backgroundColor=(0.68, 0.52, 0.80),
    )
    cmds.separator(height=2, style="in")
    cmds.text(
        label="Stretchy spline IK spine. Build with the controls in their rest pose.",
        align="left",
        wordWrap=True,
        height=36,
    )

    ui["names_section"] = _begin_collapsible_section("Bind joint names")
    ui["hip_name"] = cmds.textFieldGrp(
        label="Hip", text=spine.SOURCE_NAMES["hip"]
    )
    ui["spine_prefix"] = cmds.textFieldGrp(
        label="Spine joint prefix", text=spine.SPINE_PREFIX
    )

    ui["spine_count"] = cmds.intFieldGrp(
        numberOfFields=1, label="Spine joint count (3-6)",
        value1=spine.SPINE_JOINT_COUNT,
    )
    cmds.text(
        label="Bind joints are <prefix>1 .. <prefix>N above hip (default spine1..spine3).",
        align="left",
        wordWrap=True,
        height=36,
    )
    _end_collapsible_section()

    ui["controls_section"] = _begin_collapsible_section("Control names")
    cmds.text(
        label="Root / spine controls: scale lock + parenting new controls.",
        align="left",
        wordWrap=True,
        height=36,
    )
    ui["controls"] = {
        key: cmds.textFieldGrp(
            label={"root": "Root control", "hip": "Hip control",
                   "spine": "Spine control", "thorax": "Thorax control"}[key],
            text=spine.CONTROL_NAMES[key],
        )
        for key in ("root", "hip", "spine", "thorax")
    }
    ui["existing_controls"] = cmds.checkBox(
        label="Use pre-created hip / thorax controls",
        value=False,
    )
    ui["control_radius"] = cmds.floatFieldGrp(
        numberOfFields=1, label="Hip / thorax circle radius",
        value1=spine.DEFAULT_CONTROL_RADIUS, precision=2,
    )
    _end_collapsible_section()

    ui["chain_title"] = _begin_collapsible_section("Step 1 — IK Joint Chain")
    cmds.text(
        label="Duplicate hip..spineN into an IK chain (reoriented X-along-spine for the spline solver), like the arm/leg builders. No FK chain: hip/thorax controls already give FK-style operation.",
        align="left",
        wordWrap=True,
        height=72,
    )
    _end_collapsible_section()

    ui["spline_title"] = _begin_collapsible_section("Step 2 — Spline IK + Clusters")
    cmds.text(
        label="Create the hip/thorax controls (unless pre-created), cluster the curve ends to the controls, and constrain the bind joints.",
        align="left",
        wordWrap=True,
        height=56,
    )
    ui["num_spans"] = cmds.intFieldGrp(
        numberOfFields=1, label="Number of spans",
        value1=spine.DEFAULT_NUM_SPANS,
    )
    ui["twist_type"] = cmds.optionMenu(label="Twist type")
    for label in ("Ease In-Out", "Linear", "Ease In", "Ease Out"):
        cmds.menuItem(label=label)
    ui["cvs_per_end"] = cmds.intFieldGrp(
        numberOfFields=1, label="CVs per end cluster", value1=3
    )
    ui["top_follows"] = cmds.checkBox(
        label="Top bind joint follows thorax control directly",
        value=False,
    )
    ui["lock_scale"] = cmds.checkBox(
        label="Lock and hide scale on spine controls",
        value=True,
    )
    _end_collapsible_section()

    ui["twist_title"] = _begin_collapsible_section("Step 3 — Twist Compensation")
    cmds.text(
        label="roll = hip rotation; twist = thorax rotation - hip rotation, so the hip twist is not counted twice.",
        align="left",
        wordWrap=True,
        height=56,
    )
    ui["twist"] = cmds.checkBox(label="Include twist in build", value=True)
    ui["twist_axis"] = spine.make_twist_axis_selector()
    _end_collapsible_section()

    ui["stretch_title"] = _begin_collapsible_section("Step 4 — Stretchy Scale")
    cmds.text(
        label="Scale the IK joints by current/rest curve length (joint length axes are auto-detected).",
        align="left",
        wordWrap=True,
        height=40,
    )
    ui["stretch"] = cmds.checkBox(label="Include stretch in build", value=True)
    _end_collapsible_section()
    cmds.setParent("..")
    cmds.setParent("..")
    return ui


def _make_tab(tabs, label, make_column):
    """Add one tab; content sits in a scroll layout as a safety net."""
    scroll = cmds.scrollLayout(childResizable=True)
    cmds.columnLayout(adjustableColumn=True)
    ui = make_column()
    cmds.setParent("..")  # back to the scroll layout
    cmds.setParent("..")  # back to the tab layout
    cmds.tabLayout(tabs, edit=True, tabLabel=[(scroll, label)])
    return ui


def show_ui():
    for window_name in (
        "armIkFkWindow", "legIkFkReverseFootWindow", "spineSplineIkWindow"
    ):
        if cmds.window(window_name, exists=True):
            cmds.deleteUI(window_name)
    if cmds.window(WINDOW, exists=True):
        cmds.deleteUI(WINDOW)
    window = cmds.window(
        WINDOW,
        title="Arm + Leg + Spine Rig Builder",
        sizeable=True,
        widthHeight=(460, 820),
    )
    cmds.setParent(window)
    # Form layout: Build All stays pinned at the top, the tabs fill the
    # rest of the window at any size.
    root_form = cmds.formLayout()
    build_all_button = cmds.button(
        label="Build Arm + Leg + Spine",
        height=32,
        backgroundColor=(0.42, 0.65, 0.42),
    )
    tabs = cmds.tabLayout(innerMarginWidth=4, innerMarginHeight=4)
    arm_ui = _make_tab(tabs, "ARM", _make_arm_column)
    leg_ui = _make_tab(tabs, "LEG", _make_leg_column)
    spine_ui = _make_tab(tabs, "SPINE", _make_spine_column)
    cmds.setParent(root_form)
    cmds.button(
        build_all_button,
        edit=True,
        command=lambda *_: _run_build(
            "Arm + Leg + Spine",
            _build_all,
            {"arm": arm_ui, "leg": leg_ui, "spine": spine_ui},
        ),
    )
    cmds.formLayout(
        root_form,
        edit=True,
        attachForm=[
            (build_all_button, "top", 8),
            (build_all_button, "left", 10),
            (build_all_button, "right", 10),
            (tabs, "left", 6),
            (tabs, "right", 6),
            (tabs, "bottom", 6),
        ],
        attachControl=[(tabs, "top", 6, build_all_button)],
    )
    cmds.showWindow(window)
    # Minimum size is locked to exactly fit all content (the tallest tab),
    # so nothing is ever cut off or needs scrolling.
    cmds.window(window, edit=True, resizeToFitChildren=True)
    width = cmds.window(window, query=True, width=True)
    height = cmds.window(window, query=True, height=True)
    _set_window_minimum_size(window, max(460, width), height)
    return window


if __name__ == "__main__":
    show_ui()
