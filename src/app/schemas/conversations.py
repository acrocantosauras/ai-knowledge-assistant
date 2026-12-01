"""Conversation and message schemas."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import RequestModel, small_json


# Message schemas
class MessageBase(BaseModel):
    """Base message schema."""

    role: str = Field(..., description="Message role (user, assistant, system)")
    content: str = Field(..., description="Message content")
    token_count: int | None = Field(None, description="Token count")
    metadata: dict = Field(default_factory=dict, description="Message metadata")


class MessageCreate(MessageBase, RequestModel):
    """Schema for creating a message."""

    # Tighter than MessageBase, which also describes stored messages.
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=20_000)
    token_count: int | None = Field(None, ge=0, le=1_000_000)

    _small_metadata = field_validator("metadata")(small_json)


class MessageResponse(MessageBase):
    """Schema for message response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    user_id: UUID
    created_at: datetime
    updated_at: datetime


# Conversation schemas
class ConversationBase(BaseModel):
    """Base conversation schema."""

    title: str | None = Field(None, max_length=255, description="Conversation title")
    status: str = Field(default="active", description="Conversation status")
    metadata: dict = Field(default_factory=dict, description="Conversation metadata")


class ConversationCreate(RequestModel):
    """Schema for creating a conversation."""

    title: str | None = Field(None, max_length=255)
    metadata: dict = Field(default_factory=dict)

    _small_metadata = field_validator("metadata")(small_json)


class ConversationUpdate(RequestModel):
    """Schema for updating a conversation."""

    title: str | None = Field(None, max_length=255)
    status: str | None = Field(None, max_length=50)
    metadata: dict | None = Field(None)

    _small_metadata = field_validator("metadata")(small_json)


class ConversationResponse(ConversationBase):
    """Schema for conversation response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    created_at: datetime
    updated_at: datetime
    message_count: int | None = Field(None, description="Number of messages")


class ConversationWithMessages(ConversationResponse):
    """Schema for conversation with messages."""

    messages: list[MessageResponse] = Field(default_factory=list)


class ConversationListResponse(BaseModel):
    """Schema for listing conversations."""

    conversations: list[ConversationResponse]
    total: int
    limit: int
    offset: int
