from __future__ import annotations

import json
from pathlib import Path

import pytest

from banc import ErreurBanc, charger_cartouche, lire_score, valider_nom_cartouche, valider_ref


BASE = """\
nom = "demo"
description = "Démo"
version = 1
image = "python"
duree = 30
memoire = 512
cpus = 1
commande_noter = "true"
mode_verdict = "statistique"
[metrique]
nom = "score"
type = "continu"
sens = "min"
"""


def _cartouche(tmp_path: Path, texte: str) -> Path:
    racine = tmp_path / "banc"
    dossier = racine / "cartouches" / "demo"
    dossier.mkdir(parents=True)
    (dossier / "cartouche.toml").write_text(texte, encoding="utf-8")
    return racine


def test_cartouche_continue_exige_score_echec_et_refuse_les_cles_inconnues(tmp_path: Path) -> None:
    racine = _cartouche(tmp_path, BASE)
    with pytest.raises(ErreurBanc, match="score_echec"):
        charger_cartouche(racine, "demo")
    fichier = racine / "cartouches" / "demo" / "cartouche.toml"
    fichier.write_text(
        BASE.replace("[metrique]", "score_echec = 999\ninconnue = true\n[metrique]"), encoding="utf-8"
    )
    with pytest.raises(ErreurBanc, match="inconnues"):
        charger_cartouche(racine, "demo")


@pytest.mark.parametrize("nom", ["../demo", "Demo", "-demo", "a" * 65, "demo espace"])
def test_noms_pieges_refuses(nom: str) -> None:
    with pytest.raises(ErreurBanc):
        valider_nom_cartouche(nom)


@pytest.mark.parametrize("ref", ["-main", "a..b", "avec espace", "", "x\ny"])
def test_refs_piegees_refusees(ref: str) -> None:
    with pytest.raises(ErreurBanc):
        valider_ref(ref)


@pytest.mark.parametrize(
    "contenu",
    [
        b'{"cas":{"a":NaN}}',
        b'{"cas":{"a":Infinity}}',
        b'{"cas":{"a":true}}',
        ('{"cas":{"a":' + "9" * 400 + "}}").encode(),
    ],
)
def test_score_json_piege_refuse(tmp_path: Path, contenu: bytes) -> None:
    fichier = tmp_path / "score.json"
    fichier.write_bytes(contenu)
    with pytest.raises(ErreurBanc):
        lire_score(fichier, "binaire")


def test_score_de_six_mo_refuse_sans_etre_charge(tmp_path: Path) -> None:
    fichier = tmp_path / "score.json"
    fichier.write_bytes(b" " * (6 * 1024 * 1024))
    with pytest.raises(ErreurBanc, match="5 Mo"):
        lire_score(fichier)


def test_score_valide_details_et_binaire(tmp_path: Path) -> None:
    fichier = tmp_path / "score.json"
    fichier.write_text('{"cas":{"a::b[1]":1},"details":{"rappel":0.9}}', encoding="utf-8")
    score = lire_score(fichier, "binaire")
    assert score.cas == {"a::b[1]": 1.0}
    assert score.details == {"rappel": 0.9}


def test_noms_de_tests_parametres_acceptes(tmp_path):
    import json
    from banc.scores import lire_score
    chemin = tmp_path / "score.json"
    cles = ["tests.t::test_x[0-0-0 nouveauté (0 déjà vue)]", "tests.t::test_y[a\\\\xe9 b]", "t::z[forme inattendue]"]
    chemin.write_text(json.dumps({"cas": {c: 1 for c in cles}}))
    assert set(lire_score(chemin).cas) == set(cles)


def test_nom_de_cas_avec_caractere_de_controle_refuse(tmp_path):
    import json
    import pytest
    from banc.scores import lire_score
    chemin = tmp_path / "score.json"
    chemin.write_text(json.dumps({"cas": {"a\nb": 1}}))
    with pytest.raises(Exception):
        lire_score(chemin)


def test_cartouche_refuse_binaire_a_minimiser(tmp_path: Path) -> None:
    texte = BASE.replace('type = "continu"', 'type = "binaire"')
    racine = _cartouche(tmp_path, texte)
    with pytest.raises(ErreurBanc, match="binaire.*min"):
        charger_cartouche(racine, "demo")


def test_non_regression_refuse_metrique_continue_et_garde_fous(tmp_path: Path) -> None:
    texte = BASE.replace(
        'mode_verdict = "statistique"',
        'mode_verdict = "non-regression"\npassages = 2\nscore_echec = 999',
    )
    racine = _cartouche(tmp_path, texte)
    with pytest.raises(ErreurBanc, match="non-regression.*binaire"):
        charger_cartouche(racine, "demo")
    fichier = racine / "cartouches" / "demo" / "cartouche.toml"
    fichier.write_text(
        texte.replace('type = "continu"', 'type = "binaire"').replace(
            'sens = "min"', 'sens = "max"'
        ).replace("[metrique]", "garde_fous = { rappel_min = 0.8 }\n[metrique]"),
        encoding="utf-8",
    )
    with pytest.raises(ErreurBanc, match="garde_fous.*non-regression"):
        charger_cartouche(racine, "demo")


def test_continue_a_minimiser_exige_un_score_echec_pire_que_le_seuil(tmp_path: Path) -> None:
    racine = _cartouche(
        tmp_path,
        BASE.replace("[metrique]", "score_echec = 9\nseuil_reference = 10\n[metrique]"),
    )
    with pytest.raises(ErreurBanc, match="score_echec.*seuil_reference"):
        charger_cartouche(racine, "demo")


def test_cas_declares_et_validation_partagee_des_noms(tmp_path: Path) -> None:
    nom = "cas paramétré (été)"
    racine = _cartouche(
        tmp_path,
        BASE.replace(
            "[metrique]",
            f"score_echec = 999\ncas_attendus = 'declares'\ncas = [{json.dumps(nom)}]\n"
            f"poids = {{{json.dumps(nom)} = 2}}\n[metrique]",
        ),
    )
    cartouche = charger_cartouche(racine, "demo")
    assert cartouche.cas_attendus == "declares"
    assert cartouche.cas == (nom,)


@pytest.mark.parametrize("nom", ["   ", "a\x85b"])
def test_noms_de_cas_non_imprimables_ou_vides_refuses_partout(tmp_path: Path, nom: str) -> None:
    score = tmp_path / "score.json"
    score.write_text(json.dumps({"cas": {nom: 1}}), encoding="utf-8")
    with pytest.raises(ErreurBanc, match="clé de cas"):
        lire_score(score)
    racine = _cartouche(
        tmp_path,
        BASE.replace("[metrique]", f"score_echec = 999\npoids = {{{json.dumps(nom)} = 2}}\n[metrique]"),
    )
    with pytest.raises(ErreurBanc, match="clé de poids"):
        charger_cartouche(racine, "demo")


def test_score_json_lien_symbolique_refuse(tmp_path: Path) -> None:
    cible = tmp_path / "vrai-score.json"
    cible.write_text('{"cas":{"a":1}}', encoding="utf-8")
    lien = tmp_path / "score.json"
    lien.symlink_to(cible)
    with pytest.raises(ErreurBanc, match="fichier ordinaire"):
        lire_score(lien)
