"""Controllo accessi: email istituzionale verificata E socio Associato.

Entrambe le condizioni sono necessarie. I test coprono i casi richiesti:
socio in carica, ex socio con casella ancora attiva, utente assente dal
registro, email non istituzionale, email non verificata, sessione aperta e
poi revocata, endpoint API, registrazione sospesa, assenza di scorciatoie
per staff/superuser e comportamento fail-closed.
"""
import json

import pytest
from django.contrib.auth import get_user_model
from django.core import mail, signing
from django.db import DatabaseError
from django.test import override_settings
from django.urls import reverse

from dashboard import accesso as acc
from dashboard.models import Soci
from dashboard.tests.helpers import abilita_accesso

User = get_user_model()
PWD = 'Pwd!1234'

_ids = iter(range(7000, 7999))


def _socio(nome, cognome, status='Associato', ruolo='Junior Consultant'):
    s = Soci(id=next(_ids), nome_1=nome, cognome=cognome, ruolo=ruolo,
             area_di_appartenenza='BD', status=status)
    s.save()
    return s


def _utente(socio=None, email=None, verificata=True, **kw):
    email = email or socio.email_jesap
    u = User.objects.create_user(
        username=kw.pop('username', email.split('@')[0]),
        email=email, password=PWD, **kw)
    if verificata:
        abilita_accesso(u)
    return u


# ════════════════════════════════════════════════════════════════════════
#  1. Socio in carica con email verificata: entra
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_socio_associato_con_email_verificata_accede(client):
    u = _utente(_socio('Anna', 'Verdi'))
    assert acc.valuta_accesso(u).ok is True
    assert client.post(reverse('login'),
                       {'username': u.email, 'password': PWD}).status_code == 302
    assert client.get(reverse('home')).status_code == 200


# ════════════════════════════════════════════════════════════════════════
#  2. Ex socio con casella @jesap.it ancora attiva: escluso
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize('status', ['Alumnus', 'Dimissionario', '', None])
def test_ex_socio_con_email_attiva_escluso(client, status):
    u = _utente(_socio('Bruno', 'Neri', status=status))
    esito = acc.valuta_accesso(u)
    assert esito.ok is False
    assert esito.motivo == acc.NON_ASSOCIATO
    # L'email istituzionale da sola non autorizza.
    assert acc.email_istituzionale(u.email) and acc.email_verificata(u)
    r = client.post(reverse('login'), {'username': u.email, 'password': PWD})
    assert r.status_code == 200                      # nessun redirect: login negato
    assert '_auth_user_id' not in client.session     # nessuna sessione creata
    assert client.get(reverse('home')).status_code == 302


@pytest.mark.django_db
def test_matricola_sospesa_esclusa(client):
    s = _socio('Carla', 'Blu')
    u = _utente(s)
    with override_settings(SOCI_SOSPESI=frozenset({s.id})):
        esito = acc.valuta_accesso(u)
        assert esito.ok is False and esito.motivo == acc.SOCIO_SOSPESO
        client.force_login(u)
        assert client.get(reverse('home')).status_code == 302


# ════════════════════════════════════════════════════════════════════════
#  3. Utente assente dal registro SOCI
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_utente_non_nel_registro_escluso(client):
    u = _utente(email='fantasma@jesap.it', username='fantasma')
    esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo == acc.NON_NEL_REGISTRO
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 302


# ════════════════════════════════════════════════════════════════════════
#  4. Email non istituzionale
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize('email', [
    'tizio@gmail.com',
    'tizio@jesap.it.evil.com',
    'tizio@sub.jesap.it',
    'tizio@JESAP.IT.co',
])
def test_email_non_istituzionale_esclusa(client, email):
    assert acc.email_istituzionale(email) is False
    u = _utente(email=email, username=email.split('@')[0] + '.x')
    esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo == acc.EMAIL_NON_ISTITUZIONALE
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 302


@pytest.mark.django_db
def test_dominio_istituzionale_accettato_case_insensitive():
    assert acc.email_istituzionale('Mario.Rossi@JESAP.IT') is True
    assert acc.email_istituzionale('') is False
    assert acc.email_istituzionale(None) is False


# ════════════════════════════════════════════════════════════════════════
#  5. Email istituzionale NON verificata: non basta il dominio
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_email_non_verificata_non_accede(client):
    u = _utente(_socio('Dario', 'Rosa'), verificata=False)
    esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo == acc.EMAIL_NON_VERIFICATA
    # Login consentito ma confinato alla pagina di verifica.
    r = client.post(reverse('login'), {'username': u.email, 'password': PWD})
    assert r.status_code == 302 and r.url == reverse('verifica_email')
    assert client.get(reverse('home')).status_code == 302
    assert client.get(reverse('home')).url == reverse('verifica_email')


@pytest.mark.django_db
def test_verifica_email_completa_lo_sblocco(client):
    u = _utente(_socio('Elsa', 'Gialli'), verificata=False)
    client.force_login(u)
    mail.outbox.clear()
    assert client.post(reverse('verifica_email')).status_code == 302
    assert len(mail.outbox) == 1 and mail.outbox[0].to == [u.email]

    token = signing.TimestampSigner(salt='jesap.verifica-email').sign(
        f'{u.pk}:{u.email}')
    r = client.get(reverse('verifica_email_conferma', args=[token]))
    assert r.status_code == 302 and r.url == reverse('home')
    assert acc.valuta_accesso(User.objects.get(pk=u.pk)).ok is True


@pytest.mark.django_db
def test_token_di_verifica_di_un_altro_utente_rifiutato(client):
    vittima = _utente(_socio('Fabio', 'Viola'), verificata=False)
    attaccante = _utente(_socio('Gino', 'Grigi'), verificata=False)
    token = signing.TimestampSigner(salt='jesap.verifica-email').sign(
        f'{vittima.pk}:{vittima.email}')
    client.force_login(attaccante)
    r = client.get(reverse('verifica_email_conferma', args=[token]))
    assert r.status_code == 302 and r.url == reverse('verifica_email')
    assert acc.email_verificata(User.objects.get(pk=attaccante.pk)) is False


@pytest.mark.django_db
def test_verifica_email_non_sblocca_un_ex_socio(client):
    u = _utente(_socio('Ivo', 'Marroni', status='Alumnus'), verificata=False)
    client.force_login(u)
    token = signing.TimestampSigner(salt='jesap.verifica-email').sign(
        f'{u.pk}:{u.email}')
    r = client.get(reverse('verifica_email_conferma', args=[token]))
    # Email confermata, ma il registro non autorizza: fuori.
    assert r.status_code == 302 and r.url == reverse('login')
    assert '_auth_user_id' not in client.session


# ════════════════════════════════════════════════════════════════════════
#  6. Sessione aperta e poi revocata
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_sessione_aperta_viene_chiusa_dopo_la_revoca(client):
    s = _socio('Luca', 'Azzurri')
    u = _utente(s)
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 200

    # Revoca nel registro ufficiale, a sessione aperta.
    s.status = 'Alumnus'
    s.save()

    r = client.get(reverse('home'))
    assert r.status_code == 302 and r.url == reverse('login')
    assert '_auth_user_id' not in client.session      # sessione chiusa


@pytest.mark.django_db
def test_utente_disattivato_con_sessione_aperta_escluso(client):
    u = _utente(_socio('Mara', 'Bianchi'))
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 200
    u.is_active = False
    u.save(update_fields=['is_active'])
    assert client.get(reverse('home')).status_code == 302


# ════════════════════════════════════════════════════════════════════════
#  7. Endpoint API: la sessione non vale come credenziale
# ════════════════════════════════════════════════════════════════════════

def _post_api(client, token=None, sessione=False):
    kw = {}
    if token is not None:
        kw['HTTP_AUTHORIZATION'] = f'Bearer {token}'
    return client.post(reverse('rec_api_candidature'),
                       data=json.dumps({'risposta': {}}),
                       content_type='application/json', **kw)


@pytest.mark.django_db
def test_api_senza_token_401(client):
    assert _post_api(client).status_code == 401


@pytest.mark.django_db
def test_api_token_sbagliato_401(client):
    assert _post_api(client, token='token-errato').status_code == 401


@pytest.mark.django_db
def test_api_token_giusto_non_richiede_sessione(client):
    # 409 = token accettato, manca una sessione di recruitment aperta.
    assert _post_api(client, token='test-token').status_code == 409


@pytest.mark.django_db
def test_api_sessione_di_revocato_403_json(client):
    s = _socio('Nina', 'Corallo')
    u = _utente(s)
    client.force_login(u)
    s.status = 'Alumnus'
    s.save()
    r = _post_api(client)          # solo sessione, nessun token
    assert r.status_code == 403
    assert r['Content-Type'].startswith('application/json')
    assert json.loads(r.content)['error'] == 'non autorizzato'


# ════════════════════════════════════════════════════════════════════════
#  8. Registrazione sospesa per default
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_registrazione_sospesa_per_default(client):
    s = _socio('Olga', 'Perla')
    r = client.get(reverse('register_step1'))
    assert r.status_code == 200
    assert '<form method="POST"' not in r.content.decode()
    mail.outbox.clear()
    client.post(reverse('register_step1'), {'email': s.email_jesap})
    assert mail.outbox == []
    assert User.objects.filter(email__iexact=s.email_jesap).exists() is False


@pytest.mark.django_db
@override_settings(REGISTRAZIONI_APERTE=True)
def test_registrazione_aperta_solo_per_soci_associati(client):
    attivo = _socio('Piero', 'Rubino')
    ex = _socio('Rita', 'Ambra', status='Alumnus')
    mail.outbox.clear()
    client.post(reverse('register_step1'), {'email': attivo.email_jesap})
    assert len(mail.outbox) == 1
    mail.outbox.clear()
    client.post(reverse('register_step1'), {'email': ex.email_jesap})
    assert mail.outbox == []


@pytest.mark.django_db
@override_settings(REGISTRAZIONI_APERTE=True)
def test_registrazione_segna_email_verificata(client):
    s = _socio('Sara', 'Topazio')
    token = signing.TimestampSigner().sign(s.email_jesap)
    r = client.post(reverse('register_step2', args=[token]),
                    {'password': 'Nuova!1234', 'password_confirm': 'Nuova!1234'})
    assert r.status_code == 302
    u = User.objects.get(email__iexact=s.email_jesap)
    assert acc.email_verificata(u) is True
    assert acc.valuta_accesso(u).ok is True


@pytest.mark.django_db
def test_token_di_registrazione_non_vale_a_registrazioni_chiuse(client):
    s = _socio('Tino', 'Zaffiro')
    token = signing.TimestampSigner().sign(s.email_jesap)
    r = client.post(reverse('register_step2', args=[token]),
                    {'password': 'Nuova!1234', 'password_confirm': 'Nuova!1234'})
    assert r.status_code == 302 and r.url == reverse('login')
    assert User.objects.filter(email__iexact=s.email_jesap).exists() is False


# ════════════════════════════════════════════════════════════════════════
#  Nessuna scorciatoia: staff, superuser, endpoint alternativi, admin
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize('flag', ['is_staff', 'is_superuser'])
@pytest.mark.parametrize('rotta', ['home', 'progetti', 'soci', 'partnerships',
                                   'tasks', 'credenziali', 'rec_home'])
def test_staff_e_superuser_senza_socio_non_bypassano(client, flag, rotta):
    u = _utente(email='root@jesap.it', username=f'root.{flag}',
                **{flag: True, 'is_staff': True})
    client.force_login(u)
    r = client.get(reverse(rotta))
    assert r.status_code == 302 and r.url == reverse('login')


@pytest.mark.django_db
def test_admin_django_non_bypassa(client):
    u = _utente(email='root2@jesap.it', username='root2',
                is_staff=True, is_superuser=True)
    client.force_login(u)
    r = client.get('/admin/')
    assert r.status_code == 302 and r.url == reverse('login')


@pytest.mark.django_db
def test_pagine_libere_restano_raggiungibili(client):
    u = _utente(email='root3@jesap.it', username='root3')
    client.force_login(u)
    for url in (reverse('login'), reverse('register_step1'), '/healthz'):
        assert client.get(url).status_code in (200, 302)


# ════════════════════════════════════════════════════════════════════════
#  Accesso amministrativo di emergenza: solo se dichiarato in env
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_emergenza_disattivata_per_default(client):
    u = _utente(email='sos@jesap.it', username='sos',
                is_staff=True, is_superuser=True)
    assert acc.valuta_accesso(u).ok is False


@pytest.mark.django_db
def test_emergenza_solo_per_superuser_dichiarato(client):
    sup = _utente(email='sos2@jesap.it', username='sos2',
                  is_staff=True, is_superuser=True)
    normale = _utente(email='sos3@jesap.it', username='sos3')
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=frozenset({'sos2', 'sos3'})):
        esito = acc.valuta_accesso(sup)
        assert esito.ok is True and esito.motivo == acc.ACCESSO_EMERGENZA
        # Non superuser: la dichiarazione non basta.
        assert acc.valuta_accesso(normale).ok is False


# ════════════════════════════════════════════════════════════════════════
#  Fail-closed: registro non verificabile => accesso negato
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_registro_non_leggibile_nega_accesso(client, monkeypatch):
    u = _utente(_socio('Ugo', 'Quarzo'))
    assert acc.valuta_accesso(u).ok is True

    def esplodi(*a, **k):
        raise DatabaseError('registro non raggiungibile')

    monkeypatch.setattr(Soci.objects, 'filter', esplodi)
    esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo == acc.REGISTRO_NON_VERIFICABILE

    client.force_login(u)
    monkeypatch.setattr(Soci.objects, 'filter', esplodi)
    assert client.get(reverse('home')).status_code == 302


@pytest.mark.django_db
def test_gruppo_non_leggibile_nega_accesso(monkeypatch):
    u = _utente(_socio('Vera', 'Rame'))

    class GruppiRotti:
        def filter(self, *a, **k):
            raise DatabaseError('gruppi non leggibili')

    monkeypatch.setattr(type(u), 'groups', property(lambda self: GruppiRotti()))
    assert acc.email_verificata(u) is False
    assert acc.valuta_accesso(u).motivo == acc.EMAIL_NON_VERIFICATA


# ════════════════════════════════════════════════════════════════════════
#  La verifica segue l'indirizzo, non l'account
# ════════════════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_cambio_email_revoca_la_verifica(client):
    s = _socio('Zeno', 'Onice')
    u = _utente(s)
    assert acc.valuta_accesso(u).ok is True

    # Cambio dell'indirizzo (admin Django, shell, management command).
    u.email = 'altro.indirizzo@jesap.it'
    u.save()
    u.refresh_from_db()
    assert acc.email_verificata(u) is False
    assert acc.valuta_accesso(u).motivo == acc.EMAIL_NON_VERIFICATA


@pytest.mark.django_db
def test_salvataggi_che_non_toccano_email_non_revocano(client):
    u = _utente(_socio('Yuri', 'Giada'))
    u.first_name = 'Yuri'
    u.save()
    u.refresh_from_db()
    assert acc.email_verificata(u) is True
    assert acc.valuta_accesso(u).ok is True


# ════════════════════════════════════════════════════════════════════════
#  9. Esclusione per matricola: lista completa di sospensioni
#
#  Verifica che una lista di sospensione piena (nove matricole, la
#  dimensione del caso reale) sia parsata come in `setup/settings.py` e
#  applicata su login, sessioni gia' aperte, account staff e superuser,
#  richieste protette, endpoint API e registrazione.
#
#  Le matricole qui sono fittizie: l'elenco reale vive solo nella variabile
#  d'ambiente SOCI_SOSPESI e nel file di lavoro fuori dal repository, che e'
#  pubblico. Nessun dato personale nei test.
# ════════════════════════════════════════════════════════════════════════

MATRICOLE_SOSPESE = [90010001, 90010002, 90010003, 90010004, 90010005,
                     90010006, 90010007, 90010008, 90010009]
MATRICOLA_LIBERA = 90019999

# Stringa nella stessa forma della variabile d'ambiente di produzione.
SOSPESI_ENV = ','.join(str(m) for m in MATRICOLE_SOSPESE)


def _sospesi_da_env(valore=SOSPESI_ENV):
    """Parsing identico a quello di setup/settings.py."""
    return frozenset(
        int(x) for x in (v.strip() for v in valore.split(',')) if x.isdigit()
    )


def _socio_matricola(matricola, nome='Socio', cognome='Prova'):
    s = Soci(id=matricola, nome_1=nome, cognome=f'{cognome}{matricola}',
             ruolo='Junior Consultant', area_di_appartenenza='BD',
             status='Associato')
    s.save()
    return s


def test_lista_di_sospensione_parsata_correttamente():
    sospesi = _sospesi_da_env()
    assert sospesi == set(MATRICOLE_SOSPESE)
    assert len(sospesi) == 9
    # Spazi, voci vuote e valori non numerici non rompono il parsing.
    assert _sospesi_da_env(' 90010001 , ,90010002, abc ') == {90010001, 90010002}
    # Lista vuota: nessuna sospensione, non un blocco totale.
    assert _sospesi_da_env('') == frozenset()


@pytest.mark.django_db
@pytest.mark.parametrize('matricola', MATRICOLE_SOSPESE)
def test_matricola_in_lista_esclusa_anche_se_associato(client, matricola):
    """Associato nel registro + email verificata, ma matricola sospesa."""
    u = _utente(_socio_matricola(matricola))
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        esito = acc.valuta_accesso(u)
        assert esito.ok is False and esito.motivo == acc.SOCIO_SOSPESO
        # login negato, nessuna sessione creata
        r = client.post(reverse('login'), {'username': u.email, 'password': PWD})
        assert r.status_code == 200
        assert '_auth_user_id' not in client.session
        # sessione forzata: la richiesta protetta viene comunque respinta
        client.force_login(u)
        assert client.get(reverse('home')).status_code == 302
        assert '_auth_user_id' not in client.session


@pytest.mark.django_db
def test_matricola_fuori_lista_non_toccata(client):
    """La sospensione colpisce solo le matricole elencate."""
    u = _utente(_socio_matricola(MATRICOLA_LIBERA))
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        assert acc.valuta_accesso(u).ok is True
        client.force_login(u)
        assert client.get(reverse('home')).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize('flag', ['is_staff', 'is_superuser'])
def test_sospensione_senza_bypass_per_staff_e_superuser(client, flag):
    u = _utente(_socio_matricola(MATRICOLE_SOSPESE[0]), **{flag: True})
    with override_settings(SOCI_SOSPESI=_sospesi_da_env(),
                           ACCESSO_EMERGENZA_USERNAMES=frozenset()):
        assert acc.valuta_accesso(u).motivo == acc.SOCIO_SOSPESO
        client.force_login(u)
        assert client.get(reverse('home')).status_code == 302
        assert client.get('/admin/').status_code in (302, 403)


@pytest.mark.django_db
def test_sospensione_chiude_una_sessione_gia_aperta(client):
    u = _utente(_socio_matricola(MATRICOLE_SOSPESE[1]))
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 200     # prima: dentro
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        r = client.get(reverse('home'))
        assert r.status_code == 302 and r.url == reverse('login')
        assert '_auth_user_id' not in client.session


@pytest.mark.django_db
def test_api_con_sola_sessione_di_sospeso_403(client):
    u = _utente(_socio_matricola(MATRICOLE_SOSPESE[2]))
    client.force_login(u)
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        r = _post_api(client)
        assert r.status_code == 403
        assert json.loads(r.content)['error'] == 'non autorizzato'


@pytest.mark.django_db
@override_settings(REGISTRAZIONI_APERTE=True)
def test_sospeso_non_puo_registrarsi(client):
    s = _socio_matricola(MATRICOLE_SOSPESE[3])
    mail.outbox.clear()
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        client.post(reverse('register_step1'), {'email': s.email_jesap})
    assert mail.outbox == []
    assert User.objects.filter(email__iexact=s.email_jesap).exists() is False


@pytest.mark.django_db
def test_sospensione_per_matricola_non_per_omonimia(client):
    """La chiave e' la matricola: un omonimo con matricola diversa entra.

    Serve per il caso delle matricole duplicate nel foglio soci: la
    sospensione segue la chiave primaria del registro, non il nome.
    """
    sospeso = _socio_matricola(MATRICOLE_SOSPESE[4], nome='Omonimo')
    libero = _socio_matricola(MATRICOLA_LIBERA, nome='Omonimo')
    with override_settings(SOCI_SOSPESI=_sospesi_da_env()):
        assert acc.valuta_accesso(_utente(sospeso)).motivo == acc.SOCIO_SOSPESO
        assert acc.valuta_accesso(_utente(libero)).ok is True


# ════════════════════════════════════════════════════════════════════════
#  10. Accesso di emergenza: normalizzazione delle maiuscole
#
#  La lista arriva da env minuscolata da settings.py. Prima della correzione
#  il confronto usava l'username grezzo, quindi un account con una sola
#  maiuscola non corrispondeva mai e l'accesso di emergenza era inefficace
#  proprio quando serviva. Il confronto e' ora case-insensitive, come
#  l'autenticazione (EmailOrUsernameModelBackend usa username__iexact), ma
#  rifiuta i casi ambigui.
# ════════════════════════════════════════════════════════════════════════

def _lista_env(valore):
    """Costruisce la lista come fa setup/settings.py: strip + lower."""
    return frozenset(v.strip().lower() for v in valore.split(',') if v.strip())


def _superuser(username, **kw):
    kw.setdefault('is_superuser', True)
    kw.setdefault('is_staff', True)
    return User.objects.create_user(
        username=username, email='fuori.registro@esempio.it', password=PWD, **kw)


@pytest.mark.django_db
@pytest.mark.parametrize('username', ['sosadmin', 'SosAdmin', 'SOSADMIN', 'SoSaDmIn'])
def test_emergenza_indipendente_dalle_maiuscole(username):
    """Qualunque combinazione di maiuscole dell'username dichiarato entra."""
    u = _superuser(username)
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('SosAdmin')):
        esito = acc.valuta_accesso(u)
    assert esito.ok is True and esito.motivo == acc.ACCESSO_EMERGENZA


@pytest.mark.django_db
def test_emergenza_non_ammette_username_diverso():
    """La normalizzazione non allarga la lista: un altro username resta fuori."""
    u = _superuser('altroadmin')
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('sosadmin')):
        esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo != acc.ACCESSO_EMERGENZA


@pytest.mark.django_db
def test_emergenza_non_ammette_prefissi_o_sottostringhe():
    """Nessun match parziale: il confronto e' sull'intero username."""
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('sosadmin')):
        for nome in ('sosadmin2', 'xsosadmin', 'sosadmi', 'sos'):
            u = _superuser(nome)
            esito = acc.valuta_accesso(u)
            assert esito.motivo != acc.ACCESSO_EMERGENZA, nome


@pytest.mark.django_db
def test_emergenza_richiede_superuser():
    """Essere in lista non basta: senza is_superuser non si entra."""
    u = _superuser('sosadmin', is_superuser=False)
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('sosadmin')):
        esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo != acc.ACCESSO_EMERGENZA


@pytest.mark.django_db
def test_emergenza_non_riattiva_un_account_disattivato():
    """is_active=False viene valutato prima di tutto il resto."""
    u = _superuser('sosadmin', is_active=False)
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('sosadmin')):
        esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo == acc.INATTIVO


@pytest.mark.django_db
def test_emergenza_negata_se_due_account_differiscono_solo_per_maiuscole():
    """Identita' ambigua: si nega, non si indovina quale autorizzare."""
    minuscolo = _superuser('sosadmin')
    maiuscolo = User.objects.create_user(
        username='SosAdmin', email='altro@esempio.it', password=PWD,
        is_superuser=True, is_staff=True)
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=_lista_env('sosadmin')):
        for u in (minuscolo, maiuscolo):
            esito = acc.valuta_accesso(u)
            assert esito.ok is False, u.get_username()
            assert esito.motivo != acc.ACCESSO_EMERGENZA


@pytest.mark.django_db
def test_emergenza_vuota_non_ammette_nessuno():
    """Default: lista vuota, nessuna eccezione per nessuno."""
    u = _superuser('sosadmin')
    with override_settings(ACCESSO_EMERGENZA_USERNAMES=frozenset()):
        esito = acc.valuta_accesso(u)
    assert esito.ok is False and esito.motivo != acc.ACCESSO_EMERGENZA


@pytest.mark.django_db
def test_emergenza_non_scavalca_la_sospensione_di_un_socio(client):
    """Un socio sospeso NON diventa accessibile perche' l'username somiglia
    a uno della lista: l'accesso ordinario resta chiuso."""
    socio = _socio_matricola(MATRICOLE_SOSPESE[0], nome='Sospeso')
    u = _utente(socio)                      # non superuser, email verificata
    with override_settings(SOCI_SOSPESI=_sospesi_da_env(),
                           ACCESSO_EMERGENZA_USERNAMES=_lista_env(
                               u.get_username().upper())):
        esito = acc.valuta_accesso(u)
        assert esito.ok is False and esito.motivo == acc.SOCIO_SOSPESO
        client.force_login(u)
        assert client.get(reverse('home')).status_code == 302


# ════════════════════════════════════════════════════════════════════════
#  11. Sospensione dopo la verifica dell'email
#
#  La verifica della casella non apre alcuna breccia: sospendere una
#  matricola chiude l'accesso anche a chi ha gia' dimostrato il possesso
#  dell'email e ha una sessione aperta. Dati sintetici.
# ════════════════════════════════════════════════════════════════════════

MATRICOLA_PROVA = 90020001


@pytest.mark.django_db
def test_sospensione_regge_dopo_verifica_email(client):
    socio = _socio_matricola(MATRICOLA_PROVA, nome='Prova')
    u = User.objects.create_user(username='u.prova', email=socio.email_jesap,
                                password=PWD)

    # 1. casella non confermata -> fuori
    assert acc.valuta_accesso(u).motivo == acc.EMAIL_NON_VERIFICATA

    # 2. casella confermata, matricola libera -> dentro
    acc.segna_email_verificata(u)
    assert acc.email_verificata(u) is True
    assert acc.valuta_accesso(u).ok is True
    client.force_login(u)
    assert client.get(reverse('home')).status_code == 200

    # 3. stessa casella, verifica ancora valida, matricola sospesa -> fuori
    with override_settings(SOCI_SOSPESI=frozenset({MATRICOLA_PROVA})):
        assert acc.email_verificata(u) is True
        esito = acc.valuta_accesso(u)
        assert esito.ok is False and esito.motivo == acc.SOCIO_SOSPESO
        assert client.get(reverse('home')).status_code == 302
        assert '_auth_user_id' not in client.session
        r = client.post(reverse('login'), {'username': u.email, 'password': PWD})
        assert r.status_code == 200 and '_auth_user_id' not in client.session
        assert client.get('/admin/').status_code in (302, 403)

    # 4. il registro SOCI non e' stato toccato
    socio.refresh_from_db()
    assert socio.status == 'Associato'
