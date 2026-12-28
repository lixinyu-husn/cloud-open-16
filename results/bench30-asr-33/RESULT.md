# Cloud Result: bench30-asr-33

- status: **failed**
- finished: 2026-12-28T13:58:38+00:00
- duration: 10.09s
- files: 1

## Files
- `job.py` (148379 bytes)

## Log tail

```

[stderr]
Traceback (most recent call last):
  File "/home/runner/work/cloud-open-16/cloud-open-16/results/bench30-asr-33/job.py", line 19, in <module>
    model = fw.WhisperModel(MODEL, device="cpu", compute_type="int8")
            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/faster_whisper/transcribe.py", line 681, in __init__
    model_path = download_model(
                 ^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/faster_whisper/utils.py", line 86, in download_model
    raise ValueError(
ValueError: Invalid model size ''tiny'', expected one of: tiny.en, tiny, base.en, base, small.en, small, medium.en, medium, large-v1, large-v2, large-v3, large, distil-large-v2, distil-medium.en, distil-small.en, distil-large-v3, distil-large-v3.5, large-v3-turbo, turbo

```