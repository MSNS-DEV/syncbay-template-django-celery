from django.contrib import admin

from newsletter.models import Delivery, ImportJob, Newsletter, Subscriber


@admin.register(Subscriber)
class SubscriberAdmin(admin.ModelAdmin[Subscriber]):
    list_display = ("email", "name", "status", "source", "created_at", "confirmed_at")
    list_filter = ("status", "source")
    search_fields = ("email", "name")
    readonly_fields = ("created_at", "confirmed_at", "unsubscribed_at")


@admin.register(Newsletter)
class NewsletterAdmin(admin.ModelAdmin[Newsletter]):
    list_display = ("subject", "status", "scheduled_at", "started_at", "finished_at")
    list_filter = ("status",)
    search_fields = ("subject",)
    readonly_fields = ("status", "periodic_task", "started_at", "finished_at", "created_at", "updated_at")


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin[Delivery]):
    list_display = ("email", "newsletter", "status", "attempts", "sent_at")
    list_filter = ("status",)
    search_fields = ("email",)
    raw_id_fields = ("newsletter", "subscriber")


@admin.register(ImportJob)
class ImportJobAdmin(admin.ModelAdmin[ImportJob]):
    list_display = ("filename", "status", "created_count", "updated_count", "skipped_count", "created_at")
    list_filter = ("status",)
    exclude = ("csv_text",)
    readonly_fields = ("task_id", "report", "error", "finished_at")
