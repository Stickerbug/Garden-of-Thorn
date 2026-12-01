"""Progress checks for abandoning a response in team matches."""

from typing import Any


def team_response_pass_stalled(
    pending: dict[str, Any], live_pending: object, result: object, before_count: int, *,
    after_count: int | None = None,
) -> bool:
    """An open window must shrink after a successful pass."""
    if live_pending is not pending:
        return False
    if not isinstance(result, dict) or not result.get('success'):
        return True
    if after_count is None:
        after_count = len(pending.get('counter_cards') or [])
    return after_count >= before_count
