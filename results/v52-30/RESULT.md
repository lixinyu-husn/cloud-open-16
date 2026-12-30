# Cloud Result: v52-30

- status: **failed**
- finished: 2026-12-30T11:30:03+00:00
- duration: 0.05s
- files: 1

## Files
- `job.py` (11066 bytes)

## Log tail

```

[stderr]
Traceback (most recent call last):
  File "/home/runner/work/cloud-open-16/cloud-open-16/results/v52-30/job.py", line 199, in <module>
    SPEC = {"domain": "scholar_gutendex", "category": "text", "base": "https://gutendex.com/books/?search={q}&page={p}", "kind": "json_path", "path": "results", "regex": {"id": "id", "title": "title", "summary": "summaries", "url": "formats", "author": "authors"}, "fields": {}, "queries": ["artificial intelligence", "machine learning", "open source", "climate change", "quantum computing", "biotechnology", "robotics", "cybersecurity"], "pages": 2, "cloud": true, "bot": false, "prefix": "", "opts": {}, "note": ""}
                                                                                                                                                                                                                                                                                                                                                                                                                                                                            ^^^^
NameError: name 'true' is not defined. Did you mean: 'True'?

```