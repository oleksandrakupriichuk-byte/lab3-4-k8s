from pg_fixtures import real_postgres, requires_docker  # noqa: F401

from _concurrency_helpers import insert_n_queued_tasks, run_concurrent_claimers


@requires_docker
def test_naive_claim_produces_duplicates_under_concurrency(real_postgres):
    insert_n_queued_tasks(real_postgres, n=5, seed=1)
    claims_by_process = run_concurrent_claimers(real_postgres, claim_fn="naive", num_workers=8)
    all_claimed = [task_id for claims in claims_by_process for task_id in claims]
    assert len(set(all_claimed)) < len(all_claimed)


@requires_docker
def test_atomic_skip_locked_claim_produces_no_duplicates_under_concurrency(real_postgres):
    insert_n_queued_tasks(real_postgres, n=50, seed=1)
    claims_by_process = run_concurrent_claimers(
        real_postgres, claim_fn="atomic_skip_locked", num_workers=8
    )
    all_claimed = [task_id for claims in claims_by_process for task_id in claims]
    assert len(set(all_claimed)) == len(all_claimed)
    assert len(all_claimed) == 50
