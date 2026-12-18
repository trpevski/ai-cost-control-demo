.PHONY: setup up down seed demo lint typecheck test-unit test-integration test-stress verify
test_runner = docker compose --profile test run --rm --build test
setup:
	@umask 077; test -f .env || cp .env.example .env; \
	for key in ADMIN_TOKEN TENANT_TOKEN HMAC_SECRET DB_PASSWORD TEST_PASSWORD; do \
	    if grep -q "^$$key=$$" .env; then \
	        value=$$(openssl rand -hex 32) || exit 1; \
	        sed "s/^$$key=$$/$$key=$$value/" .env > .env.tmp && mv .env.tmp .env || exit 1; \
	    fi; \
	done; chmod 600 .env
up: setup
	docker compose up -d --build
down:
	docker compose --profile test down
seed:
	docker compose run --rm api python -m app.cli seed-demo
demo:
	docker compose run --rm api python -m examples.naive_vs_atomic
lint:
	$(test_runner) sh -ec 'ruff format --check . && ruff check .'
typecheck:
	$(test_runner) mypy app examples
test-unit:
	$(test_runner) python -m pytest -q tests/unit
test-integration:
	$(test_runner) sh -ec 'python -m alembic upgrade head && python -m pytest -q tests/integration -m "not stress"'
test-stress:
	$(test_runner) sh -ec 'python -m alembic upgrade head && python -m pytest -q -m stress'
verify: setup
	$(test_runner) sh -ec 'ruff format --check . && ruff check . && mypy app examples && python -m alembic upgrade head && python -m pytest -q && export HMAC_SECRET=$$(python -c "import secrets;print(secrets.token_hex(32))") && python -m examples.naive_vs_atomic'
