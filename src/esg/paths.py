"""Project paths. Every stage resolves files through this module."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DATA = ROOT / "data"
RAW = DATA / "raw"
INTERIM = DATA / "interim"
PROCESSED = DATA / "processed"
KPI = PROCESSED / "kpi"
DB = DATA / "db" / "esg.db"
MANIFEST = DATA / "manifest.csv"
REGISTRY = INTERIM / "registry.csv"

PARAMS = ROOT / "params.yaml"
COMPANIES = ROOT / "configs" / "companies.yaml"
PIPELINE = ROOT / "configs" / "pipeline.yaml"
KPI_SCHEMA = ROOT / "configs" / "kpi_schema.yaml"

EVAL = ROOT / "eval"
