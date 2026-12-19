"""The app run inside the eval's own process: started as a server starts it, reached through its real routes."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, redirect_stdout

import httpx
from app.infrastructure.observability import setup_observability
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@contextmanager
def output_hidden() -> Iterator[None]:
    """Keep what the app prints (one JSON line per trace event) out of what the eval prints."""
    with redirect_stdout(io.StringIO()):
        yield


def spans_in_memory(*, export: bool) -> InMemorySpanExporter:
    """Switch tracing on and keep every finished span in memory, where timings, cost and graders read them.

    With export on, the spans also go to Phoenix: its exporter stays next to the in-memory one.
    """
    with output_hidden():
        setup_observability(export=export)
    memory = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    if export:
        provider.add_span_processor(SimpleSpanProcessor(memory), replace_default_processor=False)
    else:
        provider.add_span_processor(SimpleSpanProcessor(memory))
    return memory


@asynccontextmanager
async def client_for(app) -> AsyncIterator[httpx.AsyncClient]:
    """Start the app once, as a server does, and give a client that posts to it without a network.

    One event loop serves the whole run, so anything the app keeps between requests stays bound to it.
    The client has no timeout of its own: with no network there is nothing for it to time, and each
    case has its own deadline.
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    with output_hidden():
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://fursah.eval", timeout=None) as client:
            yield client
    finally:
        with output_hidden():
            await lifespan.__aexit__(None, None, None)
