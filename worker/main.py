import asyncio
import signal

from worker.config import get_worker_config
from worker.loop import run_worker
from worker.metrics import start_metrics_server


async def _main() -> None:
    cfg = get_worker_config()
    start_metrics_server()

    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, shutdown_event.set)

    await run_worker(cfg, shutdown_event)


if __name__ == "__main__":
    asyncio.run(_main())
