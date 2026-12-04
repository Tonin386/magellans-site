"""Modération a posteriori du tableau des annonces : signalements, masquage, suppression."""

from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.audit import log_activity
from core.http import smart_redirect
from core.permissions import capability_required
from noticeboard.models import Post, Reply, Report

from ..tables import table


@capability_required("content")
def noticeboard(request):
    queryset = Post.objects.select_related("author").annotate(reply_count=Count("replies"))
    status = request.GET.get("statut", "")
    if status == "hidden":
        queryset = queryset.filter(is_hidden=True)
    elif status in Post.Status.values:
        queryset = queryset.filter(status=status)
    context = table(
        request,
        queryset,
        search_fields=["title", "body", "pending_email", "pending_name", "author__email", "author__last_name", "author__first_name"],
        sorts={"date": "created_at", "publication": "published_at"},
        default_sort="-date",
        per_page=40,
    )
    context.update(
        {
            "status": status,
            "statuses": Post.Status.choices,
            "reports": Report.objects.filter(status=Report.Status.OPEN).select_related("content_type", "reporter", "reporter__site_person"),
            "counts": {
                "open": Post.objects.open().count(),
                "pending": Post.objects.filter(status=Post.Status.PENDING).count(),
                "replies": Reply.objects.count(),
            },
        }
    )
    if request.htmx and request.htmx.target == "table":
        return render(request, "backoffice/noticeboard/partials/posts_table.html", context)
    return render(request, "backoffice/noticeboard/index.html", context)


@capability_required("content")
def post_detail(request, pk):
    post = get_object_or_404(Post.objects.select_related("author"), pk=pk)
    replies = post.replies.select_related("author", "author__site_person")
    reports = Report.objects.filter(content_type__model="post", object_id=str(post.pk))
    return render(request, "backoffice/noticeboard/post.html", {"post": post, "replies": replies, "reports": reports})


def _moderate(request, obj, label):
    action = request.POST.get("action")
    if action == "hide":
        obj.is_hidden = True
        obj.hidden_reason = request.POST.get("reason", "").strip()[:300]
        obj.save(update_fields=["is_hidden", "hidden_reason"])
        log_activity(request, "noticeboard-hidden", f"{label} masquée : {obj}.", target=obj, category="content", data={"motif": obj.hidden_reason})
        messages.success(request, f"{label} masquée.")
    elif action == "unhide":
        obj.is_hidden = False
        obj.hidden_reason = ""
        obj.save(update_fields=["is_hidden", "hidden_reason"])
        log_activity(request, "noticeboard-unhidden", f"{label} de nouveau visible : {obj}.", target=obj, category="content")
        messages.success(request, f"{label} de nouveau visible.")
    elif action == "delete":
        log_activity(request, "noticeboard-deleted", f"{label} supprimée par le CA : {obj}.", category="content")
        obj.delete()
        messages.success(request, f"{label} supprimée.")
        return False
    return True


@capability_required("content")
@require_POST
def post_moderate(request, pk):
    post = get_object_or_404(Post, pk=pk)
    if _moderate(request, post, "Annonce"):
        return smart_redirect(request, "backoffice:noticeboard-post", pk=post.pk)
    return smart_redirect(request, "backoffice:noticeboard")


@capability_required("content")
@require_POST
def reply_moderate(request, pk):
    reply = get_object_or_404(Reply, pk=pk)
    post_pk = reply.post_id
    _moderate(request, reply, "Réponse")
    return smart_redirect(request, "backoffice:noticeboard-post", pk=post_pk)


@capability_required("content")
@require_POST
def report_handle(request, pk):
    report = get_object_or_404(Report, pk=pk)
    status = request.POST.get("status")
    if status in (Report.Status.HANDLED, Report.Status.DISMISSED):
        report.status = status
        report.handled_by = request.user
        report.handled_at = timezone.now()
        report.save(update_fields=["status", "handled_by", "handled_at"])
        log_activity(request, "noticeboard-report-handled", f"Signalement {report.get_status_display().lower()} : {report.target_repr}.", target=report, category="content")
        messages.success(request, "Signalement mis à jour.")
    return smart_redirect(request, "backoffice:noticeboard")
