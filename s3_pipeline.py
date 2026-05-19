"""
s3_pipeline.py

Demonstrates an S3-based data pipeline for surgical analytics.
Uploads procedure data, runs analysis, writes results back to S3.

Setup:
  1. Create an S3 bucket (e.g. "surgical-analytics-demo")
  2. Set AWS credentials: aws configure  (or set environment variables)
     AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION
  3. Set BUCKET_NAME below or via environment variable

This pattern mirrors how SDSC likely moves data between:
  - Raw procedure data (video frames, annotations) stored in S3
  - Analysis results written back to S3 for downstream use
"""

import json
import os
import io
import csv
import statistics
from datetime import datetime
import boto3
from botocore.exceptions import ClientError

BUCKET_NAME = os.environ.get("S3_BUCKET", "surgical-analytics-demo")
s3 = boto3.client("s3")


# ── Bucket setup ──────────────────────────────────────────────────────────────
def create_bucket_if_not_exists(bucket_name):
    try:
        s3.head_bucket(Bucket=bucket_name)
        print(f"Bucket '{bucket_name}' already exists.")
    except ClientError as e:
        if e.response["Error"]["Code"] == "404":
            region = boto3.session.Session().region_name or "us-east-1"
            if region == "us-east-1":
                s3.create_bucket(Bucket=bucket_name)
            else:
                s3.create_bucket(
                    Bucket=bucket_name,
                    CreateBucketConfiguration={"LocationConstraint": region}
                )
            print(f"Created bucket '{bucket_name}'.")
        else:
            raise


# ── Upload ────────────────────────────────────────────────────────────────────
def upload_json(data, key):
    body = json.dumps(data, indent=2).encode("utf-8")
    s3.put_object(Bucket=BUCKET_NAME, Key=key, Body=body,
                  ContentType="application/json")
    print(f"Uploaded {key} ({len(body):,} bytes)")


def upload_csv_from_records(records, key, fieldnames):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(records)
    body = buf.getvalue().encode("utf-8")
    s3.put_object(Bucket=BUCKET_NAME, Key=key, Body=body,
                  ContentType="text/csv")
    print(f"Uploaded {key} ({len(records)} rows)")


# ── Download ──────────────────────────────────────────────────────────────────
def download_json(key):
    obj = s3.get_object(Bucket=BUCKET_NAME, Key=key)
    return json.loads(obj["Body"].read().decode("utf-8"))


def download_csv(key):
    obj = s3.get_object(Bucket=BUCKET_NAME, Key=key)
    reader = csv.DictReader(io.StringIO(obj["Body"].read().decode("utf-8")))
    return list(reader)


# ── Analysis ──────────────────────────────────────────────────────────────────
def compute_surgeon_summary(procedures):
    """
    Compute per-surgeon summary statistics.
    Mirrors the kind of caregiver-level analysis done in the MIMIC project.
    """
    from collections import defaultdict
    surgeon_data = defaultdict(lambda: {
        "procedures": [], "efficiency_scores": [],
        "complications": 0, "institutions": set()
    })

    for p in procedures:
        sid = p["surgeon_id"]
        surgeon_data[sid]["procedures"].append(p)
        surgeon_data[sid]["efficiency_scores"].append(
            p["metrics"]["efficiency_score"]
        )
        if p["outcome"]["complication"] is not None:
            surgeon_data[sid]["complications"] += 1
        surgeon_data[sid]["institutions"].add(p["institution"])

    summary = []
    for sid, d in surgeon_data.items():
        n = len(d["procedures"])
        scores = d["efficiency_scores"]
        summary.append({
            "surgeon_id": sid,
            "procedure_count": n,
            "mean_efficiency": round(statistics.mean(scores), 2),
            "sd_efficiency": round(statistics.stdev(scores) if n > 1 else 0, 2),
            "complication_rate": round(d["complications"] / n, 4),
            "institution_count": len(d["institutions"]),
        })

    return sorted(summary, key=lambda x: -x["procedure_count"])


def compute_phase_tool_matrix(procedures, procedure_type="EEA"):
    """
    Build a phase x tool frequency matrix for a given procedure type.
    Useful for understanding instrument usage patterns — directly relevant
    to SDSC tool detection and phase recognition work.
    """
    from collections import defaultdict
    matrix = defaultdict(lambda: defaultdict(int))
    total_frames = defaultdict(int)

    for p in procedures:
        if p["procedure_type"] != procedure_type:
            continue
        for phase in p["phases"]:
            phase_name = phase["phase_name"]
            for frame in phase["sample_frames"]:
                total_frames[phase_name] += 1
                for tool in frame["tools_present"]:
                    matrix[phase_name][tool] += 1

    # Normalize to frequency
    result = {}
    for phase, tools in matrix.items():
        n = total_frames[phase]
        result[phase] = {tool: round(count / n, 4)
                         for tool, count in sorted(
                             tools.items(), key=lambda x: -x[1]
                         )}
    return result


# ── Main pipeline ─────────────────────────────────────────────────────────────
def run_pipeline():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"\nSurgical Analytics S3 Pipeline — {timestamp}")
    print("=" * 60)

    # 1. Setup
    create_bucket_if_not_exists(BUCKET_NAME)

    # 2. Load local data and upload to S3 as raw input
    print("\nStep 1: Uploading raw procedure data to S3...")
    with open("synthetic_procedures.json") as f:
        procedures = json.load(f)

    upload_json(procedures, f"raw/procedures_{timestamp}.json")

    # 3. Compute surgeon-level summary and upload
    print("\nStep 2: Computing surgeon summary statistics...")
    surgeon_summary = compute_surgeon_summary(procedures)
    upload_json(surgeon_summary, f"results/{timestamp}/surgeon_summary.json")

    # Also upload as CSV for downstream use (e.g., Tableau, R)
    fieldnames = ["surgeon_id", "procedure_count", "mean_efficiency",
                  "sd_efficiency", "complication_rate", "institution_count"]
    upload_csv_from_records(surgeon_summary,
                            f"results/{timestamp}/surgeon_summary.csv",
                            fieldnames)

    # 4. Compute phase-tool matrix
    print("\nStep 3: Computing phase-tool frequency matrix...")
    tool_matrix = compute_phase_tool_matrix(procedures, "EEA")
    upload_json(tool_matrix, f"results/{timestamp}/phase_tool_matrix.json")

    # 5. Read results back from S3 to verify round-trip
    print("\nStep 4: Verifying round-trip — reading results from S3...")
    surgeon_data = download_json(f"results/{timestamp}/surgeon_summary.json")
    print(f"  Retrieved {len(surgeon_data)} surgeon records from S3.")
    print(f"  Top surgeon: {surgeon_data[0]['surgeon_id']} "
          f"({surgeon_data[0]['procedure_count']} procedures, "
          f"efficiency={surgeon_data[0]['mean_efficiency']})")

    # 6. List what we've written
    print("\nStep 5: S3 objects written this run:")
    response = s3.list_objects_v2(Bucket=BUCKET_NAME,
                                   Prefix=f"results/{timestamp}/")
    for obj in response.get("Contents", []):
        print(f"  s3://{BUCKET_NAME}/{obj['Key']} "
              f"({obj['Size']:,} bytes)")

    print("\nPipeline complete.")
    return surgeon_summary, tool_matrix


if __name__ == "__main__":
    run_pipeline()
