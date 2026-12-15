import random
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, task_crud
from app.config import get_settings
from app.db import get_db
from app.errors import ApiError
from app.schemas import TaskCreateRequest, TaskList, TaskOut

router = APIRouter()


@router.post("/emergency-calls/{call_id}/tasks", response_model=TaskOut, status_code=202)
async def create_task(
    call_id: uuid.UUID,
    body: TaskCreateRequest = TaskCreateRequest(),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    call = await crud.get_call(db, call_id)
    if call is None:
        raise ApiError(404, "emergency call not found")
    seed = random.randint(0, 2**31 - 1)
    task = await task_crud.create_task(db, record_id=call.id, seed=seed, run_after=body.run_after)
    return TaskOut.model_validate(task)


@router.get("/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> TaskOut:
    task = await task_crud.get_task(db, task_id)
    if task is None:
        raise ApiError(404, "task not found")
    return TaskOut.model_validate(task)


@router.get("/tasks", response_model=TaskList)
async def list_tasks(
    status: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=0),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> TaskList:
    settings = get_settings()
    effective_limit = settings.pagination_default_limit if limit is None else limit
    if effective_limit > settings.pagination_max_limit:
        raise ApiError(
            400, f"limit must not exceed {settings.pagination_max_limit}", field="limit"
        )

    tasks, total = await task_crud.list_tasks(db, status, effective_limit, offset)
    return TaskList(
        items=[TaskOut.model_validate(t) for t in tasks],
        total=total,
        limit=effective_limit,
        offset=offset,
    )
