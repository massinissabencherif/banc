#!/bin/sh

if [ -d figes/tests ]; then
    rm -rf variante/tests || exit 3
    cp -R figes/tests variante/tests || exit 3
fi
rm -f variante/conftest.py variante/pytest.ini variante/setup.cfg variante/tox.ini || exit 3
rm -f /tmp/junit.xml || exit 3

cd variante || exit 3
uv sync --frozen --link-mode=copy -q || exit 3
uv run --frozen pytest tests -q -o addopts="" -o python_files="test_*.py *_test.py" -o junit_family=xunit2 -p no:cacheprovider --junitxml=/tmp/junit.xml
code=$?
if [ "$code" -ge 2 ]; then
    exit "$code"
fi
python3 ../epreuve/junit_score.py /tmp/junit.xml > /travail/sortie/score.json || exit $?
exit 0
