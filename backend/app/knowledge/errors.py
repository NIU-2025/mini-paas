class IngestionError(Exception):
    """Only safe, user-visible messages may cross the job boundary."""

    def __init__(self, code, message, retryable=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class LeaseLost(Exception):
    pass
