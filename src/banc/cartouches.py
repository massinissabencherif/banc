"""Chargement et validation stricte des cartouches."""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .erreurs import ErreurBanc
from .validation import nom_cas_valide

NOM_CARTOUCHE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CLES = {
    "nom", "description", "version", "image", "reseau", "duree", "memoire", "cpus",
    "commande_noter", "metrique", "mode_verdict", "passages", "gain_minimal",
    "score_echec", "seuil_reference", "garde_fous", "poids", "figer",
    "cas_attendus", "cas",
}
_CLES_REQUISES = {
    "nom", "description", "version", "image", "duree", "memoire", "cpus",
    "commande_noter", "metrique", "mode_verdict",
}


@dataclass(frozen=True)
class Cartouche:
    nom: str
    description: str
    version: int
    image: str
    reseau: str
    duree: int
    memoire: int
    cpus: float
    commande_noter: str
    metrique_nom: str
    metrique_type: str
    sens: str
    mode_verdict: str
    passages: int
    gain_minimal: float = 0.0
    score_echec: float | None = None
    seuil_reference: float | None = None
    garde_fous: dict[str, float] = field(default_factory=dict)
    poids: dict[str, float] = field(default_factory=dict)
    figer: tuple[str, ...] = ()
    cas_attendus: str = "champion"
    cas: tuple[str, ...] = ()

    @property
    def valeur_echec(self) -> float:
        return 0.0 if self.metrique_type == "binaire" else float(self.score_echec)


def valider_nom_cartouche(nom: str) -> str:
    if not isinstance(nom, str) or not NOM_CARTOUCHE.fullmatch(nom):
        raise ErreurBanc(f"nom de cartouche invalide : {nom!r}")
    return nom


def _nombre(valeur: Any, nom: str, *, positif: bool = False, nul_admis: bool = True) -> float:
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ErreurBanc(f"{nom} doit être un nombre fini") from exc
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or not math.isfinite(nombre):
        raise ErreurBanc(f"{nom} doit être un nombre fini")
    if positif and (nombre < 0 if nul_admis else nombre <= 0):
        attendu = "positif ou nul" if nul_admis else "strictement positif"
        raise ErreurBanc(f"{nom} doit être {attendu}")
    return nombre


def _chaine(data: dict[str, Any], cle: str) -> str:
    valeur = data.get(cle)
    if not isinstance(valeur, str) or not valeur.strip():
        raise ErreurBanc(f"{cle} doit être une chaîne non vide")
    return valeur


def _dossier_fige(valeur: Any) -> str:
    if not isinstance(valeur, str) or not valeur or "\\" in valeur:
        raise ErreurBanc("figer doit contenir des chemins de dossiers relatifs sûrs")
    chemin = PurePosixPath(valeur)
    if chemin.is_absolute() or any(part in ("", ".", "..") for part in chemin.parts):
        raise ErreurBanc(f"dossier à figer invalide : {valeur!r}")
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in chemin.parts):
        raise ErreurBanc(f"dossier à figer invalide : {valeur!r}")
    return valeur


def charger_cartouche(depot_banc: Path, nom: str) -> Cartouche:
    """Charge ``cartouches/<nom>/cartouche.toml`` sans tolérer de clé inconnue."""
    nom = valider_nom_cartouche(nom)
    fichier = Path(depot_banc) / "cartouches" / nom / "cartouche.toml"
    try:
        with fichier.open("rb") as flux:
            data = tomllib.load(flux)
    except FileNotFoundError as exc:
        raise ErreurBanc(f"cartouche introuvable : {nom}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ErreurBanc(f"cartouche illisible {nom!r} : {exc}") from exc
    inconnues = set(data) - _CLES
    manquantes = _CLES_REQUISES - set(data)
    if inconnues:
        raise ErreurBanc("clés inconnues dans la cartouche : " + ", ".join(sorted(inconnues)))
    if manquantes:
        raise ErreurBanc("clés manquantes dans la cartouche : " + ", ".join(sorted(manquantes)))
    if data["nom"] != nom:
        raise ErreurBanc("le nom déclaré ne correspond pas au dossier de la cartouche")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ErreurBanc("version doit valoir 1")
    description = _chaine(data, "description")
    image = _chaine(data, "image")
    if image not in {"python", "node", "calcul"}:
        raise ErreurBanc("image doit valoir python, node ou calcul")
    reseau = data.get("reseau", "aucun")
    if reseau not in {"aucun", "paquets"}:
        raise ErreurBanc("reseau doit valoir aucun ou paquets")
    duree, memoire = data["duree"], data["memoire"]
    if type(duree) is not int or not 1 <= duree <= 3600:
        raise ErreurBanc("duree doit être un entier entre 1 et 3600 secondes")
    if type(memoire) is not int or not 1 <= memoire <= 3072:
        raise ErreurBanc("memoire doit être un entier entre 1 et 3072 Mo")
    cpus = _nombre(data["cpus"], "cpus", positif=True, nul_admis=False)
    if cpus > 2:
        raise ErreurBanc("cpus ne peut pas dépasser 2")
    commande = _chaine(data, "commande_noter")
    metrique = data["metrique"]
    if not isinstance(metrique, dict) or set(metrique) != {"nom", "type", "sens"}:
        raise ErreurBanc("metrique doit contenir exactement nom, type et sens")
    metrique_nom = metrique.get("nom")
    if not isinstance(metrique_nom, str) or not metrique_nom.strip():
        raise ErreurBanc("metrique.nom doit être une chaîne non vide")
    metrique_type, sens = metrique.get("type"), metrique.get("sens")
    if metrique_type not in {"binaire", "continu"}:
        raise ErreurBanc("metrique.type doit valoir binaire ou continu")
    if sens not in {"max", "min"}:
        raise ErreurBanc("metrique.sens doit valoir max ou min")
    mode = data["mode_verdict"]
    if mode not in {"non-regression", "statistique"}:
        raise ErreurBanc("mode_verdict doit valoir non-regression ou statistique")
    if mode == "non-regression" and (metrique_type != "binaire" or sens != "max"):
        raise ErreurBanc("non-regression exige une métrique binaire avec sens = 'max'")
    if metrique_type == "binaire" and sens == "min":
        raise ErreurBanc("une métrique binaire ne peut pas avoir sens = 'min'")
    passages = data.get("passages", 2 if mode == "non-regression" else 5)
    if type(passages) is not int or passages < 1:
        raise ErreurBanc("passages doit être un entier strictement positif")
    if mode == "non-regression" and passages < 2:
        raise ErreurBanc("non-regression exige au moins 2 passages")
    gain = _nombre(data.get("gain_minimal", 0), "gain_minimal", positif=True)
    score_echec = data.get("score_echec")
    if metrique_type == "continu" and score_echec is None:
        raise ErreurBanc("score_echec est obligatoire pour une métrique continue")
    if score_echec is not None:
        score_echec = _nombre(score_echec, "score_echec")
    seuil = data.get("seuil_reference")
    if seuil is not None:
        seuil = _nombre(seuil, "seuil_reference")
    if metrique_type == "continu" and sens == "min" and seuil is not None and score_echec <= seuil:
        raise ErreurBanc("score_echec doit être supérieur à seuil_reference pour une métrique à minimiser")
    garde_fous = data.get("garde_fous", {})
    if not isinstance(garde_fous, dict):
        raise ErreurBanc("garde_fous doit être une table")
    if mode == "non-regression" and garde_fous:
        raise ErreurBanc("garde_fous est interdit en mode non-regression")
    gardes: dict[str, float] = {}
    for cle, valeur in garde_fous.items():
        if not isinstance(cle, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}_(min|max)", cle):
            raise ErreurBanc(f"garde-fou invalide : {cle!r}")
        gardes[cle] = _nombre(valeur, f"garde_fous.{cle}")
    poids = data.get("poids", {})
    if not isinstance(poids, dict):
        raise ErreurBanc("poids doit être une table")
    poids_valides: dict[str, float] = {}
    for cle, valeur in poids.items():
        if not nom_cas_valide(cle):
            raise ErreurBanc(f"clé de poids invalide : {cle!r}")
        poids_valides[cle] = _nombre(valeur, f"poids.{cle}", positif=True, nul_admis=False)
    figer = data.get("figer", [])
    if not isinstance(figer, list) or not all(isinstance(item, str) for item in figer):
        raise ErreurBanc("figer doit être une liste de dossiers")
    dossiers = tuple(_dossier_fige(item) for item in figer)
    if len(set(dossiers)) != len(dossiers):
        raise ErreurBanc("figer contient un dossier en double")
    cas_attendus = data.get("cas_attendus", "champion")
    if cas_attendus not in {"declares", "champion"}:
        raise ErreurBanc("cas_attendus doit valoir declares ou champion")
    cas_data = data.get("cas", [])
    if not isinstance(cas_data, list) or not all(nom_cas_valide(item) for item in cas_data):
        raise ErreurBanc("cas doit être une liste de noms de cas valides")
    if len(set(cas_data)) != len(cas_data):
        raise ErreurBanc("cas contient un nom en double")
    if cas_attendus == "declares" and not cas_data:
        raise ErreurBanc("cas_attendus = 'declares' exige une liste cas non vide")
    if cas_attendus == "champion" and cas_data:
        raise ErreurBanc("cas n'est permis qu'avec cas_attendus = 'declares'")
    return Cartouche(
        nom=nom,
        description=description,
        version=1,
        image=image,
        reseau=reseau,
        duree=duree,
        memoire=memoire,
        cpus=cpus,
        commande_noter=commande,
        metrique_nom=metrique_nom,
        metrique_type=metrique_type,
        sens=sens,
        mode_verdict=mode,
        passages=passages,
        gain_minimal=gain,
        score_echec=score_echec,
        seuil_reference=seuil,
        garde_fous=gardes,
        poids=poids_valides,
        figer=dossiers,
        cas_attendus=cas_attendus,
        cas=tuple(cas_data),
    )
