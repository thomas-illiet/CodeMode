.PHONY: \
	audit \
	benchmark \
	check \
	docker-smoke \
	image \
	runtime-requirements \
	sbom \
	test \
	test-full \
	test-postgres \
	web-check \
	web-coverage \
	web-test \
	web-types

check:
	uv lock --check
	uv run --locked --all-groups ruff format --check .
	uv run --locked --all-groups ruff check .
	uv run --locked --all-groups ty check src benchmarks scripts
	uv run --locked python scripts/check_docstrings.py

test:
	uv run --locked --all-groups pytest --cov --cov-report=term-missing
	mkdir -p build
	uv run --locked --all-groups coverage json -o build/coverage.json
	uv run --locked python scripts/check_coverage.py build/coverage.json --line 80

test-full:
	uv run --locked --all-groups pytest --cov --cov-report=term-missing
	mkdir -p build
	uv run --locked --all-groups coverage json -o build/coverage.json
	uv run --locked python scripts/check_coverage.py build/coverage.json --line 90 --branch 90 --per-file-line 80

test-postgres:
	./scripts/test-postgres

benchmark:
	uv run --locked --all-groups python -m benchmarks

runtime-requirements:
	mkdir -p build
	uv export --quiet --locked --no-default-groups --no-emit-project --format requirements-txt -o build/runtime-requirements.txt

audit: runtime-requirements
	uv run --locked --group audit pip-audit --disable-pip --require-hashes -r build/runtime-requirements.txt

sbom: runtime-requirements
	uv venv --allow-existing build/sbom-venv
	uv pip sync --strict --require-hashes --python build/sbom-venv/bin/python build/runtime-requirements.txt
	uv run --locked --group audit cyclonedx-py environment build/sbom-venv/bin/python --pyproject pyproject.toml --output-reproducible --of JSON -o build/sbom.cdx.json

image:
	docker compose build

web-types:
	uv run --locked python -m code_mode_gateway.portal.openapi > frontend/openapi.json
	npm --prefix frontend run generate:api

web-check:
	npm --prefix frontend ci --no-audit --no-fund
	$(MAKE) web-types
	npm --prefix frontend run build
	$(MAKE) web-coverage

web-coverage:
	npm --prefix frontend run coverage

web-test:
	npm --prefix frontend run test

docker-smoke:
	./scripts/docker-smoke
