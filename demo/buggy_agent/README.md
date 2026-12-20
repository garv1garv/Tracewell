# Demo: Buggy Support Agent

A deterministic support agent with four tools (`search_orders`, `get_policy`, `issue_refund`, `send_email`) plus `verify_identity`.

## Planted Bugs
- **BUG-A**: `search_orders("118", bug_a=True)` returns a stale `"processing"` status instead of `"shipped"`.
- **BUG-B**: With `bug_b=True`, the agent calls `issue_refund` without calling `verify_identity` first.

## Running
```bash
tracewell demo
```
To use Ollama instead of the scripted fake model, set `TRACEWELL_DEMO_MODEL=<model>` and `OLLAMA_BASE_URL=http://localhost:11434/v1`.
