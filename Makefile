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

# Homework 2: service, attack, scenarios

.PHONY: run attack scenarios

run:
	uv run uvicorn --factory app.api:create_app --host 0.0.0.0 --port 8000

attack:
	uv run python -m scenarios.attack

scenarios:
	uv run python -m scenarios.run

# Operator interface: build, development server

.PHONY: ui ui-dev

ui:
	cd web && npm ci && npm run build

ui-dev:
	cd web && npm install && npm run dev
