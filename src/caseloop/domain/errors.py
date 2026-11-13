"""Errors raised by domain logic. The API maps each one to an HTTP status."""

from __future__ import annotations


class DomainError(Exception):
    pass


class NotFound(DomainError):  # 404
    pass


class Forbidden(DomainError):  # 403: not the case owner
    pass


class InvalidInput(DomainError):  # 422: bad file, unknown doc_type or field
    pass


class Stale(DomainError):  # 409: e.g. approving a proposal the current review did not affirm
    pass
