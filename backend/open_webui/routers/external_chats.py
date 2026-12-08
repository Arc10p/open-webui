"""Text-only sessions owned by a separately authorized, stateful provider."""

import asyncio
import os
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from open_webui.models.chats import ChatForm, Chats
from open_webui.utils.auth import get_human_user

router = APIRouter()
SESSION_META = 'upstream_session_id'
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class Message(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    role: Literal['user', 'assistant']
    content: str = Field(max_length=262144)


class Session(BaseModel):
    status: Literal['idle', 'running', 'failed']
    messages: list[Message] = Field(max_length=2000)


class Created(BaseModel):
    id: UUID


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    input: str = Field(min_length=1, max_length=32768)


class Empty(BaseModel):
    model_config = ConfigDict(extra='forbid')


def provider():
    url = os.environ.get('EXTERNAL_CHAT_API_URL', '').strip().rstrip('/')
    token = os.environ.get('EXTERNAL_CHAT_API_TOKEN', '').strip()
    owner = os.environ.get('EXTERNAL_CHAT_OWNER_EMAIL', '').strip().casefold()
    try:
        parsed = urlsplit(url)
        # Arena's public API is stateless chat completions; it is not this contract.
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.hostname.casefold().rstrip('.').split('.')[-2:] in (['arena', 'ai'], ['lmarena', 'ai'])
                or not token or not owner):
            return None
    except ValueError:
        return None
    return url, token, owner


def visible_to(user) -> bool:
    settings = provider()
    return bool(settings and user and user.role == 'admin' and user.email.casefold() == settings[2])


async def require_owner(request: Request, response: Response, user=Depends(get_human_user)):
    if not visible_to(user):
        raise HTTPException(404, 'External sessions are unavailable.')
    # Require an explicitly supplied session token for this JSON-only API.
    if not request.headers.get('authorization', '').lower().startswith('bearer '):
        raise HTTPException(403, 'A session bearer token is required.')
    response.headers['Cache-Control'] = 'no-store'
    return user


async def call_upstream(method: str, path: str, body: dict | None = None) -> Session:
    url, token, _ = provider()
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=45, connect=10, sock_read=40),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as client:
            async with client.request(
                method, url + path, json=body, allow_redirects=False,
                headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'},
            ) as reply:
                if reply.status == 404:
                    raise HTTPException(404, 'Conversation not found at the provider.')
                if reply.status in (409, 429):
                    raise HTTPException(reply.status, 'The provider is busy. Refresh before sending again.')
                if reply.status not in (200, 201, 202):
                    raise HTTPException(502, 'The external provider refused the request.')
                data = bytearray()
                async for chunk in reply.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE_BYTES:
                        raise HTTPException(502, 'The external response exceeds the supported size.')
                return Session.model_validate_json(data)
    except asyncio.TimeoutError:
        raise HTTPException(504, 'The provider timed out. Refresh before sending again.') from None
    except (aiohttp.ClientError, ValidationError, ValueError):
        raise HTTPException(502, 'The external provider did not return a valid response.') from None


def is_external_session(chat) -> bool:
    return bool(chat and (chat.meta or {}).get(SESSION_META) == chat.id)


async def require_bound_chat(chat_id: UUID, user_id: str) -> str:
    id = str(chat_id)
    chat = await Chats.get_chat_metadata_by_id(id)
    if not is_external_session(chat) or chat.user_id != user_id:
        raise HTTPException(404, 'No external session is bound to this chat.')
    return id


@router.post('', response_model=Created, status_code=201)
async def create_session(form: Empty, user=Depends(require_owner)):
    # Only routing metadata is local. The first send is responsible for creating the upstream thread.
    id = str(uuid4())
    chat = await Chats.insert_new_chat(
        id, user.id, ChatForm(chat={'title': '上游会话', 'models': []}),
        internal_meta={SESSION_META: id},
    )
    if chat is None:
        raise HTTPException(500, 'Could not create a chat.')
    return Created(id=id)


@router.get('/{chat_id}', response_model=Session)
async def get_session(chat_id: UUID, user=Depends(require_owner)):
    id = await require_bound_chat(chat_id, user.id)
    return await call_upstream('GET', f'/sessions/{id}')


@router.post('/{chat_id}/input', response_model=Session)
async def send_input(chat_id: UUID, form: Input, user=Depends(require_owner)):
    id = await require_bound_chat(chat_id, user.id)
    return await call_upstream('POST', f'/sessions/{id}/input', {'input': form.input})
