import json
import os
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app
from app.modules.mentor.routes import Question, generate_answer

TOPIC = 'History · इतिहास'
CONTEXT = [{'id': 'S1', 'title': TOPIC, 'text': 'Modern Indian history, with particular emphasis on Maharashtra.', 'reference': 'Published syllabus version 3'}]


class MentorTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def login(self, admin=False):
        app.dependency_overrides[authenticate] = lambda: Identity(uuid4(), 'test', admin, 'aal2')

    def test_access_onboarding_and_topic_checks_precede_provider(self):
        payload = {'question': 'What is covered?', 'language': 'mr', 'topic': TOPIC}
        path = '/api/v1/mentor/messages'
        with patch('app.modules.mentor.routes.generate_answer') as model:
            self.assertEqual(self.client.post(path, json=payload).status_code, 401)
            self.login(admin=True)
            self.assertEqual(self.client.post(path, json=payload).status_code, 403)
            self.login()
            with patch('app.modules.mentor.routes.profile_request', return_value=None):
                self.assertEqual(self.client.post(path, json=payload).status_code, 409)
            with patch('app.modules.mentor.routes.profile_request', return_value={'exam': 'mpsc-group-c-prelims'}):
                with patch('app.modules.mentor.routes.catalog_request', return_value=[]):
                    self.assertEqual(self.client.post(path, json=payload).status_code, 409)
                with patch('app.modules.mentor.routes.catalog_request', return_value=[{'content': {'topics': []}}]):
                    self.assertEqual(self.client.post(path, json=payload).status_code, 422)
            self.assertEqual(self.client.post(path, json={**payload, 'language': 'xx'}).status_code, 422)
            self.assertEqual(self.client.post(path, json={**payload, 'question': 'x'*1001}).status_code, 422)
            model.assert_not_called()

    def test_only_enrolled_published_topic_is_sent_and_cited(self):
        self.login()
        exam = {'version': 3, 'content': {'topics': [{'title': TOPIC, 'description': CONTEXT[0]['text']}]}}
        with patch('app.modules.mentor.routes.profile_request', return_value={'exam': 'mpsc-group-c-prelims'}):
            with patch('app.modules.mentor.routes.catalog_request', return_value=[exam]) as catalog:
                with patch('app.modules.mentor.routes.generate_answer', return_value={'answer': 'आधुनिक भारत व महाराष्ट्राचा इतिहास.', 'supported': True, 'citations': ['S1']}) as model:
                    result = self.client.post('/api/v1/mentor/messages', json={'topic': TOPIC, 'language': 'mr', 'question': 'काय अभ्यासायचे?'}).json()
        self.assertEqual(catalog.call_args.args[1], 'published_exams')
        self.assertEqual(catalog.call_args.kwargs['params']['slug'], 'eq.mpsc-group-c-prelims')
        self.assertEqual(model.call_args.args[1], CONTEXT)
        self.assertEqual(result['sources'], CONTEXT)
        self.assertEqual(result['syllabus_url'], '/exams/mpsc-group-c-prelims')

    def test_reviewed_excerpts_are_scoped_ranked_and_cited(self):
        self.login()
        source = {
            'topic': TOPIC, 'title': 'Reviewed Marathi example', 'excerpt': 'किल्ल्यांची रचना आणि संरक्षण.',
            'language': 'mr', 'url': 'https://example.org/reading', 'source_date': '2026-01-02',
            'locator': 'Section 1',
        }
        exam = {'version': 3, 'content': {
            'topics': [{'title': TOPIC, 'description': CONTEXT[0]['text']}],
            'study_sources': [{**source, 'topic': 'Other topic'}, source],
        }}
        payload = {'topic': TOPIC, 'language': 'mr', 'question': 'किल्ल्यांची रचना कशी होती?'}
        with patch('app.modules.mentor.routes.profile_request', return_value={'exam': 'mpsc-group-c-prelims'}):
            with patch('app.modules.mentor.routes.catalog_request', return_value=[exam]):
                with patch('app.modules.mentor.routes.generate_answer') as model:
                    model.return_value = {'answer': 'किल्ल्यांची रचना [S3].', 'supported': True, 'citations': ['S3']}
                    response = self.client.post('/api/v1/mentor/messages', json=payload)
                    model.return_value = {'answer': 'Ignored', 'supported': False, 'citations': ['S3']}
                    unsupported = self.client.post('/api/v1/mentor/messages', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([entry['id'] for entry in model.call_args.args[1]], ['S1', 'S3'])
        self.assertNotIn('url', model.call_args.args[1][1])
        self.assertEqual(response.json()['sources'][0]['url'], source['url'])
        self.assertEqual(response.json()['sources'][0]['reference'], '2026-01-02 · Section 1')
        self.assertEqual(unsupported.json()['sources'], [])
        self.assertFalse(unsupported.json()['supported'])

    def test_provider_validation_rejects_forged_and_missing_citations(self):
        variants = [
            {'answer': 'Claim', 'supported': True, 'citations': ['S99']},
            {'answer': 'Claim', 'supported': True, 'citations': []},
            {'answer': 'https://invented.invalid', 'supported': True, 'citations': ['S1']},
            {'answer': 'Claim', 'supported': 'true', 'citations': ['S1']},
            {'answer': '  ', 'supported': True, 'citations': ['S1']},
        ]
        with patch.dict(os.environ, {'NVIDIA_API_KEY': 'test', 'NVIDIA_MODEL': 'test'}):
            for output in variants:
                response = httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(output)}}]}, request=httpx.Request('POST', 'https://integrate.api.nvidia.com'))
                with patch('app.modules.mentor.routes.httpx.post', return_value=response):
                    with self.assertRaises(HTTPException) as caught:
                        generate_answer(Question(question='Explain scope', topic=TOPIC), CONTEXT)
                    self.assertEqual(caught.exception.status_code, 502)

    def test_provider_outage_and_busy_are_safe(self):
        question = Question(question='Explain scope', topic=TOPIC)
        with patch.dict(os.environ, {'NVIDIA_API_KEY': 'test', 'NVIDIA_MODEL': 'test'}):
            with patch('app.modules.mentor.routes.httpx.post', side_effect=httpx.ConnectError('private error')):
                with self.assertRaises(HTTPException) as caught:
                    generate_answer(question, CONTEXT)
                self.assertEqual(caught.exception.status_code, 502)
                self.assertNotIn('private error', caught.exception.detail)
            with patch('app.modules.mentor.routes.slots', threading.BoundedSemaphore(0)):
                with self.assertRaises(HTTPException) as caught:
                    generate_answer(question, CONTEXT)
                self.assertEqual(caught.exception.status_code, 429)

    def test_direct_answer_mode_and_bounded_output(self):
        output = {'answer': 'Modern Indian history.', 'supported': True, 'citations': ['S1']}
        response = httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(output)}}]}, request=httpx.Request('POST', 'https://integrate.api.nvidia.com'))
        with patch.dict(os.environ, {'NVIDIA_API_KEY': 'test', 'NVIDIA_MODEL': 'test'}):
            with patch('app.modules.mentor.routes.httpx.post', return_value=response) as provider:
                self.assertEqual(generate_answer(Question(question='Explain scope', topic=TOPIC), CONTEXT), output)
                self.assertEqual(provider.call_args.kwargs['json']['chat_template_kwargs'], {'enable_thinking': False})
                self.assertEqual(provider.call_args.kwargs['json']['max_tokens'], 900)
                self.assertEqual(provider.call_args.kwargs['timeout'], 40)
