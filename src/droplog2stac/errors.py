"""User-facing errors for drop-log conversion."""


class DroplogError(Exception):
    """A problem in the inputs or in a catalog on disk.

    The message is meant to be printed as-is. It names the file or field
    and the correction, and it does not include a traceback.
    """
