"""
mongo_pipeline.py

Demonstrates MongoDB operations on synthetic surgical procedure data.
Uses MongoDB Atlas (free tier) or local MongoDB.

To use MongoDB Atlas:
  1. Create free cluster at cloud.mongodb.com
  2. Get connection string: mongodb+srv://user:pass@cluster.mongodb.net/
  3. Set MONGODB_URI environment variable or paste below

To use local MongoDB:
  MONGODB_URI = "mongodb://localhost:27017/"
"""

import json
import os
from collections import defaultdict
import pymongo
from pymongo import MongoClient

# ── Connection ────────────────────────────────────────────────────────────────
MONGODB_URI = os.environ.get("MONGODB_URI", "mongodb://localhost:27017/")
DB_NAME = "surgical_analytics"
COLLECTION_NAME = "procedures"


def get_collection():
    client = MongoClient(MONGODB_URI)
    db = client[DB_NAME]
    return db[COLLECTION_NAME], client


# ── Load data ─────────────────────────────────────────────────────────────────
def load_procedures(filepath="synthetic_procedures.json"):
    with open(filepath) as f:
        return json.load(f)


# ── Ingest ────────────────────────────────────────────────────────────────────
def ingest(procedures, collection):
    collection.drop()  # fresh start
    result = collection.insert_many(procedures)
    print(f"Inserted {len(result.inserted_ids)} documents.")

    # Create indexes for common query patterns
    collection.create_index("surgeon_id")
    collection.create_index("institution")
    collection.create_index("procedure_type")
    collection.create_index("date")
    collection.create_index([("metrics.efficiency_score", pymongo.DESCENDING)])
    print("Indexes created.")


# ── Queries ───────────────────────────────────────────────────────────────────
def q1_procedures_by_institution(collection):
    """How many procedures per institution, broken down by procedure type?"""
    pipeline = [
        {"$group": {
            "_id": {
                "institution": "$institution",
                "procedure_type": "$procedure_type"
            },
            "count": {"$sum": 1},
            "mean_efficiency": {"$avg": "$metrics.efficiency_score"}
        }},
        {"$sort": {"_id.institution": 1, "_id.procedure_type": 1}}
    ]
    results = list(collection.aggregate(pipeline))

    # Group by institution for display
    by_institution = defaultdict(list)
    for r in results:
        by_institution[r["_id"]["institution"]].append(
            (r["_id"]["procedure_type"], r["count"], r["mean_efficiency"])
        )

    print("\nQ1: Procedure counts by institution and type:")
    for institution in sorted(by_institution):
        total = sum(n for _, n, _ in by_institution[institution])
        print(f"  {institution} (n={total}):")
        for proc_type, n, eff in by_institution[institution]:
            print(f"    {proc_type}: {n} (mean efficiency={eff:.1f})")
    return by_institution


def q2_complication_rate_by_surgeon(collection):
    """Which surgeons have the highest complication rates?"""
    pipeline = [
        {"$group": {
            "_id": "$surgeon_id",
            "total_procedures": {"$sum": 1},
            "complications": {
                "$sum": {"$cond": [
                    {"$ne": ["$outcome.complication", None]}, 1, 0
                ]}
            },
            "mean_efficiency": {"$avg": "$metrics.efficiency_score"}
        }},
        {"$addFields": {
            "complication_rate": {
                "$divide": ["$complications", "$total_procedures"]
            }
        }},
        {"$sort": {"complication_rate": -1}},
        {"$limit": 5}
    ]
    results = list(collection.aggregate(pipeline))
    print("\nQ2: Top 5 surgeons by complication rate:")
    for r in results:
        print(f"  {r['_id']}: {r['complication_rate']:.1%} "
              f"({r['complications']}/{r['total_procedures']} procedures, "
              f"efficiency={r['mean_efficiency']:.1f})")
    return results


def q3_tool_frequency_by_phase(collection, procedure_type="EEA"):
    """What tools appear most often in each phase for a given procedure type?"""
    pipeline = [
        {"$match": {"procedure_type": procedure_type}},
        {"$unwind": "$phases"},
        {"$unwind": "$phases.sample_frames"},
        {"$unwind": "$phases.sample_frames.tools_present"},
        {"$group": {
            "_id": {
                "phase": "$phases.phase_name",
                "tool": "$phases.sample_frames.tools_present"
            },
            "count": {"$sum": 1}
        }},
        {"$sort": {"_id.phase": 1, "count": -1}},
    ]
    results = list(collection.aggregate(pipeline))

    # Group by phase
    by_phase = defaultdict(list)
    for r in results:
        by_phase[r["_id"]["phase"]].append((r["_id"]["tool"], r["count"]))

    print(f"\nQ3: Top tools by phase for {procedure_type}:")
    for phase in ["Opening", "Approach", "Resection", "Hemostasis", "Closure"]:
        tools = sorted(by_phase[phase], key=lambda x: -x[1])[:3]
        tool_str = ", ".join(f"{t}({n})" for t, n in tools)
        print(f"  {phase}: {tool_str}")
    return by_phase


def q4_efficiency_distribution(collection):
    """Summary statistics on efficiency scores by procedure type."""
    pipeline = [
        {"$group": {
            "_id": "$procedure_type",
            "mean_efficiency": {"$avg": "$metrics.efficiency_score"},
            "min_efficiency": {"$min": "$metrics.efficiency_score"},
            "max_efficiency": {"$max": "$metrics.efficiency_score"},
            "count": {"$sum": 1},
            "complication_count": {
                "$sum": {"$cond": [
                    {"$ne": ["$outcome.complication", None]}, 1, 0
                ]}
            }
        }},
        {"$sort": {"mean_efficiency": -1}}
    ]
    results = list(collection.aggregate(pipeline))
    print("\nQ4: Efficiency scores by procedure type:")
    for r in results:
        print(f"  {r['_id']}: mean={r['mean_efficiency']:.1f}, "
              f"range=[{r['min_efficiency']:.1f}, {r['max_efficiency']:.1f}], "
              f"n={r['count']}, complications={r['complication_count']}")
    return results


def q5_data_quality_check(collection):
    """
    Data quality investigation: identify procedures with anomalous
    duration or efficiency scores (analogous to the MIMIC data quality work).
    """
    # Flag procedures > 3 SD from mean duration within procedure type
    pipeline = [
        {"$group": {
            "_id": "$procedure_type",
            "mean_duration": {"$avg": "$duration_minutes"},
            "stddev_duration": {"$stdDevSamp": "$duration_minutes"}
        }}
    ]
    stats = {r["_id"]: r for r in collection.aggregate(pipeline)}

    flagged = []
    for proc_type, s in stats.items():
        threshold_high = s["mean_duration"] + 3 * s["stddev_duration"]
        threshold_low = s["mean_duration"] - 3 * s["stddev_duration"]
        anomalies = list(collection.find(
            {
                "procedure_type": proc_type,
                "$or": [
                    {"duration_minutes": {"$gt": threshold_high}},
                    {"duration_minutes": {"$lt": threshold_low}}
                ]
            },
            {"_id": 0, "surgeon_id": 1, "institution": 1,
             "duration_minutes": 1, "procedure_type": 1}
        ))
        flagged.extend(anomalies)

    print(f"\nQ5: Data quality — anomalous duration records (>3 SD): {len(flagged)}")
    for f in flagged[:5]:
        print(f"  {f['procedure_type']} at {f['institution']} "
              f"by {f['surgeon_id']}: {f['duration_minutes']} min")
    return flagged


# ── Main ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Loading synthetic procedures...")
    procedures = load_procedures()

    print("Connecting to MongoDB...")
    collection, client = get_collection()

    print("Ingesting data...")
    ingest(procedures, collection)

    # Run queries
    q1_procedures_by_institution(collection)
    q2_complication_rate_by_surgeon(collection)
    q3_tool_frequency_by_phase(collection, "EEA")
    q4_efficiency_distribution(collection)
    q5_data_quality_check(collection)

    client.close()
    print("\nDone.")
