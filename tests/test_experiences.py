from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from calculateur import Verdict

import banc.__main__ as cli_module
import banc.experiences as module
from banc import (
    AbandonInfrastructure, ErreurBanc, Score, Variante, analyser_variante, comparer, definir_champion,
    lister_experiences, promouvoir, verifier,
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


def ajouter_cartouche(
    depot: Path,
    nom: str,
    *,
    metrique: str = "binaire",
    sens: str = "max",
    extra: str = "",
) -> None:
    dossier = depot / "cartouches" / nom / "epreuve"
    dossier.mkdir(parents=True)
    (dossier / "noter.sh").write_text("true\n", encoding="utf-8")
    score_echec = "score_echec=999\n" if metrique == "continu" else ""
    (dossier.parent / "cartouche.toml").write_text(
        f"""nom='{nom}'
description='démo'
version=1
image='python'
duree=30
memoire=512
cpus=1
commande_noter='true'
mode_verdict='statistique'
passages=1
{score_echec}{extra}
[metrique]
nom='score'
type='{metrique}'
sens='{sens}'
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(depot), "add", "."], check=True)
    subprocess.run(["git", "-C", str(depot), "commit", "-qm", f"cartouche {nom}"], check=True)


def test_analyser_variante_resout_la_racine_git(tmp_path: Path) -> None:
    depot = depot_git(tmp_path, "variante")
    variante = analyser_variante(f"{depot}@HEAD")
    assert variante.depot == depot.resolve()
    assert variante.ref == "HEAD"


def test_analyser_variante_refuse_immediatement_une_ref_inexistante(tmp_path: Path) -> None:
    depot = depot_git(tmp_path, "variante")
    with pytest.raises(ErreurBanc, match="introuvable"):
        analyser_variante(f"{depot}@inexistante")
    with pytest.raises(ErreurBanc, match="référence git invalide"):
        Variante(depot, "-dangereuse")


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
    assert "nouveau" not in vus["champion"]
    assert "nouveau" not in vus["challenger"]
    passages = [json.loads(ligne) for ligne in (exp.dossier / "passages.jsonl").read_text().splitlines()]
    assert passages[1]["cas_inattendus"] == ["nouveau"]
    verdict = json.loads((exp.dossier / "verdict.json").read_text())
    assert verdict["details"]["cas_inattendus"] == ["nouveau"]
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
            labo=labo, lancer_mission=faux_lancer, delai_reprise=0,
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


def test_cas_declares_absents_valent_echec_et_inattendus_sont_signales(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    depot_banc = depot_git(tmp_path, "banc", tests=False)
    ajouter_cartouche(
        depot_banc,
        "canonique",
        metrique="continu",
        extra="cas_attendus='declares'\ncas=['a','b']\n",
    )
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    reponses = [{"a": 1, "parasite": 100}, {"a": 2, "parasite": 200}]
    captures: dict[str, Any] = {}

    appels = 0

    def lance(*args: Any) -> FauxResultat:
        nonlocal appels
        resultat = resultat_score(tmp_path, appels + 1, reponses[appels])
        appels += 1
        return resultat

    def faux_verdict(champ: Any, chall: Any, *args: Any, **kwargs: Any) -> Verdict:
        captures.update(champion=champ, challenger=chall)
        return Verdict("indecis", ["test"], {})

    monkeypatch.setattr(module, "verdict_statistique", faux_verdict)
    exp = comparer(
        depot_banc, "canonique", Variante(challenger), champion=Variante(champion),
        labo=tmp_path / "labo", lancer_mission=lance,
    )
    assert captures["champion"] == {"a": [1.0], "b": [999.0]}
    assert captures["challenger"] == {"a": [2.0], "b": [999.0]}
    assert "parasite" not in captures["champion"]
    rapport = (exp.dossier / "rapport.md").read_text()
    assert "parasite" in rapport


def test_premier_passage_champion_non_notable_abandonne(tmp_path: Path) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    labo = tmp_path / "labo"
    with pytest.raises(ErreurBanc, match="champion non notable"):
        comparer(
            RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
            labo=labo, lancer_mission=lambda *args: FauxResultat(1, "m-1", None),
        )
    dossier = next((labo / "banc" / "experiences").iterdir())
    assert json.loads((dossier / "experience.json").read_text())["statut"] == "champion_non_notable"
    assert not (dossier / "verdict.json").exists()


def test_garde_fou_exige_tous_les_passages_et_reference(tmp_path: Path) -> None:
    cartouche = module.Cartouche(
        "x", "x", 1, "python", "aucun", 1, 1, 1, "true", "x", "continu", "max",
        "statistique", 2, score_echec=-1, garde_fous={"rappel_min": 0.8},
    )
    passages = [
        module._Passage("challenger", 1, Score({"a": 1}, {"rappel": 0.9}), None, 1, 0, "m1"),
        module._Passage("challenger", 2, None, "échec", 1, 1, "m2"),
    ]
    assert not module._garde_fous_ok(cartouche, passages, "challenger")

    depot_banc = depot_git(tmp_path, "banc", tests=False)
    ajouter_cartouche(
        depot_banc, "gardes", metrique="continu",
        extra="seuil_reference=0.5\ngarde_fous={rappel_min=0.8}\n",
    )
    appels = 0

    def lance(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        resultat = resultat_score(tmp_path, 20 + appels, {"a": 1 if appels == 1 else 999})
        if appels == 1:
            (resultat.dossier / "sortie" / "score.json").write_text(
                json.dumps({"cas": {"a": 1}, "details": {"rappel": 0.2}})
            )
        return resultat

    with pytest.raises(ErreurBanc, match="garde-fou"):
        verifier(depot_banc, "gardes", lancer_mission=lance)


def test_sha_figes_tests_de_ref_courte_et_promotion_epinglee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    sha_champion = subprocess.check_output(["git", "-C", str(champion), "rev-parse", "HEAD"], text=True).strip()
    sha_challenger = subprocess.check_output(["git", "-C", str(challenger), "rev-parse", "HEAD"], text=True).strip()
    appels: list[list[Any]] = []

    def lance(sources: list[Any], *args: Any) -> FauxResultat:
        appels.append(sources)
        return resultat_score(tmp_path, 40 + len(appels), {"cas": 1})

    monkeypatch.setattr(
        module, "verdict_non_regression",
        lambda *args: Verdict("promouvoir", ["ok"], {"cas_gagnes": [], "cas_perdus": []}),
    )
    labo = tmp_path / "labo"
    exp = comparer(
        RACINE, "tests-python", f"{challenger}@HEAD", champion=f"{champion}@HEAD",
        tests_de="HEAD", labo=labo, lancer_mission=lance,
    )
    for index, sources in enumerate(appels):
        assert sources[0].ref != "HEAD"
        assert sources[1].ref == (sha_champion if index % 2 == 0 else sha_challenger)
        assert sources[2].ref == sha_challenger
    fichier = promouvoir(exp.ident, depot_banc=RACINE, labo=labo)
    assert f"@{sha_challenger}" in fichier.read_text()
    rapport = (exp.dossier / "rapport.md").read_text()
    assert "tests fournis par le challenger : à réserver à du code relu" in rapport


def test_tests_de_refuse_sans_dossiers_a_figer(tmp_path: Path) -> None:
    depot_banc = depot_git(tmp_path, "banc", tests=False)
    ajouter_cartouche(depot_banc, "sans-figer")
    depot = depot_git(tmp_path, "variante")
    with pytest.raises(ErreurBanc, match="--tests-de.*figer"):
        comparer(
            depot_banc, "sans-figer", Variante(depot), champion=Variante(depot), tests_de="HEAD",
            labo=tmp_path / "labo", lancer_mission=lambda *args: None,
        )


def test_reprises_respectent_le_delai(monkeypatch: pytest.MonkeyPatch) -> None:
    attentes: list[float] = []
    appels = 0

    def lance(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        if appels < 3:
            return FauxResultat(None, None, None, erreur="temporaire")
        return FauxResultat(1, "m", None)

    monkeypatch.setattr(module.time, "sleep", attentes.append)
    passage = module._executer_passage([], module.charger_cartouche(RACINE, "tests-python"), "t", "c", 1, lance, 0.25)
    assert passage.echec
    assert attentes == [0.25, 0.25]


def test_demande_invalide_et_interruption_finalisent_experience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    champion = depot_git(tmp_path, "champion")
    challenger = depot_git(tmp_path, "challenger")
    labo = tmp_path / "labo"

    def invalide(*args: Any) -> Any:
        raise module.DemandeInvalide("archive refusée")

    with pytest.raises(ErreurBanc, match="archive refusée"):
        comparer(
            RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
            labo=labo, lancer_mission=invalide,
        )
    dossier_erreur = next((labo / "banc" / "experiences").iterdir())
    meta = json.loads((dossier_erreur / "experience.json").read_text())
    assert meta["statut"] == "erreur" and meta["termine_le"]

    labo2 = tmp_path / "labo2"
    appels = 0

    def interrompu(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        if appels == 2:
            raise KeyboardInterrupt
        return resultat_score(tmp_path, 70 + appels, {"cas": 1})

    with pytest.raises(KeyboardInterrupt):
        comparer(
            RACINE, "tests-python", Variante(challenger), champion=Variante(champion),
            labo=labo2, lancer_mission=interrompu,
        )
    dossier = next((labo2 / "banc" / "experiences").iterdir())
    assert json.loads((dossier / "experience.json").read_text())["statut"] == "interrompue"
    assert [json.loads(ligne) for ligne in (dossier / "passages.jsonl").read_text().splitlines()]
    assert not (dossier / "verdict.json").exists()

    monkeypatch.setattr(cli_module, "comparer", lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert cli_module.main(
        ["comparer", "tests-python", "--challenger", str(challenger), "--champion", str(champion)]
    ) == 130


def test_promotion_refuse_les_traces_mal_formees(tmp_path: Path) -> None:
    labo = tmp_path / "labo"
    dossier = labo / "banc" / "experiences" / "exp"
    dossier.mkdir(parents=True)
    (dossier / "verdict.json").write_text("[]")
    (dossier / "experience.json").write_text("{}")
    with pytest.raises(ErreurBanc, match="traces invalides"):
        promouvoir("exp", depot_banc=RACINE, labo=labo)
    with pytest.raises(ErreurBanc, match="mal formé"):
        lister_experiences(labo=labo)


def test_verifier_exige_que_la_variante_vide_echoue_franchement(tmp_path: Path) -> None:
    appels = 0

    def lance(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        return resultat_score(
            tmp_path, 90 + appels,
            {"a": 1, "b": 1} if appels == 1 else {"a": 1, "b": 0},
        )

    with pytest.raises(ErreurBanc, match="échoue franchement"):
        verifier(RACINE, "tests-python", lancer_mission=lance)


def test_rapport_affiche_graine_empreintes_et_echecs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    depot_banc = depot_git(tmp_path, "banc", tests=False)
    ajouter_cartouche(depot_banc, "rapport", metrique="continu")
    depot = depot_git(tmp_path, "variante")
    appels = 0

    def lance(*args: Any) -> FauxResultat:
        nonlocal appels
        appels += 1
        if appels == 2:
            return FauxResultat(1, "echec", None)
        return resultat_score(tmp_path, 100 + appels, {"a": 1})

    monkeypatch.setattr(module, "verdict_statistique", lambda *a, **k: Verdict("rejeter", ["non"], {}))
    exp = comparer(
        depot_banc, "rapport", Variante(depot), champion=Variante(depot),
        labo=tmp_path / "labo", lancer_mission=lance,
    )
    texte = (exp.dossier / "rapport.md").read_text()
    assert "Graine" in texte and "Empreintes" in texte
    assert "notation terminée avec le code 1" in texte


def test_ecriture_json_est_atomique(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remplacements: list[tuple[Path, Path]] = []
    original = Path.replace

    def remplacer(source: Path, cible: Path) -> Path:
        remplacements.append((source, Path(cible)))
        return original(source, cible)

    monkeypatch.setattr(Path, "replace", remplacer)
    cible = tmp_path / "trace.json"
    module._ecrire_json(cible, {"ok": True})
    assert json.loads(cible.read_text()) == {"ok": True}
    assert remplacements and remplacements[-1][1] == cible
