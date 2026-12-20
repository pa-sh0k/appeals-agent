.PHONY: test chat demo demo-error trace

DEMO_DB = var/demo.db

test:
	uv run pytest -q

chat:
	uv run python -m app.cli chat

demo:
	rm -f $(DEMO_DB)
	DB_PATH=$(DEMO_DB) uv run python -m app.cli demo --appeal A-001 --yes

demo-error:
	rm -f $(DEMO_DB)
	DB_PATH=$(DEMO_DB) uv run python -m app.cli demo --appeal A-001 --yes --fault kb_search:timeout:3

trace:
	uv run python -m app.cli trace

# Project: quality evaluation, comparison of modes and cost.

.PHONY: evals evals-report search-eval compare labels labels-agreement cost

evals:
	uv run python -m evals.run
	uv run python -m evals.report

evals-report:
	uv run python -m evals.report

search-eval:
	uv run python -m evals.search_eval

compare:
	uv run python -m compare.run

labels:
	uv run python -m evals.labels

labels-agreement:
	uv run python -m evals.agreement

cost:
	uv run python -m app.views $(SESSION)
