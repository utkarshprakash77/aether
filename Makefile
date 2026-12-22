PY=.venv/bin/python
setup:      ; python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
bootstrap:  ; cd backend && ../$(PY) -m scripts.bootstrap --transactions 400000
api:        ; cd backend && ../.venv/bin/uvicorn app.main:app --reload --port 8000
web:        ; cd frontend && npm install && npm run dev
test:       ; cd backend && ../$(PY) -m pytest -q
bench:      ; cd backend && ../$(PY) -m scripts.benchmark --transactions 1000000
