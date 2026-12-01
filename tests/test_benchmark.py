import unittest

from tools.benchmark_inference import summarize


class InferenceMetrics(unittest.TestCase):
    def test_aggregate_rate_uses_batch_wall_time(self):
        base = {'context_target': 2048, 'concurrency': 2, 'cache_mode': 'shared',
                'reasoning': 'none', 'error': None, 'completion_tokens': 256,
                'prompt_tokens': 2048, 'cached_prompt_tokens': 2048,
                'ttft_seconds': .1, 'elapsed_seconds': 2,
                'observed_stream_tokens_per_second': 135}
        rows = [dict(base, batch=0, started_at=0, ended_at=2),
                dict(base, batch=0, started_at=0, ended_at=2)]
        result = summarize(rows)[0]
        self.assertEqual(result['aggregate_tokens_per_second_median'], 256)
        self.assertEqual(result['requests'], 2)

    def test_failed_batches_do_not_inflate_throughput(self):
        row = {'context_target': 2048, 'concurrency': 1, 'cache_mode': 'unique',
               'reasoning': 'medium', 'error': 'TimeoutError', 'completion_tokens': None,
               'batch': 0, 'started_at': 0, 'ended_at': 20}
        result = summarize([row])[0]
        self.assertEqual(result['errors'], 1)
        self.assertIsNone(result['aggregate_tokens_per_second_median'])
