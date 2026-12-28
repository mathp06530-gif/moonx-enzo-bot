"""Closed 4H bar clock checks for the PAPER TRADING live runner."""

from __future__ import annotations

from datetime import UTC, datetime

from superfusion.data.venues import latest_closed_4h_close_ms

CLOSED_4H_HOURS_UTC = (0, 4, 8, 12, 16, 20)


def _utc_now_ms(now: datetime | None = None) -> int:
    current = datetime.now(UTC) if now is None else now
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    else:
        current = current.astimezone(UTC)
    return int(current.timestamp() * 1000)


def latest_closed_4h_bar_utc(now: datetime | None = None) -> str:
    close_ms = latest_closed_4h_close_ms(_utc_now_ms(now))
    close = datetime.fromtimestamp(close_ms / 1000.0, tz=UTC).replace(microsecond=0)
    if close.hour not in CLOSED_4H_HOURS_UTC or close.minute != 0 or close.second != 0:
        raise RuntimeError(f"Computed closed 4H bar is not on the UTC 4H grid: {close.isoformat()}")
    return close.isoformat().replace("+00:00", "Z")


def assert_last_bar_matches_latest_closed(
    last_bar_utc: str | None,
    *,
    now: datetime | None = None,
) -> str:
    """Fail loudly when last_bar_utc is missing or behind the latest closed 4H bar.

    A rerun on the same already-processed bar is valid when last_bar_utc already
    equals the latest closed 4H close (00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC).
    """
    expected = latest_closed_4h_bar_utc(now)
    if not last_bar_utc:
        raise RuntimeError(
            "PAPER TRADING last_bar_utc is missing; "
            f"expected latest closed 4H bar {expected}"
        )
    if str(last_bar_utc) != expected:
        raise RuntimeError(
            "PAPER TRADING last_bar_utc is stale or skipped a closed 4H bar: "
            f"last_bar_utc={last_bar_utc} expected={expected}"
        )
    return expected
