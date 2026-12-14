from prometheus_client import Counter, Gauge, Histogram, start_http_server

worker_tasks_total = Counter(
    "worker_tasks_total", "Total tasks this worker finished handling", ["result"]
)
worker_claims_total = Counter(
    "worker_claims_total", "Total claim attempts by outcome", ["result"]
)
worker_task_duration_seconds = Histogram(
    "worker_task_duration_seconds", "Duration of each task-processing step", ["step"]
)
worker_tasks_in_flight = Gauge(
    "worker_tasks_in_flight", "Number of tasks this worker is currently processing"
)


def start_metrics_server(port: int = 9100) -> None:
    start_http_server(port)
