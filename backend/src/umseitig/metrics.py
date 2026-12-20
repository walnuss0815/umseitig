"""Prometheus metrics: request counts by route template, everything else counted at scrape time.

Labels only ever hold method, route template, status class, and fixed state or kind names (plus job
type names, which are set by the code). Never names, texts, file names, user names or ids.
"""

import hmac
import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import Connection, Engine, and_, func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from umseitig.auth.deps import public
from umseitig.jobs import heartbeat, registry
from umseitig.jobs import worker as _worker  # noqa: F401  (registers every job handler)
from umseitig.models import ExportItem, ImportSession, Job, Photo, PhotoSide

log = logging.getLogger(__name__)

METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
JOB_STATES = ("queued", "running", "done", "failed")
SIDE_KINDS = ("pending", "front", "back", "envelope")
SESSION_STATES = ("active", "stopping", "checking", "closed")
EXPORT_ITEM_STATES = ("waiting", "sent", "done", "already_there", "skipped", "failed")


def _family(name: str, doc: str, label: str, counts: dict[str, int]) -> GaugeMetricFamily:
    family = GaugeMetricFamily(name, doc, labels=[label])
    for key, count in counts.items():
        family.add_metric([key], count)
    return family


def _by(
    conn: Connection, column: object, states: tuple[str, ...], *where: object
) -> dict[str, int]:
    rows = conn.execute(select(column, func.count()).where(*where).group_by(column))  # type: ignore[call-overload]
    found = dict(rows.all())
    return {state: found.get(state, 0) for state in states}


class DatabaseCollector(Collector):
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def collect(self) -> Iterator[GaugeMetricFamily]:
        families: list[GaugeMetricFamily] = []
        try:
            families = self._query()
            answered = 1
        except SQLAlchemyError:
            log.exception("metrics: database query failed")
            answered = 0
        up = GaugeMetricFamily("umseitig_database_up", "1 if the database answered")
        up.add_metric([], answered)
        yield up
        yield from families

    def _query(self) -> list[GaugeMetricFamily]:
        now = datetime.now(UTC)
        # shortcut: counts are not cached, each scrape runs a few GROUP BY queries; cache them
        # once photo_side passes about a million rows
        with self.engine.connect() as conn:
            jobs = conn.execute(
                select(Job.type, Job.state, func.count()).group_by(Job.type, Job.state)
            )
            known = registry.types()
            by_job: dict[tuple[str, str], int] = {}
            for job_type, state, count in jobs:
                # an unregistered type could be anything: it must not become a label
                key = (job_type if job_type in known else "other", state)
                by_job[key] = by_job.get(key, 0) + count
            oldest = conn.execute(
                select(func.min(Job.run_after)).where(Job.state == "queued", Job.run_after <= now)
            ).scalar()
            photos = conn.execute(
                select(
                    func.count(),
                    func.count().filter(and_(Photo.visible.is_(True), Photo.deleted_at.is_(None))),
                    func.count().filter(Photo.deleted_at.is_not(None)),
                )
            ).one()
            sides = _by(conn, PhotoSide.kind, SIDE_KINDS, PhotoSide.discarded_at.is_(None))
            sessions = _by(conn, ImportSession.state, SESSION_STATES)
            items = _by(conn, ExportItem.state, EXPORT_ITEM_STATES)
        families = []
        job_family = GaugeMetricFamily(
            "umseitig_jobs", "Background jobs by type and state", labels=["type", "state"]
        )
        for job_type in sorted({t for t, _ in by_job}):
            for state in JOB_STATES:
                job_family.add_metric([job_type, state], by_job.get((job_type, state), 0))
        families.append(job_family)
        if oldest is not None and oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=UTC)
        queue_age = GaugeMetricFamily(
            "umseitig_job_oldest_queued_age_seconds", "Age of the oldest queued job that is due"
        )
        queue_age.add_metric([], (now - oldest).total_seconds() if oldest else 0)
        families.append(queue_age)
        total, visible, trashed = photos
        families += [
            _family(
                "umseitig_photos",
                "Photos: all, visible in the library, in the trash",
                "state",
                {"total": total, "visible": visible, "trashed": trashed},
            ),
            _family("umseitig_photo_sides", "Scanned sides that are not discarded", "kind", sides),
            _family("umseitig_import_sessions", "Import sessions by state", "state", sessions),
            _family("umseitig_export_items", "Export items by state", "state", items),
        ]
        if ages := heartbeat.ages(self.engine, now):
            beat = GaugeMetricFamily(
                "umseitig_worker_heartbeat_age_seconds",
                "Seconds since the freshest worker heartbeat",
            )
            beat.add_metric([], min(ages.values()))
            families.append(beat)
        return families


class Metrics:
    def __init__(self, engine: Engine) -> None:
        # one registry per app: tests build many apps in one process
        self.registry = CollectorRegistry()
        labels = ["method", "route", "status"]
        self.requests = Counter(
            "umseitig_http_requests", "HTTP requests", labels, registry=self.registry
        )
        self.durations = Histogram(
            "umseitig_http_request_duration_seconds",
            "HTTP request duration",
            labels,
            registry=self.registry,
        )
        self.registry.register(DatabaseCollector(engine))


class RequestMetrics:
    def __init__(self, app: ASGIApp, metrics: Metrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        started = time.perf_counter()

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            method = scope["method"] if scope["method"] in METHODS else "other"
            # set by the router once it found a route; the template, never the concrete path
            route = getattr(scope.get("route"), "path", None) or "other"
            labels = (method, route, f"{status // 100}xx")
            self.metrics.requests.labels(*labels).inc()
            self.metrics.durations.labels(*labels).observe(time.perf_counter() - started)


router = APIRouter(dependencies=[Depends(public)])


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request) -> Response:
    token = request.app.state.settings.metrics_token
    secret = token.get_secret_value() if token is not None else ""
    if not secret:
        raise HTTPException(404, "Not Found")  # disabled until a token is configured
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.encode(), secret.encode()):
        raise HTTPException(401, "not_authenticated", headers={"WWW-Authenticate": "Bearer"})
    return Response(
        generate_latest(request.app.state.metrics.registry), media_type=CONTENT_TYPE_LATEST
    )
