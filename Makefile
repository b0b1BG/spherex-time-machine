PY      ?= .venv/bin/python
PIP     ?= .venv/bin/pip
GO      ?= go
ADDR    ?= 127.0.0.1:8090

.PHONY: help setup notebook pipeline demo-data server web test lint fmt docker clean-cache

help:
	@echo "make setup       - create .venv and install Python deps; download Go deps"
	@echo "make demo-data   - precompute the featured fields in fields.json (needs internet)"
	@echo "make server      - build + run the Go server on $(ADDR) (also serves web/)"
	@echo "make web         - alias for server (the frontend has no build step)"
	@echo "make pipeline RA=.. DEC=.. SIZE=..  - build one field"
	@echo "make test        - pytest + go test"
	@echo "make lint        - ruff + go vet + gofmt check + JS syntax check"
	@echo "make notebook    - start JupyterLab on notebooks/"

setup:
	python3 -m venv .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r pipeline/requirements.txt
	cd server && $(GO) mod download

notebook:
	$(PIP) install -q jupyterlab
	$(PY) -m jupyter lab notebooks/

RA   ?= 56.75
DEC  ?= 24.12
SIZE ?= 10
pipeline:
	$(PY) -m pipeline build-field --ra $(RA) --dec $(DEC) --size $(SIZE)

demo-data:
	$(PY) -m pipeline demo

server:
	cd server && $(GO) build -o stm-server . && STM_ROOT=.. ./stm-server -addr $(ADDR)

web: server

test:
	$(PY) -m pytest -q pipeline/tests
	cd server && $(GO) test ./...

lint:
	$(PY) -m ruff check pipeline tools
	cd server && $(GO) vet ./... && test -z "$$(gofmt -l .)"
	@for f in web/js/*.js; do node --input-type=module --check < $$f || exit 1; done; echo "js ok"

fmt:
	$(PY) -m ruff format pipeline tools
	cd server && gofmt -w .

docker:
	docker build -f deploy/Dockerfile -t spherex-time-machine .

clean-cache:
	rm -rf data/cache/cutouts data/cache/aligned
