from django import forms

from core.antispam import AntiSpamFormMixin, spam_reasons
from core.forms import StyledFormMixin
from noticeboard.models import Category


class ContactForm(StyledFormMixin, AntiSpamFormMixin, forms.Form):
    antispam_min_seconds = 5  # personne n'écrit un message en moins de 5 secondes

    name = forms.CharField(label="Ton nom", max_length=100, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="Ton e-mail", widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    phone = forms.CharField(
        label="Téléphone", max_length=20, required=False, widget=forms.TextInput(attrs={"autocomplete": "tel", "type": "tel"})
    )
    subject = forms.ChoiceField(
        label="Sujet",
        choices=[
            ("question", "Une question sur l'association"),
            ("membership", "Adhésion"),
            ("project", "Un projet, une captation, un partenariat"),
            ("warehouse", "Le magasin de matériel"),
            ("other", "Autre chose"),
        ],
    )
    message = forms.CharField(
        label="Ton message", max_length=5000, widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Raconte-nous…"})
    )
    # Publication facultative sur le tableau des annonces (après confirmation par e-mail).
    publish = forms.BooleanField(
        label="Publier aussi ma demande sur le tableau des annonces",
        required=False,
        help_text="Toute la communauté pourra la lire et y répondre. Seuls ton prénom et l'initiale de ton nom seront affichés ; "
        "tu confirmeras la publication par e-mail et pourras la supprimer à tout moment.",
        widget=forms.CheckboxInput(attrs={"@change": "sync()"}),
    )
    post_title = forms.CharField(
        label="Titre de l'annonce",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Ex. : Cherche monteur·se pour un clip"}),
    )
    post_category = forms.ChoiceField(
        label="Catégorie", required=False, choices=[("", "Choisis une catégorie")] + list(Category.choices)
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.spam_reasons = []

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("publish"):
            if not cleaned.get("post_title", "").strip():
                self.add_error("post_title", "Donne un titre à ton annonce.")
            if not cleaned.get("post_category"):
                self.add_error("post_category", "Choisis une catégorie.")
        text = f"{cleaned.get('post_title', '')}\n{cleaned.get('message', '')}"
        self.spam_reasons = spam_reasons(cleaned.get("name", ""), text)
        if self.spam_reasons:
            raise forms.ValidationError(
                "Ton message ressemble à un message automatique (liens, publicité…) et n'a pas été envoyé. "
                "Reformule-le sans liens, ou écris-nous directement par e-mail.",
                code="spam",
            )
        return cleaned
