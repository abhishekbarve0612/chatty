"""Errors the API turns into JSON responses."""


class TurnRejected(Exception):
    """A request the app refuses, with a stable code and the HTTP status to send."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
