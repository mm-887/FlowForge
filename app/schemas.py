from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base for all configs: unknown keys are errors, not silently dropped."""
    model_config = ConfigDict(extra="forbid")


class RetryConfig(StrictModel):
    """Retry policy shared by nodes that can be retried."""
    max_attempts: int = Field(default=1, ge=1, le=10)
    delay_sec: float = Field(default=1, ge=0)


class CanvasPosition(StrictModel):
    """Canvas position schema."""
    x: float = Field(default=0.0)
    y: float = Field(default=0.0)


class ScheduleTriggerConfig(StrictModel):
    """Schedule trigger configuration schema."""
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$") 
    timezone: str
    repeat: Literal["once", "daily", "weekly"]


class HttpRequestConfig(StrictModel):
    """HTTP request configuration schema."""
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str
    retry: RetryConfig = RetryConfig()


class ConditionConfig(StrictModel):
    """Condition configuration schema."""
    left: str | int | float | bool
    operator: Literal[
        "equals", "not_equals", "greater_than", "less_than", "contains"
    ]
    right: str | int | float | bool


class SendMessageConfig(StrictModel):
    """Send message configuration schema."""
    message: str
    to: str


class AgentConfig(StrictModel):
    """Agent configuration schema."""
    prompt: str = Field(min_length=1)
    system_prompt: str | None = None
    retry: RetryConfig = RetryConfig()


class ScheduleTriggerNode(StrictModel):
    """Schedule trigger node schema."""
    id: str
    type: Literal["schedule_trigger"] = "schedule_trigger"
    config: ScheduleTriggerConfig
    position: CanvasPosition = Field(default_factory=lambda: CanvasPosition(x=0.0, y=0.0))


class HttpRequestNode(StrictModel):
    """HTTP request node schema."""
    id: str
    type: Literal["http_request"] = "http_request"
    config: HttpRequestConfig
    position: CanvasPosition = Field(default_factory=lambda: CanvasPosition(x=0.0, y=0.0))


class ConditionNode(StrictModel):
    """Condition node schema."""
    id: str
    type: Literal["condition"] = "condition"
    config: ConditionConfig
    position: CanvasPosition = Field(default_factory=lambda: CanvasPosition(x=0.0, y=0.0))


class SendMessageNode(StrictModel):
    """Send message node schema."""
    id: str
    type: Literal["send_message"] = "send_message"
    config: SendMessageConfig
    position: CanvasPosition = Field(default_factory=lambda: CanvasPosition(x=0.0, y=0.0))


class AgentNode(StrictModel):
    """Agent node schema."""
    id: str
    type: Literal["agent"] = "agent"
    config: AgentConfig
    position: CanvasPosition = Field(default_factory=lambda: CanvasPosition(x=0.0, y=0.0))


class Edge(StrictModel):
    """Edge schema."""
    id: str
    source: str
    target: str
    source_handle: str | None = Field(default=None, alias="sourceHandle")
    model_config = ConfigDict(populate_by_name=True)


class Workflow(StrictModel):
    """Workflow schema."""
    version: int = Field(default=1, ge=1)
    name: str
    nodes: list[Annotated[Union[ScheduleTriggerNode, HttpRequestNode, ConditionNode, SendMessageNode, AgentNode], Field(discriminator="type")]]
    edges: list[Edge] = Field(default_factory=list)