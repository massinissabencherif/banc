"""Commande ``banc``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .erreurs import ErreurBanc
from .experiences import comparer, definir_champion, lister_experiences, promouvoir, rapport, verifier


def _analyseur() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="banc", description="Banc d'essai de la Forge")
    parser.add_argument(
        "--depot-banc", type=Path, default=Path(__file__).resolve().parents[2],
        help="racine du dépôt banc",
    )
    sous = parser.add_subparsers(dest="commande", required=True)
    p_verifier = sous.add_parser("verifier", help="vérifier la référence d'une cartouche")
    p_verifier.add_argument("cartouche")
    p_champion = sous.add_parser("champion", help="désigner explicitement un champion")
    p_champion.add_argument("cartouche")
    p_champion.add_argument("variante")
    p_comparer = sous.add_parser("comparer", help="comparer un challenger au champion")
    p_comparer.add_argument("cartouche")
    p_comparer.add_argument("--challenger", required=True)
    p_comparer.add_argument("--champion")
    p_comparer.add_argument("--passages", type=int)
    p_comparer.add_argument("--tests-de")
    p_promouvoir = sous.add_parser("promouvoir", help="promouvoir le challenger d'une expérience")
    p_promouvoir.add_argument("experience")
    sous.add_parser("liste", help="lister les expériences")
    p_rapport = sous.add_parser("rapport", help="afficher le rapport d'une expérience")
    p_rapport.add_argument("experience")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _analyseur().parse_args(argv)
    try:
        if args.commande == "verifier":
            verifier(args.depot_banc, args.cartouche)
            print(f"Cartouche {args.cartouche} vérifiée.")
        elif args.commande == "champion":
            fichier = definir_champion(args.cartouche, args.variante, depot_banc=args.depot_banc)
            print(f"Champion enregistré dans {fichier}.")
        elif args.commande == "comparer":
            experience = comparer(
                args.depot_banc, args.cartouche, args.challenger, champion=args.champion,
                passages=args.passages, tests_de=args.tests_de,
            )
            print(f"{experience.ident} : {experience.verdict.decision}")
            for explication in experience.verdict.explications:
                print(explication)
        elif args.commande == "promouvoir":
            fichier = promouvoir(args.experience, depot_banc=args.depot_banc)
            print(f"Champion promu dans {fichier}.")
        elif args.commande == "liste":
            for experience in lister_experiences():
                print(
                    f"{experience.get('id', '?')}\t{experience.get('cartouche', '?')}\t"
                    f"{experience.get('decision') or experience.get('statut', '?')}"
                )
        elif args.commande == "rapport":
            print(rapport(args.experience), end="")
    except ErreurBanc as exc:
        print(f"banc : erreur : {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("banc : interrompu.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
