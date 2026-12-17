from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


# Les dépendances sont éditables dans le venv du chantier. Ce repli ne sert que si
# un fichier .pth local a été créé sans saut de ligne par une ancienne version de uv.
for projet in ("enclume", "calculateur"):
    source = Path.home() / "Desktop" / projet / "src"
    if importlib.util.find_spec(projet) is None and source.is_dir() and str(source) not in sys.path:
        sys.path.insert(0, str(source))
