from django import forms

from core.antispam import AntiSpamFormMixin, spam_reasons
from core.forms import StyledFormMixin

from .models import Category, Post, Reply, Report

SPAM_ERROR = (
    "Ton texte ressemble à un message automatique (liens, publicité…). "
    "Reformule-le sans liens, ou écris-nous si tu penses que c'est une erreur."
)


class PostForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Post
        fields = ["category", "title", "body", "location", "timing", "show_contact"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Ex. : Cherche ingé son pour un court-métrage en février"}),
            "body": forms.Textarea(
                attrs={
                    "rows": 8,
                    "placeholder": "Le projet, ce que tu cherches, les dates, l'ambiance… "
                    "Pas besoin d'y mettre ton téléphone : on pourra te répondre ici ou en message privé.",
                }
            ),
            "location": forms.TextInput(attrs={"placeholder": "Ex. : Paris 11e, Lyon, à distance…"}),
            "timing": forms.TextInput(attrs={"placeholder": "Ex. : tournage mi-janvier, un week-end en mars…"}),
        }
        help_texts = {"timing": ""}

    spam_name = ""

    def clean(self):
        cleaned = super().clean()
        self.spam_reasons = spam_reasons(self.spam_name or "", f"{cleaned.get('title', '')}\n{cleaned.get('body', '')}")
        if self.spam_reasons:
            raise forms.ValidationError(SPAM_ERROR, code="spam")
        return cleaned


class AnonymousPostForm(AntiSpamFormMixin, PostForm):
    """Dépôt sans compte : la publication sera confirmée par un lien envoyé par e-mail."""

    antispam_min_seconds = 8

    name = forms.CharField(
        label="Ton prénom et ton nom",
        max_length=100,
        help_text="Seuls ton prénom et l'initiale de ton nom seront affichés.",
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    email = forms.EmailField(
        label="Ton e-mail",
        help_text="Jamais affiché sans ton accord. Tu y recevras le lien pour publier ton annonce.",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    phone = forms.CharField(
        label="Téléphone", max_length=20, required=False, widget=forms.TextInput(attrs={"autocomplete": "tel", "type": "tel"})
    )

    field_order = ["name", "email", "phone", "category", "title", "body", "location", "timing", "show_contact"]

    def clean(self):
        self.spam_name = self.data.get("name", "")
        return super().clean()


class ReplyForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Reply
        fields = ["body", "show_contact"]
        widgets = {
            "body": forms.Textarea(attrs={"rows": 4, "placeholder": "Présente-toi, dis ce que tu proposes…"}),
        }
        labels = {"body": "Ta réponse"}

    def clean(self):
        cleaned = super().clean()
        if spam_reasons("", cleaned.get("body", "")):
            raise forms.ValidationError(SPAM_ERROR, code="spam")
        return cleaned


class ReportForm(StyledFormMixin, forms.Form):
    reason = forms.ChoiceField(label="Motif", choices=Report.Reason.choices, widget=forms.RadioSelect)
    details = forms.CharField(
        label="Précisions",
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Ce qui pose problème, en quelques mots."}),
    )


class BoardFilterForm(forms.Form):
    q = forms.CharField(required=False)
    categorie = forms.ChoiceField(required=False, choices=[("", "Toutes")] + list(Category.choices))
