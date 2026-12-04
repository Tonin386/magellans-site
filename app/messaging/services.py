"""Messagerie privée : ouverture des conversations, envoi, notifications par e-mail."""

from django.db import transaction
from django.utils import timezone

from core.emails import send_templated_email

from .models import Block, Conversation, Participant, PrivateMessage


class MessagingError(Exception):
    pass


def conversation_between(a, b):
    return (
        Conversation.objects.filter(participants__member=a)
        .filter(participants__member=b)
        .order_by("-last_message_at")
        .first()
    )


def can_write(sender, recipient):
    if recipient is None or not recipient.is_active or recipient.pk == sender.pk:
        return False
    return not Block.between(sender, recipient)


@transaction.atomic
def start_conversation(sender, recipient, body, *, post=None):
    if not can_write(sender, recipient):
        raise MessagingError("Impossible d'écrire à cette personne.")
    conversation = conversation_between(sender, recipient)
    if conversation is None:
        conversation = Conversation.objects.create(post=post)
        Participant.objects.bulk_create(
            [Participant(conversation=conversation, member=sender), Participant(conversation=conversation, member=recipient)]
        )
    return conversation, send_message(conversation, sender, body)


@transaction.atomic
def send_message(conversation, sender, body):
    now = timezone.now()
    others = list(conversation.participants.exclude(member=sender).select_related("member"))
    if any(Block.between(sender, other.member) for other in others):
        raise MessagingError("Cette conversation est bloquée.")
    message = PrivateMessage.objects.create(conversation=conversation, sender=sender, body=body.strip(), created_at=now)
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now)
    conversation.last_message_at = now
    conversation.participants.filter(member=sender).update(last_read_at=now, archived=False)
    conversation.participants.exclude(member=sender).update(archived=False)
    for participant in others:
        transaction.on_commit(lambda p=participant: notify(p, sender, conversation))
    return message


def notify(participant, sender, conversation):
    """Un e-mail par série de messages non lus (pas un par message), sans le contenu du message."""
    participant.refresh_from_db()
    member = participant.member
    person = member.person
    if not member.is_active or (person is not None and not person.notify_messages):
        return
    if participant.last_notified_at and not (participant.last_read_at and participant.last_read_at >= participant.last_notified_at):
        return
    if send_templated_email("messaging_new_message", {"sender": sender, "conversation": conversation, "member": member}, [member.email]):
        Participant.objects.filter(pk=participant.pk).update(last_notified_at=timezone.now())


def mark_read(participant):
    now = timezone.now()
    Participant.objects.filter(pk=participant.pk).update(last_read_at=now)
    participant.last_read_at = now


def unread_count(member):
    if not getattr(member, "is_authenticated", False):
        return 0
    return Participant.objects.filter(member=member, archived=False).unread().count()
