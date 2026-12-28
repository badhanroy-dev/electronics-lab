class RobotError(Exception):
    """A problem with a message that is ready to show to the user."""


class Interrupted(Exception):
    """An alert must be spoken now. Features must let this one pass through."""
