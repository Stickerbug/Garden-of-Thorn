"""Legacy state-log slicing for already-projected recipient payloads."""

from typing import Any


def slice_state_log_for_recipient(
    state: dict[str, Any],
    engine: object,
    recipient_key: str,
    *,
    force_full: bool = False,
) -> None:
    """Mutate the payload and engine's per-recipient send cursor, not the log list.

    The caller owns projection, log_total, recipient identity and sending. The
    cursor records what was prepared to send, not what the client acknowledged.
    """
    log = state.get("log")
    if not isinstance(log, list) or not log:
        return
    start = max(0, int(state.get("log_start") or 0))
    total = start + len(log)
    generation = int(getattr(engine, "_log_rewrite_generation", 0) or 0)
    state["log_gen"] = generation

    sent = getattr(engine, "_log_sent_totals", None)
    if not isinstance(sent, dict):
        sent = {}
        try:
            setattr(engine, "_log_sent_totals", sent)
        except Exception:
            return
    last = sent.get(recipient_key)
    if (
        not force_full
        and isinstance(last, dict)
        and start <= int(last.get("total") or 0) <= total
        and int(last.get("gen") or 0) == generation
    ):
        skip = int(last.get("total") or 0) - start
        if skip:
            state["log"] = log[skip:]
            state["log_start"] = int(last.get("total") or 0)
    sent[recipient_key] = {"total": total, "gen": generation}
