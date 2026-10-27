"""Public errors contain fixed messages, never submitted values."""


class HubError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def validation_error() -> HubError:
    return HubError("validation_error", "Invalid resource fields.", 422)
