"""Opérations du tableau des annonces : dépôt, confirmation, notifications, signalements."""

import datetime
import logging

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.audit import log_activity
from core.emails import send_templated_email
from core.models import SiteSettings
from members.models import Member, Person

from .models import Post, Reply, Report
from .privacy import split_name

logger = logging.getLogger(__name__)

HOUR = 60 * 60


def moderation_recipients():
    site = SiteSettings.load()
    return site.recipients("noticeboard") or site.recipients("contact")


def person_for_contact(name, email, phone=""):
    """Fiche personne correspondant à une adresse e-mail confirmée (créée si besoin)."""
    account = Member.objects.filter(email__iexact=email).first()
    if account and account.person:
        return account.person
    person = (
        Person.objects.filter(email__iexact=email).order_by("-site_profile_id", "-created_at", "-pk").first()
    )
    if person:
        if not person.phone and phone:
            person.phone = phone[:15]
            person.save(update_fields=["phone", "updated_at"])
        return person
    first_name, last_name = split_name(name)
    return Person.objects.create(
        email=email,
        first_name=first_name or None,
        last_name=last_name or None,
        phone=(phone or "")[:15],
        role="X",
        additional_notes="Fiche créée lors de la publication d'une annonce sur le site.",
    )


def create_pending_post(*, name, email, phone="", source=Post.Source.SITE, send_email=True, **fields):
    """Annonce déposée sans compte : en attente jusqu'au clic sur le lien reçu par e-mail."""
    post = Post.objects.create(
        status=Post.Status.PENDING,
        source=source,
        pending_name=name.strip()[:100],
        pending_email=email.strip().lower(),
        pending_phone=(phone or "").strip()[:20],
        **fields,
    )
    if send_email:
        send_templated_email("noticeboard_confirm", {"post": post}, [post.pending_email])
    return post


@transaction.atomic
def publish_post(post, request=None):
    """Publie une annonce ; une annonce en attente est d'abord rattachée à une fiche personne."""
    first_time = post.published_at is None
    if post.author_id is None:
        post.author = person_for_contact(post.pending_name, post.pending_email, post.pending_phone)
        post.pending_name = post.pending_email = post.pending_phone = ""
    post.publish()
    post.save()
    log_activity(
        request,
        "noticeboard-published",
        f"Annonce publiée : « {post.title} » ({post.get_source_display().lower()}).",
        target=post,
        category="content",
    )
    if first_time:
        transaction.on_commit(lambda: notify_moderators("new_post", post=post))
    return post


def create_site_post(author_person, request=None, **fields):
    """Annonce déposée par une personne connectée : en ligne immédiatement (modération a posteriori)."""
    post = Post(author=author_person, source=Post.Source.SITE, **fields)
    return publish_post(post, request)


def notify_moderators(kind, **context):
    recipients = moderation_recipients()
    if recipients:
        send_templated_email("noticeboard_moderation", {"kind": kind, **context}, recipients)


def _throttled(key, period=HOUR):
    """``True`` si une notification portant cette clé est déjà partie récemment."""
    return not cache.add(f"noticeboard:notified:{key}", 1, period)


def notify_reply(reply):
    """Prévient l'auteur·ice de l'annonce (et, si c'est elle ou lui qui répond, les autres participant·es)."""
    post = reply.post
    author = post.author
    replier_person = reply.author.person
    if author and (replier_person is None or replier_person.pk != author.pk):
        if author.notify_replies and author.contact_email and not _throttled(f"post:{post.pk}"):
            send_templated_email(
                "noticeboard_new_reply",
                {"post": post, "reply": reply, "has_account": post.author_account is not None, "to_author": True},
                [author.contact_email],
            )
        return
    # L'auteur·ice répond : les personnes ayant déjà répondu sont prévenues.
    others = (
        Member.objects.filter(noticeboard_replies__post=post, noticeboard_replies__is_hidden=False, is_active=True)
        .exclude(pk=reply.author_id)
        .distinct()
        .select_related("site_person")
    )
    for member in others:
        person = member.person
        if person and not person.notify_replies:
            continue
        if _throttled(f"post:{post.pk}:member:{member.pk}"):
            continue
        send_templated_email(
            "noticeboard_new_reply",
            {"post": post, "reply": reply, "has_account": True, "to_author": False},
            [member.email],
        )


def create_account_for(person):
    """Crée un compte (invitation à choisir un mot de passe) pour l'auteur·ice d'une annonce."""
    from members.auth_views import send_invitation_email

    if person.site_profile_id:
        return None
    email = person.contact_email
    if not email or Member.objects.filter(email__iexact=email).exists():
        return None
    account = Member.objects.create_user(email, None, is_active=False, person=person)
    send_invitation_email(account)
    return account


def report_content(target, *, reporter=None, reason, details="", request=None):
    """Enregistre un signalement et prévient le CA (une seule fois par contenu et par jour)."""
    from django.contrib.contenttypes.models import ContentType

    if isinstance(target, Post):
        excerpt = f"{target.title}\n\n{target.body}"
    else:
        excerpt = target.body
    report = Report.objects.create(
        content_type=ContentType.objects.get_for_model(target),
        object_id=str(target.pk),
        target_repr=str(target)[:300],
        excerpt=excerpt[:2000],
        reporter=reporter if getattr(reporter, "is_authenticated", False) else None,
        reason=reason,
        details=(details or "").strip()[:1000],
    )
    log_activity(request, "noticeboard-report", f"Signalement : {report.target_repr} ({report.get_reason_display()}).", target=report, category="content")
    if not _throttled(f"report:{report.content_type_id}:{report.object_id}", 24 * HOUR):
        notify_moderators("report", report=report)
    return report


def expiring_posts(now=None):
    now = now or timezone.now()
    return Post.objects.filter(
        status=Post.Status.PUBLISHED,
        is_hidden=False,
        expires_at__lte=now + datetime.timedelta(days=7),
        expires_at__gt=now,
        reminder_sent_at__isnull=True,
    ).select_related("author", "author__site_profile")


def replies_visible_to(post, user, *, is_moderator=False):
    replies = Reply.objects.filter(post=post).select_related("author", "author__site_person")
    if is_moderator:
        return replies
    if getattr(user, "is_authenticated", False):
        return replies.filter(Q(is_hidden=False) | Q(author=user))
    return replies.filter(is_hidden=False)
