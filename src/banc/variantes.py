"""Analyse sûre des variantes ``chemin[@ref]``."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .erreurs import ErreurBanc

_REF = re.compile(r"^[A-Za-z0-9_./~^-]{1,100}$")


@dataclass(frozen=True)
class Variante:
    depot: Path
    ref: str = "HEAD"

    def __post_init__(self) -> None:
        valider_ref(self.ref)

    def __str__(self) -> str:
        return f"{self.depot}@{self.ref}"


def valider_ref(ref: str) -> str:
    if (not isinstance(ref, str) or not _REF.fullmatch(ref) or ref.startswith("-")
            or ".." in ref or any(car.isspace() for car in ref)):
        raise ErreurBanc(f"référence git invalide : {ref!r}")
    return ref


def analyser_variante(texte: str, *, base: Path | None = None) -> Variante:
    if not isinstance(texte, str) or not texte:
        raise ErreurBanc("variante vide")
    chemin_texte, separateur, ref = texte.rpartition("@")
    if not separateur:
        chemin_texte, ref = texte, "HEAD"
    elif not chemin_texte or not ref:
        raise ErreurBanc(f"variante invalide : {texte!r}")
    valider_ref(ref)
    chemin = Path(chemin_texte).expanduser()
    if not chemin.is_absolute():
        chemin = (base or Path.cwd()) / chemin
    resultat = subprocess.run(
        ["git", "-C", str(chemin), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=False,
    )
    if resultat.returncode != 0:
        raise ErreurBanc(f"{chemin} n'est pas un dépôt git existant")
    variante = Variante(Path(resultat.stdout.strip()).resolve(), ref)
    if empreinte(variante) is None:
        raise ErreurBanc(f"référence git introuvable : {ref!r} dans {variante.depot}")
    return variante


def empreinte(variante: Variante) -> str | None:
    resultat = subprocess.run(
        ["git", "-C", str(variante.depot), "rev-parse", "--verify", f"{variante.ref}^{{commit}}", "--"],
        capture_output=True, text=True, check=False,
    )
    return resultat.stdout.splitlines()[0] if resultat.returncode == 0 and resultat.stdout else None
