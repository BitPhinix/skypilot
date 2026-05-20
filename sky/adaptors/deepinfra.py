"""DeepInfra REST API adaptor.

DeepInfra has no first-party Python SDK for GPU containers; this module is a
thin ``requests`` wrapper around the documented REST endpoints under
``https://api.deepinfra.com/v1/containers``.
"""

import os
import time
from typing import Any, Dict, Optional

from sky.adaptors import common

requests = common.LazyImport('requests')

_REST_BASE = 'https://api.deepinfra.com/v1'
_MAX_RETRIES = 3
_TIMEOUT = 30

# Credentials file: a plain text file with the bearer token on a single line.
# Mirrors RunPod's ``~/.runpod/config.toml`` pattern but kept minimal because
# DeepInfra has no vendored SDK to coexist with.
CREDENTIAL_PATH = '~/.deepinfra/api_key'
_ENV_VARS = ('DEEPINFRA_API_KEY', 'DEEPINFRA_TOKEN')


def get_api_key() -> Optional[str]:
    """Returns the configured DeepInfra API key, or None if unset.

    Lookup order: env vars (``DEEPINFRA_API_KEY``, ``DEEPINFRA_TOKEN``) then
    the credential file at ``~/.deepinfra/api_key``.
    """
    for var in _ENV_VARS:
        value = os.environ.get(var)
        if value:
            return value.strip()
    path = os.path.expanduser(CREDENTIAL_PATH)
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read().strip()
        if content:
            return content
    return None


def _require_api_key() -> str:
    key = get_api_key()
    if not key:
        raise RuntimeError(
            'DeepInfra API key is not set. Export DEEPINFRA_API_KEY or write '
            f'the token to {CREDENTIAL_PATH}.')
    return key


def rest_request(method: str,
                 path: str,
                 json: Optional[Dict[str, Any]] = None,
                 timeout: Optional[int] = None) -> Any:
    """Issues a REST call against the DeepInfra container API.

    Retries on transient network errors and 5xx/429 responses. Raises a
    ``RuntimeError`` for non-retryable 4xx responses so the caller can surface
    the server's error message to the user.
    """
    url = f'{_REST_BASE}{path}'
    headers = {
        'Authorization': f'Bearer {_require_api_key()}',
        'Content-Type': 'application/json',
    }
    attempt = 0
    while True:
        attempt += 1
        try:
            resp = requests.request(method,
                                    url,
                                    headers=headers,
                                    json=json,
                                    timeout=timeout or _TIMEOUT)
        except Exception as e:  # pylint: disable=broad-except
            if attempt >= _MAX_RETRIES:
                raise RuntimeError(
                    f'DeepInfra REST network error: {e}') from e
            time.sleep(1)
            continue

        if resp.status_code >= 500 or resp.status_code == 429:
            if attempt >= _MAX_RETRIES:
                raise RuntimeError(
                    f'DeepInfra REST error {resp.status_code}: {resp.text}')
            time.sleep(1)
            continue

        if resp.status_code >= 400:
            raise RuntimeError(
                f'DeepInfra REST error {resp.status_code}: {resp.text}')

        if resp.text:
            try:
                return resp.json()
            except Exception:  # pylint: disable=broad-except
                return resp.text
        return None
