"""Lecture bornée et stricte de ``score.json``."""

from __future__ import annotations

import json
import math
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .erreurs import ErreurBanc
from .validation import nom_cas_valide

TAILLE_SCORE_MAX = 5 * 1024 * 1024
@dataclass(frozen=True)
class Score:
    cas: dict[str, float]
    details: dict[str, float] = field(default_factory=dict)


def _constante_interdite(valeur: str) -> None:
    raise ValueError(f"constante JSON interdite : {valeur}")


def _nombre(valeur: Any, contexte: str) -> float:
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ErreurBanc(f"{contexte} doit être un nombre fini (les booléens sont refusés)") from exc
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or not math.isfinite(nombre):
        raise ErreurBanc(f"{contexte} doit être un nombre fini (les booléens sont refusés)")
    return nombre


def lire_score(fichier: Path, type_metrique: str | None = None) -> Score:
    """Lit un score sans jamais charger plus de 5 Mio en mémoire."""
    try:
        informations = fichier.lstat()
    except OSError as exc:
        raise ErreurBanc("score.json absent ou inaccessible") from exc
    if not stat.S_ISREG(informations.st_mode) or fichier.is_symlink():
        raise ErreurBanc("score.json doit être un fichier ordinaire, pas un lien")
    taille = informations.st_size
    if taille > TAILLE_SCORE_MAX:
        raise ErreurBanc("score.json dépasse la limite de 5 Mo")
    try:
        with fichier.open("rb") as flux:
            brut = flux.read(TAILLE_SCORE_MAX + 1)
        if len(brut) > TAILLE_SCORE_MAX:
            raise ErreurBanc("score.json dépasse la limite de 5 Mo")
        data = json.loads(brut, parse_constant=_constante_interdite)
    except ErreurBanc:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ErreurBanc(f"score.json invalide : {exc}") from exc
    if not isinstance(data, dict) or not {"cas"} <= set(data) <= {"cas", "details"}:
        raise ErreurBanc("score.json doit contenir exactement cas et, facultativement, details")
    if not isinstance(data["cas"], dict):
        raise ErreurBanc("score.json.cas doit être un objet")
    cas: dict[str, float] = {}
    for cle, valeur in data["cas"].items():
        if not nom_cas_valide(cle):
            raise ErreurBanc(f"clé de cas invalide : {cle!r}")
        nombre = _nombre(valeur, f"score du cas {cle!r}")
        if type_metrique == "binaire" and nombre not in (0.0, 1.0):
            raise ErreurBanc(f"le score binaire du cas {cle!r} doit valoir 0 ou 1")
        cas[cle] = nombre
    details_data = data.get("details", {})
    if not isinstance(details_data, dict):
        raise ErreurBanc("score.json.details doit être un objet")
    details: dict[str, float] = {}
    for cle, valeur in details_data.items():
        if not isinstance(cle, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", cle):
            raise ErreurBanc(f"clé de détail invalide : {cle!r}")
        details[cle] = _nombre(valeur, f"détail {cle!r}")
    return Score(cas, details)
