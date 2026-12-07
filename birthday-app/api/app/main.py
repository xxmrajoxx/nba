from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import db

app = FastAPI()


@app.get("/health")
def health() -> JSONResponse:
    if db.database_is_up():
        return JSONResponse({"status": "ok", "database": "ok"})
    return JSONResponse({"status": "error", "database": "down"}, status_code=503)
