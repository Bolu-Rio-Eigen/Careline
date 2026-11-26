class ConcurrentWriteError(RuntimeError):
    """The write conflicted with an existing record or a newer revision."""


class IdempotencyConflictError(RuntimeError):
    """The supplied command key is already associated with another episode."""
