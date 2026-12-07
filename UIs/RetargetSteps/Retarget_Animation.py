"""Legacy Load Animation entry; use the Import Animation implementation."""
from pathlib import Path
from runpy import run_path

_module = run_path(str(Path(__file__).with_name("Retarget_Import.py")))
LABEL = _module["LABEL"]
DefaultSetting = _module["DefaultSetting"]
Fields = _module["Fields"]
NormalizeSettings = _module["NormalizeSettings"]
Run = _module["Run"]
