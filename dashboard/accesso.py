"""Controllo accessi JESAP — punto unico di verita'.

Per entrare nel CRM servono **entrambe** le condizioni:

1. indirizzo istituzionale ``@jesap.it`` di cui l'utente ha dimostrato il
   possesso (ha cliccato un link firmato ricevuto su quella casella);
2. presenza nel registro SOCI con ``STATUS='Associato'`` e matricola non
   sospesa.

L'email da sola non basta: un ex socio con casella ancora attiva viene
escluso dalla condizione 2. Il registro da solo non basta: chi non ha
dimostrato il possesso della casella viene escluso dalla condizione 1.

Il possesso dell'email e' registrato con l'appartenenza al gruppo Django
``Email verificata`` (tabelle ``auth_group``/``auth_user_groups``, nessuna
modifica di schema). I 20 account creati prima di questo controllo non sono
nel gruppo: per loro l'accesso e' chiuso finche' non ri-verificano.

Fail-closed: qualunque errore nella lettura del registro SOCI nega l'accesso.
"""
from __future__ import annotations

import logging
from typing import NamedTuple

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.db import DatabaseError
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

log = logging.getLogger(__name__)

DOMINIO_ISTITUZIONALE = 'jesap.it'
GRUPPO_EMAIL_VERIFICATA = 'Email verificata'

# Motivi di diniego. Solo EMAIL_NON_VERIFICATA e' recuperabile dall'utente.
ANONIMO = 'anonimo'
OK = 'ok'
ACCESSO_EMERGENZA = 'accesso_emergenza'
INATTIVO = 'utente_disattivato'
EMAIL_ASSENTE = 'email_assente'
EMAIL_NON_ISTITUZIONALE = 'email_non_istituzionale'
EMAIL_NON_VERIFICATA = 'email_non_verificata'
NON_NEL_REGISTRO = 'non_presente_nel_registro_soci'
NON_ASSOCIATO = 'status_non_associato'
SOCIO_SOSPESO = 'matricola_sospesa'
REGISTRO_NON_VERIFICABILE = 'registro_soci_non_verificabile'

# Messaggi mostrati all'utente: volutamente generici, non rivelano se
# l'account esiste, se e' un ex socio o se la casella e' nota.
_MSG_GENERICO = (
    'Accesso non autorizzato. Il CRM è riservato ai soci in carica: '
    'se ritieni che sia un errore, contatta il CdA.'
)
MESSAGGI = {
    EMAIL_NON_VERIFICATA: (
        'Devi confermare il possesso della tua casella @jesap.it prima di '
        'accedere.'
    ),
    REGISTRO_NON_VERIFICABILE: (
        'Verifica degli accessi momentaneamente non disponibile. Riprova '
        'tra qualche minuto.'
    ),
}


class Esito(NamedTuple):
    ok: bool
    motivo: str
    socio: object = None

    @property
    def messaggio(self) -> str:
        return MESSAGGI.get(self.motivo, _MSG_GENERICO)


def email_istituzionale(email: str | None) -> bool:
    """True se l'indirizzo e' nel dominio istituzionale."""
    email = (email or '').strip().lower()
    return bool(email) and email.rpartition('@')[2] == DOMINIO_ISTITUZIONALE


def email_verificata(user) -> bool:
    """True se l'utente ha dimostrato il possesso della casella.

    Non guarda il dominio ne' il campo email in se': guarda l'appartenenza al
    gruppo, che viene concessa solo dopo il click su un link firmato inviato a
    quell'indirizzo.
    """
    try:
        return user.groups.filter(name=GRUPPO_EMAIL_VERIFICATA).exists()
    except DatabaseError:
        return False


def segna_email_verificata(user) -> None:
    """Registra il possesso della casella (chiamata solo dopo il click)."""
    from django.contrib.auth.models import Group

    gruppo, _ = Group.objects.get_or_create(name=GRUPPO_EMAIL_VERIFICATA)
    user.groups.add(gruppo)


def _usernames_emergenza() -> frozenset:
    """Lista di emergenza normalizzata a minuscole.

    `settings` la minuscola gia'; qui si normalizza comunque, per non
    dipendere da come la variabile viene costruita.
    """
    grezza = getattr(settings, 'ACCESSO_EMERGENZA_USERNAMES', ()) or ()
    return frozenset(v.strip().lower() for v in grezza if v and v.strip())


def emergenza_ammessa(user) -> bool:
    """True se `user` e' un superuser esplicitamente in lista di emergenza.

    Il confronto e' case-insensitive, come l'autenticazione: il backend
    `EmailOrUsernameModelBackend` cerca con `username__iexact`. Confrontare
    l'username grezzo contro una lista minuscolata rendeva l'accesso di
    emergenza inefficace per qualunque username con una maiuscola.

    Se due account differiscono solo per maiuscole, l'identita' e' ambigua:
    l'accesso di emergenza viene NEGATO invece di indovinare quale dei due
    autorizzare. Fail-closed anche su errore del database.
    """
    lista = _usernames_emergenza()
    if not lista:
        return False
    if not getattr(user, 'is_superuser', False):
        return False
    nome = (user.get_username() or '').strip().lower()
    if not nome or nome not in lista:
        return False
    try:
        omonimi = type(user)._default_manager.filter(username__iexact=nome).count()
    except DatabaseError:
        log.exception('accesso di emergenza: registro utenti non leggibile')
        return False
    if omonimi > 1:
        log.warning('accesso di emergenza NEGATO: %d account con username '
                    'equivalente a meno delle maiuscole', omonimi)
        return False
    return True


def socio_autorizzato(email: str):
    """Socio del registro abilitato all'accesso, oppure un motivo di diniego.

    Ritorna ``(socio, None)`` se autorizzato, ``(None, motivo)`` altrimenti.
    Fail-closed su qualunque errore del database.
    """
    from .models import Soci

    email = (email or '').strip()
    if not email:
        return None, EMAIL_ASSENTE
    try:
        presenti = list(
            Soci.objects.filter(email_jesap__iexact=email).order_by('id')[:20]
        )
    except DatabaseError:
        log.warning('accesso: registro SOCI non leggibile, accesso negato')
        return None, REGISTRO_NON_VERIFICABILE

    if not presenti:
        return None, NON_NEL_REGISTRO

    sospesi = getattr(settings, 'SOCI_SOSPESI', frozenset())
    associati = [s for s in presenti if (s.status or '').strip().lower() == 'associato']
    if not associati:
        return None, NON_ASSOCIATO
    ammessi = [s for s in associati if s.id not in sospesi]
    if not ammessi:
        return None, SOCIO_SOSPESO
    return ammessi[0], None


def valuta_accesso(user) -> Esito:
    """Esito del controllo accessi per `user`. Unico punto di decisione."""
    if not getattr(user, 'is_authenticated', False):
        return Esito(False, ANONIMO)
    if not user.is_active:
        return Esito(False, INATTIVO)

    # Accesso amministrativo di emergenza: vedi ACCESSO_EMERGENZA.md.
    if emergenza_ammessa(user):
        log.warning('accesso di emergenza usato da un superuser')
        return Esito(True, ACCESSO_EMERGENZA)

    email = (user.email or '').strip()
    if not email:
        return Esito(False, EMAIL_ASSENTE)
    if not email_istituzionale(email):
        return Esito(False, EMAIL_NON_ISTITUZIONALE)
    if not email_verificata(user):
        return Esito(False, EMAIL_NON_VERIFICATA)

    socio, motivo = socio_autorizzato(email)
    if motivo:
        return Esito(False, motivo)
    return Esito(True, OK, socio)


# ════════════════════════════════════════════════════════════════════════
#  Middleware: il controllo vale per OGNI richiesta, non per i soli view
#  decorati. Chiude anche le sessioni aperte prima della revoca.
# ════════════════════════════════════════════════════════════════════════

# Percorsi raggiungibili senza essere un socio autorizzato. Tutto il resto e'
# protetto, admin Django compreso.
PREFISSI_LIBERI = (
    '/login/',
    '/logout/',
    '/register/',
    '/verifica-email/',
    '/password-reset/',
    '/reset/',
    '/static/',
    '/healthz',
)

# Percorsi che rispondono in JSON: niente redirect, 403 secco.
PREFISSI_API = ('/recruitment/api/',)


def _libero(path: str) -> bool:
    return any(path.startswith(p) for p in PREFISSI_LIBERI)


class ControlloAccessoMiddleware:
    """Nega ogni richiesta autenticata che non superi `valuta_accesso`."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is None or not getattr(user, 'is_authenticated', False):
            return self.get_response(request)

        path = request.path
        esito = valuta_accesso(user)
        if esito.ok:
            # Unica sorgente: il socio deciso qui alimenta anche la cache di
            # permissions.get_socio, cosi' la query non viene rifatta.
            from .permissions import _CACHE_ATTR

            request.jesap_accesso = esito
            setattr(user, _CACHE_ATTR, esito.socio)
            return self.get_response(request)

        if any(path.startswith(p) for p in PREFISSI_API):
            # Endpoint a token: la sessione non deve mai valere come credenziale.
            return JsonResponse({'error': 'non autorizzato'}, status=403)

        if esito.motivo == EMAIL_NON_VERIFICATA:
            # Recuperabile: non chiudo la sessione, mando alla verifica.
            if _libero(path):
                return self.get_response(request)
            messages.info(request, esito.messaggio)
            return redirect(reverse('verifica_email'))

        if _libero(path):
            return self.get_response(request)

        # Revoca: la sessione esistente non vale piu'.
        logout(request)
        messages.error(request, esito.messaggio)
        return redirect(reverse('login'))
