#!/usr/bin/env python3
"""Entry point: initializes the DB and starts the server.
Run: python run.py   (then open http://localhost:8000)
"""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("server.main:app", host="0.0.0.0", port=8000, reload=False)
