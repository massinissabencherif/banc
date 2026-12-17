#!/bin/sh

if [ -d figes/tests ]; then
    rm -rf variante/tests
    cp -R figes/tests variante/tests
fi

cd variante || exit 3
uv sync --frozen --link-mode=copy -q || exit 3
uv run --frozen pytest -q -p no:cacheprovider --junitxml=/tmp/junit.xml
code=$?
if [ "$code" -ge 2 ]; then
    exit "$code"
fi
python3 ../epreuve/junit_score.py /tmp/junit.xml > /travail/sortie/score.json || exit $?
exit 0
