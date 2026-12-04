"""Tableau des annonces : recherches d'équipe, de comédien·nes, de matériel…

Une annonce appartient à une *personne* (``members.Person``), avec ou sans compte :
les annonces déposées depuis le formulaire de contact ou reprises des anciens e-mails
restent « en attente » tant que leur auteur·ice n'a pas confirmé la publication
(lien personnel ``manage_key`` envoyé par e-mail). Rien n'est public sans accord.
"""

import datetime
import secrets

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.urls import reverse
from django.utils import timezone

# Durée de publication d'une annonce (prolongeable par son auteur·ice).
POST_LIFETIME = datetime.timedelta(days=90)
# Une annonce jamais confirmée (formulaire de contact, reprise des e-mails) est effacée après ce délai.
PENDING_LIFETIME = datetime.timedelta(days=30)


def new_manage_key():
    return secrets.token_urlsafe(24)


class Category(models.TextChoices):
    CREW = "crew", "Recherche équipe technique"
    CASTING = "casting", "Casting / comédien·nes"
    SERVICES = "services", "Je propose mes services"
    GEAR = "gear", "Matériel, décor, lieu"
    PROJECT = "project", "Projet / partenariat"
    OTHER = "other", "Question / autre"


CATEGORY_ICONS = {
    "crew": "clapperboard",
    "casting": "drama",
    "services": "hand-helping",
    "gear": "camera",
    "project": "handshake",
    "other": "message-circle-question",
}


class PostQuerySet(models.QuerySet):
    def public(self):
        """Annonces visibles par tout le monde : en ligne ou pourvues, non masquées par le CA."""
        return self.filter(status__in=[Post.Status.PUBLISHED, Post.Status.RESOLVED], is_hidden=False)

    def open(self):
        return self.filter(status=Post.Status.PUBLISHED, is_hidden=False)


class Post(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "En attente de confirmation"
        PUBLISHED = "published", "En ligne"
        RESOLVED = "resolved", "Pourvue"
        ARCHIVED = "archived", "Archivée"

    class Source(models.TextChoices):
        SITE = "site", "Déposée sur le site"
        CONTACT_FORM = "contact_form", "Formulaire de contact"
        IMPORT = "import", "Reprise d'un e-mail"

    author = models.ForeignKey(
        "members.Person",
        verbose_name="Auteur·ice",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="noticeboard_posts",
    )
    category = models.CharField("Catégorie", max_length=12, choices=Category.choices, default=Category.OTHER)
    title = models.CharField("Titre", max_length=120)
    body = models.TextField("Annonce", max_length=5000)
    location = models.CharField("Lieu", max_length=100, blank=True)
    timing = models.CharField("Quand ?", max_length=100, blank=True, help_text="Ex. : tournage mi-janvier, un week-end en mars…")
    show_contact = models.BooleanField(
        "Afficher mes coordonnées",
        default=False,
        help_text="Ton e-mail et ton téléphone seront visibles des membres connecté·es (jamais des visiteurs anonymes).",
    )

    status = models.CharField("Statut", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    source = models.CharField("Origine", max_length=12, choices=Source.choices, default=Source.SITE)
    is_hidden = models.BooleanField("Masquée par le CA", default=False)
    hidden_reason = models.CharField("Motif du masquage", max_length=300, blank=True)

    # Coordonnées saisies avant confirmation (formulaire de contact, reprise des e-mails),
    # effacées dès que l'annonce est rattachée à une fiche personne.
    pending_name = models.CharField("Nom (en attente)", max_length=100, blank=True)
    pending_email = models.EmailField("E-mail (en attente)", blank=True)
    pending_phone = models.CharField("Téléphone (en attente)", max_length=20, blank=True)

    manage_key = models.CharField(max_length=64, unique=True, default=new_manage_key, editable=False)

    created_at = models.DateTimeField("Créée le", default=timezone.now)
    updated_at = models.DateTimeField("Modifiée le", auto_now=True)
    published_at = models.DateTimeField("Publiée le", null=True, blank=True)
    expires_at = models.DateTimeField("Expire le", null=True, blank=True, db_index=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Reprise des e-mails reçus sur l'adresse de contact
    import_ref = models.CharField("Référence de l'e-mail d'origine", max_length=200, unique=True, null=True, blank=True, editable=False)
    received_at = models.DateTimeField("E-mail reçu le", null=True, blank=True)
    invited_at = models.DateTimeField("Invitation envoyée le", null=True, blank=True)

    objects = PostQuerySet.as_manager()

    class Meta:
        verbose_name = "Annonce"
        ordering = ["-published_at", "-created_at"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("noticeboard:detail", kwargs={"pk": self.pk})

    def get_manage_url(self):
        return reverse("noticeboard:manage", kwargs={"key": self.manage_key})

    @property
    def is_public(self):
        return self.status in (self.Status.PUBLISHED, self.Status.RESOLVED) and not self.is_hidden

    @property
    def is_open(self):
        return self.status == self.Status.PUBLISHED and not self.is_hidden

    @property
    def is_new(self):
        return bool(self.published_at and timezone.now() - self.published_at < datetime.timedelta(days=3))

    @property
    def category_icon(self):
        return CATEGORY_ICONS.get(self.category, "megaphone")

    @property
    def author_email(self):
        if self.author_id:
            return self.author.contact_email
        return self.pending_email

    @property
    def author_account(self):
        """Compte actif de l'auteur·ice (pour la messagerie), sinon ``None``."""
        person = self.author
        if person and person.site_profile_id and person.site_profile.is_active:
            return person.site_profile
        return None

    def purge_date(self):
        start = self.invited_at or self.created_at
        return start + PENDING_LIFETIME

    def publish(self, now=None):
        now = now or timezone.now()
        self.status = self.Status.PUBLISHED
        self.published_at = self.published_at or now
        self.expires_at = now + POST_LIFETIME
        self.reminder_sent_at = None

    def extend(self, now=None):
        now = now or timezone.now()
        self.expires_at = now + POST_LIFETIME
        self.reminder_sent_at = None
        if self.status == self.Status.ARCHIVED:
            self.status = self.Status.PUBLISHED

    def is_owned_by(self, user):
        person = getattr(user, "person", None) if getattr(user, "is_authenticated", False) else None
        return bool(person and self.author_id == person.pk)


class Reply(models.Model):
    post = models.ForeignKey(Post, verbose_name="Annonce", on_delete=models.CASCADE, related_name="replies")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Auteur·ice", on_delete=models.CASCADE, related_name="noticeboard_replies"
    )
    body = models.TextField("Réponse", max_length=3000)
    show_contact = models.BooleanField(
        "Afficher mes coordonnées",
        default=False,
        help_text="Ton e-mail et ton téléphone seront visibles des membres connecté·es.",
    )
    is_hidden = models.BooleanField("Masquée par le CA", default=False)
    hidden_reason = models.CharField("Motif du masquage", max_length=300, blank=True)
    created_at = models.DateTimeField("Date", default=timezone.now)
    edited_at = models.DateTimeField("Modifiée le", null=True, blank=True)

    class Meta:
        verbose_name = "Réponse"
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Réponse de {self.author} à « {self.post} »"

    def get_absolute_url(self):
        return f"{self.post.get_absolute_url()}#reponse-{self.pk}"


class Report(models.Model):
    """Signalement d'une annonce, d'une réponse ou d'un message privé au CA."""

    class Reason(models.TextChoices):
        SPAM = "spam", "Spam ou publicité"
        ABUSE = "abuse", "Propos insultants, harcèlement"
        PRIVACY = "privacy", "Informations personnelles exposées"
        ILLEGAL = "illegal", "Contenu illégal ou arnaque"
        OTHER = "other", "Autre"

    class Status(models.TextChoices):
        OPEN = "open", "À traiter"
        HANDLED = "handled", "Traité"
        DISMISSED = "dismissed", "Classé sans suite"

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    target = GenericForeignKey("content_type", "object_id")
    target_repr = models.CharField("Contenu signalé", max_length=300, blank=True)
    excerpt = models.TextField("Extrait", blank=True)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Signalé par", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reason = models.CharField("Motif", max_length=10, choices=Reason.choices, default=Reason.OTHER)
    details = models.TextField("Précisions", blank=True, max_length=1000)
    status = models.CharField("Statut", max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    created_at = models.DateTimeField("Date", default=timezone.now)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Traité par", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    handled_at = models.DateTimeField("Traité le", null=True, blank=True)

    class Meta:
        verbose_name = "Signalement"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"Signalement ({self.get_reason_display()}) : {self.target_repr}"
