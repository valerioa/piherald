from __future__ import annotations

import logging

import requests

logging.getLogger("urllib3").setLevel(logging.WARNING)

HEADERS = {"User-Agent": "piherald/0.1 (personal weather display)"}


class DataError(Exception):
    """A weather or map request failed in a way the UI can show."""


def get_json(url: str, params: dict | None = None, timeout: float = 12) -> dict:
    response = _get(url, params, timeout)
    _raise_for_status(response)
    payload = _payload(response)
    if not isinstance(payload, dict):
        raise DataError("The service returned an unexpected document.")
    return payload


def get_document(url: str, params: dict | None = None, timeout: float = 12) -> dict | list:
    """JSON object or list. An error document from a failed status is returned."""
    response = _get(url, params, timeout)
    payload = _payload(response)
    if isinstance(payload, dict) and payload.get("error") and response.status_code >= 400:
        return payload
    _raise_for_status(response)
    if not isinstance(payload, (dict, list)):
        raise DataError("The service returned an unexpected document.")
    return payload


def _get(url: str, params: dict | None, timeout: float):
    try:
        return requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    except requests.Timeout:
        raise DataError("The request timed out.") from None
    except requests.RequestException as exc:
        raise DataError(f"Network error ({exc.__class__.__name__}).") from None


def _payload(response) -> dict | list:
    try:
        payload = response.json()
    except ValueError:
        raise DataError("The service returned something that was not JSON.") from None
    if not isinstance(payload, (dict, list)):
        raise DataError("The service returned an unexpected document.")
    return payload


def _raise_for_status(response) -> None:
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        raise DataError(f"Network error ({exc.__class__.__name__}).") from None
