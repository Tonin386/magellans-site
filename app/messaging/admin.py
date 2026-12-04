"""Les messages privés ne sont volontairement pas consultables dans l'administration :
seuls les blocages (sans contenu) y figurent, pour le support technique."""

from django.contrib import admin

from .models import Block


@admin.register(Block)
class BlockAdmin(admin.ModelAdmin):
    list_display = ["blocker", "blocked", "created_at"]
    raw_id_fields = ["blocker", "blocked"]
