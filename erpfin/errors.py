class ErpError(Exception):
    """Base class for all expected, user-facing errors."""


class LedgerError(ErpError):
    """A journal entry breaks a bookkeeping rule, e.g. debits != credits."""


class PurchasingError(ErpError):
    """A Purchase-to-Pay step is not allowed, e.g. paying before attest."""


class PermissionDenied(ErpError):
    """The user's role may not perform this action."""
