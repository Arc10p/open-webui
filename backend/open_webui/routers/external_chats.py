"""Text-only sessions owned by a separately authorized, stateful provider."""

import asyncio
import json
import os
from typing import Annotated, Literal
from urllib.parse import urlsplit

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from open_webui.utils.auth import get_human_user

router = APIRouter()
SessionID = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_-]{1,128}$')]
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class Summary(BaseModel):
    id: SessionID
    title: str = Field(max_length=256)


class Message(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    role: Literal['user', 'assistant']
    content: str = Field(max_length=262144)


class Session(Summary):
    status: Literal['idle', 'running', 'failed']
    messages: list[Message] = Field(max_length=2000)


class Sessions(BaseModel):
    sessions: list[Summary] = Field(max_length=1000)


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


async def require_owner(request: Request, user=Depends(get_human_user)):
    if not visible_to(user):
        raise HTTPException(404, 'External sessions are unavailable.')
    # Require an explicitly supplied session token for this JSON-only API.
    if not request.headers.get('authorization', '').lower().startswith('bearer '):
        raise HTTPException(403, 'A session bearer token is required.')


async def call_upstream(method, path, schema, body=None):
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
                return schema.model_validate(json.loads(data))
    except asyncio.TimeoutError:
        raise HTTPException(504, 'The provider timed out. Refresh before sending again.') from None
    except (aiohttp.ClientError, ValidationError, ValueError):
        raise HTTPException(502, 'The external provider did not return a valid response.') from None


@router.get('', response_model=Sessions, dependencies=[Depends(require_owner)])
async def list_sessions():
    return await call_upstream('GET', '/sessions', Sessions)


@router.post('', response_model=Session, dependencies=[Depends(require_owner)])
async def create_session(form: Empty):
    return await call_upstream('POST', '/sessions', Session, {})


async def for_session(method, session_id, suffix='', body=None):
    session = await call_upstream(method, f'/sessions/{session_id}{suffix}', Session, body)
    if session.id != session_id:
        raise HTTPException(502, 'The provider returned the wrong conversation.')
    return session


@router.get('/{session_id}', response_model=Session, dependencies=[Depends(require_owner)])
async def get_session(session_id: Annotated[SessionID, Path()]):
    return await for_session('GET', session_id)


@router.post('/{session_id}/input', response_model=Session, dependencies=[Depends(require_owner)])
async def send_input(session_id: Annotated[SessionID, Path()], form: Input):
    return await for_session('POST', session_id, '/input', {'input': form.input})
