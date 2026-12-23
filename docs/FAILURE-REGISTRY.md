# Failure registry (coremem)

每次 P0/P1 修复必须能追到可单独运行的用例或明确的证据位置。

| ID | Failure | Regression / evidence |
|---|---|---|
| F-01 | Stale `dup_guard` missing after later `ok` | `tests/test_dup_guard_state.py` |
| F-02 | Unresolved total shown as sample count | `tests/test_unresolved_set.py`, `tests/test_session_inject.mjs` |
| F-03 | Malformed session-status response treated as absence | `tests/test_session_status.py` |
| F-04 | Capture health green from fresh log after failed run | `tests/test_capture_health.py` |
| F-05 | Historical L1 drift hidden behind L2 ok | `tests/test_l1_integrity_audit.py` |
| F-06 | L3 accepted evidence without SHA or with retired line | `tests/test_l3_evidence.py` |
| F-07 | L2 recall green after repeating a low score / config drift | `tests/test_l2_health.py`, `tests/test_eval_config.py` |
| F-08 | L2 KIS 92→79.5 misread as regression despite sample drift | `src/l2_kis.py --ids-file`; audit `20261215/REPORT.md` |
| F-09 | Golden fluctuation mistaken for stable regression | `src/golden_eval.py` config snapshot + `unanswerable`; audit `20261223/CLAUDE-OPUS-56-REVIEW.md` |
