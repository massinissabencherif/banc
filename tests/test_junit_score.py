from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "cartouches" / "tests-python" / "epreuve" / "junit_score.py"


def test_junit_score_reussite_echec_erreur_et_saut(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("junit_score", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    xml = tmp_path / "junit.xml"
    xml.write_text(
        """<testsuites><testsuite>
        <testcase classname="pkg.Test" name="ok" />
        <testcase classname="pkg.Test" name="ko"><failure /></testcase>
        <testcase classname="pkg.Test" name="boom"><error /></testcase>
        <testcase classname="pkg.Test" name="skip"><skipped /></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    assert module.scores_junit(xml) == {
        "pkg.Test::ok": 1,
        "pkg.Test::ko": 0,
        "pkg.Test::boom": 0,
        "pkg.Test::skip": 0,
    }


def test_junit_score_combine_les_doublons_pessimistement(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("junit_score_doublons", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    xml = tmp_path / "junit.xml"
    xml.write_text(
        """<testsuites><testsuite>
        <testcase classname="pkg.Test" name="meme"><failure /></testcase>
        <testcase classname="pkg.Test" name="meme" />
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    assert module.scores_junit(xml) == {"pkg.Test::meme": 0}


def test_script_de_notation_verrouille_la_collecte() -> None:
    script = (SCRIPT.parent / "noter.sh").read_text(encoding="utf-8")
    assert "rm -rf variante/tests || exit 3" in script
    assert "cp -R figes/tests variante/tests || exit 3" in script
    for fichier in ("conftest.py", "pytest.ini", "setup.cfg", "tox.ini"):
        assert f"variante/{fichier}" in script
    assert "rm -f /tmp/junit.xml" in script
    assert (
        'uv run --frozen pytest tests -q -o addopts="" '
        '-o python_files="test_*.py *_test.py" -o junit_family=xunit2 '
        '-p no:cacheprovider --junitxml=/tmp/junit.xml'
    ) in script
