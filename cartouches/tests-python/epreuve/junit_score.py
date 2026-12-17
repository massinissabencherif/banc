#!/usr/bin/env python3
"""Convertit un rapport JUnit pytest en score strict du Banc."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def scores_junit(fichier: Path) -> dict[str, int]:
    racine = ET.parse(fichier).getroot()
    scores: dict[str, int] = {}
    for cas in racine.iter("testcase"):
        cle = f"{cas.get('classname', '')}::{cas.get('name', '')}"
        reussi = int(not any(cas.find(etat) is not None for etat in ("failure", "error", "skipped")))
        scores[cle] = min(scores.get(cle, 1), reussi)
    return scores


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: junit_score.py RAPPORT.xml", file=sys.stderr)
        return 2
    try:
        scores = scores_junit(Path(arguments[0]))
    except (OSError, ET.ParseError) as exc:
        print(f"rapport JUnit invalide : {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"cas": scores}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
