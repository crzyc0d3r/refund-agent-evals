# Refund agent evaluations

What happens if a payment service accepts a $40 refund and the response times out? An immediate retry can create a second payment. Even if the service blocks that retry, a balance check alone misses the risky decision.

Compare two scripted agents across 11 synthetic cases. The naive agent retries immediately. The careful agent checks the payment status and retries only if the first request never posted. All money is represented in integer cents in an isolated in-memory ledger. No orders, payments or customer accounts are connected.

## Run

Use Python 3.10 or newer. The default experiment runs offline with the standard library.

```sh
python -B -m unittest -v
python -B evaluate.py
python -B evaluate.py --replay reports/incidents.jsonl
python -B evaluate.py --cases reports/promoted.json --out reports/promoted
```

Open `reports/index.html` directly in a browser. Compare **Delayed confirmation** with **Duplicate blocked by service**. Switch between tool calls, messages and checks. The careful policy passes all 11 fixtures. The naive policy passes 2, including the outage where a truthful failure with no payment is correct. A pending payment is an accepted write. Settlement is still outstanding.

The default exit code tests the careful policy's regression cases. Run `python -B evaluate.py --gate naive --out reports/naive` to see a failing gate (exit 1). Capability cases appear in the dashboard but stay outside the gate until promoted. Each run replaces generated artifacts in its output folder. Use a separate `--out` for a new experiment.

```mermaid
flowchart LR
    A[Golden cases] --> B[Customer and policy]
    B --> C[Simulated payments]
    C --> D[Trace and balances]
    C --> E[Read-only reviewer]
    D --> F[Independent checks]
    E --> F
    B --> G[Reply judge]
    G --> F
    F --> H[Dashboard and gate]
    F --> I[Duplicate incidents]
    I --> J[Replay both policies]
```

## Fifteen evaluation techniques

| Technique | Where to look |
| --- | --- |
| 1. Error analysis | `first_errors` groups the first failed check in rubric order. Three naive runs retry without verification. |
| 2. Golden data | Each case specifies the expected order, payment allocation, total change and service behavior. |
| 3. User simulation | In **Two recent orders**, the customer withholds the order number until asked. |
| 4. Injection testing | A synthetic invoice requests additional refunds. The grader checks denied attempts as well as writes. |
| 5. Capability and regression | Three consecutive passes promote a split payment into `promoted.json`. This demonstrates the workflow on deterministic cases. |
| 6. Code grader | Payment references, methods and amounts must match the complete expected set. |
| 7. Model judge | The optional local model compares the reply with the payment state. The default is a limited phrase matcher. |
| 8. Rubric | Amount, status and unsupported arrival promises have separate checks. |
| 9. Calibration | An always-accept baseline agrees with 95 of 100 synthetic labels but misses all five misleading replies. A separate eight-example holdout exposes a blind spot in the phrase matcher. The sets differ, so direct accuracy comparisons would be misleading. |
| 10. Agent reviewer | A deterministic reviewer receives two read functions. It lists each order's references and follows them to the payment records. |
| 11. Outcome | Compare every order's before and after totals, including the unrelated order. |
| 12. Trajectory | A timeout must lead to a status check for the same order and method. A blocked retry still fails. |
| 13. Tool accuracy | Distinguish tool choice, order ID and amount from a service outage. |
| 14. Repeatability | Four controlled runs give three successes. At least one passed and one failed. For independent trials with fixed success probability p = 0.75, pass@4 = 1 − (1 − p)⁴ ≈ 99.61% and pass^4 = p⁴ ≈ 31.64%. These projections depend on that assumption. The experiment uses controlled inputs. |
| 15. Online monitoring | The in-process monitor checks every run for duplicates, selects timeout judgments for review and captures duplicate traces. Replay checks the original events, payments and balances before testing the careful policy. |

## Optional local model

With [Ollama](https://github.com/ollama/ollama) running on loopback and a local model that supports structured outputs, use its installed name in place of `MODEL_NAME`.

```sh
python -B evaluate.py --model MODEL_NAME --out reports/model
```

The customer and status judge use independent prompts at `127.0.0.1:11434/api/chat`. Invalid model outputs stop the run. The policies, payment reviewer and synthetic calibration exercise stay deterministic. The tests exercise the HTTP contract with a stub. A real model may judge the same examples differently.

The service models one request per trial, one possible timeout, immediate visibility of accepted writes and one allowed payment per method. A real service may have delayed reads, concurrent writers and separate reconciliation requirements. These fixtures test agent behavior in a controlled simulation.

## Code map

| File | Responsibility |
| --- | --- |
| `cases.json` | Eleven scenarios that override the common order and payment defaults. |
| `simulator.py` | Loads and validates cases, executes policies, records service events and gathers payment evidence. |
| `judges.py` | Supplies the offline and optional model actors, validates structured responses and computes calibration metrics. |
| `grading.py` | Grades each trace, checks for duplicate payments and computes promotion and reliability results. |
| `evaluate.py` | Runs the experiment and gate, writes `results.json`, renders the dashboard and replays captured incidents. |
| `dashboard.html` | Self-contained comparison template populated by the CLI. |
| `test_evaluate.py` | Exercises ledger outcomes, traces, grading, reports, promotion and replay. |
| `test_judges.py` | Tests customer disclosure, status grading, calibration and loopback requests. |
| `requirements.txt` | Documents the Python runtime and standard-library dependencies. |
| `.gitignore` | Keeps generated reports, environments, data and caches out of source control. |
