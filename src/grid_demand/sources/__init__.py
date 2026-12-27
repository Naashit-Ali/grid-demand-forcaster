"""One module per data provider, plus a shared HTTP helper."""

import re

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt


class SourceError(RuntimeError):
    """A data source failed or returned something we do not understand."""


def _worth_retrying(error: BaseException) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code == 429 or error.response.status_code >= 500
    return isinstance(error, httpx.TransportError)


def _wait_seconds(state) -> float:
    """Follow the server's Retry-After header, otherwise back off 5, 10, 20, 40 seconds."""
    error = state.outcome.exception()
    if isinstance(error, httpx.HTTPStatusError):
        header = error.response.headers.get("Retry-After", "")
        if header.isdigit():
            return min(int(header) + 1, 300)
    return min(5 * 2 ** (state.attempt_number - 1), 60)


@retry(
    retry=retry_if_exception(_worth_retrying),
    wait=_wait_seconds,
    stop=stop_after_attempt(5),
    reraise=True,
)
def _get(url: str, params: dict) -> httpx.Response:
    response = httpx.get(url, params=params, timeout=90, follow_redirects=True)
    response.raise_for_status()
    return response


def get(url: str, params: dict) -> httpx.Response:
    try:
        return _get(url, params)
    except httpx.HTTPStatusError as error:
        body = re.sub(r"\s+", " ", error.response.text)[:200]
        # Built without the full URL, because the ENTSO-E token travels in it.
        raise SourceError(f"{url} answered {error.response.status_code}: {body}") from None
    except httpx.TransportError as error:
        raise SourceError(f"Could not reach {url}: {type(error).__name__}") from None
