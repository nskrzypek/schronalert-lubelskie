"""Test configuration: everything runs offline with the deterministic mock LLM.

No API key or Google Cloud credential is needed (CI requirement).
"""

import os
import tempfile

os.environ["SCHRONALERT_MODEL_BACKEND"] = "mock"
os.environ["SESSION_DB_URL"] = "memory://"
os.environ["MEMORY_BACKEND"] = "in_memory"
os.environ["LOG_LEVEL"] = "INFO"
os.environ.pop("GOOGLE_API_KEY", None)
os.environ.pop("ENABLE_CLOUD_DLP", None)

import pytest  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

SPAN_EXPORTER = InMemorySpanExporter()


class FakeToolContext:
    """Minimal stand-in for ADK ToolContext in unit tests."""

    def __init__(self, state=None):
        self.state = dict(state or {})


@pytest.fixture
def tool_context():
    return FakeToolContext()


@pytest.fixture
def span_exporter():
    SPAN_EXPORTER.clear()
    return SPAN_EXPORTER


@pytest.fixture
async def service(span_exporter):
    from schronalert.runtime import SchronAlertService

    svc = SchronAlertService(span_exporter=span_exporter)
    yield svc
    await svc.shutdown()


@pytest.fixture
def tmp_db_path():
    with tempfile.TemporaryDirectory() as d:
        yield os.path.join(d, "memory.db")
