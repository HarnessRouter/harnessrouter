"""Where a connection's secrets are kept: the gateway's encrypted secret store (backing.SecretStore), bound by
routes.install. A bot token, a webhook secret, a Slack signing secret, a WhatsApp token, App Secret and verify token
are written here and nowhere else: never in a record, never in a log line, never in an answer.

Each secret is filed under the organization's own secret space and a name made from the account id and what it is
(core.secret_name). A credential is only ever written where it is encrypted at rest: on a server with no
HR_SECRET_KEY the write is refused, as it is for every other credential the gateway keeps.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import HTTPException


class SecretError(RuntimeError):
    """The secret store could not be read or written. Its words never carry a secret or its name."""


# bound by routes.install: (space, name) -> value | None; (space, name, value); (space, name)
_get: Callable[[str, str], Awaitable[str | None]] | None = None
_put: Callable[[str, str, str], Awaitable[None]] | None = None
_delete: Callable[[str, str], Awaitable[None]] | None = None
_space: Callable[[str], str | None] = lambda org: org or None
_encrypts: Callable[[], bool] = lambda: True
NOT_ENCRYPTED = ("Refusing to store this credential: HR_SECRET_KEY is not set, so it could only be written to disk in "
                 "plaintext. Set HR_SECRET_KEY to a passphrase and restart.")


def bind(*, get, put, delete, space, encrypts=None) -> None:
    global _get, _put, _delete, _space, _encrypts
    _get, _put, _delete, _space = get, put, delete, space
    if encrypts is not None:
        _encrypts = encrypts


def encrypts() -> bool:
    """Whether what is stored here is encrypted at rest: a connect is refused before anything is made when it isn't."""
    try:
        return bool(_encrypts())
    except Exception:  # noqa: BLE001
        return False


def _where(org: str) -> str:
    s = _space(org)
    if not s:
        raise SecretError("no organization to keep the secret for")
    return s


async def get(org: str, name: str) -> str:
    """The secret, '' when there is none."""
    if _get is None:
        raise SecretError("the secret store is not set up")
    try:
        return await _get(_where(org), name) or ""
    except SecretError:
        raise
    except Exception as e:  # noqa: BLE001 — only its kind: a store's error can name what it was asked
        raise SecretError(type(e).__name__) from None


async def put(org: str, name: str, value: str) -> None:
    if _put is None:
        raise SecretError("the secret store is not set up")
    if not value:
        raise SecretError("an empty secret is not kept")
    try:
        await _put(_where(org), name, value)
    except HTTPException:
        raise                       # the store's own refusal (no HR_SECRET_KEY: 501), which says what to set
    except SecretError:
        raise
    except Exception as e:  # noqa: BLE001
        raise SecretError(type(e).__name__) from None


async def delete(org: str, name: str) -> None:
    """Forget a secret; one already gone counts as deleted."""
    if _delete is None:
        raise SecretError("the secret store is not set up")
    try:
        await _delete(_where(org), name)
    except Exception as e:  # noqa: BLE001
        raise SecretError(type(e).__name__) from None
