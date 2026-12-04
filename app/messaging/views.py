"""Messagerie privée : boîte de réception, conversation, nouveau message."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from core.antispam import rate_limited, spam_reasons
from core.forms import StyledFormMixin
from members.models import Person
from noticeboard.models import Post, Reply
from noticeboard.privacy import member_public_name

from . import services
from .models import Block, Participant, PrivateMessage

DAY = 24 * 60 * 60


class MessageForm(StyledFormMixin, forms.Form):
    body = forms.CharField(
        label="Message",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Écris ton message…"}),
    )


@login_required
def inbox(request):
    archived = request.GET.get("archives") == "1"
    participations = (
        Participant.objects.filter(member=request.user, archived=archived, conversation__messages__isnull=False)
        .distinct()
        .select_related("conversation", "conversation__post")
        .prefetch_related(
            Prefetch("conversation__participants", queryset=Participant.objects.select_related("member", "member__site_person"))
        )
        .order_by("-conversation__last_message_at")
    )
    rows = []
    for participation in participations:
        conversation = participation.conversation
        other = conversation.other_participant(request.user)
        last = conversation.messages.order_by("-created_at", "-pk").first()
        rows.append(
            {
                "conversation": conversation,
                "other_name": member_public_name(other.member if other else None),
                "last": last,
                "unread": participation.has_unread,
            }
        )
    return render(request, "messaging/inbox.html", {"rows": rows, "archived": archived})


def _participation(request, pk):
    participation = (
        Participant.objects.filter(member=request.user, conversation_id=pk)
        .select_related("conversation", "conversation__post")
        .first()
    )
    if participation is None:
        raise Http404
    return participation


@login_required
@require_http_methods(["GET", "POST"])
def conversation(request, pk):
    participation = _participation(request, pk)
    conv = participation.conversation
    other = conv.other_participant(request.user)
    other_member = other.member if other else None
    blocked_by_me = bool(other_member and Block.objects.filter(blocker=request.user, blocked=other_member).exists())
    blocked = bool(other_member and Block.between(request.user, other_member))
    form = MessageForm(request.POST or None)
    if request.method == "POST":
        if blocked or other_member is None or not other_member.is_active:
            form.add_error(None, "Tu ne peux plus écrire dans cette conversation.")
        elif rate_limited(request, "pm-send", limit=60, period=3600, key=f"user:{request.user.pk}"):
            form.add_error(None, "Tu envoies beaucoup de messages : patiente un peu.")
        elif form.is_valid():
            services.send_message(conv, request.user, form.cleaned_data["body"])
            form = MessageForm()
            if not request.htmx:
                return redirect(conv)
    services.mark_read(participation)
    context = {
        "conversation": conv,
        "thread": conv.messages.select_related("sender", "sender__site_person"),
        "other": other_member,
        "other_name": member_public_name(other_member),
        "form": form,
        "blocked": blocked,
        "blocked_by_me": blocked_by_me,
        "participation": participation,
    }
    if request.htmx and request.method == "GET" and request.GET.get("rafraichir"):
        return render(request, "messaging/partials/messages.html", context)  # le formulaire en cours de saisie n'est pas touché
    if request.htmx and request.method == "POST":
        return render(request, "messaging/partials/thread.html", context)
    return render(request, "messaging/conversation.html", context)


def _recipient_for(request, kind, pk):
    """Destinataire d'un nouveau message : seulement depuis une annonce, une réponse ou l'annuaire."""
    post = None
    if kind == "annonce":
        post = get_object_or_404(Post.objects.public().select_related("author__site_profile"), pk=pk)
        recipient = post.author_account
    elif kind == "reponse":
        reply = get_object_or_404(Reply.objects.select_related("post", "author"), pk=pk, is_hidden=False)
        if not reply.post.is_public:
            raise Http404
        post, recipient = reply.post, reply.author
    elif kind == "membre":
        viewer = request.user.person
        if viewer is None or not viewer.is_current_member:
            raise Http404
        person = get_object_or_404(Person.objects.in_directory().select_related("site_profile"), pk=pk)
        recipient = person.site_profile
    else:
        raise Http404
    if recipient is None or not recipient.is_active:
        raise Http404
    return recipient, post


@login_required
@require_http_methods(["GET", "POST"])
def start(request, kind, pk):
    recipient, post = _recipient_for(request, kind, pk)
    if recipient.pk == request.user.pk:
        messages.info(request, "C'est toi !")
        return redirect(post or "messaging:inbox")
    existing = services.conversation_between(request.user, recipient)
    if existing and request.method == "GET":
        return redirect(existing)
    initial = {"body": f"Bonjour, je te contacte à propos de ton annonce « {post.title} ».\n\n"} if post and kind == "annonce" else {}
    form = MessageForm(request.POST or None, initial=initial)
    if request.method == "POST":
        if not services.can_write(request.user, recipient):
            form.add_error(None, "Impossible d'écrire à cette personne.")
        elif rate_limited(request, "pm-start", limit=10, period=DAY, key=f"user:{request.user.pk}"):
            form.add_error(None, "Tu as déjà ouvert beaucoup de conversations aujourd'hui : réessaie demain.")
        elif form.is_valid():
            body = form.cleaned_data["body"]
            if spam_reasons("", body):
                form.add_error("body", "Ce message ressemble à un message automatique (liens, publicité…).")
            else:
                conversation, _ = services.start_conversation(request.user, recipient, body, post=post)
                messages.success(request, "Message envoyé.")
                return redirect(conversation)
    return render(
        request,
        "messaging/start.html",
        {"form": form, "recipient_name": member_public_name(recipient), "post": post, "kind": kind, "pk": pk},
    )


@login_required
@require_POST
def block(request, pk):
    participation = _participation(request, pk)
    other = participation.conversation.other_participant(request.user)
    if other is None:
        raise Http404
    existing = Block.objects.filter(blocker=request.user, blocked=other.member)
    if existing.exists():
        existing.delete()
        messages.success(request, f"{member_public_name(other.member)} est débloqué·e.")
    else:
        Block.objects.create(blocker=request.user, blocked=other.member)
        messages.success(request, f"{member_public_name(other.member)} ne peut plus t'écrire.")
    return redirect(participation.conversation)


@login_required
@require_POST
def archive(request, pk):
    participation = _participation(request, pk)
    Participant.objects.filter(pk=participation.pk).update(archived=not participation.archived)
    messages.success(request, "Conversation désarchivée." if participation.archived else "Conversation archivée.")
    return redirect("messaging:inbox")


@login_required
@require_POST
def delete_message(request, pk):
    message = get_object_or_404(PrivateMessage, pk=pk, sender=request.user)
    conversation = message.conversation
    message.delete()
    messages.success(request, "Message supprimé.")
    return redirect(conversation)
