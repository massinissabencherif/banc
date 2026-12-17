# Banc d'essai

`banc` compare deux variantes de code, passage par passage, dans l'Enclume. Les scores sont lus strictement,
normalisés sur les mêmes cas, puis confiés au Calculateur pour produire un verdict expliqué.

## Commandes

```console
banc verifier tests-python
banc champion tests-python /chemin/du/depot@HEAD
banc comparer tests-python --challenger /chemin/du/depot@branche
banc promouvoir 20261217-220000-000000-a1b2c3
banc liste
banc rapport 20261217-220000-000000-a1b2c3
```

`--depot-banc` permet de choisir un autre dépôt de cartouches. Sans `--champion`, `comparer` utilise le champion
enregistré. Pour `tests-python`, les tests sont figés depuis `--tests-de` ou, par défaut, depuis le challenger.
`--tests-de` accepte une référence du dépôt challenger (`main`, un SHA) ou une variante complète
(`/chemin/depot@ref`). Le défaut challenger est signalé dans le rapport, car il suppose que les tests ont été relus.
Toutes les références sont résolues en SHA avant le premier passage et restent immuables pendant l'expérience.

Les traces sont écrites dans `$LABO_IA_DIR/banc/experiences/` (par défaut `~/.labo-ia`) : métadonnées JSON,
passages JSONL écrits au fil de l'eau, verdict JSON et rapport Markdown en français. Une panne d'infrastructure est
rejouée deux fois ; après trois échecs, l'expérience est abandonnée sans verdict.

## Cartouches

Une cartouche vit dans `cartouches/<nom>/`, avec `cartouche.toml`, `epreuve/` et une `reference/` réservée à
`banc verifier`. La référence n'est jamais incluse dans les sources d'un concurrent. Une métrique continue doit
déclarer `score_echec`, afin qu'un passage raté ne puisse jamais devenir artificiellement le meilleur score.

L'ensemble canonique se déclare avec `cas_attendus = "declares"` et `cas = [...]`, ou avec
`cas_attendus = "champion"` pour reprendre les cas du premier passage réussi du champion. Les cas absents reçoivent
la valeur d'échec ; les cas supplémentaires sont ignorés et signalés dans les traces et le rapport.

## Développement

```console
/Users/massinissabencherif/Desktop/banc/.venv/bin/python -m pytest -q
```

La suite simule l'Enclume et ne demande aucun réseau.
