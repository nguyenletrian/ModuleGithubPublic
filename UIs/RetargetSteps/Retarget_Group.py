"""Group metadata; each group may own its own animation source."""
LABEL = "Group"


def DefaultSetting():
    return {"text": "", "old_animations_path": "", "old_animations_mode": "File",
            "old_animations_namespace": "", "old_animations_load_mode": "Import",
            "old_animations_excluded": []}


def Fields():
    return [("", "text", "note")]
