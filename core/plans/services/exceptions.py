"""Exceptions raised by the plans service layer (messages are user-facing Persian)."""


class PlanError(Exception):
    default_message = "خطایی رخ داد."
    default_code = "error"

    def __init__(self, message=None, *, code=None, reasons=None):
        self.reasons = list(reasons or [])
        self.message = message or (self.reasons[0] if self.reasons else self.default_message)
        self.code = code or self.default_code
        super().__init__(self.message)

    @property
    def messages(self):
        """All human-readable reasons (at least one)."""
        return self.reasons or [self.message]


class InvalidRequest(PlanError):
    """The data given to a service function is not acceptable."""

    default_code = "invalid"


class TransitionError(PlanError):
    default_code = "transition_error"


class TransitionNotAllowed(TransitionError):
    """No such transition, wrong role/permission, or the source status changed."""

    default_message = "این تغییر وضعیت مجاز نیست."
    default_code = "not_allowed"


class TransitionBlocked(TransitionError):
    """The transition exists but a business rule prevents it right now."""

    default_message = "شرایط لازم برای این تغییر وضعیت فراهم نیست."
    default_code = "blocked"


class CapacityFull(TransitionBlocked):
    default_message = "ظرفیت دریافت درخواست جدید در حال حاضر تکمیل است. لطفاً بعداً دوباره تلاش کنید."
    default_code = "capacity_full"
