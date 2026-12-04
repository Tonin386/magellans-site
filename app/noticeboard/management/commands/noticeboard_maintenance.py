"""Tâche quotidienne du tableau des annonces (cron : ./run.sh noticeboard).

- rappel une semaine avant l'expiration d'une annonce (lien pour la prolonger) ;
- archivage des annonces expirées ;
- effacement des annonces jamais confirmées après 30 jours (minimisation des données).
"""

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from core.audit import log_activity
from core.emails import send_templated_email
from noticeboard.models import PENDING_LIFETIME, Post
from noticeboard.services import expiring_posts


class Command(BaseCommand):
    help = "Rappels d'expiration, archivage et effacement des annonces non confirmées."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Affiche ce qui serait fait, sans rien modifier.")

    def handle(self, *args, dry_run=False, **options):
        now = timezone.now()
        reminders = 0
        for post in expiring_posts(now):
            email = post.author_email
            if not email:
                continue
            reminders += 1
            if not dry_run and send_templated_email("noticeboard_expiring", {"post": post}, [email]):
                Post.objects.filter(pk=post.pk).update(reminder_sent_at=now)

        expired = Post.objects.filter(status__in=[Post.Status.PUBLISHED, Post.Status.RESOLVED], expires_at__lte=now)
        archived = expired.count()
        if not dry_run and archived:
            expired.update(status=Post.Status.ARCHIVED)

        limit = now - PENDING_LIFETIME
        stale = Post.objects.filter(status=Post.Status.PENDING).filter(
            Q(invited_at__lte=limit) | Q(invited_at__isnull=True, created_at__lte=limit)
        )
        purged = stale.count()
        if not dry_run and purged:
            stale.delete()

        summary = f"{reminders} rappel(s), {archived} annonce(s) archivée(s), {purged} annonce(s) non confirmée(s) effacée(s)."
        if not dry_run and (archived or purged):
            log_activity(None, "noticeboard-maintenance", f"Tableau des annonces : {summary}", category="content")
        self.stdout.write(("[simulation] " if dry_run else "") + summary)
