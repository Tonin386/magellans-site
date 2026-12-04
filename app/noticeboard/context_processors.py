from django.utils.functional import SimpleLazyObject

from core.permissions import has_capability


def moderation(request):
    """Signalements à traiter (badge de l'espace CA), calculé seulement si affiché."""
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated):
        return {"open_reports": 0}

    def count():
        if not has_capability(user, "content"):
            return 0
        from .models import Report

        return Report.objects.filter(status=Report.Status.OPEN).count()

    return {"open_reports": SimpleLazyObject(count)}
