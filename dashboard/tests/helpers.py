"""Helper condivisi dai test.

`abilita_accesso` riproduce cio' che in produzione fa `register_step2`: segna
l'email come verificata. Senza di essa il middleware di controllo accessi
blocca l'utente, quindi ogni test che simula un socio reale deve chiamarla.
"""
from dashboard.accesso import segna_email_verificata


def abilita_accesso(user):
    """Registra il possesso della casella istituzionale per `user`."""
    segna_email_verificata(user)
    return user
