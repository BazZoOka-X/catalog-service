"""DAG: забор справочников из Catalog Service и загрузка в PostgreSQL.

Логика:
  1. GET /api/catalogs/{code}/rows/ — полный снимок строк справочника (Bearer-токен).
  2. Upsert строк в dwh.catalog_rows через PostgresHook (по catalog + external_id).

Требуется в Airflow:
  - соединение `postgres_conn` (PostgresHook)
  - переменные:
      catalog_service_base_url       — например http://<ip>:80
      catalog_service_airflow_token  — равно AIRFLOW_API_TOKEN из .env приложения
      catalog_service_codes          — коды справочников через запятую
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import requests
from airflow import DAG
from airflow.models import Variable
from airflow.operators.python import PythonOperator
from airflow.providers.postgres.hooks.postgres import PostgresHook

logger = logging.getLogger(__name__)

# --- настройки (Airflow Variables) ---
BASE_URL = Variable.get("catalog_service_base_url", default_var="http://catalog-service")
TOKEN = Variable.get("catalog_service_airflow_token", default_var="")
CODES = [
    c.strip()
    for c in Variable.get(
        "catalog_service_codes", default_var="contractors,nomenclature",
    ).split(",")
    if c.strip()
]

PG_CONN_ID = "postgres_conn"
TARGET_TABLE = "dwh.catalog_rows"


def _fetch_snapshot(catalog_code: str) -> dict:
    url = f"{BASE_URL.rstrip('/')}/api/catalogs/{catalog_code}/rows/"
    resp = requests.get(
        url,
        headers={"Authorization": f"Bearer {TOKEN}"},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()


def _parse_dt(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_catalog(catalog_code: str) -> None:
    """Забирает снимок справочника и upsert'ит строки в PostgreSQL."""
    payload = _fetch_snapshot(catalog_code)
    rows = payload.get("rows", [])

    if not rows:
        logger.info("Справочник '%s': строк нет", catalog_code)
        return

    hook = PostgresHook(postgres_conn_id=PG_CONN_ID)
    conn = hook.get_conn()
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            for row in rows:
                cur.execute(
                    f"""
                    INSERT INTO {TARGET_TABLE}
                        (catalog, external_id, key_data, data, status, updated_at)
                    VALUES (%s, %s, %s::jsonb, %s::jsonb, %s, %s::timestamptz)
                    ON CONFLICT (catalog, external_id) DO UPDATE SET
                        key_data   = EXCLUDED.key_data,
                        data       = EXCLUDED.data,
                        status     = EXCLUDED.status,
                        updated_at = EXCLUDED.updated_at,
                        loaded_at  = now()
                    """,
                    (
                        payload["catalog"],
                        row["external_id"],
                        json.dumps(row.get("key_data") or {}, ensure_ascii=False),
                        json.dumps(row.get("data") or {}, ensure_ascii=False),
                        row.get("status"),
                        _parse_dt(row.get("updated_at")),
                    ),
                )
        conn.commit()
        logger.info("Справочник '%s': %d строк загружено", catalog_code, len(rows))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


default_args = {
    "owner": "data",
    "depends_on_past": False,
    "start_date": datetime(2024, 1, 1),
    "retries": 2,
    "retry_delay": timedelta(minutes=2),
}

with DAG(
    dag_id="catalog_service_to_postgres",
    default_args=default_args,
    description="Забор справочников из Catalog Service в PostgreSQL",
    schedule="@daily",
    catchup=False,
    max_active_runs=1,
    tags=["catalog-service", "dwh"],
) as dag:

    for code in CODES:
        PythonOperator(
            task_id=f"load_{code}",
            python_callable=load_catalog,
            op_kwargs={"catalog_code": code},
        )
