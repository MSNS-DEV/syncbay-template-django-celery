"""Staff UI: dashboard, subscribers, CSV import/export, newsletters."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from celery.result import AsyncResult
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    JsonResponse,
    StreamingHttpResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from newsletter import services
from newsletter.csvio import CsvFormatError, decode_upload, write_csv
from newsletter.forms import ImportForm, NewsletterForm, ScheduleForm, SubscriberFilterForm
from newsletter.health import worker_state
from newsletter.models import Delivery, ImportJob, Newsletter, Subscriber
from newsletter.redis_client import get_redis
from newsletter.rendering import render_html
from newsletter.tasks import import_subscribers
from newsletter.views.public import request_origin

View = Callable[..., HttpResponseBase]


def staff_required(view: View) -> View:
    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        user = request.user
        if user.is_authenticated and user.is_active and user.is_staff:
            return view(request, *args, **kwargs)
        if request.path.startswith("/staff/api/"):
            return JsonResponse({"error": "staff login required"}, status=403)
        from django.contrib.auth.views import redirect_to_login

        return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)

    return never_cache(wrapper)


def _worker_status() -> str:
    try:
        value = get_redis().get(settings.WORKER_HEARTBEAT_KEY)
    except Exception:
        return "stale"
    return worker_state(value if isinstance(value, str) else None)


def _subscriber_counts() -> dict[str, int]:
    rows = Subscriber.objects.values("status").annotate(n=Count("id"))
    counts = {status: 0 for status, _ in Subscriber.Status.choices}
    for row in rows:
        counts[row["status"]] = row["n"]
    counts["total"] = sum(counts.values())
    return counts


def delivery_counts(newsletter_id: int) -> dict[str, int]:
    return Delivery.objects.filter(newsletter_id=newsletter_id).aggregate(
        total=Count("id"),
        queued=Count("id", filter=Q(status=Delivery.Status.QUEUED)),
        sent=Count("id", filter=Q(status=Delivery.Status.SENT)),
        failed=Count("id", filter=Q(status=Delivery.Status.FAILED)),
    )


@staff_required
@require_GET
def dashboard(request: HttpRequest) -> HttpResponse:
    context = {
        "counts": _subscriber_counts(),
        "newsletters": Newsletter.objects.all()[:5],
        "imports": ImportJob.objects.all()[:3],
        "worker": _worker_status(),
        "email_configured": settings.EMAIL_CONFIGURED,
    }
    return render(request, "newsletter/staff/dashboard.html", context)


# ------------------------------------------------------------------------------------------
# Subscribers
# ------------------------------------------------------------------------------------------


def _filtered_subscribers(request: HttpRequest) -> tuple[SubscriberFilterForm, QuerySet[Subscriber]]:
    form = SubscriberFilterForm(request.GET or None)
    queryset = Subscriber.objects.all()
    if form.is_valid():
        q = form.cleaned_data["q"].strip()
        if q:
            queryset = queryset.filter(Q(email__icontains=q) | Q(name__icontains=q))
        if form.cleaned_data["status"]:
            queryset = queryset.filter(status=form.cleaned_data["status"])
        if form.cleaned_data["source"]:
            queryset = queryset.filter(source=form.cleaned_data["source"])
    return form, queryset


@staff_required
@require_GET
def subscriber_list(request: HttpRequest) -> HttpResponse:
    form, queryset = _filtered_subscribers(request)
    page = Paginator(queryset, 50).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "newsletter/staff/subscribers.html",
        {"form": form, "page": page, "query": query.urlencode(), "counts": _subscriber_counts()},
    )


@staff_required
@require_POST
def subscriber_delete(request: HttpRequest, pk: int) -> HttpResponse:
    subscriber = get_object_or_404(Subscriber, pk=pk)
    subscriber.delete()
    messages.success(request, f"Deleted {subscriber.email}.")
    return redirect("staff-subscribers")


@staff_required
@require_GET
def subscriber_export(request: HttpRequest) -> StreamingHttpResponse:
    _, queryset = _filtered_subscribers(request)
    rows = queryset.order_by("id").values_list(
        "email", "name", "status", "source", "created_at", "confirmed_at"
    )
    response = StreamingHttpResponse(
        write_csv(rows.iterator(chunk_size=2000)), content_type="text/csv; charset=utf-8"
    )
    stamp = timezone.now().strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = f'attachment; filename="subscribers-{stamp}.csv"'
    return response


@staff_required
@require_http_methods(["GET", "POST"])
def subscriber_import(request: HttpRequest) -> HttpResponse:
    form = ImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            text = decode_upload(upload.read())
        except CsvFormatError as exc:
            form.add_error("file", str(exc))
        else:
            task_id = str(uuid.uuid4())
            with transaction.atomic():
                job = ImportJob.objects.create(
                    filename=str(upload.name)[:255],
                    created_by=request.user,  # type: ignore[misc]
                    task_id=task_id,
                    csv_text=text,
                )
                transaction.on_commit(lambda: import_subscribers.apply_async(args=(job.pk,), task_id=task_id))
            return redirect("staff-import-detail", pk=job.pk)
    status = 400 if request.method == "POST" else 200
    return render(
        request,
        "newsletter/staff/import.html",
        {
            "form": form,
            "imports": ImportJob.objects.all()[:10],
            "max_mb": settings.IMPORT_MAX_BYTES // (1024 * 1024),
        },
        status=status,
    )


@staff_required
@require_GET
def import_detail(request: HttpRequest, pk: int) -> HttpResponse:
    job = get_object_or_404(ImportJob, pk=pk)
    return render(request, "newsletter/staff/import_detail.html", {"job": job})


def _import_payload(job: ImportJob) -> dict[str, Any]:
    return {
        "id": job.pk,
        "status": job.status,
        "filename": job.filename,
        "total_rows": job.total_rows,
        "created": job.created_count,
        "updated": job.updated_count,
        "skipped": job.skipped_count,
        "report": job.report,
        "error": job.error,
    }


@staff_required
@require_GET
def task_status(request: HttpRequest, task_id: str) -> JsonResponse:
    job = ImportJob.objects.filter(task_id=task_id).first()
    if job is None:
        return JsonResponse({"error": "unknown task"}, status=404)
    result: AsyncResult[Any] = AsyncResult(task_id)
    state = result.state
    progress: dict[str, Any] = {"processed": 0, "total": 0}
    info = result.info
    if isinstance(info, dict):
        progress = {"processed": info.get("processed", 0), "total": info.get("total", 0)}
    # The DB row is the source of truth once the job has finished (results expire after a day).
    if job.status in {ImportJob.Status.DONE, ImportJob.Status.FAILED}:
        state = "SUCCESS" if job.status == ImportJob.Status.DONE else "FAILURE"
        progress = {"processed": job.total_rows, "total": job.total_rows}
    return JsonResponse(
        {
            "task_id": task_id,
            "state": state,
            "ready": job.status in {ImportJob.Status.DONE, ImportJob.Status.FAILED},
            "progress": progress,
            "job": _import_payload(job),
        }
    )


# ------------------------------------------------------------------------------------------
# Newsletters
# ------------------------------------------------------------------------------------------


@staff_required
@require_GET
def newsletter_list(request: HttpRequest) -> HttpResponse:
    newsletters = Newsletter.objects.annotate(
        sent_count=Count("deliveries", filter=Q(deliveries__status=Delivery.Status.SENT)),
        failed_count=Count("deliveries", filter=Q(deliveries__status=Delivery.Status.FAILED)),
    ).order_by("-created_at", "-id")
    page = Paginator(newsletters, 25).get_page(request.GET.get("page"))
    return render(request, "newsletter/staff/newsletters.html", {"page": page})


def _compose(request: HttpRequest, newsletter: Newsletter | None) -> HttpResponse:
    if newsletter is not None and not newsletter.editable:
        messages.error(request, "Sent newsletters cannot be edited.")
        return redirect("staff-newsletter-detail", pk=newsletter.pk)
    form = NewsletterForm(request.POST or None, instance=newsletter)
    preview_html = ""
    status = 200
    if request.method == "POST":
        if form.is_valid():
            if request.POST.get("action") == "preview":
                preview_html = render_html(form.cleaned_data["body_markdown"])
            else:
                saved = form.save(commit=False)
                if saved.created_by_id is None:
                    saved.created_by = request.user  # type: ignore[assignment]
                saved.save()
                messages.success(request, "Newsletter saved.")
                return redirect("staff-newsletter-detail", pk=saved.pk)
        else:
            status = 400
    elif newsletter is not None:
        preview_html = render_html(newsletter.body_markdown)
    return render(
        request,
        "newsletter/staff/compose.html",
        {"form": form, "newsletter": newsletter, "preview_html": preview_html},
        status=status,
    )


@staff_required
@require_http_methods(["GET", "POST"])
def newsletter_create(request: HttpRequest) -> HttpResponse:
    return _compose(request, None)


@staff_required
@require_http_methods(["GET", "POST"])
def newsletter_edit(request: HttpRequest, pk: int) -> HttpResponse:
    return _compose(request, get_object_or_404(Newsletter, pk=pk))


@staff_required
@require_GET
def newsletter_detail(
    request: HttpRequest, pk: int, schedule_form: ScheduleForm | None = None
) -> HttpResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    deliveries = newsletter.deliveries.all()
    status_filter = request.GET.get("status", "")
    if status_filter in Delivery.Status.values:
        deliveries = deliveries.filter(status=status_filter)
    page = Paginator(deliveries, 50).get_page(request.GET.get("page"))
    return render(
        request,
        "newsletter/staff/newsletter_detail.html",
        {
            "newsletter": newsletter,
            "html": render_html(newsletter.body_markdown),
            "stats": delivery_counts(newsletter.pk),
            "active_subscribers": Subscriber.objects.filter(status=Subscriber.Status.ACTIVE).count(),
            "page": page,
            "status_filter": status_filter,
            "statuses": Delivery.Status.choices,
            "schedule_form": schedule_form or ScheduleForm(),
            "time_zone": settings.TIME_ZONE,
        },
        status=400 if schedule_form is not None else 200,
    )


@staff_required
@require_POST
def newsletter_send(request: HttpRequest, pk: int) -> HttpResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    try:
        services.send_now(newsletter, request_origin(request))
    except services.ScheduleError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Sending started. Delivery records update below.")
    return redirect("staff-newsletter-detail", pk=pk)


@staff_required
@require_POST
def newsletter_schedule(request: HttpRequest, pk: int) -> HttpResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    form = ScheduleForm(request.POST)
    if not form.is_valid():
        request.method = "GET"
        return newsletter_detail(request, pk, schedule_form=form)  # type: ignore[return-value]
    try:
        services.schedule(newsletter, form.cleaned_data["send_at"], request_origin(request))
    except services.ScheduleError as exc:
        messages.error(request, str(exc))
    else:
        local = timezone.localtime(form.cleaned_data["send_at"])
        messages.success(request, f"Scheduled for {local:%Y-%m-%d %H:%M} {settings.TIME_ZONE}.")
    return redirect("staff-newsletter-detail", pk=pk)


@staff_required
@require_POST
def newsletter_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    try:
        services.cancel_schedule(newsletter)
    except services.ScheduleError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Schedule cancelled; the newsletter is a draft again.")
    return redirect("staff-newsletter-detail", pk=pk)


@staff_required
@require_POST
def newsletter_delete(request: HttpRequest, pk: int) -> HttpResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    if newsletter.status in {Newsletter.Status.QUEUED, Newsletter.Status.SENDING}:
        messages.error(request, "A newsletter cannot be deleted while it is sending.")
        return redirect("staff-newsletter-detail", pk=pk)
    if newsletter.status == Newsletter.Status.SCHEDULED:
        services.cancel_schedule(newsletter)
    newsletter.delete()
    messages.success(request, f"Deleted “{newsletter.subject}”.")
    return redirect("staff-newsletters")


@staff_required
@require_GET
def newsletter_stats(request: HttpRequest, pk: int) -> JsonResponse:
    newsletter = get_object_or_404(Newsletter, pk=pk)
    return JsonResponse({"id": newsletter.pk, "status": newsletter.status, **delivery_counts(pk)})
