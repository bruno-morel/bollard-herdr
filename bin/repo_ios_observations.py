"""Event-driven sampling for supplemental Safari probes, never a device verdict."""

import json
import queue
import time


def observations(reports, *, timeout=60, idle=12, clock=time.monotonic):
    """Yield transitions once, including a return to an earlier orientation.

    Send an initial observation and settled resize/orientation or assertion
    changes, not timed samples. Include the document identity, viewport,
    safe-area, identities/deadlines and assertions in each observation.
    Repeated reports cannot extend either deadline.
    """
    if not (0 < idle <= timeout <= 180):
        raise ValueError("Expected a bounded Safari observation window")
    end = clock() + timeout
    deadline = min(end, clock() + idle)
    previous = None
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            return
        try:
            row = reports.get(timeout=remaining)
        except queue.Empty:
            return
        # Never ignore a changed finding, even at identical dimensions.
        key = json.dumps({k: v for k, v in row.items() if k != "time"},
                         sort_keys=True, allow_nan=False)
        if key == previous:
            continue
        previous = key
        deadline = min(end, clock() + idle)
        yield row
        if row.get("event") in ("error", "done"):
            return
