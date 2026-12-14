import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, SmallInteger, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Nullable columns and the one-to-one `result` relationship below are typed as
# Mapped[X] rather than Mapped[X | None] / Mapped[Optional[X]] (with
# nullable=True / uselist=False given explicitly to mapped_column/relationship
# instead): this local SQLAlchemy 2.0.36 install crashes while destringifying
# a union annotation under Python 3.14's new lazy-annotation evaluation
# (TypeError in sqlalchemy.util.typing.make_union_type) for ANY `X | None`
# or `Optional[X]` Mapped annotation. Confirmed in isolation; not specific to
# this schema. A real optionality type hint would be preferable once the
# library catches up to this Python version.


class Base(DeclarativeBase):
    pass


class EmergencyCall(Base):
    __tablename__ = "emergency_calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_number: Mapped[str] = mapped_column(String(50), nullable=False)
    urgency_category: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    arrived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome: Mapped[str] = mapped_column(String(255), nullable=False)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("emergency_calls.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    token: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str] = mapped_column(String(255), nullable=True)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)

    result: Mapped["TaskResult"] = relationship("TaskResult", uselist=False, viewonly=True)


class TaskResult(Base):
    __tablename__ = "task_results"

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tasks.id"), primary_key=True
    )
    token: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str] = mapped_column(String(255), nullable=False)
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
