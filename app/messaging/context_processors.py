from django.utils.functional import SimpleLazyObject


def inbox(request):
    """Nombre de conversations non lues (calculé seulement si un gabarit l'affiche)."""
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated):
        return {"unread_messages": 0}
    from .services import unread_count

    return {"unread_messages": SimpleLazyObject(lambda: unread_count(user))}
