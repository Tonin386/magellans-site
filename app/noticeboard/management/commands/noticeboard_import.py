"""Reprise des e-mails reçus sur l'adresse de contact, avec l'accord de leurs auteur·ices.

Chaque demande devient une annonce *en attente* (jamais publiée d'office) et chaque
expéditeur·ice reçoit UN e-mail, à son adresse seule, avec un lien pour relire, publier
ou refuser. Sans réponse, les brouillons sont effacés au bout de 30 jours.

Fichier JSON attendu (liste) :
    [{"ref": "id du message", "received_at": "2026-10-03T14:12:00+02:00",
      "name": "Camille Dupont", "email": "camille@example.org", "phone": "",
      "category": "crew", "title": "…", "body": "…", "location": "", "timing": ""}]

    ./run.sh manage noticeboard_import fichier.json            # simulation
    ./run.sh manage noticeboard_import fichier.json --send     # création + e-mails
"""

import json
import time
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.audit import log_activity
from core.emails import send_templated_email
from noticeboard.models import PENDING_LIFETIME, Category, Post
from noticeboard.privacy import mask_contact_details, split_name


class Command(BaseCommand):
    help = "Crée des annonces en attente à partir d'anciens e-mails et invite leurs auteur·ices à les publier."

    def add_arguments(self, parser):
        parser.add_argument("path", help="Fichier JSON des demandes validées.")
        parser.add_argument("--send", action="store_true", help="Crée les annonces et envoie les invitations (sinon : simulation).")
        parser.add_argument("--pause", type=float, default=2.0, help="Pause entre deux e-mails, en secondes.")

    def handle(self, path, send=False, pause=2.0, **options):
        try:
            with open(path, encoding="utf-8") as handle:
                entries = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            raise CommandError(f"Lecture impossible : {error}") from error
        if not isinstance(entries, list):
            raise CommandError("Le fichier doit contenir une liste de demandes.")

        by_email = defaultdict(list)
        for index, entry in enumerate(entries, 1):
            try:
                ref = str(entry["ref"]).strip()
                email = entry["email"].strip().lower()
                validate_email(email)
                title = entry["title"].strip()[:120]
                body = mask_contact_details(entry["body"].strip())[:5000]
            except Exception as error:  # noqa: BLE001 — on signale la ligne fautive
                raise CommandError(f"Demande n°{index} invalide : {error}") from error
            if not (ref and title and body):
                raise CommandError(f"Demande n°{index} incomplète (ref, title, body).")
            category = entry.get("category") if entry.get("category") in Category.values else Category.OTHER
            by_email[email].append(
                {
                    "ref": ref,
                    "name": (entry.get("name") or "").strip()[:100],
                    "phone": (entry.get("phone") or "").strip()[:20],
                    "received_at": parse_datetime(entry.get("received_at") or ""),
                    "category": category,
                    "title": title,
                    "body": body,
                    "location": (entry.get("location") or "").strip()[:100],
                    "timing": (entry.get("timing") or "").strip()[:100],
                }
            )

        existing = set(Post.objects.filter(import_ref__isnull=False).values_list("import_ref", flat=True))
        created_posts = sent = skipped = failed = 0
        now = timezone.now()
        for email, items in by_email.items():
            fresh = [item for item in items if item["ref"] not in existing]
            skipped += len(items) - len(fresh)
            if not fresh:
                continue
            name = next((item["name"] for item in fresh if item["name"]), "")
            self.stdout.write(f"{'→' if send else '·'} {email} ({name or 'sans nom'}) : " + " | ".join(item["title"] for item in fresh))
            if not send:
                continue
            posts = [
                Post.objects.create(
                    status=Post.Status.PENDING,
                    source=Post.Source.IMPORT,
                    import_ref=item["ref"],
                    received_at=item["received_at"],
                    pending_name=item["name"] or name,
                    pending_email=email,
                    pending_phone=item["phone"],
                    category=item["category"],
                    title=item["title"],
                    body=item["body"],
                    location=item["location"],
                    timing=item["timing"],
                )
                for item in fresh
            ]
            created_posts += len(posts)
            context = {"posts": posts, "first_name": split_name(name)[0], "purge_date": now + PENDING_LIFETIME}
            if send_templated_email("noticeboard_invitation", context, [email]):
                Post.objects.filter(pk__in=[post.pk for post in posts]).update(invited_at=now)
                sent += 1
            else:
                failed += 1
                self.stderr.write(f"  ✗ échec de l'envoi à {email} (annonces créées, invitation à renvoyer)")
            time.sleep(pause)

        if send:
            log_activity(
                None,
                "noticeboard-import",
                f"Reprise des e-mails : {created_posts} annonce(s) en attente créée(s), {sent} invitation(s) envoyée(s), {failed} échec(s).",
                category="content",
            )
        mode = "" if send else "[simulation] "
        self.stdout.write(
            f"{mode}{len(by_email)} expéditeur·ice(s), {sum(len(v) for v in by_email.values())} demande(s), "
            f"{skipped} déjà importée(s), {created_posts} créée(s), {sent} invitation(s) envoyée(s), {failed} échec(s)."
        )
