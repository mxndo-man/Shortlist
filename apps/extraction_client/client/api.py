# synced from shortlist-extractor v0.5.1 client/

import os

import httpx

from .models import ExtractionResult, FetchedPosting, FieldValue
from .stub_data import STUB_FIELDS, stub_postings

# Seconds to wait for the extractor. Background jobs can wait longer for the CPU student:
# set EXTRACTOR_TIMEOUT (compose.yaml uses 300).
TIMEOUT_SECONDS = float(os.environ.get("EXTRACTOR_TIMEOUT", "30"))


class ExtractionError(Exception):
    """The extraction service couldn't answer. Fall back to manual entry."""


def _mode() -> str:
    return os.environ.get("EXTRACTOR_MODE", "stub")


def _base_url() -> str:
    return os.environ.get("EXTRACTOR_URL", "http://localhost:8001")


def extract(
    *,
    text: str | None = None,
    url: str | None = None,
    fields: list[str] | None = None,
    title: str | None = None,
    organization: str | None = None,
    location: str | None = None,
    http: httpx.Client | None = None,
) -> ExtractionResult:
    # Extract fields from posting text (or a supported job board URL).
    if (text is None) == (url is None):
        raise ValueError("Pass exactly one of text= or url=.")
    if _mode() == "stub":
        wanted = fields or list(STUB_FIELDS)
        return ExtractionResult(
            backend="offline-stub",
            model_version="stub-1",
            fields={name: FieldValue(**STUB_FIELDS[name]) for name in wanted},
        )
    payload = {"text": text, "url": url, "fields": fields}
    # Send the job board's header with stored text, so the model sees header + body
    if title is not None:
        payload |= {"title": title, "organization": organization, "location": location}
    data = _post("/v1/extract", payload, http)
    return ExtractionResult.from_json(data)


def fetch_source(
    *, provider: str, token: str, http: httpx.Client | None = None
) -> list[FetchedPosting]:
    # fetch one employer's internship postings from its public job board
    if _mode() == "stub":
        return [FetchedPosting.from_json(p) for p in stub_postings(provider, token)]
    data = _post("/v1/sources/fetch", {"provider": provider, "token": token}, http)
    return [FetchedPosting.from_json(p) for p in data["postings"]]


def _post(path: str, payload: dict, http: httpx.Client | None) -> dict:
    # `http` lets tests pass FastAPI's TestClient instead of a real network client.
    try:
        if http is not None:
            response = http.post(path, json=payload)
        else:
            with httpx.Client(base_url=_base_url(), timeout=TIMEOUT_SECONDS) as client:
                response = client.post(path, json=payload)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        status, body = exc.response.status_code, exc.response.text[:200]
        raise ExtractionError(f"Extractor returned {status}: {body}") from exc
    except httpx.HTTPError as exc:
        raise ExtractionError(
            f"Couldn't reach the extractor at {_base_url()}: {exc}"
        ) from exc
