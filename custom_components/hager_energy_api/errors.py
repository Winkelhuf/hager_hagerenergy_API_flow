"""Fehlerklassen der offiziellen Hager Energy API."""
from __future__ import annotations


class HagerApiError(Exception):
    """Allgemeiner Fehler der Hager Energy API."""


class HagerApiConnectionError(HagerApiError):
    """API nicht erreichbar (Netzwerk, Zeitüberschreitung, 5xx)."""


class HagerApiAuthError(HagerApiError):
    """Client-ID/Secret abgelehnt oder Zugriff verweigert."""


class HagerApiNotFoundError(HagerApiError):
    """Ressource nicht vorhanden (z. B. Prognose ohne AI360, Preise von morgen vor der Auktion)."""


class HagerApiRateLimitError(HagerApiError):
    """Zu viele Anfragen (HTTP 429)."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after
