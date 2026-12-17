"""Orchestration des passages, verdicts et traces du Banc."""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import secrets
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from calculateur import Verdict, verdict_non_regression, verdict_statistique
from enclume.client import Source, lancer

from .cartouches import Cartouche, charger_cartouche, valider_nom_cartouche
from .erreurs import AbandonInfrastructure, ErreurBanc
from .scores import Score, lire_score
from .variantes import Variante, analyser_variante, empreinte

Lanceur = Callable[..., Any]


@dataclass(frozen=True)
class Experience:
    ident: str
    dossier: Path
    verdict: Verdict


@dataclass(frozen=True)
class _Passage:
    concurrent: str
    numero: int
    score: Score | None
    echec: str | None
    tentatives: int
    code: int | None
    mission: str | None


def dossier_labo() -> Path:
    valeur = os.environ.get("LABO_IA_DIR")
    return Path(valeur).expanduser() if valeur else Path.home() / ".labo-ia"


def _maintenant() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _jsonable(valeur: Any) -> Any:
    if dataclasses.is_dataclass(valeur):
        return {cle: _jsonable(item) for cle, item in dataclasses.asdict(valeur).items()}
    if isinstance(valeur, dict):
        return {str(cle): _jsonable(item) for cle, item in valeur.items()}
    if isinstance(valeur, (list, tuple)):
        return [_jsonable(item) for item in valeur]
    if isinstance(valeur, Path):
        return str(valeur)
    if isinstance(valeur, (str, int, float, bool)) or valeur is None:
        return valeur
    if hasattr(valeur, "item"):
        return valeur.item()
    return str(valeur)


def _ecrire_json(fichier: Path, valeur: Any) -> None:
    fichier.write_text(
        json.dumps(_jsonable(valeur), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _journaliser(labo: Path, ident: str, resume: str, detail: str) -> None:
    """Écrit au format du journal du labo, sans dépendre de la Vigie."""
    try:
        dossier = labo / "journal"
        dossier.mkdir(parents=True, exist_ok=True)
        ligne = {
            "v": 1,
            "ts": _maintenant(),
            "agent": "banc",
            "session": f"banc-{ident}",
            "projet": None,
            "type": "delegation",
            "resume": resume,
            "detail": detail,
            "statut": None,
        }
        with (dossier / f"{datetime.now().date().isoformat()}.jsonl").open("a", encoding="utf-8") as flux:
            fcntl.flock(flux, fcntl.LOCK_EX)
            flux.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _sources(
    depot_banc: Path,
    cartouche: Cartouche,
    variante: Variante | None,
    tests_de: Variante | None,
    *,
    reference: bool = False,
) -> list[Source]:
    sources = [Source(Path(depot_banc), "HEAD", "epreuve", f"cartouches/{cartouche.nom}/epreuve")]
    if reference:
        sources.append(
            Source(Path(depot_banc), "HEAD", "variante", f"cartouches/{cartouche.nom}/reference")
        )
    elif variante is not None:
        sources.append(Source(variante.depot, variante.ref, "variante"))
        if cartouche.figer:
            if tests_de is None:
                raise ErreurBanc("--tests-de est requis pour figer les dossiers de cette cartouche")
            for dossier in cartouche.figer:
                sources.append(Source(tests_de.depot, tests_de.ref, f"figes/{dossier}", dossier))
    return sources


def _executer_passage(
    sources: list[Source],
    cartouche: Cartouche,
    titre: str,
    concurrent: str,
    numero: int,
    lancer_mission: Lanceur,
) -> _Passage:
    derniere_erreur = "échec d'infrastructure sans détail"
    for tentative in range(1, 4):
        resultat = lancer_mission(
            sources,
            cartouche.commande_noter,
            cartouche.image,
            cartouche.reseau,
            cartouche.duree,
            cartouche.memoire,
            cartouche.cpus,
            titre,
        )
        if getattr(resultat, "infrastructure_en_echec", getattr(resultat, "erreur", None) is not None):
            derniere_erreur = getattr(resultat, "erreur", None) or derniere_erreur
            continue
        code = getattr(resultat, "code", None)
        mission = getattr(resultat, "ident", None)
        if code != 0:
            return _Passage(concurrent, numero, None, f"notation terminée avec le code {code}", tentative, code, mission)
        dossier = getattr(resultat, "dossier", None)
        if dossier is None:
            return _Passage(concurrent, numero, None, "score.json absent", tentative, code, mission)
        try:
            score = lire_score(Path(dossier) / "sortie" / "score.json", cartouche.metrique_type)
        except ErreurBanc as exc:
            return _Passage(concurrent, numero, None, str(exc), tentative, code, mission)
        return _Passage(concurrent, numero, score, None, tentative, code, mission)
    raise AbandonInfrastructure(
        f"infrastructure indisponible après 3 tentatives pour {concurrent}, passage {numero} : {derniere_erreur}"
    )


def _ligne_passage(passage: _Passage) -> dict[str, Any]:
    return {
        "ts": _maintenant(),
        "concurrent": passage.concurrent,
        "passage": passage.numero,
        "tentatives": passage.tentatives,
        "mission": passage.mission,
        "code": passage.code,
        "echec_concurrent": passage.echec,
        "cas": passage.score.cas if passage.score else {},
        "details": passage.score.details if passage.score else {},
    }


def _matrice(passages: list[_Passage], concurrent: str, cas: list[str], echec: float) -> dict[str, list[float]]:
    selection = [passage for passage in passages if passage.concurrent == concurrent]
    return {
        nom: [passage.score.cas.get(nom, echec) if passage.score else echec for passage in selection]
        for nom in cas
    }


def _garde_fous_ok(cartouche: Cartouche, passages: list[_Passage]) -> bool:
    if not cartouche.garde_fous:
        return True
    details = [passage.score.details for passage in passages if passage.concurrent == "challenger" and passage.score]
    for garde, seuil in cartouche.garde_fous.items():
        nom, operation = garde.rsplit("_", 1)
        valeurs = [detail[nom] for detail in details if nom in detail]
        if not valeurs:
            return False
        moyenne = sum(valeurs) / len(valeurs)
        if operation == "min" and moyenne < seuil:
            return False
        if operation == "max" and moyenne > seuil:
            return False
    return True


def _rapport_md(
    cartouche: Cartouche,
    champion: Variante,
    challenger: Variante,
    passages: int,
    verdict: Verdict,
) -> str:
    details = verdict.details
    gagnes = details.get("cas_gagnes", [])
    perdus = details.get("cas_perdus", [])
    explications = "\n".join(f"- {texte}" for texte in verdict.explications)
    return (
        f"# Rapport de l'expérience — {cartouche.nom}\n\n"
        f"- Cartouche : `{cartouche.nom}` — {cartouche.description}\n"
        f"- Champion : `{champion}`\n"
        f"- Challenger : `{challenger}`\n"
        f"- Passages par concurrent : {passages}\n"
        f"- Cas gagnés : {', '.join(gagnes) if gagnes else 'aucun'}\n"
        f"- Cas perdus : {', '.join(perdus) if perdus else 'aucun'}\n\n"
        f"## Décision : {verdict.decision}\n\n{explications}\n"
    )


def _variante(valeur: str | Variante) -> Variante:
    return valeur if isinstance(valeur, Variante) else analyser_variante(valeur)


def _champion_enregistre(cartouche: str, labo: Path) -> Variante:
    fichier = labo / "banc" / "champions" / f"{cartouche}.toml"
    try:
        with fichier.open("rb") as flux:
            data = tomllib.load(flux)
        valeur = data["variante"]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as exc:
        raise ErreurBanc(
            f"aucun champion enregistré pour {cartouche!r} ; utilisez --champion ou 'banc champion'"
        ) from exc
    if not isinstance(valeur, str):
        raise ErreurBanc(f"champion enregistré invalide pour {cartouche!r}")
    return analyser_variante(valeur)


def comparer(
    depot_banc: Path,
    nom_cartouche: str,
    challenger: str | Variante,
    *,
    champion: str | Variante | None = None,
    passages: int | None = None,
    tests_de: str | Variante | None = None,
    labo: Path | None = None,
    lancer_mission: Lanceur | None = None,
) -> Experience:
    """Exécute N paires entrelacées et demande le verdict au Calculateur."""
    depot_banc = Path(depot_banc).resolve()
    labo = Path(labo) if labo is not None else dossier_labo()
    lancer_mission = lancer if lancer_mission is None else lancer_mission
    cartouche = charger_cartouche(depot_banc, nom_cartouche)
    challenger_v = _variante(challenger)
    champion_v = _variante(champion) if champion is not None else _champion_enregistre(cartouche.nom, labo)
    nombre = cartouche.passages if passages is None else passages
    if type(nombre) is not int or nombre < 1:
        raise ErreurBanc("le nombre de passages doit être un entier strictement positif")
    if cartouche.mode_verdict == "non-regression" and nombre < 2:
        raise ErreurBanc("non-regression exige au moins 2 passages")
    tests_v = _variante(tests_de) if tests_de is not None else (challenger_v if cartouche.figer else None)
    graine = secrets.randbits(63) if cartouche.mode_verdict == "statistique" else None
    ident = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + secrets.token_hex(3)
    dossier = labo / "banc" / "experiences" / ident
    dossier.mkdir(parents=True, exist_ok=False)
    titre = f"{cartouche.nom} : {champion_v.depot.name} contre {challenger_v.depot.name}"
    meta = {
        "id": ident,
        "cree_le": _maintenant(),
        "statut": "en_cours",
        "cartouche": cartouche.nom,
        "champion": str(champion_v),
        "challenger": str(challenger_v),
        "tests_de": str(tests_v) if tests_v else None,
        "passages": nombre,
        "graine": graine,
        "empreintes": {
            "champion": empreinte(champion_v),
            "challenger": empreinte(challenger_v),
            "tests": empreinte(tests_v) if tests_v else None,
            "epreuve": empreinte(Variante(depot_banc, "HEAD")),
        },
    }
    _ecrire_json(dossier / "experience.json", meta)
    _journaliser(labo, ident, f"Claude → Banc : {titre}", f"expérience {ident}")
    executes: list[_Passage] = []
    try:
        with (dossier / "passages.jsonl").open("a", encoding="utf-8") as journal:
            for numero in range(1, nombre + 1):
                for concurrent, variante in (("champion", champion_v), ("challenger", challenger_v)):
                    passage = _executer_passage(
                        _sources(depot_banc, cartouche, variante, tests_v),
                        cartouche,
                        f"{titre} — {concurrent} {numero}/{nombre}",
                        concurrent,
                        numero,
                        lancer_mission,
                    )
                    executes.append(passage)
                    journal.write(json.dumps(_ligne_passage(passage), ensure_ascii=False) + "\n")
                    journal.flush()
                    os.fsync(journal.fileno())
    except AbandonInfrastructure:
        meta["statut"] = "abandon_infrastructure"
        meta["termine_le"] = _maintenant()
        _ecrire_json(dossier / "experience.json", meta)
        _journaliser(labo, ident, f"Fin : {titre} (abandon)", f"expérience {ident}")
        raise
    cas = sorted({nom for passage in executes if passage.score for nom in passage.score.cas})
    if not cas:
        meta["statut"] = "sans_cas"
        meta["termine_le"] = _maintenant()
        _ecrire_json(dossier / "experience.json", meta)
        _journaliser(labo, ident, f"Fin : {titre} (abandon)", f"expérience {ident}")
        raise ErreurBanc("aucun cas valide observé : impossible de rendre un verdict")
    scores_champion = _matrice(executes, "champion", cas, cartouche.valeur_echec)
    scores_challenger = _matrice(executes, "challenger", cas, cartouche.valeur_echec)
    if cartouche.mode_verdict == "non-regression":
        verdict = verdict_non_regression(scores_champion, scores_challenger)
    else:
        poids = [cartouche.poids.get(nom, 1.0) for nom in cas] if cartouche.poids else None
        verdict = verdict_statistique(
            scores_champion,
            scores_challenger,
            cartouche.sens,
            poids,
            cartouche.gain_minimal,
            _garde_fous_ok(cartouche, executes),
            graine=int(graine),
        )
    meta["statut"] = "terminee"
    meta["termine_le"] = _maintenant()
    meta["cas"] = cas
    _ecrire_json(dossier / "experience.json", meta)
    _ecrire_json(dossier / "verdict.json", verdict)
    (dossier / "rapport.md").write_text(
        _rapport_md(cartouche, champion_v, challenger_v, nombre, verdict), encoding="utf-8"
    )
    _journaliser(labo, ident, f"Fin : {titre} ({verdict.decision})", f"expérience {ident}")
    return Experience(ident, dossier, verdict)


def verifier(
    depot_banc: Path,
    nom_cartouche: str,
    *,
    lancer_mission: Lanceur | None = None,
) -> bool:
    """Vérifie l'oracle puis s'assure que l'épreuve seule ne le reproduit pas."""
    depot_banc = Path(depot_banc).resolve()
    cartouche = charger_cartouche(depot_banc, nom_cartouche)
    lancer_mission = lancer if lancer_mission is None else lancer_mission
    reference = _executer_passage(
        _sources(depot_banc, cartouche, None, None, reference=True), cartouche,
        f"Vérification {cartouche.nom} — référence", "reference", 1, lancer_mission,
    )
    if reference.score is None or not reference.score.cas:
        raise ErreurBanc(f"la référence de {cartouche.nom!r} a échoué : {reference.echec}")
    if cartouche.metrique_type == "binaire":
        reference_ok = all(score == 1 for score in reference.score.cas.values())
    else:
        if cartouche.seuil_reference is None:
            raise ErreurBanc("seuil_reference est obligatoire pour vérifier une métrique continue")
        reference_ok = all(
            score >= cartouche.seuil_reference if cartouche.sens == "max" else score <= cartouche.seuil_reference
            for score in reference.score.cas.values()
        )
    if not reference_ok:
        raise ErreurBanc("la référence n'atteint pas le score maximal ou le seuil_reference")
    vide = _executer_passage(
        _sources(depot_banc, cartouche, None, None), cartouche,
        f"Vérification {cartouche.nom} — sans variante", "sans-variante", 1, lancer_mission,
    )
    if vide.score is None:
        return True
    echec = cartouche.valeur_echec
    moins_bien = any(
        (vide.score.cas.get(nom, echec) < score if cartouche.sens == "max"
         else vide.score.cas.get(nom, echec) > score)
        for nom, score in reference.score.cas.items()
    )
    if not moins_bien:
        raise ErreurBanc("un passage sans variante obtient un score aussi bon que la référence")
    return True


def _chaine_toml(valeur: str) -> str:
    return json.dumps(valeur, ensure_ascii=False)


def definir_champion(
    nom_cartouche: str,
    variante: str | Variante,
    *,
    depot_banc: Path,
    labo: Path | None = None,
    experience: str = "",
) -> Path:
    labo = Path(labo) if labo is not None else dossier_labo()
    cartouche = charger_cartouche(Path(depot_banc), valider_nom_cartouche(nom_cartouche))
    variante_v = _variante(variante)
    dossier = labo / "banc" / "champions"
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / f"{cartouche.nom}.toml"
    fichier.write_text(
        f"variante = {_chaine_toml(str(variante_v))}\n"
        f"defini_le = {_chaine_toml(_maintenant())}\n"
        f"experience = {_chaine_toml(experience)}\n",
        encoding="utf-8",
    )
    return fichier


def _dossier_experience(ident: str, labo: Path) -> Path:
    if not ident or Path(ident).name != ident or ident in {".", ".."}:
        raise ErreurBanc(f"identifiant d'expérience invalide : {ident!r}")
    dossier = labo / "banc" / "experiences" / ident
    if not dossier.is_dir():
        raise ErreurBanc(f"expérience introuvable : {ident}")
    return dossier


def promouvoir(ident: str, *, depot_banc: Path, labo: Path | None = None) -> Path:
    labo = Path(labo) if labo is not None else dossier_labo()
    dossier = _dossier_experience(ident, labo)
    try:
        verdict = json.loads((dossier / "verdict.json").read_text(encoding="utf-8"))
        experience = json.loads((dossier / "experience.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ErreurBanc(f"traces invalides pour l'expérience {ident}") from exc
    if verdict.get("decision") != "promouvoir":
        raise ErreurBanc("promotion refusée : le verdict de l'expérience n'est pas 'promouvoir'")
    return definir_champion(
        experience["cartouche"], experience["challenger"], depot_banc=depot_banc,
        labo=labo, experience=ident,
    )


def lister_experiences(*, labo: Path | None = None) -> list[dict[str, Any]]:
    labo = Path(labo) if labo is not None else dossier_labo()
    racine = labo / "banc" / "experiences"
    resultat: list[dict[str, Any]] = []
    if not racine.is_dir():
        return resultat
    for dossier in sorted(racine.iterdir(), reverse=True):
        try:
            meta = json.loads((dossier / "experience.json").read_text(encoding="utf-8"))
            verdict_fichier = dossier / "verdict.json"
            meta["decision"] = (
                json.loads(verdict_fichier.read_text(encoding="utf-8")).get("decision")
                if verdict_fichier.is_file() else None
            )
            resultat.append(meta)
        except (OSError, json.JSONDecodeError):
            continue
    return resultat


def rapport(ident: str, *, labo: Path | None = None) -> str:
    labo = Path(labo) if labo is not None else dossier_labo()
    fichier = _dossier_experience(ident, labo) / "rapport.md"
    try:
        return fichier.read_text(encoding="utf-8")
    except OSError as exc:
        raise ErreurBanc(f"rapport absent pour l'expérience {ident}") from exc
