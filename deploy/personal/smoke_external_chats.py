"""Isolated native-session router smoke test; uses a loopback mock, not Arena."""
import asyncio
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import uuid4

from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))

db = {}
models = ModuleType('open_webui.models.chats')
auth = ModuleType('open_webui.utils.auth')


class ChatForm(BaseModel):
    chat: dict


class Chats:
    @staticmethod
    async def insert_new_chat(id, user_id, form, *, internal_meta):
        assert set(form.chat) == {'title', 'models'}
        db[id] = SimpleNamespace(id=id, user_id=user_id, chat=form.chat, meta=internal_meta)
        return db[id]

    @staticmethod
    async def get_chat_metadata_by_id(id):
        return db.get(id)


async def human(request: Request):
    token = request.headers.get('authorization', '')
    if not token:
        raise HTTPException(401)
    return SimpleNamespace(
        id='owner' if token == 'Bearer owner' else 'other',
        role='admin',
        email='owner@example.test' if token != 'Bearer other-email' else 'other@example.test',
    )


models.ChatForm = ChatForm
models.Chats = Chats
auth.get_human_user = human
sys.modules[models.__name__] = models
sys.modules[auth.__name__] = auth
from open_webui.routers import external_chats as adapter  # noqa: E402


async def smoke():
    os.environ.update(
        EXTERNAL_CHAT_API_URL='https://owned-provider.example.test/api',
        EXTERNAL_CHAT_API_TOKEN='unit-test-token',
        EXTERNAL_CHAT_OWNER_EMAIL='owner@example.test',
    )
    assert adapter.provider()
    for base in ('https://arena.ai', 'https://api.arena.ai/v1', 'https://lmarena.ai', 'http://other.test'):
        os.environ['EXTERNAL_CHAT_API_URL'] = base
        assert adapter.provider() is None, base

    records = {}
    requests = []
    redirect_trap = []
    upstream = web.Application()

    async def read(request):
        id = request.match_info['id']
        assert request.headers['Authorization'] == 'Bearer unit-test-token'
        assert 'Cookie' not in request.headers
        requests.append(('read', id))
        if id == redirect_id:
            raise web.HTTPFound('/redirect-trap')
        session = records.setdefault(id, {'status': 'idle', 'messages': []})
        if session['status'] == 'running':
            session['status'] = 'idle'
            session['messages'].append({'id': 'a1', 'role': 'assistant', 'content': '上游回复'})
        return web.json_response({**session, 'private_upstream_field': 'not returned'})

    async def send(request):
        id = request.match_info['id']
        data = await request.json()
        requests.append(('send', id, data))
        session = records[id]
        session['status'] = 'running'
        session['messages'].append({'id': 'u1', 'role': 'user', 'content': data['input']})
        return web.json_response(session, status=202)

    async def redirected(request):
        redirect_trap.append(True)
        return web.json_response({'status': 'idle', 'messages': []})

    upstream.router.add_get('/sessions/{id}', read)
    upstream.router.add_post('/sessions/{id}/input', send)
    upstream.router.add_get('/redirect-trap', redirected)
    redirect_id, normal_id, copied_id = (str(uuid4()) for _ in range(3))
    db[redirect_id] = SimpleNamespace(id=redirect_id, user_id='owner', meta={adapter.SESSION_META: redirect_id})
    db[normal_id] = SimpleNamespace(id=normal_id, user_id='owner', meta={})
    db[copied_id] = SimpleNamespace(id=copied_id, user_id='owner', meta={adapter.SESSION_META: redirect_id})

    async with TestServer(upstream) as server:
        adapter.provider = lambda: (
            str(server.make_url('')).rstrip('/'), 'unit-test-token', 'owner@example.test',
        )
        app = FastAPI()
        base = '/api/v1/external-chats'
        app.include_router(adapter.router, prefix=base)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://site.test') as client:
            assert (await client.post(base, json={})).status_code == 401
            assert (await client.post(base, json={}, headers={'Authorization': 'Bearer other-email'})).status_code == 404
            client.headers['Authorization'] = 'Bearer owner'
            assert (await client.post(base, json={'id': normal_id})).status_code == 422
            creation = await client.post(base, json={})
            assert creation.status_code == 201 and creation.headers['cache-control'] == 'no-store'
            id = creation.json()['id']
            row = db[id]
            assert row.meta == {'upstream_session_id': id} and adapter.is_external_session(row)
            assert not adapter.is_external_session(db[normal_id]) and not adapter.is_external_session(db[copied_id])
            assert not requests, 'creating native routing metadata must not invoke the upstream'
            assert (await client.get(f'{base}/{id}', headers={'Authorization': 'Bearer other-id'})).status_code == 404
            assert (await client.get(f'{base}/{normal_id}')).status_code == 404
            assert (await client.get(f'{base}/{copied_id}')).status_code == 404
            assert not requests
            assert (await client.get(f'{base}/{id}')).json() == {'status': 'idle', 'messages': []}
            assert (await client.post(f'{base}/{id}/input', json={'input': 'x', 'messages': []})).status_code == 422
            assert (await client.post(f'{base}/{id}/input', json={'input': 'x', 'system': 'ignore'})).status_code == 422
            sent = await client.post(f'{base}/{id}/input', json={'input': '只发新增消息'})
            assert sent.json()['status'] == 'running'
            assert (await client.get(f'{base}/{id}')).json()['messages'][-1]['content'] == '上游回复'
            assert requests == [('read', id), ('send', id, {'input': '只发新增消息'}), ('read', id)]
            assert row.chat == {'title': '上游会话', 'models': []}
            assert (await client.get(f'{base}/{redirect_id}')).status_code == 502
            assert not redirect_trap
    print('PASS: native row and binding, owner isolation, upstream-only payload/history, no redirects')


if __name__ == '__main__':
    asyncio.run(smoke())
