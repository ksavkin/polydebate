"""
Tests for local models through Ollama. Run from backend/: pytest test_ollama.py
Set OLLAMA_TEST_URL and OLLAMA_TEST_MODEL to also run against a real Ollama server.
"""
import asyncio
import json
import os

import pytest
import requests
from aiohttp import web

from services import openrouter
from services.openrouter import OpenRouterService

OUTCOMES = [{'name': 'Yes', 'price': 0.6}, {'name': 'No', 'price': 0.4}]
ANSWER = {'argument': 'Local models work.', 'predictions': {'Yes': 70, 'No': 30}}


def make_service(ollama_url):
    service = OpenRouterService()
    service.api_key = 'secret-openrouter-key'
    service.ollama_url = ollama_url
    return service


def ask(service, model_id):
    return service.generate_response(
        model_id=model_id, market_question='Will it work?', market_description='Test',
        outcomes=OUTCOMES, context=[], round_num=1)


def run_with_server(model_id):
    """Send one request to a fake chat API and return (result, captured request)"""
    seen = {}

    async def chat(request):
        seen['headers'] = dict(request.headers)
        seen['body'] = await request.json()
        return web.json_response({'choices': [{'message': {'content': json.dumps(ANSWER)}}]})

    async def main():
        app = web.Application()
        app.router.add_post('/v1/chat/completions', chat)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        service = make_service(url)
        service.base_url = f"{url}/v1"
        try:
            return await ask(service, model_id)
        finally:
            await runner.cleanup()

    return asyncio.run(main()), seen


def test_local_request_uses_schema_and_hides_key():
    result, seen = run_with_server('ollama/llama3.2:3b')
    assert result['predictions'] == ANSWER['predictions']
    assert seen['body']['model'] == 'llama3.2:3b'
    schema = seen['body']['response_format']['json_schema']['schema']
    assert schema['properties']['predictions']['required'] == ['Yes', 'No']
    assert 'Authorization' not in seen['headers']


def test_cloud_request_is_unchanged():
    _, seen = run_with_server('openai/gpt-5.1-chat')
    assert seen['body']['model'] == 'openai/gpt-5.1-chat'
    assert 'response_format' not in seen['body']
    assert seen['headers']['Authorization'] == 'Bearer secret-openrouter-key'


def test_local_model_needs_base_url():
    with pytest.raises(Exception, match='OLLAMA_BASE_URL'):
        asyncio.run(ask(make_service(''), 'ollama/llama3.2:3b'))


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_lists_local_models_when_openrouter_is_down(monkeypatch):
    def get(url, **kwargs):
        if url.endswith('/api/tags'):
            return FakeResponse({'models': [{'name': 'llama3.2:3b'}]})
        raise requests.ConnectionError('offline')

    monkeypatch.setattr(openrouter.requests, 'get', get)
    result = make_service('http://localhost:11434').get_available_models()
    assert [m['id'] for m in result['models']] == ['ollama/llama3.2:3b']
    assert result['free_count'] == 1


def test_ollama_down_does_not_break_cloud_models(monkeypatch):
    def get(url, **kwargs):
        if url.endswith('/api/tags'):
            raise requests.ConnectionError('ollama is not running')
        return FakeResponse({'data': []})

    monkeypatch.setattr(openrouter.requests, 'get', get)
    assert make_service('http://localhost:11434').get_available_models()['models'] == []


@pytest.mark.skipif(not os.getenv('OLLAMA_TEST_URL'), reason='needs a running Ollama server')
def test_real_ollama():
    service = make_service(os.environ['OLLAMA_TEST_URL'])
    model_id = f"ollama/{os.environ['OLLAMA_TEST_MODEL']}"
    assert model_id in [m['id'] for m in service.get_local_models()]
    result = asyncio.run(ask(service, model_id))
    assert set(result['predictions']) == {'Yes', 'No'}
