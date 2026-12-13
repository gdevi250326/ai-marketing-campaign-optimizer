
import csv
import sqlite3
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "dataset"

DATABASES = [
    "ab_tests",
    "ads",
    "ad_limits",
    "case_scopes",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "video_segment_metrics",
]


def load_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_database(name):
    path = DATA / f"{name}.sqlite"
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row

    tables = [
        row["name"]
        for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    ]

    result = {}

    for table in tables:
        result[table] = [
            dict(row)
            for row in con.execute(f'SELECT * FROM "{table}"')
        ]

    con.close()
    return result


def group_by(rows, field):
    grouped = defaultdict(list)

    for row in rows:
        grouped[row.get(field)].append(row)

    return dict(grouped)


def load_all_data():
    requests = load_csv(DATA / "marketing_requests.csv")

    databases = {
        name: load_database(name)
        for name in DATABASES
    }

    briefs = {}

    for path in (DATA / "campaign_briefs").glob("*.md"):
        briefs[path.stem] = path.read_text(encoding="utf-8")

    return requests, databases, briefs


def build_indexes(databases):
    ads = databases["ads"]["ads"]
    scopes = databases["case_scopes"]["case_scopes"]
    deliveries = databases["delivery_report"]["delivery_report"]
    outcomes = databases["outcome_reports"]["outcome_reports"]
    secondary = databases["secondary_reports"]["secondary_reports"]
    limits = databases["ad_limits"]["ad_limits"]
    tests = databases["ab_tests"]["ab_tests"]
    videos = databases["video_segment_metrics"]["video_segment_metrics"]

    return {
        "ads_by_id": {r["ad_id"]: r for r in ads},
        "scopes_by_case": group_by(scopes, "case_id"),
        "deliveries_by_scope": group_by(deliveries, "scope_id"),
        "outcomes_by_delivery": group_by(outcomes, "delivery_id"),
        "secondary_by_delivery": group_by(secondary, "delivery_id"),
        "limits_by_scope": group_by(limits, "scope_id"),
        "tests_by_delivery": group_by(tests, "delivery_id"),
        "videos_by_delivery": group_by(videos, "delivery_id"),
    }


def main():
    requests, databases, briefs = load_all_data()
    indexes = build_indexes(databases)

    print("DATA INDEX TEST")
    print("Requests:", len(requests))
    print("Campaign briefs:", len(briefs))
    print("Ads indexed:", len(indexes["ads_by_id"]))
    print("Cases with scopes:", len(indexes["scopes_by_case"]))
    print("Scopes with deliveries:", len(indexes["deliveries_by_scope"]))
    print("Deliveries with outcome reports:", len(indexes["outcomes_by_delivery"]))
    print("Deliveries with secondary reports:", len(indexes["secondary_by_delivery"]))
    print("Scopes with ad limits:", len(indexes["limits_by_scope"]))
    print("Data indexing completed.")


if __name__ == "__main__":
    main()
