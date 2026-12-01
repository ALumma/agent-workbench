# Studio concurrency benchmark — 1 December 2026

HoldemAI was stopped and its state and unfinished worktrees preserved before measurement. Model: `DeepSeek-V4.1-Flash-1017`, using the existing Studio endpoint. No inference-server configuration was changed.

## Repeated direct measurements

Each row summarizes three synchronized batches. Aggregate throughput divides generated completion tokens by batch wall time. Requests used deterministic synthetic coding prompts, no tools, temperature zero, and reasoning disabled. Shared prefixes were warmed. Unique prefixes reported zero cached tokens. Output caps were 512 tokens for shared runs and 256 for unique runs.

| Cache | Actual prompt tokens | Concurrent requests | Aggregate tokens/s, median | First token, median seconds | Request, median seconds |
|---|---:|---:|---:|---:|---:|
| shared | 1,851 | 1 | 80.0 | 0.09 | 6.40 |
| shared | 1,851.0 | 2 | 123.1 | 0.10 | 8.32 |
| shared | 1,851 | 3 | 129.8 | 0.12 | 11.83 |
| shared | 1,851.0 | 4 | 162.2 | 0.11 | 12.63 |
| shared | 1,851 | 7 | 205.9 | 0.13 | 17.41 |
| shared | 31,586 | 1 | 81.1 | 0.24 | 6.32 |
| shared | 31,586.0 | 2 | 125.7 | 0.21 | 8.15 |
| shared | 31,586 | 3 | 119.4 | 0.19 | 12.87 |
| shared | 31,586.0 | 4 | 147.4 | 0.24 | 13.90 |
| shared | 31,586 | 7 | 184.4 | 0.26 | 19.42 |
| unique | 1,853 | 1 | 48.7 | 2.09 | 5.25 |
| unique | 1,853 | 3 | 57.5 | 4.11 | 13.35 |
| unique | 31,588 | 1 | 10.7 | 20.59 | 23.94 |
| unique | 31,588 | 3 | 11.1 | 41.00 | 69.12 |

The cached 32K case gains aggregate throughput with concurrency. The uncached 32K case gains only about 4% from one to three requests, while median request duration rises from 23.9 to 69.1 seconds. Context processing and cache behavior materially affect useful concurrency. A two-request default is a conservative pilot setting, rather than a demonstrated throughput optimum.

## Large-context exploratory measurements

This matrix was interrupted and is incomplete. At approximately 619K prompt tokens, the completed warm batches produced 35.4 aggregate tokens/s at concurrency one and 52.8 at concurrency three, with request durations of 7.2 and 14.5 seconds. A 127K/concurrency-seven batch produced 121.8 aggregate tokens/s. These are single batches and should not be compared as a complete repeated curve.

The first large-prefix preparation interval was approximately 483 seconds between calibration ending and the first measured batch starting. That includes input construction and warmup, so it is not a precise first-token measurement. Switching giant prefixes caused another long warmup. Following cancellation, a subsequent calibration also stalled before recovering. Server queue and GPU telemetry were unavailable, so the exact causes cannot be separated. These delays are operational evidence against allowing routine sessions to grow to hundreds of thousands of tokens.

## Reasoning and native harness controls

The short medium-reasoning profile completed three batches each at concurrency one and three. The 512-token cap measures bounded generation, not successful code completion or reasoning quality. Reasoning tokens are included in server completion usage and are not counted twice.

The matched native OpenCode control used fresh sessions, no tools, temperature zero, reasoning disabled and 512 output tokens. Its approximately 2.3K-token prompts differ from the direct prompts, so this is not a bit-identical model A/B.
Native overhead outside the reported model interval had median 0.065 seconds and maximum 0.392 seconds. Most observed latency was inside that interval. Basic Python/OpenCode request plumbing does not explain the earlier multi-minute gaps by itself.

## Scope and limitations

The fully repeated direct profiles contain 138 completed requests, and the matched native control contains 12. The incomplete large-context profile adds 11 exploratory requests. The initial unmatched native control is retained separately and excluded from conclusions. Calibration and warmups are excluded from measured throughput. Small-sample percentiles are descriptive. Other users of the Studio server could not be excluded. Streaming rates include buffering and interleaving and are not pure GPU decode measurements. Synthetic token throughput does not establish software-delivery speed or model quality.

The workflow audit also found oversized persistent contexts, redundant second reviews and a worker waiting after submission. These multiply latency independently of raw inference speed. Keep source review, use risk-based integration review, bound context and measure feature completion time in a small resumed pilot.

Raw JSON/JSONL files are alongside this report. They contain metrics and output hashes, without credentials or generated source text. See [methodology](../../../docs/benchmark-methodology.md) and [rework](../../../docs/workbench-rework.md).
