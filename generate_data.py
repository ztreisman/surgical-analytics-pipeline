"""
generate_data.py

Generates synthetic surgical procedure records for the MongoDB pipeline demo.
Parameterized to resemble neurosurgical EEA procedure data similar to SDSC-EEA.
"""

import random
import datetime
import json

random.seed(42)

INSTITUTIONS = ["UCSF", "Mayo Clinic", "Johns Hopkins", "Cleveland Clinic", "MGH"]
SURGEONS = [f"Surgeon_{i:03d}" for i in range(1, 21)]  # 20 surgeons
PROCEDURE_TYPES = ["EEA", "Craniotomy", "Spinal Fusion", "DBS Implant"]
TOOLS = [
    "Suction", "Drill", "Rhoton Dissector", "Bipolar Forceps",
    "Cotton Patty", "Grasper", "Curette", "Irrigation",
    "Monopolar Electrocautery", "Tissue Shaver"
]
PHASES = ["Opening", "Approach", "Resection", "Hemostasis", "Closure"]
COMPLICATIONS = [None, "CSF Leak", "Bleeding", "Infection"]

# Assign surgeons to institutions (4 surgeons per institution)
SURGEON_ASSIGNMENTS = {
    surgeon: INSTITUTIONS[i // 4]
    for i, surgeon in enumerate(SURGEONS)
}


def random_date(start_year=2022, end_year=2025):
    start = datetime.date(start_year, 1, 1)
    end = datetime.date(end_year, 12, 31)
    delta = end - start
    return (start + datetime.timedelta(days=random.randint(0, delta.days))).isoformat()


def generate_frame_annotations(n_frames, phase, phase_duration_sec):
    """Generate tool annotations for a sample of frames in a phase."""
    frames = []
    phase_tools = {
        "Opening":    ["Suction", "Monopolar Electrocautery"],
        "Approach":   ["Suction", "Drill", "Rhoton Dissector"],
        "Resection":  ["Suction", "Grasper", "Curette", "Bipolar Forceps"],
        "Hemostasis": ["Suction", "Bipolar Forceps", "Cotton Patty"],
        "Closure":    ["Suction", "Irrigation"],
    }
    primary_tools = phase_tools.get(phase, ["Suction"])

    # Sample random timestamps within the phase, then sort
    timestamps = sorted(random.uniform(0, phase_duration_sec) 
                       for _ in range(n_frames))

    for i, ts in enumerate(timestamps):
        n_tools = random.choices([1, 2, 3], weights=[0.4, 0.4, 0.2])[0]
        pool = primary_tools + random.sample(
            [t for t in TOOLS if t not in primary_tools],
            k=min(3, len(TOOLS) - len(primary_tools))
        )
        frame_tools = random.sample(pool, k=min(n_tools, len(pool)))
        frames.append({
            "frame_index": i,
            "timestamp_sec": round(ts, 3),
            "tools_present": frame_tools,
            "phase": phase,
        })
    return frames


def generate_procedure():
    """Generate one synthetic surgical procedure document."""
    surgeon = random.choice(SURGEONS)
    institution = SURGEON_ASSIGNMENTS[surgeon]  # Use surgeon's assigned institution
    procedure_type = random.choice(PROCEDURE_TYPES)
    date = random_date()

    # Duration varies by procedure type
    duration_minutes = int(random.gauss(
        {"EEA": 210, "Craniotomy": 180, "Spinal Fusion": 240, "DBS Implant": 150}[procedure_type],
        30
    ))
    duration_minutes = max(60, duration_minutes)

    # Generate phases with frame counts proportional to duration
    phases = []
    phase_durations = {
        "Opening": 0.1, "Approach": 0.2,
        "Resection": 0.4, "Hemostasis": 0.15, "Closure": 0.15
    }
    total_frames = duration_minutes * 60 * 30  # seconds per minute * frames per second

    for phase, fraction in phase_durations.items():
        n_frames = int(total_frames * fraction)
        phase_duration_sec = duration_minutes * 60 * fraction
        phases.append({
            "phase_name": phase,
            "duration_minutes": round(duration_minutes * fraction, 1),
            "frame_count": n_frames,
            "sample_frames": generate_frame_annotations(
                min(n_frames, 50), phase, phase_duration_sec
            )
        })

    # Outcome
    complication = random.choices(
        COMPLICATIONS,
        weights=[12, 1, 1, 1]
    )[0] # 80% no complication
    resection_extent = random.choices(
        ["gross_total", "near_total", "subtotal"],
        weights=[0.6, 0.25, 0.15]
    )[0] if procedure_type == "EEA" else None

    # Composite efficiency score (simulated)
    base_score = random.gauss(72, 15)
    efficiency_score = round(max(0, min(100, base_score)), 1)

    return {
        "surgeon_id": surgeon,
        "institution": institution,
        "procedure_type": procedure_type,
        "date": date,
        "duration_minutes": duration_minutes,
        "phases": phases,
        "outcome": {
            "complication": complication,
            "resection_extent": resection_extent,
            "icu_days": random.randint(1, 14) if complication else random.randint(0, 5),
        },
        "metrics": {
            "efficiency_score": efficiency_score,
            "phase_transition_count": len(phases) - 1,
            "tool_variety": len(set(
                t for p in phases for f in p["sample_frames"] for t in f["tools_present"]
            )),
        }
    }


def generate_dataset(n=200):
    return [generate_procedure() for _ in range(n)]


if __name__ == "__main__":
    procedures = generate_dataset(200)
    with open("synthetic_procedures.json", "w") as f:
        json.dump(procedures, f, indent=2)
    print(f"Generated {len(procedures)} synthetic procedure records.")
    print(f"Sample keys: {list(procedures[0].keys())}")
