"""
config.py - ONE place that reads settings and creates connections.

Why a separate file?
    Every other script (loader, queries, agent) needs to connect to Neo4j
    and/or the LLM. Instead of repeating that code in every file, they all
    just do:   from config import get_neo4j_driver, get_llm_client

Where do the secrets come from?
    From the ".env" file in the project root. python-dotenv reads that file
    and puts each line (NAME=value) into environment variables, which we
    then read with os.getenv("NAME").
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# --- Paths -------------------------------------------------------------
# PROJECT_ROOT = the "knowledge-graph" folder (one level above /src)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"          # where generated CSV files go

# Load the .env file from the project root (does nothing if it's missing).
load_dotenv(PROJECT_ROOT / ".env", override=True)

# --- LLM settings ------------------------------------------------------
# The model name is read from .env so you can switch models without
# touching code. Falls back to gpt-oss-120b if not set.
LLM_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")


def get_neo4j_driver():
    """
    Create a Neo4j "driver" - think of it as a phone line to the database.
    You open it once, send many queries through it, and close it at the end.
    """
    from neo4j import GraphDatabase

    uri = os.getenv("NEO4J_URI")
    user = os.getenv("NEO4J_USERNAME")
    password = os.getenv("NEO4J_PASSWORD")

    if not uri or not password or "xxxxxxxx" in uri:
        raise RuntimeError(
            "Neo4j settings missing. Fill in NEO4J_URI and NEO4J_PASSWORD "
            "in .env from your Aura credentials file."
        )

    # Security note (Windows fix):
    # Aura's certificate is signed by "SSL.com TLS RSA Root CA 2022". Windows
    # may not have that root installed yet, so verification fails with
    # "self-signed certificate in certificate chain". Instead of turning
    # verification OFF (unsafe), we verify against certifi's up-to-date list
    # of trusted root certificates. The connection is still fully encrypted
    # and the server's identity is still checked.
    if uri.startswith("neo4j+s://"):
        import certifi
        from neo4j import TrustCustomCAs

        return GraphDatabase.driver(
            uri.replace("neo4j+s://", "neo4j://"),   # scheme without +s, so...
            auth=(user, password),
            encrypted=True,                           # ...we set encryption ourselves
            trusted_certificates=TrustCustomCAs(certifi.where()),
        )

    return GraphDatabase.driver(uri, auth=(user, password))


def get_llm_client():
    """
    Create a Groq client. It automatically reads GROQ_API_KEY from the
    environment (which load_dotenv filled in from .env).
    """
    from groq import Groq

    key = os.getenv("GROQ_API_KEY", "")
    if not key or key == "gsk_your-key-here":
        raise RuntimeError(
            "GROQ_API_KEY missing. Create one at https://console.groq.com/keys "
            "and put it in .env"
        )
    return Groq()
