"""Group metadata and stage note; execution is owned by Retarget."""

LABEL = "Group"


def DefaultSetting():
    return {"text": ""}


def Fields():
    return [("", "text", "note")]
