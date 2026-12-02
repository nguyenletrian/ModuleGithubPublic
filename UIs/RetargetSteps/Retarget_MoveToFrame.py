"""Move current time to a frame, expanding Maya's playback range as needed."""
import math

import maya.cmds as cmds

LABEL = "Move To Frame"


def DefaultSetting():
    return {"frame": 0.0}


def Fields():
    return [("Frame", "frame", "float")]


def _expand_timeline(frame):
    """Expand playback and animation ranges only; never shrink existing bounds."""
    current = {
        "minTime": cmds.playbackOptions(query=True, minTime=True),
        "maxTime": cmds.playbackOptions(query=True, maxTime=True),
        "animationStartTime": cmds.playbackOptions(query=True, animationStartTime=True),
        "animationEndTime": cmds.playbackOptions(query=True, animationEndTime=True),
    }
    expanded = {
        "minTime": min(current["minTime"], frame),
        "maxTime": max(current["maxTime"], frame),
        "animationStartTime": min(current["animationStartTime"], current["minTime"], frame),
        "animationEndTime": max(current["animationEndTime"], current["maxTime"], frame),
    }
    changes = {key: value for key, value in expanded.items() if value != current[key]}
    # Expand the enclosing animation range before the visible playback range.
    for key in ("animationStartTime", "animationEndTime", "minTime", "maxTime"):
        if key in changes:
            cmds.playbackOptions(**{key: changes[key]})
    return expanded



def Run(settings, context):
    frame = float(settings.get("frame", 0.0))
    if not math.isfinite(frame):
        raise ValueError("Move To Frame: frame must be finite.")
    timeline = _expand_timeline(frame)
    cmds.currentTime(frame, edit=True, update=True)
    return {"frame": cmds.currentTime(query=True), "timeline": timeline}
