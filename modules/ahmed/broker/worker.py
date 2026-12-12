"""Long-running worker process: `python -m broker.worker notifications|reconciliation`.
Healthcheck for Docker: `python -m broker.worker --healthcheck`."""
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

log = logging.getLogger("paylink.worker")
DEFAULT_HEARTBEAT = "/tmp/worker.heartbeat"


class Worker:
    def __init__(self, poll: Callable[[], int], ticks: Sequence[Callable] = (),
                 heartbeat_path: Optional[str] = None, sleep: Callable = time.sleep,
                 error_backoff: float = 2.0):
        self.poll, self.ticks, self.heartbeat_path = poll, list(ticks), heartbeat_path
        self.sleep, self.error_backoff = sleep, error_backoff
        self._stopped = False

    def run_once(self) -> int:
        try:
            handled = self.poll()
        except Exception:                      # broker down: keep the process alive, back off
            log.exception("poll failed, backing off %.1fs", self.error_backoff)
            self.sleep(self.error_backoff)
            handled = 0
            healthy = False
        else:
            healthy = True
        for tick in self.ticks:                # periodic jobs (retries, inbox scan)
            try:
                tick()
            except Exception:
                log.exception("tick %s failed", getattr(tick, "__qualname__", tick))
        if healthy and self.heartbeat_path:
            Path(self.heartbeat_path).touch()
        return handled

    def stop(self, *_args) -> None:
        self._stopped = True

    def run_forever(self, install_signal_handlers: bool = True) -> None:
        if install_signal_handlers:
            signal.signal(signal.SIGTERM, self.stop)
            signal.signal(signal.SIGINT, self.stop)
        while not self._stopped:
            self.run_once()
        log.info("worker stopped")


def is_healthy(heartbeat_path: str, max_age_seconds: float = 60) -> bool:
    try:
        return time.time() - os.path.getmtime(heartbeat_path) <= max_age_seconds
    except OSError:
        return False


def main(argv: Optional[list] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    heartbeat = os.environ.get("HEARTBEAT_FILE", DEFAULT_HEARTBEAT)
    if argv == ["--healthcheck"]:
        return 0 if is_healthy(heartbeat) else 1
    if len(argv) != 1 or argv[0] not in ("notifications", "reconciliation"):
        print("usage: python -m broker.worker notifications|reconciliation|--healthcheck")
        return 2
    if argv[0] == "notifications":
        from notifications.container import build_notifications_worker
        worker, _ = build_notifications_worker(dict(os.environ))
    else:
        from reconciliation.container import build_reconciliation_worker
        worker, _ = build_reconciliation_worker(dict(os.environ))
    log.info("%s worker started", argv[0])
    worker.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
