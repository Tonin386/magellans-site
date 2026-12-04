from django.contrib import admin

from .models import Post, Reply, Report


class ReplyInline(admin.TabularInline):
    model = Reply
    extra = 0
    raw_id_fields = ["author"]
    fields = ["author", "body", "show_contact", "is_hidden", "created_at"]


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ["title", "category", "status", "source", "is_hidden", "published_at", "expires_at"]
    list_filter = ["status", "category", "source", "is_hidden"]
    search_fields = ["title", "body", "pending_email", "author__email", "author__last_name"]
    raw_id_fields = ["author"]
    readonly_fields = ["import_ref", "created_at", "updated_at"]
    inlines = [ReplyInline]


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ["target_repr", "reason", "status", "created_at", "handled_by"]
    list_filter = ["status", "reason"]
    raw_id_fields = ["reporter", "handled_by"]
