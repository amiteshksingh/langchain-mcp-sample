# src/app/rebuild_rag.py

from src.app.config import load_settings
from src.app.rag_engine import rebuild_vector_db_google

settings = load_settings()

rebuild_vector_db_google(settings)