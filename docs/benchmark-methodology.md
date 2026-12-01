# Inference throughput experiment

The project workflow is stopped before measurement. Active native sessions are
interrupted through the operator execution mechanism, and unfinished worktrees
and workflow SQLite state are preserved. The coordinator and its private model
harness exit. No model-server configuration or account service is changed.

The benchmark uses the configured Studio model and synthetic code-like prompts.
Credentials are read privately in the VM and excluded from recorded results.
Output text is hashed rather than stored. No project source, chats or model
credentials are sent as benchmark prompts.

## Direct endpoint tests

Measure synchronized batches at concurrency 1, 2, 3, 4 and 7. Repeat and randomize
case order with a recorded deterministic seed. Test short, medium and long
contexts separately. Use actual prompt/completion token counts reported by the
server, retaining reasoning-token and cache counters separately.

The primary workload requests substantial Python code and caps each completion.
This exercises software-generation output rather than repetitive counting alone.
The primary comparison disables thinking to isolate generation. A separate
medium-reasoning comparison reproduces the workbench's configured thinking mode.

Shared-prefix batches use an unmeasured eight-token warmup. Unique-prefix batches
change the beginning of the prompt. A unique prefix does not prove every server
cache is empty. Report actual cached token counters alongside each result.
Context targets are approximate and calibrated against actual server tokenization.

Each request records client-side time to first content/reasoning chunk, time to
first visible content, total duration, stream span, completion usage, finish
reason, error class, chunk count and output hash. Record every outcome, including
failures. Preserve per-request JSONL and aggregate summaries. Stop escalation on
errors and examine the evidence before further requests.

Aggregate throughput is the sum of completion tokens in a synchronized batch
divided by the interval from its earliest request start to its latest completion.
Per-request stream-rate estimates use completion tokens minus the first token,
divided by first-to-last content/reasoning chunk time. Chunk buffering and
speculative output affect this estimate. Queueing and prompt processing are
included in time to first token. These client measurements cannot separate those
two components without additional server telemetry.

Completion tokens follow the server's convention. Retain its reasoning-token
field without adding it again to the completion total. The OpenCode normalized
usage fields are a different representation and need independent reconciliation.

Repeated-batch medians and ranges show run-to-run variability. Report sample
counts. Small-sample p95 values are descriptive and are not precise estimates of
production tail latency. Record throughput and latency together. Higher aggregate
throughput can coexist with slower individual requests.

## Harness control

Start a separate private pinned OpenCode process in a disposable scratch
directory. Use fresh sessions, deny tools and use the same model with a fixed
output cap and thinking disabled. Compare synchronized one- and three-request
batches. Collect normalized generated-token counts, input/context counts and
end-to-end latency. Record the harness's additional prompt overhead.

This measures a minimal harness. Full workflow tool catalogs, tools, repeated
review, planning and growing conversation histories are separate overheads.
No project task is dispatched during the control test.

## Limitations

The model endpoint is shared infrastructure. This experiment stops the workbench
load but cannot establish exclusive use by other clients. Synthetic code prompts
measure performance, not correctness or coding quality. The benchmark does not
measure prefill tokens/sec independently. Hardware and server scheduler limits
must not be inferred solely from the advertised context limit.

## Reproduction

Run tools/benchmark_inference.py inside the isolated machine, pointing it at its
existing Studio configuration. Use a new output directory for every invocation.
The output directory contains metadata, calibration, per-request records and
summary JSON. An example command follows.

```sh
python3 tools/benchmark_inference.py \
  --output /tmp/awb-inference-example \
  --contexts 2048,32768 \
  --concurrency 1,2,3,4,7 \
  --repeats 3 --max-tokens 512
```

Use `--cache-modes unique` for unique prefixes and `--reasoning medium` for the
thinking-mode comparison. tools/benchmark_harness.py is an explicit opt-in native
harness control and consumes inference. Neither benchmark is part of automatic
unit-test discovery.
