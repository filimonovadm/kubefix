class KubefixError(Exception):
    """An expected failure with a message for the user."""

    exit_code = 1


class UsageError(KubefixError):
    exit_code = 2


class EnvironmentProblem(KubefixError):
    exit_code = 3


class ForeignFiles(EnvironmentProblem):
    """Files that kubefix did not create are in its way."""
