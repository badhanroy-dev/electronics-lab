"""What a feature is.

To add one: write maya/features/<name>.py with a class called Feature, then put "<name>"
in the features list of config.toml. Nothing else needs to change. See README.md.
"""


class BaseFeature:
    name = "feature"
    last = False                           # True only for the companion

    def __init__(self, robot):
        self.robot = robot

    def start(self):
        """Prepare hardware and start your own threads. Raise RobotError to stay off."""

    def stop(self):
        """Close everything, for example stop the motors."""

    def handle(self, text):
        """Somebody said this. Return True if it was for this feature and is done."""
        return False

    def context(self):
        """A short fact that the companion should know, for example the gas level."""
        return ""
