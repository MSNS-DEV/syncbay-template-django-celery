from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import path

from newsletter.views import public, staff

admin.site.site_header = "Newsletter admin"
admin.site.site_title = "Newsletter admin"

urlpatterns = [
    path("", public.home, name="home"),
    path("subscribe/", public.subscribe, name="subscribe"),
    path("confirm/<str:token>/", public.confirm, name="confirm"),
    path("unsubscribe/<str:token>/", public.unsubscribe, name="unsubscribe"),
    path("brand.css", public.brand_css, name="brand-css"),
    path("accounts/login/", public.RateLimitedLoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("staff/", staff.dashboard, name="staff-dashboard"),
    path("staff/subscribers/", staff.subscriber_list, name="staff-subscribers"),
    path("staff/subscribers/export.csv", staff.subscriber_export, name="staff-export"),
    path("staff/subscribers/import/", staff.subscriber_import, name="staff-import"),
    path("staff/subscribers/<int:pk>/delete/", staff.subscriber_delete, name="staff-subscriber-delete"),
    path("staff/imports/<int:pk>/", staff.import_detail, name="staff-import-detail"),
    path("staff/api/tasks/<str:task_id>/", staff.task_status, name="staff-task-status"),
    path("staff/newsletters/", staff.newsletter_list, name="staff-newsletters"),
    path("staff/newsletters/new/", staff.newsletter_create, name="staff-newsletter-new"),
    path("staff/newsletters/<int:pk>/", staff.newsletter_detail, name="staff-newsletter-detail"),
    path("staff/newsletters/<int:pk>/edit/", staff.newsletter_edit, name="staff-newsletter-edit"),
    path("staff/newsletters/<int:pk>/send/", staff.newsletter_send, name="staff-newsletter-send"),
    path("staff/newsletters/<int:pk>/schedule/", staff.newsletter_schedule, name="staff-newsletter-schedule"),
    path("staff/newsletters/<int:pk>/cancel/", staff.newsletter_cancel, name="staff-newsletter-cancel"),
    path("staff/newsletters/<int:pk>/delete/", staff.newsletter_delete, name="staff-newsletter-delete"),
    path("staff/api/newsletters/<int:pk>/stats/", staff.newsletter_stats, name="staff-newsletter-stats"),
    path("admin/", admin.site.urls),
]
