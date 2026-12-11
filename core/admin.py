from django.contrib import admin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import (FAQ, Announcement, Attachment, ContactMessage, Feedback, IdVerification, LegalRequest, LoginAttempt, Message, Notification,
                     BlockedSlot, OfficeClosure, Profile, StatusHistory, SupportChat, SupportMessage, VerificationCode, notify)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "role", "phone", "phone_verified", "email_verified", "city"]
    list_filter = ["role", "city", "phone_verified", "email_verified"]
    search_fields = ["user__username", "user__first_name", "user__last_name", "phone"]


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0


class StatusHistoryInline(admin.TabularInline):
    model = StatusHistory
    extra = 0
    readonly_fields = ["old_status", "new_status", "changed_by", "note", "created_at"]
    can_delete = False


class AttachmentInline(admin.TabularInline):
    model = Attachment
    extra = 0


@admin.register(LegalRequest)
class LegalRequestAdmin(admin.ModelAdmin):
    list_display = ["reference", "title", "kind", "practice_area", "status", "user", "created_at"]
    list_filter = ["kind", "status", "practice_area"]
    search_fields = ["reference", "title", "user__username", "user__first_name", "user__last_name"]
    inlines = [MessageInline, StatusHistoryInline, AttachmentInline]


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ["user", "text", "is_read", "created_at"]


@admin.register(StatusHistory)
class StatusHistoryAdmin(admin.ModelAdmin):
    list_display = ["request", "old_status", "new_status", "changed_by", "created_at"]
    list_filter = ["new_status"]


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ["request", "kind", "uploaded_by", "uploaded_at"]
    list_filter = ["kind"]


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "topic", "is_handled", "created_at"]
    list_filter = ["topic", "is_handled"]
    search_fields = ["name", "email", "message"]


@admin.register(FAQ)
class FAQAdmin(admin.ModelAdmin):
    list_display = ["question", "category", "order", "is_active", "is_archived"]
    list_editable = ["order", "is_active"]
    list_filter = ["category", "is_active", "is_archived"]


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ["title", "type", "published_on", "status", "updated_by", "updated_at"]
    list_filter = ["status", "type"]
    search_fields = ["title", "summary", "content"]
    readonly_fields = ["created_by", "updated_by", "created_at", "updated_at"]


class SupportMessageInline(admin.TabularInline):
    model = SupportMessage
    extra = 0


@admin.register(SupportChat)
class SupportChatAdmin(admin.ModelAdmin):
    list_display = ["__str__", "user", "handed_to_staff", "assigned_to", "is_closed", "updated_at"]
    list_filter = ["handed_to_staff", "is_closed"]
    inlines = [SupportMessageInline]


@admin.register(OfficeClosure)
class OfficeClosureAdmin(admin.ModelAdmin):
    list_display = ["date", "reason"]


@admin.register(BlockedSlot)
class BlockedSlotAdmin(admin.ModelAdmin):
    list_display = ["date", "time", "reason", "created_by"]


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ["request", "rating", "created_at"]
    list_filter = ["rating"]


@admin.register(VerificationCode)
class VerificationCodeAdmin(admin.ModelAdmin):
    """Read-only. The real code is never stored, only its hash."""
    list_display = ["user", "purpose", "channel", "attempts", "used", "created_at", "expires_at"]
    list_filter = ["purpose", "channel", "used"]
    exclude = ["code_hash"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    list_display = ["username", "ip_address", "success", "created_at"]
    list_filter = ["success"]
    search_fields = ["username", "ip_address"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(IdVerification)
class IdVerificationAdmin(admin.ModelAdmin):
    """Staff check the ID photos here until the staff pages have their own screen."""

    list_display = ["user", "id_type", "status", "how", "submitted_at", "reviewed_by"]
    list_filter = ["status", "id_type"]
    search_fields = ["user__username", "user__first_name", "user__last_name"]
    readonly_fields = ["user", "submitted_at", "front_link", "back_link"]
    fields = ["user", "id_type", "how", "front_link", "back_link", "status", "reject_reason", "submitted_at",
              "reviewed_at", "reviewed_by"]
    actions = ["approve", "reject"]

    def front_link(self, obj):
        return format_html('<a href="{}" target="_blank">Open front</a>', reverse("id_photo", args=[obj.pk, "front"]))

    def back_link(self, obj):
        return format_html('<a href="{}" target="_blank">Open back</a>', reverse("id_photo", args=[obj.pk, "back"]))

    def save_model(self, request, obj, form, change):
        if change and "status" in form.changed_data and obj.status in ("verified", "rejected"):
            obj.reviewed_at = timezone.now()
            obj.reviewed_by = request.user
            super().save_model(request, obj, form, change)
            _tell_citizen(obj)
        else:
            super().save_model(request, obj, form, change)

    @admin.action(description="Approve selected IDs")
    def approve(self, request, queryset):
        for row in queryset.exclude(status="verified"):
            row.status, row.reviewed_at, row.reviewed_by = "verified", timezone.now(), request.user
            row.save()
            _tell_citizen(row)

    @admin.action(description="Reject selected IDs (photo could not be read)")
    def reject(self, request, queryset):
        for row in queryset.exclude(status="rejected"):
            row.status, row.reviewed_at, row.reviewed_by = "rejected", timezone.now(), request.user
            row.save()
            _tell_citizen(row)


def _tell_citizen(row):
    if row.status == "verified":
        notify(row.user, "Your ID was approved. You can book a consultation now.")
    elif row.status == "rejected":
        notify(row.user, "Your last ID photo couldn't be read. Please try again in good light.")
