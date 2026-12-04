"""Tests de la messagerie privée : ouverture, confidentialité, blocage, notifications."""

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from noticeboard.models import Post, Reply
from noticeboard.tests import make_member, make_post

from .models import Block, Conversation, PrivateMessage
from .services import unread_count


class MessagingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.author = make_member("camille@example.org")
        self.other = make_member("alex@example.org", first="Alex", last="Martin")
        self.intruder = make_member("eve@example.org", first="Eve", last="Durand")
        self.post = make_post(self.author.person)

    def start(self, user=None, body="Bonjour, je suis intéressé·e par ton projet."):
        self.client.force_login(user or self.other)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("messaging:start", args=["annonce", self.post.pk]), {"body": body})

    def send(self, conversation, body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(conversation.get_absolute_url(), {"body": body})

    def test_start_from_post_and_notify_without_content(self):
        response = self.start()
        conversation = Conversation.objects.get()
        self.assertRedirects(response, conversation.get_absolute_url())
        self.assertEqual(conversation.post, self.post)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["camille@example.org"])
        self.assertNotIn("intéressé", mail.outbox[0].body)
        self.assertEqual(unread_count(self.author), 1)
        self.assertEqual(unread_count(self.other), 0)

    def test_one_email_per_unread_batch(self):
        self.start()
        conversation = Conversation.objects.get()
        self.send(conversation, "Et aussi : je suis libre en mars.")
        self.assertEqual(len(mail.outbox), 1)
        self.client.force_login(self.author)
        self.client.get(conversation.get_absolute_url())  # lu
        self.assertEqual(unread_count(self.author), 0)
        self.client.force_login(self.other)
        self.send(conversation, "Tu as vu mon message ?")
        self.assertEqual(len(mail.outbox), 2)

    def test_conversation_is_private(self):
        self.start()
        conversation = Conversation.objects.get()
        self.client.force_login(self.intruder)
        self.assertEqual(self.client.get(conversation.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.post(conversation.get_absolute_url(), {"body": "coucou"}).status_code, 404)
        message = PrivateMessage.objects.get()
        self.assertEqual(self.client.get(reverse("noticeboard:report", args=["message", message.pk])).status_code, 404)

    def test_existing_conversation_is_reused(self):
        self.start()
        self.client.force_login(self.other)
        response = self.client.get(reverse("messaging:start", args=["annonce", self.post.pk]))
        self.assertRedirects(response, Conversation.objects.get().get_absolute_url())

    def test_block_stops_messages(self):
        self.start()
        conversation = Conversation.objects.get()
        self.client.force_login(self.author)
        self.client.post(reverse("messaging:block", args=[conversation.pk]))
        self.assertTrue(Block.objects.filter(blocker=self.author, blocked=self.other).exists())
        self.client.force_login(self.other)
        self.client.post(conversation.get_absolute_url(), {"body": "Encore moi"})
        self.assertEqual(PrivateMessage.objects.count(), 1)

    def test_cannot_write_to_pending_or_accountless_author(self):
        draft = make_post(None, status=Post.Status.PENDING, pending_email="x@example.org")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("messaging:start", args=["annonce", draft.pk])).status_code, 404)

    def test_start_from_reply(self):
        reply = Reply.objects.create(post=self.post, author=self.other, body="Dispo !")
        self.client.force_login(self.author)
        self.client.post(reverse("messaging:start", args=["reponse", reply.pk]), {"body": "Merci, on s'appelle ?"})
        self.assertEqual(Conversation.objects.get().participants.count(), 2)

    def test_directory_requires_current_membership(self):
        self.client.force_login(self.other)
        response = self.client.get(reverse("messaging:start", args=["membre", self.author.person.pk]))
        self.assertEqual(response.status_code, 404)

    def test_inbox_lists_conversations(self):
        self.start()
        self.client.force_login(self.author)
        html = self.client.get(reverse("messaging:inbox")).content.decode()
        self.assertIn("Alex M.", html)
        self.assertNotIn("Martin", html)

    def test_polling_returns_messages_only(self):
        self.start()
        conversation = Conversation.objects.get()
        self.client.force_login(self.author)
        url = conversation.get_absolute_url() + "?rafraichir=1"
        html = self.client.get(url, HTTP_HX_REQUEST="true").content.decode()
        self.assertIn("intéressé", html)
        self.assertNotIn("<textarea", html)  # le message en cours de saisie n'est jamais écrasé
        response = self.client.post(conversation.get_absolute_url(), {"body": "Avec plaisir !"}, HTTP_HX_REQUEST="true")
        self.assertIn("Avec plaisir", response.content.decode())
        self.assertIn("<textarea", response.content.decode())
