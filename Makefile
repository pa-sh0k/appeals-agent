.PHONY: run ui test chat trace attack evals compare labels

run:
	uv run uvicorn --factory app.api:create_app --host 0.0.0.0 --port 8000

ui:
	cd web && npm ci && npm run build

test:
	uv run pytest -q

chat:
	uv run python -m app.cli chat

trace:
	uv run python -m app.cli trace

attack:
	uv run python -m evals.attack

evals:
	uv run python -m evals.search_eval
	uv run python -m evals.run
	uv run python -m evals.report

compare:
	uv run python -m compare.run

labels:
	uv run python -m evals.labels
