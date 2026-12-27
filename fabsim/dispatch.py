"""Which waiting lot goes next. The simulator and the questions both use this one rule."""
from fabsim.settings import TIMER_URGENT_MIN


def is_urgent(limit_min, queued_min, now_min):
    """Whether a lot's timer (its queue-time limit) is about to run out. No limit: never."""
    return limit_min is not None and now_min >= queued_min + limit_min - TIMER_URGENT_MIN - 1e-6


def rank(hot, protected, due_min, lot_id, expires_min=None):
    """Lower goes first: timers about to run out (soonest first), hot lots, the priority product, then the due date.
    Give expires_min only for a lot whose timer is urgent."""
    return (expires_min is None, expires_min or 0, not hot, not protected, due_min, lot_id)
