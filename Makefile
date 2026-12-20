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
