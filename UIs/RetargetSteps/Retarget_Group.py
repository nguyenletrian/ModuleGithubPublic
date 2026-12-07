"""Group metadata for clip selection and looping; no animation import."""
LABEL = "Group"


def DefaultSetting():
    return {"text": "", "old_animations_path": "", "old_animations_mode": "File",
            "old_animations_namespace": "",
            "old_animations_excluded": []}


def Fields():
    return [("", "text", "note")]
