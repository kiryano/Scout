import json
from unittest.mock import Mock

import httpx
import pytest

from app.scrapers import enrichment
from app.scrapers.enrichment import LeadEnricher


@pytest.mark.parametrize('hunter_key', ['hunter-key', None])
def test_enrich_lead_with_monid(monkeypatch, hunter_key):
    monkeypatch.setenv('MONID_API_KEY', 'monid-key')
    post = Mock(return_value=httpx.Response(
        200,
        request=httpx.Request('POST', 'https://api.monid.ai/v1/run'),
        json={'output': {'data': {'email': 'jose@company.org'}}},
    ))
    get = Mock()
    monkeypatch.setattr(httpx, 'post', post)
    monkeypatch.setattr(httpx, 'get', get)

    enricher = LeadEnricher(hunter_api_key=hunter_key)
    monkeypatch.setattr(enricher, '_deep_scrape_website', lambda _: {
        'email': None, 'phone': None, 'all_emails': ['info@company.org'],
    })
    monkeypatch.setattr(enricher, '_predict_email_from_pattern', Mock(return_value=None))
    monkeypatch.setattr(enricher, '_generate_email_candidates', Mock(return_value=[]))
    monkeypatch.setattr(enricher, '_verify_email_smtp', Mock(return_value={
        'exists': True, 'accept_all': False,
    }))
    lead = enricher.enrich_lead({'full_name': 'José Silva', 'website': 'https://www.company.org'})

    assert lead['email'] == 'jose@company.org'
    assert lead['email_source'] == 'hunter.io'
    get.assert_not_called()
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args == ('https://api.monid.ai/v1/run',)
    assert kwargs['headers'] == {
        'Authorization': 'Bearer monid-key',
        'Content-Type': 'application/json; charset=utf-8',
    }
    assert 'José'.encode('utf-8') in kwargs['content']
    assert json.loads(kwargs['content']) == {
        'provider': 'hunterio',
        'endpoint': '/email-finder',
        'input': {'queryParams': {
            'domain': 'company.org', 'first_name': 'José', 'last_name': 'Silva',
        }},
    }


def test_hunter_no_match_through_monid(monkeypatch, caplog):
    monkeypatch.setenv('MONID_API_KEY', 'monid-key')
    post = Mock(return_value=httpx.Response(
        200,
        request=httpx.Request('POST', 'https://api.monid.ai/v1/run'),
        json={
            'status': 'COMPLETED',
            'providerResponse': {'httpStatus': 404, 'error': {'errors': []}},
        },
    ))
    get = Mock(return_value=httpx.Response(404, json={'errors': []}))
    monkeypatch.setattr(httpx, 'post', post)
    monkeypatch.setattr(httpx, 'get', get)

    with caplog.at_level('DEBUG', logger=enrichment.__name__):
        assert LeadEnricher()._find_with_hunter('José Silva', 'company.org') is None
        post.assert_called_once()
        get.assert_not_called()
        monkeypatch.delenv('MONID_API_KEY')
        assert LeadEnricher('hunter-key')._find_with_hunter('José Silva', 'company.org') is None

    get.assert_called_once()
    assert not caplog.records


def test_monid_polls_until_complete(monkeypatch):
    monkeypatch.setenv('MONID_API_KEY', 'monid-key')
    run_url = 'https://api.monid.ai/v1/runs/test-run'
    post = Mock(return_value=httpx.Response(
        202,
        request=httpx.Request('POST', 'https://api.monid.ai/v1/run'),
        json={'runId': 'test-run'},
    ))
    request = httpx.Request('GET', run_url)
    get = Mock(side_effect=[
        httpx.Response(200, request=request, json={'status': 'RUNNING'}),
        httpx.Response(200, request=request, json={
            'status': 'COMPLETED', 'output': {'data': {'email': 'jose@company.org'}},
        }),
    ])
    monkeypatch.setattr(httpx, 'post', post)
    monkeypatch.setattr(httpx, 'get', get)
    monkeypatch.setattr(enrichment.time, 'sleep', Mock())

    assert LeadEnricher()._find_with_hunter('José Silva', 'company.org') == 'jose@company.org'
    assert [call.args for call in get.call_args_list] == [(run_url,), (run_url,)]


def test_hunter_lookup_without_monid(monkeypatch):
    monkeypatch.delenv('MONID_API_KEY', raising=False)
    get = Mock(return_value=httpx.Response(200, json={'data': {'email': 'jose@company.org'}}))
    post = Mock()
    monkeypatch.setattr(httpx, 'get', get)
    monkeypatch.setattr(httpx, 'post', post)

    assert LeadEnricher('hunter-key')._find_with_hunter('José Silva', 'company.org') == 'jose@company.org'
    get.assert_called_once_with('https://api.hunter.io/v2/email-finder', params={
        'domain': 'company.org',
        'first_name': 'José',
        'last_name': 'Silva',
        'api_key': 'hunter-key',
    }, timeout=10)
    post.assert_not_called()
