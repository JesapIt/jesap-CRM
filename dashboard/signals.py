from django.contrib.auth.models import User
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.conf import settings

from .audit import diff, snapshot, write_log
from .models import Credenziale, Lead, Partnership, Progetti, Task


@receiver(post_save, sender=User)
def send_welcome_email(sender, instance, created, **kwargs):
    """Send a welcome email when a new User is created."""
    if not created or not instance.email:
        return

    site_url = getattr(settings, 'SITE_URL', 'http://localhost:8000').rstrip('/')
    login_url = f"{site_url}/login/"

    context = {
        'user': instance,
        'login_url': login_url,
    }

    text_body = render_to_string('registration/welcome_email.txt', context)
    html_body = render_to_string('registration/welcome_email.html', context)

    msg = EmailMultiAlternatives(
        subject='Benvenuto sul Gestionale di JESAP!',
        body=text_body,
        from_email=None,  # uses DEFAULT_FROM_EMAIL
        to=[instance.email],
    )
    msg.attach_alternative(html_body, 'text/html')
    msg.send(fail_silently=True)


AUDITED_MODELS = (Lead, Partnership, Progetti, Task, Credenziale)


@receiver(pre_save)
def _capture_previous_state(sender, instance, **kwargs):
    if sender not in AUDITED_MODELS:
        return
    if instance.pk is None:
        instance._audit_previous = None
        return
    try:
        previous = sender.objects.get(pk=instance.pk)
    except sender.DoesNotExist:
        instance._audit_previous = None
    else:
        instance._audit_previous = snapshot(previous)


@receiver(post_save)
def _log_save(sender, instance, created, **kwargs):
    if sender not in AUDITED_MODELS:
        return
    new_state = snapshot(instance)
    previous = getattr(instance, '_audit_previous', None)
    if created:
        write_log(instance, 'create', changes=diff(None, new_state))
    else:
        changes = diff(previous, new_state)
        if changes:
            write_log(instance, 'update', changes=changes)


@receiver(post_delete)
def _log_delete(sender, instance, **kwargs):
    if sender not in AUDITED_MODELS:
        return
    write_log(instance, 'delete', changes=diff(snapshot(instance), {}))


# ════════════════════════════════════════════════════════════════════════
#  La verifica dell'email vale per l'indirizzo verificato, non per l'utente:
#  se l'indirizzo cambia (admin Django, management command, shell), la
#  verifica decade e va rifatta sulla nuova casella.
# ════════════════════════════════════════════════════════════════════════
from django.contrib.auth import get_user_model  # noqa: E402
from django.db import DatabaseError  # noqa: E402
from django.db.models.signals import post_save, pre_save  # noqa: E402
from django.dispatch import receiver  # noqa: E402

_User = get_user_model()
_FLAG = '_jesap_email_cambiata'


@receiver(pre_save, sender=_User)
def _rileva_cambio_email(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        vecchia = (sender.objects.filter(pk=instance.pk)
                   .values_list('email', flat=True).first())
    except DatabaseError:
        return
    if vecchia is None:
        return
    cambiata = (vecchia or '').strip().lower() != (instance.email or '').strip().lower()
    setattr(instance, _FLAG, cambiata)


@receiver(post_save, sender=_User)
def _revoca_verifica_su_cambio_email(sender, instance, **kwargs):
    if not getattr(instance, _FLAG, False):
        return
    setattr(instance, _FLAG, False)
    from dashboard.accesso import GRUPPO_EMAIL_VERIFICATA

    try:
        instance.groups.remove(
            *instance.groups.filter(name=GRUPPO_EMAIL_VERIFICATA))
    except DatabaseError:
        pass
