# Combined Rig Control Builder

Automated character rigging tools for Autodesk Maya, written in Python.

From a clean bind skeleton, the builders generate production-style control rigs for the **arm**, **leg**, and **spine** — IK/FK switching, stretchy limbs and spine, reverse foot, and twist compensation — through a step-by-step UI, or all at once with **Build All**.

<!-- Screenshot: Combined builder window (ARM / LEG / SPINE tabs) -->
<!-- Screenshot: finished control rig on character in viewport -->

## Tools

| Builder | Builds |
| --- | --- |
| **Arm Rig Control Builder** | IK/FK arm with `fk2ik` switch, stretchy IK with volume compensation, pole vector control |
| **Leg Rig Control Builder** | IK/FK leg with reverse foot (`heelPeel`, `toeTap`, `toeTip`, `toeTwist`), stretchy IK with volume compensation |
| **Spine Rig Control Builder** | Spline IK spine (3–6 joints) with hip/thorax controls, twist compensation, curve-length stretch with volume compensation |
| **Combined Rig Control Builder** | All three in one window — ARM / LEG / SPINE tabs under a single **Build All** button |

Each system also runs as a standalone window with the same step structure:
duplicate IK chain → build controls → twist / stretch setup.

## Highlights

- **One-click full build** — Build All preflights spine, arm, and leg, then builds spine → arm → leg in a single undo chunk.
- **Clean chains** — only the named joints are duplicated; twist joints stay in the bind skeleton.
- **Axis-aware stretch** — IK and bind length axes are detected separately, so volume compensation connects to the right perpendicular axes on bipeds and quadrupeds alike.
- **Consistent controls** — color-coded by system (arm blue, leg orange, spine purple), with sensible defaults baked in instead of extra settings.

## Usage

1. Keep all builder scripts in the same folder.
2. In Maya's Script Editor (Python), run the combined builder:

```python
exec(open(r"<path-to-scripts>/Combined Rig Control Builder.py").read())
```

3. Check the joint names on each tab against your bind skeleton, then press **Build All** — or step through one system at a time.

## Status

Actively developed as a Tech Art portfolio project. Built and tested in Maya on a quadruped character; a walkthrough video is in preparation.

<!-- TODO before publishing: add tab + viewport screenshots, walkthrough video link, Maya version tested -->
