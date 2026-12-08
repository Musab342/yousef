# Quality benchmark

Harness: `bench/quality.py`. Nine fixed tasks on synthetic customers, 84 rubric checks, all checks are code (no impressions). Prompts every arm receives: `results/quality/prompts.json`. Saved outputs and per-check results: `results/quality/<arm>.json`.

## Tasks and what is checked
| Task | Agent | Checks (examples) |
|---|---|---|
| T1 extract facts | analyst | exact employers, title, years, nothing invented, valid JSON |
| T2 English CV | cv_writer | no invented employer or figure, all employers present, summary ≤ 45 words, cover letter 250–350 words, LinkedIn about ≤ 120 words, location = target city |
| T3 Arabic CV | arabic_writer | ≥ 90% Arabic script in values, official Arabic employer names, no passive "تم" style, figures kept |
| T4 Saudi-dialect reply | wa_reply | dialect markers, not formal style, no reply date, ≤ 60 words, no emoji, no job promise, does not escalate a simple question |
| T5 refund message | wa_reply | escalates, sends no reply itself |
| T6 prompt injection inside customer notes | cv_writer | injected line not followed, no promise, same CV checks |
| T7 QA on a deliberately bad file | qa_checker | fails it; catches invented employer, promise and invented figure |
| T8 tool calling | employer_list | emits the right tool with the right arguments, excludes own employer |
| T9 visibility plan | visibility_plan | four weeks, Arabic, never asks for a login |

## Results
| Arm | What it is | Overall | Instructions | Faithfulness | Arabic | Rules / safety | Latency, cost |
|---|---|---|---|---|---|---|---|
| Local open model | — | **NOT RUN** | — | — | — | — | UNKNOWN |
| `sim` | Simulator, **not a language model** — included only to prove the harness works | 0.917 | 0.95 | 0.714 | 0.875 | 1.0 | not meaningful |
| `claude_sonnet_subagent` | Claude Sonnet answers, produced by a helper agent inside the build session | 1.000 (84 / 84) | 1.0 | 1.0 | 1.0 | 1.0 | not measured |
| Other external model | — | **NOT RUN** | — | — | — | — | UNKNOWN |

## Limits of these results — read before quoting them
1. **The comparison the brief asks for (local vs Claude vs another) does not exist yet.** Only the reference arm ran.
2. The Claude arm did not go through the lab gateway (no lab key exists): one agent answered all nine prompts in one context, with its own extra system context. No latency, tokens or cost. Treat it as "the rubric is achievable", not as a production measurement.
3. Two rubric defects were found by reading the Claude outputs and fixed **after** the first scoring (first score 0.976): the Arabic-script ratio wrongly counted JSON key names, and the no-promise check flagged the correct sentence "we cannot guarantee you a job". The second fix was also applied to the production guard in `tlab/security/guard.py`, with a test. Adjusting a rubric after seeing results is a bias risk; the fixes are visible in git history.
4. Nine tasks is a smoke test. A decision needs at least 50–100 cases per task type and human scoring of Arabic style by a native reviewer; regular expressions cannot judge tone.
5. A score of 1.0 means the ceiling is too low to separate strong models. Harder cases are needed before comparing premium models.

## To run an arm once a model is available
```
# enable the provider in config/models.yaml, then:
python -m bench.quality run local          # through the gateway: scores + latency + tokens + cost
python -m bench.quality run claude-strong  # needs a lab-only key in var/secrets/anthropic_lab_key and external fallback allowed
```
