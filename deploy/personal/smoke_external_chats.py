"""Run from the repository root with FastAPI, aiohttp and httpx installed.

Uses the production router, a mock Open WebUI login dependency, and a mock
upstream over loopback HTTP. No real provider, login or API quota is used.
"""

import asyncio
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi import FastAPI, HTTPException, Request
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
auth = ModuleType('open_webui.utils.auth')


async def login(request: Request):
    token = request.headers.get('authorization', '')
    if not token:
        raise HTTPException(401)
    if token == 'Bearer owner':
        return SimpleNamespace(role='admin', email='owner@example.test')
    if token == 'Bearer other-admin':
        return SimpleNamespace(role='admin', email='other@example.test')
    return SimpleNamespace(role='user', email='owner@example.test')


auth.get_human_user = login
sys.modules[auth.__name__] = auth
from open_webui.routers import external_chats as router  # noqa: E402


async def smoke():
    os.environ.update(
        EXTERNAL_CHAT_API_URL='https://provider.example.test/v1',
        EXTERNAL_CHAT_API_TOKEN='fake-server-only-key',
        EXTERNAL_CHAT_OWNER_EMAIL='OWNER@example.test',
    )
    assert router.provider() is not None
    for base in (
        'http://provider.example.test', 'https://api.arena.ai/v1',
        'https://www.arena.ai', 'https://lmarena.ai', 'https://a.test?k=1',
        'https://user:pass@provider.example.test',
    ):
        os.environ['EXTERNAL_CHAT_API_URL'] = base
        assert router.provider() is None, base

    state = {'id': 'ext-1', 'title': '上游聊天', 'status': 'idle', 'messages': []}
    writes = []
    redirects = []
    upstream = web.Application()

    async def sessions(request):
        assert request.headers['Authorization'] == 'Bearer fake-server-only-key'
        assert 'Cookie' not in request.headers
        if request.method == 'POST':
            assert await request.json() == {}
            return web.json_response(state, status=201)
        return web.json_response({'sessions': [{'id': state['id'], 'title': state['title']}]})

    async def detail(request):
        if request.match_info['id'] == 'redirect':
            raise web.HTTPFound('/redirect-trap')
        if request.match_info['id'] == 'wrong-id':
            return web.json_response(state)
        if request.match_info['id'] != state['id']:
            raise web.HTTPNotFound()
        if state['status'] == 'running':
            state['status'] = 'idle'
            state['messages'].append({'id': 'reply', 'role': 'assistant', 'content': '只在上游生成'})
        return web.json_response({**state, 'private_server_field': 'not forwarded back'})

    async def add_input(request):
        body = await request.json()
        writes.append(body)
        state['messages'].append({'id': 'input', 'role': 'user', 'content': body['input']})
        state['status'] = 'running'
        return web.json_response(state, status=202)

    async def redirected(request):
        redirects.append(True)
        return web.json_response(state)

    upstream.router.add_get('/sessions', sessions)
    upstream.router.add_post('/sessions', sessions)
    upstream.router.add_get('/sessions/{id}', detail)
    upstream.router.add_post('/sessions/{id}/input', add_input)
    upstream.router.add_get('/redirect-trap', redirected)
    async with TestServer(upstream) as server:
        router.provider = lambda: (
            str(server.make_url('')).rstrip('/'), 'fake-server-only-key', 'owner@example.test',
        )
        site = FastAPI()
        site.include_router(router.router, prefix='/api/v1/external-chats')
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=site), base_url='http://webui.test',
        ) as browser:
            for token, code in (('', 401), ('other-admin', 404), ('user', 404)):
                headers = {'Authorization': f'Bearer {token}'} if token else {}
                assert (await browser.get('/api/v1/external-chats', headers=headers)).status_code == code
            browser.headers['Authorization'] = 'Bearer owner'
            assert (await browser.post('/api/v1/external-chats', json={'id': 'not allowed'})).status_code == 422
            assert (await browser.post('/api/v1/external-chats', json={})).json()['id'] == 'ext-1'
            assert (await browser.get('/api/v1/external-chats')).json()['sessions'][0]['title'] == '上游聊天'
            assert (await browser.post('/api/v1/external-chats/ext-1/input', json={'input': 'a', 'history': []})).status_code == 422
            assert (await browser.post('/api/v1/external-chats/ext-1/input', json={'input': '  '})).status_code == 422
            sent = await browser.post('/api/v1/external-chats/ext-1/input', json={'input': '  这是一条新输入  '})
            assert sent.status_code == 200 and sent.json()['status'] == 'running'
            assert writes == [{'input': '这是一条新输入'}]
            read = await browser.get('/api/v1/external-chats/ext-1')
            assert read.json()['messages'][-1]['content'] == '只在上游生成'
            assert 'private_server_field' not in read.json()
            assert (await browser.get('/api/v1/external-chats/missing')).status_code == 404
            assert (await browser.get('/api/v1/external-chats/wrong-id')).status_code == 502
            assert (await browser.get('/api/v1/external-chats/redirect')).status_code == 502 and not redirects
            assert (await browser.delete('/api/v1/external-chats/ext-1')).status_code == 405
    print('External chat smoke passed: owner-only, input-only, upstream history and generation, fail-closed')


if __name__ == '__main__':
    asyncio.run(smoke())
