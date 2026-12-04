"""Messagerie privée entre personnes inscrites sur le site.

Conversations à deux, ouvertes depuis une annonce, une réponse ou l'annuaire.
Le CA n'y a pas accès : seul un message signalé lui est transmis.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone


class Conversation(models.Model):
    post = models.ForeignKey(
        "noticeboard.Post",
        verbose_name="Annonce d'origine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="conversations",
    )
    created_at = models.DateTimeField("Créée le", default=timezone.now)
    last_message_at = models.DateTimeField("Dernier message", default=timezone.now, db_index=True)

    class Meta:
        verbose_name = "Conversation"
        ordering = ["-last_message_at"]

    def __str__(self):
        return f"Conversation #{self.pk}"

    def get_absolute_url(self):
        return reverse("messaging:conversation", kwargs={"pk": self.pk})

    def other_participant(self, member):
        for participant in self.participants.all():
            if participant.member_id != member.pk:
                return participant
        return None


class ParticipantQuerySet(models.QuerySet):
    def unread(self):
        return self.filter(
            Q(last_read_at__isnull=True) | Q(conversation__last_message_at__gt=F("last_read_at")),
            conversation__messages__isnull=False,
        ).distinct()


class Participant(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="participants")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversation_participations")
    last_read_at = models.DateTimeField(null=True, blank=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)
    archived = models.BooleanField("Archivée", default=False)

    objects = ParticipantQuerySet.as_manager()

    class Meta:
        verbose_name = "Participant·e"
        constraints = [models.UniqueConstraint(fields=["conversation", "member"], name="messaging_unique_participant")]

    def __str__(self):
        return f"{self.member} dans {self.conversation}"

    @property
    def has_unread(self):
        if not self.conversation.last_message_at:
            return False
        return self.last_read_at is None or self.conversation.last_message_at > self.last_read_at


class PrivateMessage(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="private_messages_sent"
    )
    body = models.TextField("Message", max_length=4000)
    created_at = models.DateTimeField("Date", default=timezone.now, db_index=True)

    class Meta:
        verbose_name = "Message privé"
        verbose_name_plural = "Messages privés"
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Message privé #{self.pk}"


class Block(models.Model):
    blocker = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="blocks_made")
    blocked = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="blocks_received")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Blocage"
        constraints = [models.UniqueConstraint(fields=["blocker", "blocked"], name="messaging_unique_block")]

    def __str__(self):
        return f"{self.blocker} bloque {self.blocked}"

    @classmethod
    def between(cls, a, b):
        return cls.objects.filter(Q(blocker=a, blocked=b) | Q(blocker=b, blocked=a)).exists()
