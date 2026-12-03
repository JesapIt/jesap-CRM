"""Diagnosi e revoca degli accessi al CRM.

    manage.py accessi                        # report in SOLA LETTURA
    manage.py accessi --revoca <username> --conferma
    manage.py accessi --revoca-tutte-le-sessioni --conferma

Il report non modifica nulla. La revoca chiude le sessioni dell'utente e lo
disattiva (`is_active=False`): non tocca mai il registro SOCI, che resta la
fonte ufficiale e va aggiornato nel foglio, non da qui.
"""
from collections import Counter

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from dashboard import accesso as acc


def _sessioni_di(user):
    """Sessioni non scadute che appartengono a `user`."""
    trovate = []
    for s in Session.objects.filter(expire_date__gt=timezone.now()):
        try:
            if s.get_decoded().get('_auth_user_id') == str(user.pk):
                trovate.append(s)
        except Exception:  # noqa: BLE001  sessione illeggibile: la ignoro
            continue
    return trovate


class Command(BaseCommand):
    help = 'Report degli accessi e revoca controllata. Default: sola lettura.'

    def add_arguments(self, parser):
        parser.add_argument('--revoca', metavar='USERNAME',
                            help='disattiva l utente e chiude le sue sessioni')
        parser.add_argument('--revoca-tutte-le-sessioni', action='store_true',
                            help='chiude le sessioni di tutti i non autorizzati')
        parser.add_argument('--conferma', action='store_true',
                            help='obbligatorio per qualunque scrittura')

    def handle(self, *args, **o):
        User = get_user_model()
        if o['revoca']:
            return self._revoca(User, o['revoca'], o['conferma'])
        if o['revoca_tutte_le_sessioni']:
            return self._revoca_sessioni(User, o['conferma'])
        return self._report(User)

    # ── sola lettura ────────────────────────────────────────────────────
    def _report(self, User):
        conta = Counter()
        righe = []
        for u in User.objects.order_by('username'):
            esito = acc.valuta_accesso(u)
            conta[esito.motivo] += 1
            righe.append((u.get_username(), esito.ok, esito.motivo,
                          len(_sessioni_di(u))))
        larghezza = max((len(r[0]) for r in righe), default=8)
        self.stdout.write(f'{"username".ljust(larghezza)}  esito  motivo'
                          f'                            sessioni')
        for nome, ok, motivo, n in righe:
            self.stdout.write(f'{nome.ljust(larghezza)}  '
                              f'{"OK   " if ok else "NEGA "}  '
                              f'{motivo.ljust(32)}  {n}')
        self.stdout.write('')
        for motivo, n in conta.most_common():
            self.stdout.write(f'  {motivo}: {n}')
        self.stdout.write(self.style.WARNING(
            'Sola lettura: nessuna modifica eseguita. Il registro SOCI non '
            'e stato toccato.'))

    # ── scritture, solo con --conferma ──────────────────────────────────
    def _revoca(self, User, username, conferma):
        u = User.objects.filter(username__iexact=username).first()
        if u is None:
            raise CommandError(f'utente non trovato: {username}')
        sessioni = _sessioni_di(u)
        if not conferma:
            raise CommandError(
                f'{u.get_username()}: {len(sessioni)} sessioni attive, '
                f'is_active={u.is_active}. Ripeti con --conferma per revocare.')
        for s in sessioni:
            s.delete()
        u.is_active = False
        u.save(update_fields=['is_active'])
        self.stdout.write(self.style.SUCCESS(
            f'{u.get_username()}: disattivato, {len(sessioni)} sessioni chiuse. '
            f'Registro SOCI non modificato.'))

    def _revoca_sessioni(self, User, conferma):
        bersagli = [u for u in User.objects.all() if not acc.valuta_accesso(u).ok]
        totale = sum(len(_sessioni_di(u)) for u in bersagli)
        if not conferma:
            raise CommandError(
                f'{len(bersagli)} utenti non autorizzati, {totale} sessioni '
                f'attive. Ripeti con --conferma.')
        chiuse = 0
        for u in bersagli:
            for s in _sessioni_di(u):
                s.delete()
                chiuse += 1
        self.stdout.write(self.style.SUCCESS(
            f'{chiuse} sessioni chiuse su {len(bersagli)} utenti. '
            f'Nessun utente disattivato, registro SOCI non modificato.'))
