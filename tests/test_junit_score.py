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
