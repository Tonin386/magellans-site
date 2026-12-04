"""Tableau des annonces : pages publiques, dépôt, réponses, gestion par lien personnel."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from core.antispam import rate_limited
from core.audit import log_activity
from core.http import smart_redirect
from core.permissions import has_capability

from . import services
from .forms import AnonymousPostForm, PostForm, ReplyForm, ReportForm
from .models import Category, Post, Reply

DAY = 24 * 60 * 60
PER_PAGE = 18


def _base_template(request):
    return "layouts/app.html" if request.user.is_authenticated else "layouts/public.html"


def _is_moderator(user):
    return has_capability(user, "content")


def _can_manage(post, user):
    return post.is_owned_by(user) or _is_moderator(user)


def board_list(request):
    posts = Post.objects.public().select_related("author").annotate(
        reply_count=Count("replies", filter=Q(replies__is_hidden=False))
    )
    query = (request.GET.get("q") or "").strip()
    category = request.GET.get("categorie") or ""
    show_resolved = request.GET.get("pourvues") == "1"
    if not show_resolved:
        posts = posts.filter(status=Post.Status.PUBLISHED)
    if category in Category.values:
        posts = posts.filter(category=category)
    else:
        category = ""
    for word in query.split():
        posts = posts.filter(Q(title__icontains=word) | Q(body__icontains=word) | Q(location__icontains=word))
    posts = posts.order_by("status", "-published_at")  # « published » avant « resolved »
    page = Paginator(posts, PER_PAGE).get_page(request.GET.get("page"))
    context = {
        "page": page,
        "posts": page.object_list,
        "query": query,
        "category": category,
        "categories": Category.choices,
        "show_resolved": show_resolved,
        "open_count": Post.objects.open().count(),
        "base_template": _base_template(request),
    }
    template = "noticeboard/partials/post_list.html" if request.htmx and request.htmx.target == "board-results" else "noticeboard/list.html"
    return render(request, template, context)


def post_detail(request, pk):
    post = get_object_or_404(Post.objects.select_related("author", "author__site_profile"), pk=pk)
    is_moderator = _is_moderator(request.user)
    is_owner = post.is_owned_by(request.user)
    if not (post.is_public or is_owner or is_moderator):
        raise Http404
    replies = services.replies_visible_to(post, request.user, is_moderator=is_moderator)
    author_account = post.author_account
    can_message = bool(
        request.user.is_authenticated and author_account and author_account.pk != request.user.pk
    )
    context = {
        "post": post,
        "replies": replies,
        "reply_form": ReplyForm() if request.user.is_authenticated and post.is_open else None,
        "is_owner": is_owner,
        "is_moderator": is_moderator,
        "can_message": can_message,
        "base_template": _base_template(request),
        "others": Post.objects.open().exclude(pk=post.pk).filter(category=post.category)[:3],
    }
    return render(request, "noticeboard/detail.html", context)


@require_http_methods(["GET", "POST"])
def post_create(request):
    user = request.user
    if user.is_authenticated:
        person = user.person
        if person is None or not person.clean_first_name:
            messages.warning(request, "Indique d'abord ton prénom dans ton profil : il sera affiché sur ton annonce.")
            return redirect(f"{reverse('members:profile')}?next={reverse('noticeboard:create')}")
        form = PostForm(request.POST or None)
        if request.method == "POST":
            if rate_limited(request, "nb-post", limit=5, period=DAY, key=f"user:{user.pk}"):
                form.add_error(None, "Tu as déjà publié plusieurs annonces aujourd'hui : réessaie demain.")
            elif form.is_valid():
                post = services.create_site_post(person, request, **form.cleaned_data)
                messages.success(request, "Ton annonce est en ligne ! Tu seras prévenu·e par e-mail à chaque réponse.")
                return redirect(post)
        return render(request, "noticeboard/form.html", {"form": form, "base_template": _base_template(request)})

    form = AnonymousPostForm(request.POST or None)
    if request.method == "POST":
        if rate_limited(request, "nb-post-anon", limit=3, period=3600):
            form.add_error(None, "Trop d'annonces envoyées depuis ta connexion. Réessaie dans une heure.")
        elif form.is_valid():
            data = form.cleaned_data
            if rate_limited(request, "nb-post-email", limit=3, period=DAY, key=data["email"].lower()):
                form.add_error(None, "Plusieurs annonces ont déjà été déposées avec cette adresse aujourd'hui : réessaie demain.")
            elif rate_limited(request, "nb-post-all", limit=30, period=DAY, key="site"):
                form.add_error(None, "Le tableau reçoit exceptionnellement beaucoup d'annonces : réessaie demain, désolé !")
            else:
                fields = {key: data[key] for key in ("category", "title", "body", "location", "timing", "show_contact")}
                post = services.create_pending_post(name=data["name"], email=data["email"], phone=data["phone"], **fields)
                log_activity(request, "noticeboard-pending", f"Annonce déposée sans compte, en attente de confirmation : « {post.title} ».", target=post, category="content")
                return render(request, "noticeboard/check_email.html", {"email": data["email"], "base_template": _base_template(request)})
    return render(request, "noticeboard/form.html", {"form": form, "anonymous": True, "base_template": _base_template(request)})


@login_required
@require_http_methods(["GET", "POST"])
def post_edit(request, pk):
    post = get_object_or_404(Post, pk=pk)
    if not _can_manage(post, request.user):
        raise PermissionDenied
    form = PostForm(request.POST or None, instance=post)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_activity(request, "noticeboard-edited", f"Annonce modifiée : « {post.title} ».", target=post, category="content")
        messages.success(request, "Annonce mise à jour.")
        return redirect(post)
    return render(request, "noticeboard/form.html", {"form": form, "post": post, "base_template": _base_template(request)})


def _apply_action(request, post, action):
    """Actions de l'auteur·ice (ou du CA). Retourne ``False`` si l'annonce a été supprimée."""
    if action == "resolve" and post.status == Post.Status.PUBLISHED:
        post.status = Post.Status.RESOLVED
        post.save(update_fields=["status", "updated_at"])
        messages.success(request, "Bravo ! L'annonce est marquée comme pourvue et n'accepte plus de réponses.")
    elif action == "reopen" and post.status in (Post.Status.RESOLVED, Post.Status.ARCHIVED):
        post.status = Post.Status.PUBLISHED
        post.extend()
        post.save()
        messages.success(request, "L'annonce est de nouveau en ligne pour 90 jours.")
    elif action == "extend" and post.status in (Post.Status.PUBLISHED, Post.Status.ARCHIVED):
        post.extend()
        post.save()
        messages.success(request, f"L'annonce reste en ligne jusqu'au {post.expires_at:%d/%m/%Y}.")
    elif action == "delete":
        title = post.title
        log_activity(request, "noticeboard-deleted", f"Annonce supprimée : « {title} ».", category="content")
        post.delete()
        messages.success(request, f"L'annonce « {title} » a été supprimée définitivement.")
        return False
    return True


@login_required
@require_POST
def post_action(request, pk, action):
    post = get_object_or_404(Post, pk=pk)
    if not _can_manage(post, request.user):
        raise PermissionDenied
    if _apply_action(request, post, action):
        return smart_redirect(request, post)
    return smart_redirect(request, "noticeboard:mine" if post.is_owned_by(request.user) else "noticeboard:list")


@login_required
def my_posts(request):
    person = request.user.person
    posts = (
        Post.objects.filter(author=person).annotate(reply_count=Count("replies")).order_by("-created_at")
        if person
        else Post.objects.none()
    )
    replied = (
        Post.objects.public()
        .filter(replies__author=request.user)
        .exclude(author=person)
        .distinct()
        .order_by("-published_at")[:10]
    )
    return render(request, "noticeboard/mine.html", {"posts": posts, "replied": replied})


@require_http_methods(["GET", "POST"])
def manage(request, key):
    """Gestion par lien personnel (sans compte) : publier, modifier, clore, supprimer."""
    post = Post.objects.filter(manage_key=key).select_related("author", "author__site_profile").first()
    if post is None:
        return render(request, "noticeboard/manage_gone.html", {"base_template": _base_template(request)}, status=404)
    form = PostForm(request.POST or None, instance=post)
    action = request.POST.get("action", "")
    if request.method == "POST":
        if action in ("publish", "save"):
            if form.is_valid():
                form.save(commit=False)
                if post.status == Post.Status.PENDING and action == "publish":
                    services.publish_post(post, request)
                    messages.success(request, "Ton annonce est en ligne ! Tu seras prévenu·e par e-mail à chaque réponse.")
                else:
                    post.save()
                    messages.success(request, "Annonce mise à jour.")
                return redirect("noticeboard:manage", key=key)
        elif action == "decline":
            log_activity(request, "noticeboard-declined", f"Publication refusée par son auteur·ice : « {post.title} ».", category="content")
            post.delete()
            return render(request, "noticeboard/manage_gone.html", {"declined": True, "base_template": _base_template(request)})
        elif action == "account" and post.author_id:
            if rate_limited(request, "nb-account", limit=3, period=DAY, key=f"post:{post.pk}"):
                messages.error(request, "Trop de demandes : réessaie demain.")
            elif services.create_account_for(post.author):
                messages.success(request, f"C'est parti ! Un e-mail vient d'être envoyé à {post.author.contact_email} pour choisir ton mot de passe.")
            else:
                messages.info(request, "Un compte existe déjà avec cette adresse : connecte-toi (ou utilise « Mot de passe oublié »).")
            return redirect("noticeboard:manage", key=key)
        elif action in ("resolve", "reopen", "extend", "delete"):
            if not _apply_action(request, post, action):
                return render(request, "noticeboard/manage_gone.html", {"deleted": True, "base_template": _base_template(request)})
            return redirect("noticeboard:manage", key=key)
    has_account = bool(post.author and post.author.site_profile_id)
    return render(
        request,
        "noticeboard/manage.html",
        {"post": post, "form": form, "has_account": has_account, "base_template": _base_template(request)},
    )


@login_required
@require_POST
def reply_create(request, pk):
    post = get_object_or_404(Post, pk=pk)
    if not post.is_open:
        messages.error(request, "Cette annonce n'accepte plus de réponses.")
        return smart_redirect(request, post)
    form = ReplyForm(request.POST)
    if rate_limited(request, "nb-reply", limit=30, period=3600, key=f"user:{request.user.pk}"):
        form.add_error(None, "Tu as envoyé beaucoup de réponses : patiente un peu avant de recommencer.")
    elif form.is_valid():
        reply = form.save(commit=False)
        reply.post = post
        reply.author = request.user
        reply.save()
        services.notify_reply(reply)
        messages.success(request, "Réponse publiée.")
        return smart_redirect(request, reply.get_absolute_url())
    return render(
        request,
        "noticeboard/partials/reply_form.html" if request.htmx else "noticeboard/detail.html",
        {
            "post": post,
            "reply_form": form,
            "replies": services.replies_visible_to(post, request.user, is_moderator=_is_moderator(request.user)),
            "base_template": _base_template(request),
        },
        status=422 if request.htmx else 200,
    )


@login_required
@require_POST
def reply_delete(request, pk):
    reply = get_object_or_404(Reply.objects.select_related("post"), pk=pk)
    if reply.author_id != request.user.pk and not _is_moderator(request.user):
        raise PermissionDenied
    post = reply.post
    if reply.author_id != request.user.pk:
        log_activity(request, "noticeboard-reply-deleted", f"Réponse de {reply.author} supprimée sur « {post.title} ».", target=post, category="content")
    reply.delete()
    messages.success(request, "Réponse supprimée.")
    return smart_redirect(request, post)


REPORTABLE = {"annonce": Post, "reponse": Reply}


@require_http_methods(["GET", "POST"])
def report(request, kind, pk):
    model = REPORTABLE.get(kind)
    if kind == "message":
        from messaging.models import PrivateMessage

        model = PrivateMessage
    if model is None:
        raise Http404
    target = get_object_or_404(model, pk=pk)
    if kind == "message":
        if not (request.user.is_authenticated and target.conversation.participants.filter(member=request.user).exists()):
            raise Http404
        back = reverse("messaging:conversation", kwargs={"pk": target.conversation_id})
    else:
        post = target if kind == "annonce" else target.post
        if not post.is_public:
            raise Http404
        back = target.get_absolute_url()
    form = ReportForm(request.POST or None)
    done = False
    if request.method == "POST":
        if rate_limited(request, "nb-report", limit=10, period=3600):
            form.add_error(None, "Trop de signalements envoyés : réessaie plus tard.")
        elif form.is_valid():
            services.report_content(target, reporter=request.user, reason=form.cleaned_data["reason"], details=form.cleaned_data["details"], request=request)
            done = True
            if not request.htmx:
                messages.success(request, "Merci : le CA a été prévenu et va examiner ce contenu.")
                return redirect(back)
    template = "noticeboard/partials/report_form.html" if request.htmx else "noticeboard/report.html"
    return render(
        request,
        template,
        {"form": form, "kind": kind, "target": target, "done": done, "back": back, "base_template": _base_template(request)},
    )
