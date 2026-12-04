import datetime

from django import template
from django.utils import timezone
from django.utils.timesince import timesince

from ..privacy import member_public_name, pending_public_name, public_name

register = template.Library()


@register.filter
def post_author_name(post):
    if post.author_id:
        return public_name(post.author)
    return pending_public_name(post.pending_name)


@register.filter
def member_name(member):
    return member_public_name(member)


@register.filter
def person_name(person):
    return public_name(person)


@register.filter
def since(value):
    """« il y a 3 jours », ou « à l'instant » pour une date de moins d'une minute."""
    if not value:
        return ""
    if timezone.now() - value < datetime.timedelta(minutes=1):
        return "à l'instant"
    return f"il y a {timesince(value)}"
