"""Validations partagées par les entrées du Banc."""

from __future__ import annotations

from typing import Any


def nom_cas_valide(valeur: Any) -> bool:
    """Accepte un libellé de cas lisible, borné et non vide."""
    return (
        isinstance(valeur, str)
        and 1 <= len(valeur) <= 300
        and bool(valeur.strip())
        and all(caractere.isprintable() for caractere in valeur)
    )
