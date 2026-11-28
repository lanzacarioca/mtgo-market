"""Small helpers shared by the Glue jobs: run Athena SQL and stage DataFrames as Parquet.

Writing to Iceberg goes through Athena: the job writes the new rows as Parquet to a staging
prefix, exposes them as a temporary external table and runs MERGE INTO the Iceberg table.
MERGE makes every load idempotent: running the same day twice updates instead of duplicating.
"""
import io
import time
import uuid

import boto3
import pyarrow as pa
import pyarrow.parquet as pq

athena = boto3.client("athena")
s3 = boto3.client("s3")


def run(sql, workgroup, database=None):
    """Runs one statement and waits for it. Raises with Athena's reason if it fails."""
    kw = {"QueryString": sql, "WorkGroup": workgroup}
    if database:
        kw["QueryExecutionContext"] = {"Database": database}
    qid = athena.start_query_execution(**kw)["QueryExecutionId"]
    while True:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(2)
    if st["State"] != "SUCCEEDED":
        raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason')}\n{sql[:500]}")
    return qid


def stage(df, bucket, name, schema, database, workgroup, rows_per_file=1_000_000):
    """Writes df as Parquet to s3://bucket/staging/<name>/<run>/ and creates the external table
    <database>.stg_<name>_<run> over it. Returns (table, prefix) so the caller can MERGE and clean up."""
    run_id = uuid.uuid4().hex[:8]
    prefix = f"staging/{name}/{run_id}/"
    table = pa.Table.from_pandas(df, schema=schema, preserve_index=False)
    for i in range(0, table.num_rows, rows_per_file):
        buf = io.BytesIO()
        pq.write_table(table.slice(i, rows_per_file), buf, compression="zstd")
        s3.put_object(Bucket=bucket, Key=f"{prefix}part-{i // rows_per_file:04d}.parquet", Body=buf.getvalue())
    cols = ", ".join(f"{f.name} {_athena_type(f.type)}" for f in schema)
    stg = f"stg_{name}_{run_id}"
    run(f"CREATE EXTERNAL TABLE {database}.{stg} ({cols}) STORED AS PARQUET "
        f"LOCATION 's3://{bucket}/{prefix}'", workgroup)
    return stg, prefix


def drop_stage(stg, bucket, prefix, database, workgroup):
    run(f"DROP TABLE IF EXISTS {database}.{stg}", workgroup)
    keys = [o["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
            for o in page.get("Contents", [])]
    for i in range(0, len(keys), 1000):
        s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]]})


def _athena_type(t):
    if pa.types.is_int32(t):
        return "int"
    if pa.types.is_int64(t):
        return "bigint"
    if pa.types.is_floating(t):
        return "double"
    if pa.types.is_date32(t):
        return "date"
    if pa.types.is_timestamp(t):
        return "timestamp"
    return "string"
