class NotFoundError(LookupError):
    """The requested record is missing or falls outside the caller's episode."""


class SafetyGateError(ValueError):
    """The requested action failed an authorization or safety check."""


class ConflictError(RuntimeError):
    """The requested action conflicts with the episode's current coordination state."""
