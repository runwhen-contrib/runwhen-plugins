"""The time budget of a task that asks several pods: it stops before the task's own timeout."""

import time

from k8s_gpu_operator_health.errors import RwError


class Budget:
    """Elapsed wall time since construction on a monotonic clock (ctx.now() is fixed for the run
    and cannot measure time). `clock` is injectable for tests."""

    def __init__(self, total, clock=time.monotonic):
        self.total = total
        self._clock = clock
        self._start = clock()

    def left(self):
        return self.total - (self._clock() - self._start)

    def timeout(self, cap):
        """Seconds the next call may take: `cap`, or what is left if that is less. Raises a timeout
        RwError once the budget is spent, so the call is not made."""
        left = self.left()
        if left <= 0:
            raise RwError(
                "timeout", f"not asked: the {self.total:g}s time budget of the task was spent"
            )
        return max(1.0, min(cap, left))
