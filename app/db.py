from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session
from sqlalchemy import JSON, ForeignKey, select
from datetime import datetime, timezone
from typing import Any
import asyncio
from app.executor import run_workflow
from app.schemas import Workflow


class Base(DeclarativeBase):
    pass

DEV_USER = "dev-user"   

def utc_now():
    """Return the current UTC time."""
    return datetime.now(timezone.utc)


class WorkflowRecord(Base):
    __tablename__ = "workflows"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str]
    name: Mapped[str]
    graph: Mapped[Any] = mapped_column(JSON)
    created_at: Mapped[datetime] 


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int | None] = mapped_column(ForeignKey("workflows.id"))
    user_id: Mapped[str]
    status: Mapped[str]
    snapshot: Mapped[Any] = mapped_column(JSON)
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class StepRun(Base):
    __tablename__ = "steps_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    node_id: Mapped[str]
    status: Mapped[str]
    input: Mapped[Any] = mapped_column(JSON, nullable=True)
    output: Mapped[Any] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]


def create_tables(engine):
    """Create all tables in the database."""
    Base.metadata.create_all(engine)


def create_run(engine, wf, user_id, workflow_id = None, clock = utc_now):
    """Insert a pending run with a JSON snapshot of the workflow, and return its id."""
    with Session(engine) as session:
        run = Run(
            workflow_id=workflow_id,
            user_id=user_id,
            status="pending",
            snapshot=wf.model_dump(mode="json", by_alias=True),
            created_at=clock(),
        )
        session.add(run)
        session.commit()
        return run.id


class DbRecorder:
    """Records workflow execution steps to the database."""
    def __init__(self, engine, run_id, clock = utc_now):
        self.engine = engine
        self.run_id = run_id
        self.clock = clock


    def step_started(self, node_id):
        """Record that a step has started."""
        with Session(self.engine) as session:
            session.add( StepRun(run_id=self.run_id, node_id=node_id, status="running",
                                started_at=self.clock(), attempts=0) )
            session.commit()


    def step_finished(self, node_id, status, input, output, error, attempts):
        """Record that a step has finished."""
        with Session(self.engine) as session:
            now = self.clock()
            step = session.scalars(select(StepRun).where(StepRun.run_id == self.run_id, StepRun.node_id == node_id)).first()
            if step is None:
                step = StepRun(run_id=self.run_id, node_id=node_id, status=status,
                               input=input, output=output, error=error,
                               attempts=attempts, started_at=now, finished_at=now)
                session.add(step)
            else:
                step.status = status
                step.input = input
                step.output = output
                step.error = error
                step.attempts = attempts
                step.finished_at = now
            session.commit()


async def execute_run(engine, run_id, handlers = None, sleep = asyncio.sleep, runtime = None, clock = utc_now):
    with Session(engine) as session:
        run = session.get(Run, run_id)
        if run is None:
            raise LookupError(f"Run with id {run_id} not found")
        wf = Workflow.model_validate(run.snapshot)
        run.status = "running"
        run.started_at = clock()
        session.commit()
    result = await run_workflow(wf, handlers=handlers, sleep=sleep, runtime=runtime, recorder=DbRecorder(engine, run_id, clock=clock))
    with Session(engine) as session:
        run = session.get(Run, run_id)
        run.status = "failed" if "failed" in result.status.values() else "success"
        run.finished_at = clock()
        session.commit()
    return result


def get_run(engine, run_id, user_id):
    with Session(engine) as session:
        run = session.get(Run, run_id)
        if run is None or run.user_id != user_id: 
            return None
        steps = session.scalars(select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.id)).all()
        return {
            "id": run.id, "workflow_id": run.workflow_id, "user_id": run.user_id, "status": run.status,
            "created_at": run.created_at, "started_at": run.started_at, "finished_at": run.finished_at, "snapshot": run.snapshot,
            "steps": [ { "node_id": step.node_id, "status": step.status, "input": step.input, "output": step.output, "error": step.error, "attempts": step.attempts, "started_at": step.started_at, "finished_at": step.finished_at } for step in steps ],
        }


def list_runs(engine, user_id):
    with Session(engine) as session:
        runs = session.scalars(select(Run).where(Run.user_id == user_id).order_by(Run.id.desc())).all()
        return [
            { "id": run.id, "workflow_id": run.workflow_id, "status": run.status,
              "created_at": run.created_at, "started_at": run.started_at, "finished_at": run.finished_at }
            for run in runs
        ]