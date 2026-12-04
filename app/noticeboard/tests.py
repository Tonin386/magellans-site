"""Tests du tableau des annonces : visibilité, vie privée, droits, confirmation, reprise des e-mails."""

import datetime
import json
import tempfile
from io import StringIO
from unittest import mock

from django import forms
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.antispam import AntiSpamFormMixin
from members.models import Member, Person

from .models import Post, Reply, Report
from .privacy import mask_contact_details, public_name

# Les formulaires publics exigent une preuve de travail calculée par le navigateur.
skip_antispam = mock.patch.object(AntiSpamFormMixin, "clean", lambda self: forms.Form.clean(self))


def make_member(email, first="Camille", last="Dupont", phone="0612345678", board_roles=None):
    member = Member.objects.create_user(email, "motdepasse-solide-42")
    person = member.person
    person.first_name, person.last_name, person.phone = first, last, phone
    person.board_roles = board_roles or []
    person.save()
    return member


def make_post(author=None, **fields):
    defaults = {"title": "Cherche ingé son", "body": "Court-métrage en mars à Montreuil.", "category": "crew"}
    defaults.update(fields)
    post = Post(author=author, **defaults)
    if post.status == Post.Status.PUBLISHED or "status" not in fields:
        post.publish()
    post.save()
    return post


class BaseTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.author = make_member("camille@example.org")
        self.other = make_member("alex@example.org", first="Alex", last="Martin", phone="0698765432")
        self.board = make_member("ca@example.org", first="Dominique", last="Lefèvre", board_roles=["P"])


class PrivacyTests(BaseTestCase):
    def test_public_name_hides_last_name(self):
        self.assertEqual(public_name(self.author.person), "Camille D.")

    def test_detail_never_shows_full_name_or_contact_by_default(self):
        post = make_post(self.author.person)
        for client_user in (None, self.other):
            self.client.logout()
            if client_user:
                self.client.force_login(client_user)
            html = self.client.get(post.get_absolute_url()).content.decode()
            self.assertIn("Camille D.", html)
            self.assertNotIn("Dupont", html)
            self.assertNotIn("camille@example.org", html)
            self.assertNotIn("06 12", html)

    def test_shared_contact_only_for_logged_in_viewers(self):
        post = make_post(self.author.person, show_contact=True)
        html = self.client.get(post.get_absolute_url()).content.decode()
        self.assertNotIn("camille@example.org", html)
        self.assertIn("partage ses coordonnées avec les membres connecté·es", html)
        self.client.force_login(self.other)
        html = self.client.get(post.get_absolute_url()).content.decode()
        self.assertIn("camille@example.org", html)

    def test_reply_contact_hidden_unless_opted_in(self):
        post = make_post(self.author.person)
        Reply.objects.create(post=post, author=self.other, body="Je suis dispo !")
        self.client.force_login(self.author)
        html = self.client.get(post.get_absolute_url()).content.decode()
        self.assertIn("Alex M.", html)
        self.assertNotIn("alex@example.org", html)
        self.assertNotIn("Martin", html)

    def test_mask_contact_details(self):
        text = mask_contact_details("Écris-moi à jean.dupont@gmail.com ou au 06 12 34 56 78, merci")
        self.assertNotIn("gmail", text)
        self.assertNotIn("34 56", text)
        self.assertIn("[e-mail masqué]", text)
        self.assertIn("[téléphone masqué]", text)


class VisibilityTests(BaseTestCase):
    def test_list_shows_only_open_posts(self):
        make_post(self.author.person, title="Visible")
        make_post(self.author.person, title="Brouillon", status=Post.Status.PENDING)
        make_post(self.author.person, title="Masquée", is_hidden=True)
        make_post(self.author.person, title="Archivée", status=Post.Status.ARCHIVED)
        html = self.client.get(reverse("noticeboard:list")).content.decode()
        self.assertIn("Visible", html)
        for hidden in ("Brouillon", "Masquée", "Archivée"):
            self.assertNotIn(hidden, html)

    def test_pending_and_hidden_posts_are_private(self):
        pending = make_post(None, status=Post.Status.PENDING, pending_name="Sam Roux", pending_email="sam@example.org")
        hidden = make_post(self.author.person, is_hidden=True)
        self.assertEqual(self.client.get(pending.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)
        self.client.force_login(self.author)
        self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 200)
        self.client.force_login(self.board)
        self.assertEqual(self.client.get(pending.get_absolute_url()).status_code, 200)

    def test_home_page_shows_board(self):
        make_post(self.author.person, title="Annonce mise en avant")
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("Le tableau des annonces", html)
        self.assertIn("Annonce mise en avant", html)


class PermissionTests(BaseTestCase):
    def test_reply_requires_login(self):
        post = make_post(self.author.person)
        response = self.client.post(reverse("noticeboard:reply", args=[post.pk]), {"body": "Coucou"})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.assertFalse(Reply.objects.exists())

    def test_reply_notifies_author(self):
        post = make_post(self.author.person)
        self.client.force_login(self.other)
        response = self.client.post(reverse("noticeboard:reply", args=[post.pk]), {"body": "Je suis ingé son, dispo en mars."})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Reply.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["camille@example.org"])
        self.assertNotIn("alex@example.org", mail.outbox[0].body)

    def test_no_reply_on_resolved_post(self):
        post = make_post(self.author.person, status=Post.Status.RESOLVED)
        self.client.force_login(self.other)
        self.client.post(reverse("noticeboard:reply", args=[post.pk]), {"body": "Trop tard ?"})
        self.assertFalse(Reply.objects.exists())

    def test_only_author_or_board_can_edit_or_delete(self):
        post = make_post(self.author.person)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("noticeboard:edit", args=[post.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("noticeboard:action", args=[post.pk, "delete"])).status_code, 403)
        self.client.force_login(self.author)
        self.client.post(reverse("noticeboard:action", args=[post.pk, "delete"]))
        self.assertFalse(Post.objects.filter(pk=post.pk).exists())

    def test_logged_in_post_is_published_immediately(self):
        self.client.force_login(self.author)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("noticeboard:create"),
                {"category": "casting", "title": "Deux rôles pour un clip", "body": "Tournage à Paris en avril."},
            )
        post = Post.objects.get()
        self.assertRedirects(response, post.get_absolute_url())
        self.assertEqual(post.status, Post.Status.PUBLISHED)
        self.assertEqual(post.author, self.author.person)
        self.assertIsNotNone(post.expires_at)
        self.assertEqual(len(mail.outbox), 1)  # le CA est prévenu (modération a posteriori)

    def test_spam_is_refused(self):
        self.client.force_login(self.author)
        self.client.post(
            reverse("noticeboard:create"),
            {"category": "other", "title": "SEO services", "body": "Best backlinks https://a.io https://b.io https://c.io"},
        )
        self.assertFalse(Post.objects.exists())


@skip_antispam
class ConfirmationFlowTests(BaseTestCase):
    def test_anonymous_post_waits_for_email_confirmation(self):
        response = self.client.post(
            reverse("noticeboard:create"),
            {"name": "Sam Roux", "email": "Sam@Example.org", "category": "gear", "title": "Cherche un appartement années 70", "body": "Pour un tournage de deux jours."},
        )
        self.assertContains(response, "Plus qu'un clic")
        post = Post.objects.get()
        self.assertEqual(post.status, Post.Status.PENDING)
        self.assertIsNone(post.author)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["sam@example.org"])
        self.assertIn(post.get_manage_url(), mail.outbox[0].body)
        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 404)

        mail.outbox.clear()
        response = self.client.post(
            post.get_manage_url(),
            {"action": "publish", "category": "gear", "title": "Cherche un appartement années 70", "body": "Pour un tournage de deux jours."},
        )
        post.refresh_from_db()
        self.assertEqual(post.status, Post.Status.PUBLISHED)
        self.assertEqual(post.author.email, "sam@example.org")
        self.assertEqual(public_name(post.author), "Sam R.")
        self.assertEqual(post.pending_email, "")
        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 200)

    def test_decline_deletes_the_draft(self):
        post = make_post(None, status=Post.Status.PENDING, pending_name="Sam Roux", pending_email="sam@example.org")
        response = self.client.post(post.get_manage_url(), {"action": "decline"})
        self.assertContains(response, "C'est noté")
        self.assertFalse(Post.objects.exists())
        self.assertFalse(Person.objects.filter(email="sam@example.org").exists())

    def test_unknown_key_is_harmless(self):
        response = self.client.get(reverse("noticeboard:manage", args=["inconnu"]))
        self.assertEqual(response.status_code, 404)

    def test_confirmation_attaches_existing_account(self):
        post = make_post(None, status=Post.Status.PENDING, pending_name="Camille", pending_email="CAMILLE@example.org")
        self.client.post(post.get_manage_url(), {"action": "publish", "category": "crew", "title": post.title, "body": post.body})
        post.refresh_from_db()
        self.assertEqual(post.author, self.author.person)

    def test_contact_form_can_request_publication(self):
        response = self.client.post(
            reverse("contact"),
            {
                "name": "Lou Bernard",
                "email": "lou@example.org",
                "subject": "project",
                "message": "Je cherche une équipe pour un documentaire.",
                "publish": "on",
                "post_title": "Équipe pour un documentaire",
                "post_category": "crew",
            },
        )
        self.assertContains(response, "Dernière étape pour ton annonce")
        post = Post.objects.get()
        self.assertEqual((post.status, post.source), (Post.Status.PENDING, Post.Source.CONTACT_FORM))
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["contact@magellans.fr", "lou@example.org"])

    def test_contact_form_publish_requires_title(self):
        self.client.post(
            reverse("contact"),
            {"name": "Lou Bernard", "email": "lou@example.org", "subject": "other", "message": "Bonjour à vous", "publish": "on"},
        )
        self.assertFalse(Post.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_contact_form_without_publication_creates_nothing(self):
        self.client.post(
            reverse("contact"),
            {"name": "Lou Bernard", "email": "lou@example.org", "subject": "other", "message": "Bonjour, une question."},
        )
        self.assertFalse(Post.objects.exists())
        self.assertEqual(len(mail.outbox), 1)


class ReportTests(BaseTestCase):
    def test_anonymous_report_alerts_board_once(self):
        post = make_post(self.author.person)
        url = reverse("noticeboard:report", args=["annonce", post.pk])
        self.client.post(url, {"reason": "spam"})
        self.client.post(url, {"reason": "spam", "details": "encore"})
        self.assertEqual(Report.objects.count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.client.force_login(self.board)
        html = self.client.get(reverse("backoffice:noticeboard")).content.decode()
        self.assertIn("Spam ou publicité", html)

    def test_board_can_hide_post(self):
        post = make_post(self.author.person)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse("backoffice:noticeboard-post-moderate", args=[post.pk]), {"action": "hide"}).status_code, 403)
        self.client.force_login(self.board)
        self.client.post(reverse("backoffice:noticeboard-post-moderate", args=[post.pk]), {"action": "hide", "reason": "Publicité"})
        post.refresh_from_db()
        self.assertTrue(post.is_hidden)
        self.client.logout()
        self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 404)


class MaintenanceTests(BaseTestCase):
    def test_reminders_archiving_and_purge(self):
        now = timezone.now()
        soon = make_post(self.author.person, title="Bientôt expirée")
        Post.objects.filter(pk=soon.pk).update(expires_at=now + datetime.timedelta(days=3))
        expired = make_post(self.author.person, title="Expirée")
        Post.objects.filter(pk=expired.pk).update(expires_at=now - datetime.timedelta(days=1))
        old_draft = make_post(None, status=Post.Status.PENDING, pending_email="a@example.org", title="Vieux brouillon")
        Post.objects.filter(pk=old_draft.pk).update(created_at=now - datetime.timedelta(days=31))
        recent_invite = make_post(None, status=Post.Status.PENDING, pending_email="b@example.org", title="Invitation récente")
        Post.objects.filter(pk=recent_invite.pk).update(created_at=now - datetime.timedelta(days=40), invited_at=now - datetime.timedelta(days=5))

        call_command("noticeboard_maintenance", stdout=StringIO())

        self.assertEqual([m.to for m in mail.outbox], [["camille@example.org"]])
        soon.refresh_from_db()
        self.assertIsNotNone(soon.reminder_sent_at)
        self.assertEqual(Post.objects.get(pk=expired.pk).status, Post.Status.ARCHIVED)
        self.assertFalse(Post.objects.filter(pk=old_draft.pk).exists())
        self.assertTrue(Post.objects.filter(pk=recent_invite.pk).exists())

        mail.outbox.clear()
        call_command("noticeboard_maintenance", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)  # un seul rappel


class ImportTests(BaseTestCase):
    def write(self, entries):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(entries, handle)
        handle.close()
        return handle.name

    def test_import_is_opt_in_and_idempotent(self):
        path = self.write(
            [
                {"ref": "m1", "received_at": "2026-10-03T14:12:00+02:00", "name": "Inès Garcia", "email": "ines@example.org",
                 "category": "crew", "title": "Cherche cadreuse", "body": "Appelle-moi au 06 11 22 33 44."},
                {"ref": "m2", "name": "Inès Garcia", "email": "INES@example.org", "category": "nope", "title": "Et un perchman", "body": "Pour le même projet."},
                {"ref": "m3", "name": "Paul", "email": "paul@example.org", "title": "Question", "body": "Un lieu à Lyon ?"},
            ]
        )
        call_command("noticeboard_import", path, stdout=StringIO())
        self.assertFalse(Post.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

        call_command("noticeboard_import", path, "--send", "--pause", "0", stdout=StringIO())
        self.assertEqual(Post.objects.count(), 3)
        self.assertFalse(Post.objects.public().exists())  # rien n'est publié d'office
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["ines@example.org", "paul@example.org"])
        ines_mail = next(m for m in mail.outbox if m.to == ["ines@example.org"])
        for post in Post.objects.filter(pending_email="ines@example.org"):
            self.assertIn(post.get_manage_url(), ines_mail.body)
            self.assertIsNotNone(post.invited_at)
        first = Post.objects.get(import_ref="m1")
        self.assertNotIn("33 44", first.body)
        self.assertEqual(Post.objects.get(import_ref="m2").category, "other")

        mail.outbox.clear()
        call_command("noticeboard_import", path, "--send", "--pause", "0", stdout=StringIO())
        self.assertEqual(Post.objects.count(), 3)
        self.assertEqual(len(mail.outbox), 0)


class SmokeTests(BaseTestCase):
    """Chaque page nouvelle ou modifiée s'affiche (gabarits sans erreur)."""

    def test_pages_render(self):
        post = make_post(self.author.person, show_contact=True, location="Montreuil", timing="mars")
        reply = Reply.objects.create(post=post, author=self.other, body="Dispo !", show_contact=True)
        pending = make_post(None, status=Post.Status.PENDING, source=Post.Source.IMPORT, pending_name="Sam Roux", pending_email="sam@example.org")
        anonymous_pages = [
            reverse("home"),
            reverse("noticeboard:list"),
            reverse("noticeboard:list") + "?pourvues=1&categorie=crew&q=son",
            reverse("noticeboard:create"),
            post.get_absolute_url(),
            post.get_manage_url(),
            pending.get_manage_url(),
            reverse("noticeboard:report", args=["annonce", post.pk]),
            reverse("noticeboard:report", args=["reponse", reply.pk]),
        ]
        for url in anonymous_pages:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse("noticeboard:list"), headers={"HX-Request": "true", "HX-Target": "board-results"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("noticeboard:report", args=["annonce", post.pk]), headers={"HX-Request": "true"}).status_code, 200)

        self.client.force_login(self.other)
        self.client.post(reverse("messaging:start", args=["annonce", post.pk]), {"body": "Bonjour !"})
        member_pages = [
            reverse("members:home"),
            reverse("members:profile"),
            reverse("members:export-data"),
            reverse("noticeboard:list"),
            reverse("noticeboard:create"),
            reverse("noticeboard:mine"),
            post.get_absolute_url(),
            reverse("messaging:inbox"),
            reverse("messaging:inbox") + "?archives=1",
        ]
        conversation = self.other.conversation_participations.get().conversation
        member_pages.append(conversation.get_absolute_url())
        for url in member_pages:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

        self.client.force_login(self.author)
        for url in [reverse("noticeboard:mine"), reverse("noticeboard:edit", args=[post.pk]), reverse("messaging:start", args=["reponse", reply.pk])]:
            with self.subTest(url=url):
                self.assertIn(self.client.get(url).status_code, (200, 302))

        self.client.force_login(self.board)
        board_pages = [
            reverse("backoffice:dashboard"),
            reverse("backoffice:noticeboard"),
            reverse("backoffice:noticeboard") + "?statut=hidden",
            reverse("backoffice:noticeboard-post", args=[post.pk]),
            reverse("backoffice:person-detail", args=[self.author.person.pk]),
            reverse("backoffice:settings-section", args=["notifications"]),
            pending.get_absolute_url(),
        ]
        for url in board_pages:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_gdpr_purge_and_export(self):
        post = make_post(self.author.person)
        Reply.objects.create(post=post, author=self.author, body="Précision : tournage de nuit.")
        self.client.force_login(self.author)
        data = json.loads(self.client.get(reverse("members:export-data")).content)
        self.assertEqual(len(data["annonces"]), 1)
        self.assertEqual(len(data["reponses_aux_annonces"]), 1)
        self.client.force_login(self.board)
        self.client.post(reverse("backoffice:person-purge-community", args=[self.author.person.pk]))
        self.assertFalse(Post.objects.exists())
        self.assertFalse(Reply.objects.exists())


class EmailSubjectTests(TestCase):
    def test_apostrophes_are_not_escaped_in_subjects(self):
        from core.emails import render_email

        post = Post(title="L'appart des années 70", body="…")
        subject, _, _ = render_email("noticeboard_expiring", {"post": post})
        self.assertIn("L'appart", subject)
        self.assertNotIn("&#x27;", subject)
