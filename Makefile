# language: Makefile, file: Makefile, target: Windows 11 / GNU make
# `make dev` needs GNU make; on Windows it ships with Git for Windows.
# Every target is also a plain command, documented in README.

PY      ?= python
API_PORT?= 8000
export API_PORT

.PHONY: help install dev start api ui worker test build clean

help:
	@echo "make install      install backend + frontend dependencies"
	@echo "make dev          API :8000 and UI :5173 together"
	@echo "make api          API only (uvicorn --reload)"
	@echo "make ui           UI only (vite)"
	@echo "make worker       task worker process"
	@echo "make test         pytest suite"
	@echo "make build        production frontend bundle"

install:
	$(PY) -m pip install -r requirements-dev.txt
	cd frontend && npm install

dev:
	$(PY) tools/dev.py

start:
	$(PY) start.py

api:
	$(PY) -m uvicorn backend.app.main:app --reload --reload-dir backend --host 127.0.0.1 --port $(API_PORT)

ui:
	cd frontend && npm run dev

worker:
	$(PY) -m backend.app.worker.runner

test:
	$(PY) -m pytest tests -q

build:
	cd frontend && npm run build

clean:
	$(PY) -c "from pathlib import Path; import shutil; p = Path('frontend/dist'); shutil.rmtree(p) if p.exists() else None"
