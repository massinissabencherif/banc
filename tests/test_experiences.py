from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from calculateur import Verdict

import banc.experiences as module
from banc import (
    AbandonInfrastructure, ErreurBanc, Variante, analyser_variante, comparer, definir_champion, promouvoir, verifier,
)


RACINE = Path(__file__).resolve().parents[1]


@dataclass
class FauxResultat:
    code: int | None
    ident: str | None
    dossier: Path | None
    sortie: str = ""
    erreur: str | None = None

    @property
    def infrastructure_en_echec(self) -> bool:
        return self.erreur is not None


def depot_git(tmp_path: Path, nom: str, *, tests: bool = True) -> Path:
    depot = tmp_path / nom
    depot.mkdir()
    (depot / "pyproject.toml").write_text("[project]\nname='x'\nversion='0.1.0'\n", encoding="utf-8")
    if tests:
        (depot / "tests").mkdir()
        (depot / "tests" / "test_x.py").write_text("def test_x(): assert True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(depot)], check=True)
    subprocess.run(["git", "-C", str(depot), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(depot), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(depot), "config", "commit.gpgsign", "false"], check=True)
    subprocess.run(["git", "-C", str(depot), "add", "."], check=True)
    subprocess.run(["git", "-C", str(depot), "commit", "-qm", "init"], check=True)
    return depot


def resultat_score(tmp_path: Path, numero: int, cas: dict[str, Any]) -> FauxResultat:
    dossier = tmp_path / f"resultat-{numero}"
    (dossier / "sortie").mkdir(parents=True)
    (dossier / "sortie" / "score.json").write_text(json.dumps({"cas": cas}), encoding="utf-8")
    return FauxResultat(0, f"m-{numero}", dossier)


def test_analyser_variante_resout_la_racine_git(tmp_path: Path) -> None:
    depot = depot_git(tmp_path, "variante")
    variante = analyser_variante(f"{depot}@HEAD")
    assert variante.depot == depot.resolve()
    assert variante.ref == "HEAD"


def test_sources_figees_entrelacement_et_reference_absente(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    appels: list[list[Any]] = []
    scores = [{"ancien": 1}, {"ancien": 1, "nouveau": 1}] * 2

    def faux_lancer(sources: list[Any], *args: Any) -> FauxResultat:
        appels.append(sources)
        return resultat_score(tmp_path, len(appels), scores[len(appels) - 1])

    vus: dict[str, Any] = {}

    def faux_verdict(champ: dict[str, list[float]], chall: dict[str, list[float]]) -> Verdict:
        vus.update(champion=champ, challenger=chall)
        return Verdict("promouvoir", ["gain"], {"cas_gagnes": ["nouveau"], "cas_perdus": []})

    monkeypatch.setattr(module, "verdict_non_regression", faux_verdict)
    exp = comparer(
        RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
        labo=tmp_path / "labo", lancer_mission=faux_lancer,
    )
    assert exp.verdict.decision == "promouvoir"
    assert len(appels) == 4
    for index, sources in enumerate(appels):
        assert [source.cible for source in sources] == ["epreuve", "variante", "figes/tests"]
        assert sources[1].depot == (champion if index % 2 == 0 else challenger)
        assert sources[2].depot == challenger
        assert sources[2].chemin == "tests"
        assert all("reference" not in source.chemin for source in sources)
    assert vus["champion"]["nouveau"] == [0.0, 0.0]
    assert vus["challenger"]["nouveau"] == [1.0, 1.0]
    assert (exp.dossier / "experience.json").is_file()
    assert (exp.dossier / "passages.jsonl").read_text().count("\n") == 4
    assert (exp.dossier / "verdict.json").is_file()
    assert (exp.dossier / "rapport.md").is_file()


def test_echec_concurrent_devient_zero_sur_union_des_cas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    appels = 0
    captures: dict[str, Any] = {}

    def faux_lancer(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        if appels % 2 == 0:
            return FauxResultat(3, f"m-{appels}", None)
        return resultat_score(tmp_path, appels, {"cas": 1})

    def faux_verdict(champ: dict[str, list[float]], chall: dict[str, list[float]]) -> Verdict:
        captures.update(champion=champ, challenger=chall)
        return Verdict("rejeter", ["perte"], {"cas_gagnes": [], "cas_perdus": ["cas"]})

    monkeypatch.setattr(module, "verdict_non_regression", faux_verdict)
    comparer(
        RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
        labo=tmp_path / "labo", lancer_mission=faux_lancer,
    )
    assert captures["champion"] == {"cas": [1.0, 1.0]}
    assert captures["challenger"] == {"cas": [0.0, 0.0]}


def test_infrastructure_rejouee_deux_fois_puis_abandon_sans_verdict(tmp_path: Path) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    appels = 0

    def faux_lancer(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        return FauxResultat(None, None, None, erreur="verrou indisponible")

    labo = tmp_path / "labo"
    with pytest.raises(AbandonInfrastructure, match="3 tentatives"):
        comparer(
            RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
            labo=labo, lancer_mission=faux_lancer,
        )
    assert appels == 3
    dossier = next((labo / "banc" / "experiences").iterdir())
    assert json.loads((dossier / "experience.json").read_text())["statut"] == "abandon_infrastructure"
    assert not (dossier / "verdict.json").exists()


def test_mode_statistique_transmet_sens_poids_gain_gardes_et_graine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    depot_banc = depot_git(tmp_path, "banc", tests=False)
    dossier = depot_banc / "cartouches" / "continu" / "epreuve"
    dossier.mkdir(parents=True)
    (dossier / "noter.sh").write_text("true\n")
    (dossier.parent / "cartouche.toml").write_text(
        """nom='continu'\ndescription='continue'\nversion=1\nimage='python'\nduree=30\nmemoire=512\ncpus=1\ncommande_noter='true'\nmode_verdict='statistique'\npassages=1\ngain_minimal=0.25\nscore_echec=999\npoids={a=2,b=3}\ngarde_fous={rappel_min=0.8}\n[metrique]\nnom='temps'\ntype='continu'\nsens='min'\n""",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(depot_banc), "add", "."], check=True)
    subprocess.run(["git", "-C", str(depot_banc), "commit", "-qm", "cartouche"], check=True)
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    appels = 0
    captures: dict[str, Any] = {}

    def faux_lancer(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        resultat = resultat_score(tmp_path, appels, {"a": 2, "b": 3})
        score = resultat.dossier / "sortie" / "score.json"
        score.write_text(json.dumps({"cas": {"a": 2, "b": 3}, "details": {"rappel": 0.9}}))
        return resultat

    def faux_verdict(*args: Any, **kwargs: Any) -> Verdict:
        captures.update(args=args, kwargs=kwargs)
        return Verdict("indecis", ["incertain"], {"cas_gagnes": [], "cas_perdus": []})

    monkeypatch.setattr(module, "verdict_statistique", faux_verdict)
    comparer(
        depot_banc, "continu", Variante(challenger), champion=Variante(champion),
        labo=tmp_path / "labo", lancer_mission=faux_lancer,
    )
    assert captures["args"][2:] == ("min", [2.0, 3.0], 0.25, True)
    assert isinstance(captures["kwargs"]["graine"], int)


def test_verifier_reference_seule_et_passage_vide(tmp_path: Path) -> None:
    appels: list[list[Any]] = []

    def faux_lancer(sources: list[Any], *args: Any) -> FauxResultat:
        appels.append(sources)
        if len(appels) == 1:
            return resultat_score(tmp_path, 1, {"oracle": 1})
        return FauxResultat(3, "vide", None)

    assert verifier(RACINE, "tests-python", lancer_mission=faux_lancer)
    assert [source.cible for source in appels[0]] == ["epreuve", "variante"]
    assert appels[0][1].chemin.endswith("/reference")
    assert [source.cible for source in appels[1]] == ["epreuve"]


def test_champion_absent_et_promotion_refusee(tmp_path: Path) -> None:
    challenger = depot_git(tmp_path, "challenger")
    with pytest.raises(ErreurBanc, match="aucun champion"):
        comparer(RACINE, "tests-python", Variante(challenger), labo=tmp_path / "labo", lancer_mission=lambda *a: None)
    labo = tmp_path / "labo2"
    dossier = labo / "banc" / "experiences" / "exp"
    dossier.mkdir(parents=True)
    (dossier / "verdict.json").write_text('{"decision":"rejeter"}')
    (dossier / "experience.json").write_text('{"cartouche":"tests-python","challenger":"x"}')
    with pytest.raises(ErreurBanc, match="refusée"):
        promouvoir("exp", depot_banc=RACINE, labo=labo)


def test_definir_champion_ecrit_les_trois_champs(tmp_path: Path) -> None:
    depot = depot_git(tmp_path, "champion")
    fichier = definir_champion(
        "tests-python", Variante(depot), depot_banc=RACINE, labo=tmp_path / "labo", experience="exp-1",
    )
    texte = fichier.read_text()
    assert "variante =" in texte and "defini_le =" in texte and 'experience = "exp-1"' in texte
