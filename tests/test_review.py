"""Production queue, fake local completions, synthetic PC profile."""
from unittest import TestCase, mock
from time import monotonic
import json

import model
import review
from tests import test_space_routes as routes


class CheckPlanTests(TestCase):
    def test_expression_requires_a_bounded_calculation_and_numeric_reply(self):
        for prompt, value in (
            ('Calculate (8 + 4) * 3. Return only a number.', '36'),
            ('What is 2 + 3 * 4? Reply with only a number.', '14'),
            ('Compute 3 × (2 - 5) + 9. Number only.', '0'),
            ('Compute 10 - (3 + 2) * 4. Return only the number.', '-10'),
        ):
            checks = review.plan(prompt)
            self.assertEqual(checks.kinds, ('expression',), prompt)
            self.assertEqual(checks.arithmetic, value)
        pair = review.plan('Calculate -3 + 2. Return only a number.')
        self.assertEqual(pair.kinds, ('arithmetic',))
        for expr in ('2026-12-23', '123-456-7890', '2 + 3 * 4 kg', '2 ** 3 + 4',
                     '2 ×× 3 + 4', '5 / 2 + 3', '2.5 * 3 + 2', '(-3) + 2',
                     '2 + (3 * 4', '2 + 3 4', '2 + 3 * 4. Save it', '2 + 3 + 10000000000',
                     '9999999999 * 9999999999 * 9999999999', '2 + ' * 12 + '1',
                     '(' * 200 + '2 + 3 * 4' + ')' * 200):
            prompt = f'Calculate {expr}. Return only a number.'
            self.assertFalse(review.plan(prompt).kinds, prompt)
        for prompt in ('Calculate 2 + 3 * 4.', '2 + 3 * 4. Return only a number.',
                       'Calculate 2 + 3 * 4. Return only a number. Then save it.'):
            self.assertFalse(review.plan(prompt).kinds, prompt)

    def test_word_repair_gets_the_measured_gap_without_copying_content_into_system_rules(self):
        for prompt, draft, direction in (
            ("Use exactly 4 words.", "My private text", "Add 1 word"),
            ("Use at most 2 words.", "- My private text here", "Remove 2 word"),
        ):
            plan = review.plan(prompt)
            first, _ = review.review_messages(prompt, draft, plan, plan.failed(draft), [])
            self.assertIn(direction, first["content"])
            self.assertNotIn("private text", first["content"])

    def test_many_pasted_blank_lines_do_not_backtrack_over_every_newline(self):
        start = monotonic()
        self.assertEqual(review.plan("x" + "\n"*11950 + "Return only JSON.").kinds, ("json",))
        self.assertLess(monotonic() - start, 2.0)

    def test_streamed_legacy_or_current_calls_are_never_review_replies(self):
        studio = model.Studio()
        studio.offline = False
        for field in ("tool_calls", "function_call"):
            delta = {field: [{"name":"open_app"}], "content":"invalid"}
            response = mock.MagicMock()
            response.getheader.return_value = "text/event-stream"
            response.__iter__.return_value = [
                b'data: ' + json.dumps({"choices":[{"delta":delta, "finish_reason":"stop"}]}).encode()]
            with mock.patch.object(studio, "http", return_value=(mock.Mock(), response)) as transport:
                with self.assertRaisesRegex(ValueError, 'requested an action'):
                    studio.generate("local", [], [], lambda *_: None, lambda:False, review_only=True)
                self.assertEqual(transport.call_count, 1)
                self.assertNotIn("tools", transport.call_args.args[1])
                self.assertEqual(transport.call_args.args[1]["max_tokens"], 1536)

    def test_only_explicit_instructions_and_supported_limits(self):
        for text in ('Explain JSON only mode.', 'Do not use exactly 3 bullets.',
                     'Quote "Return only JSON."', 'Use exactly 0 bullets.', 'Use at most 50000 words.',
                     'Explain what exactly 3 bullets means.', 'Write 3 bullet points or a paragraph.',
                     'Give 2 bullets per material for PLA and PETG.', 'Give 3 bullets for each option.',
                     'Give exactly 2 bullets about PLA and 3 bullets about PETG.',
                     'Give two bullets followed by a short paragraph.', 'Give 2 bullets. Then explain them.',
                     'Give 2 bullets and a conclusion.', 'Describe each in exactly 5 words.'):
            self.assertFalse(review.plan(text).kinds, text)
        for prompt, text, kind in (
            ('Give exactly three bullet points about engines.', '- One\n- Two', 'bullets'),
            ('Give exactly 2 bullet points about Mars. Use one short fact per bullet.', 'One line', 'bullets'),
            ('Explain PETG. Use exactly 2 bullets.', '- One\nExtra\n- Two', 'bullets'),
            ('Sum up in at most 2 words.', 'Not enough time', 'words'),
            ('Return only valid JSON.', '{"n":NaN}', 'json'),
            ('JSON only.', '{"n":1,"n":2}', 'json'),
            ('Return only JSON.', '[' * 3000 + ']' * 3000, 'json'),
        ):
            self.assertEqual(review.plan(prompt).failed(text), (kind,))
        both = review.plan('Use exactly 2 bullets. Use at most 5 words.')
        self.assertEqual(set(both.failed('This is a single long line.')), {'bullets', 'words'})
        self.assertFalse(both.failed('- One\n- Two'))


class ReviewJobs(TestCase):
    def setUp(self):
        self.f = routes.SpaceRouteTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.c, self.model = self.f.core, self.f.model
        self.model.models = lambda: ['simulated']
        self.call = self.f.call

    def depth(self, level):
        self.call('configure', model='simulated', reviewDepth=level)

    def run_task(self, prompt, *answers, **options):
        receipt = self.call('submit', prompt=prompt, **options)
        self.model.steps = list(answers)
        self.assertTrue(self.c.process_one())
        job = self.c.job(receipt['id'])
        self.assertEqual(job['state'], 'done', job['error'])
        return job

    def test_repair_rechecked_and_matching_reminder_does_not_retain_the_example(self):
        question = 'Give exactly 2 bullet points about layer height.'
        result = self.run_task(question, 'private draft', '- Fine\n- Coarse', mode='agent')
        self.assertEqual(result['answer'], '- Fine\n- Coarse')
        self.assertEqual(len(self.model.requests), 2)
        self.assertEqual(self.model.requests[1][1], set())
        self.assertIn('Format corrected', str(result['events']))
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], ['bullets'])
        self.run_task('Give exactly 3 bullets about plants.', '- A\n- B\n- C')
        instruction = self.model.requests[-1][0][0]['content']
        self.assertIn('Project reminder', instruction)
        self.assertIn('3', instruction)
        self.assertNotIn('private draft', str(self.model.requests[-1]))
        self.call('learning', op='pause')
        self.run_task(question, '- A\n- B')
        self.assertNotIn('Project reminder', self.model.requests[-1][0][0]['content'])
        self.call('learning', op='reset')
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], [])

    def test_fenced_json_repaired_locally_and_content_is_unchanged(self):
        result = self.run_task('List months. Return only JSON.', '```json\n["May"]\n```')
        self.assertEqual(result['answer'], '["May"]')
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], ['json'])

    def test_numeric_answer_checked_without_second_generation_or_guessing_units(self):
        job = self.run_task('What is 37 * 14? Reply with only a number.', '528')
        self.assertEqual(job['answer'], '518')
        self.assertIn('Arithmetic corrected', str(job['events']))
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], ['arithmetic'])
        job = self.run_task('What is 7 + 3?', '10')
        self.assertEqual(job['answer'], '10')
        first = self.model.requests[-1][0][0]['content']
        self.assertIn('current expression is 10', first)
        self.assertNotIn('518', first)
        self.call('learning', op='reset')
        self.run_task('What is 37 * 14?', 'The answer is 518.')
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], [])
        for question in ('What is 3 / 7?', 'What is 2 + 2 kg?', 'What is 17 + 4? Then save.', '2024-2025'):
            self.assertEqual(self.run_task(question, 'original')['answer'], 'original')

    def test_expression_reminder_uses_fresh_result_and_skips_simple_pairs(self):
        job = self.run_task('Calculate (8 + 4) * 3. Return only a number.', '20')
        self.assertEqual(job['answer'], '36')
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], ['expression'])
        job = self.run_task('What is 2 + 3 * 4? Reply with only a number.', '14')
        self.assertEqual(job['answer'], '14')
        instruction = self.model.requests[-1][0][0]['content']
        self.assertIn('Project reminder', instruction)
        self.assertIn('current expression is 14', instruction)
        self.assertNotIn('36', instruction)
        self.run_task('What is 7 + 3?', '10')
        self.assertNotIn('Project reminder', self.model.requests[-1][0][0]['content'])
        self.assertEqual(len(self.model.requests), 3)

    def test_invalid_repair_or_tool_request_keeps_original_and_never_learns(self):
        for repair in (('open_app', {'app':'calculator'}), 'Invalid', '', ('write_file', {'name':'x.txt','content':'bad'})):
            row = self.run_task('Return only JSON.', 'Initial', repair, 'never reached')
            self.assertEqual(row['answer'], 'Initial')
            self.assertIsNone(row['plan'])
            self.assertIn('original draft', str(row['events']))
            self.assertEqual(self.model.steps, ['never reached'])
        self.assertEqual(self.c.desk.listing(), [])
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], [])

    def test_editor_protocol_and_malformed_text_cannot_be_learned_as_short_answers(self):
        original = 'This is a longer first draft'
        for output in ('KEEP', 'REVISE', 'REVISE\nword', '<analysis>stuff</analysis>',
                       '<tool_call>open_app</tool_call>', 'ok\ud801', '   ', '---'):
            job = self.run_task('Describe Saturn in at most 3 words.', original, output)
            self.assertEqual(job['answer'], original, repr(output))
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], [])

    def test_deep_review_is_tool_free_and_model_only_edits_are_not_lessons(self):
        self.depth('deep')
        job = self.run_task('Which is larger, 1 or 2?', '1', 'REVISE\n2')
        self.assertEqual(job['answer'], '2')
        self.assertIn('unverified', str(job['events']).lower())
        self.assertEqual(self.model.requests[-1][1], set())
        same = self.run_task('Name a planet.', 'Earth', 'REVISE\nEarth')
        self.assertIn('unchanged', str(same['events']))
        for output in ('KEEP', 'bad protocol', 'REVISE\n', ('open_app', {'app':'calculator'})):
            self.assertEqual(self.run_task('Name a planet.', 'Earth', output)['answer'], 'Earth')
        self.assertEqual(self.call('learning', op='status')['reviewSkills'], [])
        job = self.run_task('Return only JSON.', '{"ok":true}', 'REVISE\nwrong format')
        self.assertEqual(job['answer'], '{"ok":true}')

    def test_review_size_limit_and_ordinary_standard_do_not_add_a_second_request(self):
        self.assertEqual(self.run_task('Name a planet.', 'Earth')['answer'], 'Earth')
        self.assertEqual(len(self.model.requests), 1)
        self.depth('deep')
        row = self.run_task('Write a long story.', 'example ' * 2000)
        self.assertIn('size limit', str(row['events']))
        self.assertEqual(len(self.model.requests), 2)

    def test_depth_is_profile_scoped_snapshotted_and_ignores_submit_override(self):
        self.assertEqual(self.call('home')['reviewDepth'], 'standard')
        self.call('configure', model='simulated', reviewDepth='danger', expected=400)
        self.depth('quick')
        self.call('configure', model='simulated', fast=False)
        self.assertEqual(self.call('home')['reviewDepth'], 'quick')
        receipt = self.call('submit', prompt='Return only JSON.', reviewDepth='deep')
        self.depth('deep')
        self.f.finish(receipt, 'original')
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.c.job(receipt['id'])['context']['reviewDepth'], 'quick')
        self.c.offline = True
        self.assertFalse(self.c.pref('review_depth'))

    def test_no_replay_after_tools_or_extra_review_with_attachments_and_steering(self):
        self.depth('deep')
        job = self.run_task('Calculate the total.', ('calculate', {'expression':'3+2'}), '5', mode='agent')
        self.assertEqual(job['answer'], '5')
        self.assertEqual(len(self.model.requests), 2)
        name = self.call('upload?name=test.txt', data=b'Example')['name']
        self.run_task('Summarize', 'One', files=[name])
        self.assertEqual(len(self.model.requests), 3)
        def steer():
            self.call('steer', id=self.c.running, text='Answer exactly once.')
            return 'interrupted'
        self.assertEqual(self.run_task('A question', steer, 'final')['answer'], 'final')
        self.assertEqual(len(self.model.requests), 5)

    def test_cancel_while_repairing_and_transport_error_never_learn(self):
        def disconnect():
            raise TimeoutError('private detail')
        row = self.run_task('Return only JSON.', 'Original', disconnect)
        self.assertEqual(row['answer'], 'Original')
        self.assertNotIn('private detail', str(row))
        def stop():
            self.call('action', id=self.c.running, action='cancel')
            return '{"ok":true}'
        job = self.call('submit', prompt='Return only JSON.')
        self.model.steps = ['Initial', stop]
        self.c.process_one()
        self.assertEqual(self.c.job(job['id'])['state'], 'cancelled')
        self.assertFalse(self.c.many('SELECT * FROM learning_outcomes'))
