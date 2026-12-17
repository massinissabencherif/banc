"""Erreurs métier présentées proprement par la commande."""


class ErreurBanc(Exception):
    """Entrée invalide ou opération impossible."""


class AbandonInfrastructure(ErreurBanc):
    """L'Enclume a échoué trois fois pour un même passage."""
