"""Stepped-load profile: pure per-second aggregation and stop-rule logic.

Networking/execution glue that drives a live run lives in this module too
(added by the task that consumes these functions); this part has no I/O
so it can be unit-tested without a server or a clock.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import multiprocessing as mp
import os
import random
import statistics
import tempfile
import threading
import time
from dataclasses import dataclass

import requests

from analysis.compute_metrics import _percentile

WARMUP_RATE = 200.0
WARMUP_DURATION_S = 10
STEP_DURATION_S = 30
STEP_INCREMENT = 200.0
WINDOW_S = 20.0
TRANSIENT_S = STEP_DURATION_S - WINDOW_S
TIMEOUT_S = 5.0
CONNECTIONS_PER_REPLICA = 8
REQUESTS_PER_CONNECTION = 100


class ConnectionPool:
    """A fixed set of persistent connections, cycled round-robin.

    Each connection (a `requests.Session` by default) is reused for
    `REQUESTS_PER_CONNECTION` requests, then closed and replaced by a fresh
    one from `session_factory` -- modeling 8*R long-lived client connections
    rather than a fresh TCP connection per request.
    """

    def __init__(self, num_connections: int, session_factory=None) -> None:
        self._session_factory = session_factory or _make_http_session
        self._sessions = [self._session_factory() for _ in range(num_connections)]
        self._counts = [0] * num_connections
        self._next = 0

    def acquire(self):
        idx = self._next
        self._next = (self._next + 1) % len(self._sessions)
        return self.acquire_at(idx)

    def acquire_at(self, idx: int):
        """Like `acquire`, but for an explicit slot -- for a caller that owns
        slot `idx` exclusively (e.g. one dedicated thread per connection) and
        must never share a session with a concurrent caller."""
        if self._counts[idx] >= REQUESTS_PER_CONNECTION:
            self._sessions[idx].close()
            self._sessions[idx] = self._session_factory()
            self._counts[idx] = 0
        self._counts[idx] += 1
        return self._sessions[idx]

    def close(self) -> None:
        for session in self._sessions:
            session.close()


def _make_http_session() -> requests.Session:
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=1, pool_maxsize=1)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


@dataclass
class RequestResult:
    scheduled_ts: float
    done_ts: float
    status_code: int
    error: str


@dataclass
class SecondSummary:
    second: int
    target_rate: float
    actual_send_rate: int
    achieved_rate: int
    count_2xx: int
    count_non_2xx: int
    count_conn_errors: int
    p50_ms: float
    p95_ms: float
    p99_ms: float


def aggregate_phase(
    rows: list[RequestResult],
    phase_start: float,
    duration_s: int,
    target_rate: float,
    timeout_s: float = 5.0,
) -> list[SecondSummary]:
    # A worker waits for every scheduled request to finish, however late, so
    # a result can legitimately complete after the phase's nominal duration
    # (queueing under overload). Size the bucket range to cover every actual
    # completion instead of silently discarding the stragglers.
    max_done_second = max((int(r.done_ts - phase_start) for r in rows), default=-1)
    span = int(max(duration_s, max_done_second + 1))

    sent_buckets: list[list[RequestResult]] = [[] for _ in range(span)]
    done_buckets: list[list[RequestResult]] = [[] for _ in range(span)]

    for row in rows:
        sent_second = int(row.scheduled_ts - phase_start)
        if 0 <= sent_second < span:
            sent_buckets[sent_second].append(row)
        done_second = int(row.done_ts - phase_start)
        if 0 <= done_second < span:
            done_buckets[done_second].append(row)

    summaries = []
    for second in range(span):
        done_rows = done_buckets[second]
        # A result that took longer than the timeout to complete (measured
        # from the scheduled send time) counts as non-2xx regardless of the
        # status code the late response actually carried.
        count_2xx = sum(
            1
            for r in done_rows
            if 200 <= r.status_code < 300 and (r.done_ts - r.scheduled_ts) <= timeout_s
        )
        # A timeout counts as non-2xx, not as a connection error (spec: "запит,
        # що перевищив тайм-аут, рахується як відповідь з кодом не 2xx").
        count_conn_errors = sum(1 for r in done_rows if r.error and "timeout" not in r.error.lower())
        count_non_2xx = len(done_rows) - count_2xx

        latencies_ms = sorted((r.done_ts - r.scheduled_ts) * 1000 for r in done_rows)
        summaries.append(
            SecondSummary(
                second=second,
                target_rate=target_rate,
                actual_send_rate=len(sent_buckets[second]),
                achieved_rate=count_2xx,
                count_2xx=count_2xx,
                count_non_2xx=count_non_2xx,
                count_conn_errors=count_conn_errors,
                p50_ms=_percentile(latencies_ms, 50),
                p95_ms=_percentile(latencies_ms, 95),
                p99_ms=_percentile(latencies_ms, 99),
            )
        )
    return summaries


def window_average_achieved(
    summaries: list[SecondSummary], transient_s: float, window_s: float
) -> tuple[float, float]:
    window = [
        s.achieved_rate for s in summaries if transient_s <= s.second < transient_s + window_s
    ]
    if not window:
        return 0.0, 0.0
    mean = statistics.mean(window)
    stddev = statistics.pstdev(window) if len(window) > 1 else 0.0
    return mean, stddev


def should_stop(
    step_avg_achieved: float,
    target_rate: float,
    g_limit: float | None,
    consecutive_below: int,
    ratio: float = 0.9,
) -> tuple[bool, int]:
    if g_limit is not None and step_avg_achieved >= g_limit:
        return True, consecutive_below

    if step_avg_achieved < ratio * target_rate:
        consecutive_below += 1
        return consecutive_below >= 2, consecutive_below

    return False, 0


def _do_stepped_request(
    session: requests.Session, url: str, timeout_s: float, target_time: float
) -> RequestResult:
    try:
        response = session.get(url, timeout=timeout_s)
        return RequestResult(target_time, time.time(), response.status_code, "")
    except requests.Timeout:
        return RequestResult(target_time, time.time(), 0, "timeout")
    except requests.RequestException as exc:
        return RequestResult(target_time, time.time(), 0, str(exc))


def _write_phase_part(path: str, results: list[RequestResult]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["scheduled_ts", "done_ts", "status_code", "error"])
        for r in results:
            writer.writerow([r.scheduled_ts, r.done_ts, r.status_code, r.error])


def _read_phase_part(path: str) -> list[RequestResult]:
    with open(path, newline="") as fh:
        return [
            RequestResult(
                float(row["scheduled_ts"]), float(row["done_ts"]), int(row["status_code"]), row["error"]
            )
            for row in csv.DictReader(fh)
        ]


def _connection_thread(
    pool: "ConnectionPool",
    conn_idx: int,
    num_connections: int,
    url_template: str,
    ids: list[str],
    worker_rate: float,
    count: int,
    start_time: float,
    timeout_s: float,
    results: list[RequestResult],
) -> None:
    """Every send this thread issues uses `pool`'s slot `conn_idx` exclusively --
    no other thread ever touches that session, so urllib3 never has to open an
    extra connection behind our backs."""
    for seq in range(conn_idx, count, num_connections):
        target_time = start_time + seq / worker_rate
        sleep_for = target_time - time.time()
        if sleep_for > 0:
            time.sleep(sleep_for)
        url = url_template.format(id=random.choice(ids))
        session = pool.acquire_at(conn_idx)
        results.append(_do_stepped_request(session, url, timeout_s, target_time))


def _phase_worker(
    url_template: str,
    ids: list[str],
    worker_rate: float,
    duration_s: float,
    start_time: float,
    timeout_s: float,
    out_path: str,
    num_connections: int,
) -> None:
    pool = ConnectionPool(num_connections)
    count = max(1, int(worker_rate * duration_s))
    per_connection_results: list[list[RequestResult]] = [[] for _ in range(num_connections)]

    threads = [
        threading.Thread(
            target=_connection_thread,
            args=(
                pool,
                conn_idx,
                num_connections,
                url_template,
                ids,
                worker_rate,
                count,
                start_time,
                timeout_s,
                per_connection_results[conn_idx],
            ),
        )
        for conn_idx in range(num_connections)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    pool.close()
    results = [r for bucket in per_connection_results for r in bucket]
    _write_phase_part(out_path, results)


def run_phase(
    url_template: str,
    ids: list[str],
    rate: float,
    duration_s: float,
    start_time: float,
    timeout_s: float = 5.0,
    num_connections: int = CONNECTIONS_PER_REPLICA,
) -> list[RequestResult]:
    num_workers = min(os.cpu_count() or 1, num_connections)
    worker_rate = rate / num_workers
    base, extra = divmod(num_connections, num_workers)
    connections_per_worker = [base + (1 if i < extra else 0) for i in range(num_workers)]

    with tempfile.TemporaryDirectory() as tmp_dir:
        part_paths = [os.path.join(tmp_dir, f"part{i}.csv") for i in range(num_workers)]
        processes = [
            mp.Process(
                target=_phase_worker,
                args=(
                    url_template,
                    ids,
                    worker_rate,
                    duration_s,
                    start_time,
                    timeout_s,
                    part_paths[i],
                    connections_per_worker[i],
                ),
            )
            for i in range(num_workers)
        ]
        for p in processes:
            p.start()
        for p in processes:
            p.join()

        rows: list[RequestResult] = []
        for part_path in part_paths:
            rows.extend(_read_phase_part(part_path))
        return rows


def _append_summaries(out_path: str, summaries: list[SecondSummary], elapsed_s: int, write_header: bool) -> None:
    fieldnames = [f.name for f in dataclasses.fields(SecondSummary)]
    with open(out_path, "a", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        for s in summaries:
            row = dataclasses.asdict(s)
            row["second"] = elapsed_s + s.second
            writer.writerow(row)


def run_stepped(
    url_template: str,
    ids: list[str],
    out_path: str,
    g_limit: float | None,
    num_connections: int = CONNECTIONS_PER_REPLICA,
    profile: list[tuple[float, float]] | None = None,
) -> None:
    start_time = time.time() + 1.0
    elapsed = 0

    if profile is not None:
        write_header = True
        for duration_s, rate in profile:
            phase_start = start_time + elapsed
            rows = run_phase(
                url_template, ids, rate, duration_s, phase_start, timeout_s=TIMEOUT_S, num_connections=num_connections
            )
            summaries = aggregate_phase(rows, phase_start, duration_s, rate, timeout_s=TIMEOUT_S)
            _append_summaries(out_path, summaries, elapsed, write_header=write_header)
            write_header = False
            elapsed += len(summaries)
        return

    rows = run_phase(
        url_template,
        ids,
        WARMUP_RATE,
        WARMUP_DURATION_S,
        start_time,
        timeout_s=TIMEOUT_S,
        num_connections=num_connections,
    )
    summaries = aggregate_phase(rows, start_time, WARMUP_DURATION_S, WARMUP_RATE, timeout_s=TIMEOUT_S)
    _append_summaries(out_path, summaries, elapsed, write_header=True)
    # Advance by however many seconds were actually written, not the nominal
    # duration -- a phase that overran (stragglers past its window) gets
    # extra summary rows, and the next phase's "second" column must start
    # right after the last one actually written, or two phases would claim
    # the same second.
    elapsed += len(summaries)

    consecutive_below = 0
    step_index = 0
    while True:
        target_rate = WARMUP_RATE + STEP_INCREMENT * step_index
        phase_start = start_time + elapsed
        rows = run_phase(
            url_template,
            ids,
            target_rate,
            STEP_DURATION_S,
            phase_start,
            timeout_s=TIMEOUT_S,
            num_connections=num_connections,
        )
        summaries = aggregate_phase(rows, phase_start, STEP_DURATION_S, target_rate, timeout_s=TIMEOUT_S)
        _append_summaries(out_path, summaries, elapsed, write_header=False)
        elapsed += len(summaries)

        step_avg, _ = window_average_achieved(summaries, TRANSIENT_S, WINDOW_S)
        stop, consecutive_below = should_stop(step_avg, target_rate, g_limit, consecutive_below)
        step_index += 1
        if stop:
            return


def _parse_profile(spec: str) -> list[tuple[float, float]]:
    """Parse "dur:rate,dur:rate,..." into a list of (duration_s, rate)."""
    segments = []
    for part in spec.split(","):
        duration_str, rate_str = part.split(":")
        segments.append((float(duration_str), float(rate_str)))
    return segments


def main() -> None:
    parser = argparse.ArgumentParser(description="Stepped-load profile generator")
    parser.add_argument("--url-template", required=True)
    parser.add_argument("--ids-file", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--g-limit", type=float, default=None)
    parser.add_argument("--num-connections", type=int, default=CONNECTIONS_PER_REPLICA)
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        help='Comma-separated "duration_s:rate" segments, e.g. "30:100,60:300,90:100". '
        "When given, drives exactly this sequence instead of the warmup+incrementing-steps profile.",
    )
    args = parser.parse_args()

    with open(args.ids_file) as fh:
        ids = [line.strip() for line in fh if line.strip()]

    profile = _parse_profile(args.profile) if args.profile else None
    run_stepped(args.url_template, ids, args.out, args.g_limit, args.num_connections, profile)


if __name__ == "__main__":
    main()
