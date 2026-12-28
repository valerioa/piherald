from __future__ import annotations

import logging

import requests

from piherald.api_cache import remember, saved_payload

logging.getLogger("urllib3").setLevel(logging.WARNING)

HEADERS = {"User-Agent": "piherald/0.1 (personal weather display)"}


class DataError(Exception):
    """A weather or map request failed in a way the UI can show."""


class NetworkMiss(DataError):
    """The connection failed or timed out. A saved response may stand in."""


def get_json(url: str, params: dict | None = None, timeout: float = 12) -> dict:
    try:
        response = _get(url, params, timeout)
    except NetworkMiss as exc:
        return _saved_dict(url, params, exc)
    _raise_for_status(response)
    payload = _payload(response)
    if not isinstance(payload, dict):
        raise DataError("The service returned an unexpected document.")
    remember(url, params, payload)
    return payload


def get_document(url: str, params: dict | None = None, timeout: float = 12) -> dict | list:
    """JSON object or list. An error document from a failed status is returned."""
    try:
        response = _get(url, params, timeout)
    except NetworkMiss as exc:
        return _saved_document(url, params, exc)
    payload = _payload(response)
    if isinstance(payload, dict) and payload.get("error") and response.status_code >= 400:
        return payload
    _raise_for_status(response)
    if not isinstance(payload, (dict, list)):
        raise DataError("The service returned an unexpected document.")
    remember(url, params, payload)
    return payload


def _saved_dict(url: str, params: dict | None, exc: NetworkMiss) -> dict:
    saved = saved_payload(url, params, str(exc))
    if not isinstance(saved, dict):
        raise exc
    return saved


def _saved_document(url: str, params: dict | None, exc: NetworkMiss) -> dict | list:
    saved = saved_payload(url, params, str(exc))
    if not isinstance(saved, (dict, list)):
        raise exc
    return saved


def _get(url: str, params: dict | None, timeout: float):
    try:
        return requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    except requests.Timeout:
        raise NetworkMiss("The request timed out.") from None
    except requests.RequestException as exc:
        raise NetworkMiss(f"Network error ({exc.__class__.__name__}).") from None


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
