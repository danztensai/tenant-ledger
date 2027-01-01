# Tenant Ledger
1. python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
2. uvicorn app.main:app --reload   # Swagger UI: http://localhost:8000/docs
3. pytest -q   # API, isolation, concurrency and an end-to-end story against a live server
4. docker build -t tenant-ledger . && docker run -p 8000:8000 tenant-ledger
5. Demo keys (header X-API-Key): alice-write, bob-read, sam-support (Northbridge); carol-write (Eastgate)
