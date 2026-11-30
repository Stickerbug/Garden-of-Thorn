"""Shared rule rejection for story actions."""


class StoryActionError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


def _fail(code, message):
    raise StoryActionError(code, message)
