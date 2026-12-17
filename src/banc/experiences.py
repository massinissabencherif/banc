"""Orchestration des passages, verdicts et traces du Banc."""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import secrets
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from calculateur import Verdict, verdict_non_regression, verdict_statistique
from enclume.client import Source, lancer
from enclume.protocole import DemandeInvalide

from .cartouches import Cartouche, charger_cartouche, valider_nom_cartouche
from .erreurs import AbandonInfrastructure, ErreurBanc
from .scores import Score, lire_score
from .variantes import Variante, analyser_variante, empreinte, valider_ref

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
    cas_inattendus: tuple[str, ...] = ()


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


def _ecrire_texte_atomique(fichier: Path, contenu: str) -> None:
    temporaire = fichier.with_name(f".{fichier.name}.{secrets.token_hex(4)}.tmp")
    try:
        temporaire.write_text(contenu, encoding="utf-8")
        temporaire.replace(fichier)
    finally:
        try:
            temporaire.unlink()
        except FileNotFoundError:
            pass


def _ecrire_json(fichier: Path, valeur: Any) -> None:
    _ecrire_texte_atomique(
        fichier,
        json.dumps(_jsonable(valeur), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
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
    depot_banc: Variante,
    cartouche: Cartouche,
    variante: Variante | None,
    tests_de: Variante | None,
    *,
    reference: bool = False,
) -> list[Source]:
    sources = [
        Source(depot_banc.depot, depot_banc.ref, "epreuve", f"cartouches/{cartouche.nom}/epreuve")
    ]
    if reference:
        sources.append(
            Source(
                depot_banc.depot,
                depot_banc.ref,
                "variante",
                f"cartouches/{cartouche.nom}/reference",
            )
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
    delai_reprise: float = 5.0,
) -> _Passage:
    derniere_erreur = "échec d'infrastructure sans détail"
    for tentative in range(1, 4):
        try:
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
        except DemandeInvalide as exc:
            raise ErreurBanc(f"demande refusée par l'Enclume : {exc}") from exc
        if getattr(resultat, "infrastructure_en_echec", getattr(resultat, "erreur", None) is not None):
            derniere_erreur = getattr(resultat, "erreur", None) or derniere_erreur
            if tentative < 3:
                time.sleep(delai_reprise)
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
        "cas_inattendus": list(passage.cas_inattendus),
    }


def _matrice(passages: list[_Passage], concurrent: str, cas: list[str], echec: float) -> dict[str, list[float]]:
    selection = [passage for passage in passages if passage.concurrent == concurrent]
    return {
        nom: [passage.score.cas.get(nom, echec) if passage.score else echec for passage in selection]
        for nom in cas
    }


def _garde_fous_ok(
    cartouche: Cartouche,
    passages: list[_Passage],
    concurrent: str = "challenger",
) -> bool:
    if not cartouche.garde_fous:
        return True
    selection = [passage for passage in passages if passage.concurrent == concurrent]
    if not selection or any(passage.score is None for passage in selection):
        return False
    for garde, seuil in cartouche.garde_fous.items():
        nom, operation = garde.rsplit("_", 1)
        if any(nom not in passage.score.details for passage in selection if passage.score):
            return False
        valeurs = [passage.score.details[nom] for passage in selection if passage.score]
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
    *,
    graine: int | None,
    empreintes: dict[str, str | None],
    executes: list[_Passage],
    tests_du_challenger: bool,
) -> str:
    details = verdict.details
    gagnes = details.get("cas_gagnes", [])
    perdus = details.get("cas_perdus", [])
    inattendus = details.get("cas_inattendus", [])
    explications = "\n".join(f"- {texte}" for texte in verdict.explications)
    empreintes_md = "\n".join(
        f"  - {nom} : `{valeur or 'indisponible'}`" for nom, valeur in empreintes.items()
    )
    echecs = [
        f"- {passage.concurrent} {passage.numero} : {passage.echec}"
        for passage in executes
        if passage.echec
    ]
    echecs_md = "\n".join(echecs) if echecs else "- aucun"
    avertissement_tests = (
        "\n> tests fournis par le challenger : à réserver à du code relu\n"
        if tests_du_challenger else ""
    )
    return (
        f"# Rapport de l'expérience — {cartouche.nom}\n\n"
        f"- Cartouche : `{cartouche.nom}` — {cartouche.description}\n"
        f"- Champion : `{champion}`\n"
        f"- Challenger : `{challenger}`\n"
        f"- Passages par concurrent : {passages}\n"
        f"- Graine : `{graine if graine is not None else 'sans objet'}`\n"
        f"- Empreintes :\n{empreintes_md}\n"
        f"- Cas gagnés : {', '.join(gagnes) if gagnes else 'aucun'}\n"
        f"- Cas perdus : {', '.join(perdus) if perdus else 'aucun'}\n"
        f"- Cas inattendus ignorés : {', '.join(inattendus) if inattendus else 'aucun'}\n"
        f"{avertissement_tests}\n"
        f"## Échecs par passage\n\n{echecs_md}\n\n"
        f"## Décision : {verdict.decision}\n\n{explications}\n"
    )


def _variante(valeur: str | Variante) -> Variante:
    return valeur if isinstance(valeur, Variante) else analyser_variante(valeur)


def _figer_variante(variante: Variante) -> Variante:
    sha = empreinte(variante)
    if sha is None:
        raise ErreurBanc(f"référence git introuvable : {variante.ref!r} dans {variante.depot}")
    return Variante(variante.depot, sha)


def _variante_tests(valeur: str | Variante, challenger: Variante) -> Variante:
    if isinstance(valeur, Variante):
        return valeur
    if "@" in valeur:
        return analyser_variante(valeur)
    return Variante(challenger.depot, valider_ref(valeur))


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
    delai_reprise: float = 5.0,
) -> Experience:
    """Exécute N paires entrelacées et demande le verdict au Calculateur."""
    depot_banc = Path(depot_banc).resolve()
    labo = Path(labo) if labo is not None else dossier_labo()
    lancer_mission = lancer if lancer_mission is None else lancer_mission
    cartouche = charger_cartouche(depot_banc, nom_cartouche)
    if isinstance(delai_reprise, bool) or not isinstance(delai_reprise, (int, float)) or delai_reprise < 0:
        raise ErreurBanc("delai_reprise doit être un nombre positif ou nul")
    challenger_v = _figer_variante(_variante(challenger))
    champion_v = _figer_variante(
        _variante(champion) if champion is not None else _champion_enregistre(cartouche.nom, labo)
    )
    depot_banc_v = _figer_variante(Variante(depot_banc, "HEAD"))
    nombre = cartouche.passages if passages is None else passages
    if type(nombre) is not int or nombre < 1:
        raise ErreurBanc("le nombre de passages doit être un entier strictement positif")
    if cartouche.mode_verdict == "non-regression" and nombre < 2:
        raise ErreurBanc("non-regression exige au moins 2 passages")
    if tests_de is not None and not cartouche.figer:
        raise ErreurBanc("--tests-de est interdit quand la cartouche n'a aucun dossier figer")
    if tests_de is not None:
        tests_v = _figer_variante(_variante_tests(tests_de, challenger_v))
    else:
        tests_v = challenger_v if cartouche.figer else None
    tests_du_challenger = bool(
        tests_v and tests_v.depot == challenger_v.depot and tests_v.ref == challenger_v.ref
    )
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
            "champion": champion_v.ref,
            "challenger": challenger_v.ref,
            "tests": tests_v.ref if tests_v else None,
            "epreuve": depot_banc_v.ref,
        },
        "tests_du_challenger": tests_du_challenger,
    }
    _ecrire_json(dossier / "experience.json", meta)
    _journaliser(labo, ident, f"Claude → Banc : {titre}", f"expérience {ident}")
    executes: list[_Passage] = []
    cas: list[str] | None = list(cartouche.cas) if cartouche.cas_attendus == "declares" else None
    try:
        with (dossier / "passages.jsonl").open("a", encoding="utf-8") as journal:
            for numero in range(1, nombre + 1):
                for concurrent, variante in (("champion", champion_v), ("challenger", challenger_v)):
                    passage = _executer_passage(
                        _sources(depot_banc_v, cartouche, variante, tests_v),
                        cartouche,
                        f"{titre} — {concurrent} {numero}/{nombre}",
                        concurrent,
                        numero,
                        lancer_mission,
                        float(delai_reprise),
                    )
                    if concurrent == "champion" and numero == 1 and passage.score is None:
                        executes.append(passage)
                        journal.write(json.dumps(_ligne_passage(passage), ensure_ascii=False) + "\n")
                        journal.flush()
                        os.fsync(journal.fileno())
                        raise ErreurBanc(f"champion non notable : {passage.echec}")
                    if concurrent == "champion" and numero == 1 and cas is None:
                        cas = sorted(passage.score.cas) if passage.score else []
                        if not cas:
                            executes.append(passage)
                            journal.write(json.dumps(_ligne_passage(passage), ensure_ascii=False) + "\n")
                            journal.flush()
                            os.fsync(journal.fileno())
                            raise ErreurBanc("champion non notable : aucun cas observé au premier passage")
                    attendus = set(cas or ())
                    inattendus = tuple(sorted(set(passage.score.cas if passage.score else ()) - attendus))
                    passage = dataclasses.replace(passage, cas_inattendus=inattendus)
                    executes.append(passage)
                    journal.write(json.dumps(_ligne_passage(passage), ensure_ascii=False) + "\n")
                    journal.flush()
                    os.fsync(journal.fileno())
        if not cas:
            raise ErreurBanc("champion non notable : aucun cas attendu")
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
        cas_inattendus = sorted({nom for passage in executes for nom in passage.cas_inattendus})
        if cas_inattendus:
            details = dict(verdict.details)
            details["cas_inattendus"] = cas_inattendus
            verdict = Verdict(
                verdict.decision,
                [*verdict.explications, "cas inattendus ignorés : " + ", ".join(cas_inattendus)],
                details,
            )
    except KeyboardInterrupt:
        meta["statut"] = "interrompue"
        meta["termine_le"] = _maintenant()
        _ecrire_json(dossier / "experience.json", meta)
        _journaliser(labo, ident, f"Fin : {titre} (interrompue)", f"expérience {ident}")
        raise
    except AbandonInfrastructure:
        meta["statut"] = "abandon_infrastructure"
        meta["termine_le"] = _maintenant()
        _ecrire_json(dossier / "experience.json", meta)
        _journaliser(labo, ident, f"Fin : {titre} (abandon)", f"expérience {ident}")
        raise
    except ErreurBanc as exc:
        meta["statut"] = "champion_non_notable" if str(exc).startswith("champion non notable") else "erreur"
        meta["termine_le"] = _maintenant()
        _ecrire_json(dossier / "experience.json", meta)
        _journaliser(labo, ident, f"Fin : {titre} (erreur)", f"expérience {ident} : {exc}")
        raise
    meta["statut"] = "terminee"
    meta["termine_le"] = _maintenant()
    meta["cas"] = cas
    _ecrire_json(dossier / "experience.json", meta)
    _ecrire_json(dossier / "verdict.json", verdict)
    _ecrire_texte_atomique(
        dossier / "rapport.md",
        _rapport_md(
            cartouche,
            champion_v,
            challenger_v,
            nombre,
            verdict,
            graine=graine,
            empreintes=meta["empreintes"],
            executes=executes,
            tests_du_challenger=tests_du_challenger,
        ),
    )
    _journaliser(labo, ident, f"Fin : {titre} ({verdict.decision})", f"expérience {ident}")
    return Experience(ident, dossier, verdict)


def verifier(
    depot_banc: Path,
    nom_cartouche: str,
    *,
    lancer_mission: Lanceur | None = None,
    delai_reprise: float = 5.0,
) -> bool:
    """Vérifie l'oracle puis s'assure que l'épreuve seule ne le reproduit pas."""
    depot_banc = Path(depot_banc).resolve()
    cartouche = charger_cartouche(depot_banc, nom_cartouche)
    lancer_mission = lancer if lancer_mission is None else lancer_mission
    depot_banc_v = _figer_variante(Variante(depot_banc, "HEAD"))
    reference = _executer_passage(
        _sources(depot_banc_v, cartouche, None, None, reference=True), cartouche,
        f"Vérification {cartouche.nom} — référence", "reference", 1, lancer_mission,
        delai_reprise,
    )
    if reference.score is None or not reference.score.cas:
        raise ErreurBanc(f"la référence de {cartouche.nom!r} a échoué : {reference.echec}")
    cas = list(cartouche.cas) if cartouche.cas_attendus == "declares" else sorted(reference.score.cas)
    if cartouche.metrique_type == "binaire":
        reference_ok = all(reference.score.cas.get(nom, 0.0) == 1 for nom in cas)
    else:
        if cartouche.seuil_reference is None:
            raise ErreurBanc("seuil_reference est obligatoire pour vérifier une métrique continue")
        reference_ok = all(
            reference.score.cas.get(nom, cartouche.valeur_echec) >= cartouche.seuil_reference
            if cartouche.sens == "max"
            else reference.score.cas.get(nom, cartouche.valeur_echec) <= cartouche.seuil_reference
            for nom in cas
        )
    if not reference_ok:
        raise ErreurBanc("la référence n'atteint pas le score maximal ou le seuil_reference")
    if not _garde_fous_ok(cartouche, [reference], "reference"):
        raise ErreurBanc("la référence ne respecte pas les garde-fous")
    vide = _executer_passage(
        _sources(depot_banc_v, cartouche, None, None), cartouche,
        f"Vérification {cartouche.nom} — sans variante", "sans-variante", 1, lancer_mission,
        delai_reprise,
    )
    if vide.score is None:
        return True
    if cartouche.metrique_type == "binaire":
        echec_franc = all(vide.score.cas.get(nom, 0.0) == 0 for nom in cas)
    else:
        seuil = float(cartouche.seuil_reference)
        echec_franc = all(
            vide.score.cas.get(nom, cartouche.valeur_echec) < seuil
            if cartouche.sens == "max"
            else vide.score.cas.get(nom, cartouche.valeur_echec) > seuil
            for nom in cas
        )
    if not echec_franc:
        raise ErreurBanc("la variante vide n'échoue franchement pas l'épreuve")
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
    _ecrire_texte_atomique(
        fichier,
        f"variante = {_chaine_toml(str(variante_v))}\n"
        f"defini_le = {_chaine_toml(_maintenant())}\n"
        f"experience = {_chaine_toml(experience)}\n",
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
    if not isinstance(verdict, dict) or not isinstance(experience, dict):
        raise ErreurBanc(f"traces invalides pour l'expérience {ident}")
    if verdict.get("decision") != "promouvoir":
        raise ErreurBanc("promotion refusée : le verdict de l'expérience n'est pas 'promouvoir'")
    cartouche = experience.get("cartouche")
    challenger = experience.get("challenger")
    empreintes = experience.get("empreintes")
    if (
        not isinstance(cartouche, str)
        or not isinstance(challenger, str)
        or not isinstance(empreintes, dict)
        or not isinstance(empreintes.get("challenger"), str)
    ):
        raise ErreurBanc(f"traces invalides pour l'expérience {ident}")
    challenger_v = analyser_variante(challenger)
    challenger_epingle = Variante(challenger_v.depot, empreintes["challenger"])
    return definir_champion(
        cartouche, challenger_epingle, depot_banc=depot_banc,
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
            if not isinstance(meta, dict):
                raise ErreurBanc(f"experience.json mal formé dans {dossier.name}")
            verdict_fichier = dossier / "verdict.json"
            verdict = json.loads(verdict_fichier.read_text(encoding="utf-8")) if verdict_fichier.is_file() else {}
            if not isinstance(verdict, dict):
                raise ErreurBanc(f"verdict.json mal formé dans {dossier.name}")
            meta["decision"] = verdict.get("decision")
            resultat.append(meta)
        except (OSError, json.JSONDecodeError) as exc:
            raise ErreurBanc(f"traces invalides pour l'expérience {dossier.name}") from exc
    return resultat


def rapport(ident: str, *, labo: Path | None = None) -> str:
    labo = Path(labo) if labo is not None else dossier_labo()
    fichier = _dossier_experience(ident, labo) / "rapport.md"
    try:
        return fichier.read_text(encoding="utf-8")
    except OSError as exc:
        raise ErreurBanc(f"rapport absent pour l'expérience {ident}") from exc
