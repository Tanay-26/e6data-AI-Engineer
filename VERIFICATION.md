# Verification

Real command output only. Anything not yet run says so.

## 1. Clean virtual environment, three commands

Fresh venv at `/tmp/cleanvenv_check`, Python 3.12.10, macOS, 2026-12-02.

```
$ python3 -m venv .venv
$ .venv/bin/python -m pip install -r requirements.txt
INSTALL_EXIT:0
$ .venv/bin/python -m pip freeze | wc -l
      71

$ cp .env.example .env     # (keys pasted in by the user)

$ .venv/bin/python -m streamlit run app.py --server.headless true --server.port 8599
  Uvicorn server started on :::8599
  You can now view your Streamlit app in your browser.
  Local URL: http://localhost:8599

$ curl -s -o /dev/null -w "HTTP %{http_code}\n" http://localhost:8599
HTTP 200
```

The app started and served successfully **with no API keys configured** — the
graceful-degradation requirement.

## 2. Test suite, with zero keys configured

```
$ pytest -q
119 passed, 3 skipped, 1 warning in 8.76s
```

The 3 skips are `tests/test_smoke_live.py`, which is marked `@pytest.mark.live`
and skips itself when keys are absent. Everything else is mocked.

The single warning is a `DependencyWarning` from `urllib3` about optional SOCKS
proxy support, emitted by a transitive dependency of `trafilatura`. It is not
from this project's code and does not affect behaviour.

## 3. Live end-to-end run

Pending — requires the API keys. Will be filled with real, unedited output.
