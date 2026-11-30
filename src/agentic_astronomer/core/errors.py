"""Exceptions raised by the library.

Every message should tell the caller (often an AI agent) what to do next, not just
what went wrong. The MCP layer passes these messages through unchanged.
"""

from __future__ import annotations


class AgenticAstronomerError(Exception):
    """Base class for all errors raised by agentic_astronomer."""


class InvalidCoordinateError(AgenticAstronomerError, ValueError):
    """A coordinate string could not be parsed."""


class NameResolutionError(AgenticAstronomerError):
    """An object name could not be resolved to coordinates."""


class UnknownArchiveError(AgenticAstronomerError, KeyError):
    """No archive is registered under the requested name."""

    def __str__(self) -> str:  # KeyError would otherwise quote the message
        return str(self.args[0]) if self.args else ""


class CapabilityNotSupportedError(AgenticAstronomerError):
    """The archive does not offer the requested capability (e.g. cutouts)."""


class ArchiveUnavailableError(AgenticAstronomerError):
    """The archive service is down or returned an error."""


class CredentialStoreError(AgenticAstronomerError):
    """Credentials could not be read from or written to their store."""


class AuthenticationRequiredError(AgenticAstronomerError):
    """The archive needs a login and no credentials were found."""


class AuthenticationFailedError(AgenticAstronomerError):
    """The archive rejected the credentials, or its login service failed."""
