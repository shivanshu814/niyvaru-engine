"""Typed errors, so callers can tell a bad input from a remote failure from a quota stop."""


class EngineError(Exception):
    """Base class for every error the engine raises on purpose."""


class ConfigError(EngineError):
    """Settings are missing or invalid."""


class NotFoundError(EngineError):
    """A place, route or file the stage needs does not exist."""


class RemoteError(EngineError):
    """A remote service failed after all retries."""


class QuotaError(RemoteError):
    """A free GPU quota ran out. Finished work is kept; rerun later to resume."""


class RenderError(EngineError):
    """A local render step (mflux, ffmpeg) failed."""
