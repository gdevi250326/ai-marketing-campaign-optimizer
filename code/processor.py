import sys
from collections import defaultdict

sys.path.insert(0, "code")

from main import load_all_data
from engine import (
    parse_date,
    to_number,
    allocation_amount,
    get_active_ad_limit,
    is_quality_eligible,
    calculate_cost_per_outcome,
    calculate_net_contribution,
)


def latest_report(reports, cutoff):
    eligible = [
        r for r in reports
        if r.get("reported_on")
        and parse_date(r["reported_on"]) <= parse_date(cutoff)
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda r: r["reported_on"])


def build_case_evidence(request, databases, indexes):
    case_id = request["case_id"]
    cutoff = request["as_of"]
    event = request["success_event"]
    metric = request["secondary_metric"]

    scopes = [
        s for s in databases["case_scopes"]["case_scopes"]
        if s.get("case_id") == case_id
    ]

    results = []

    for scope in scopes:
        if str(scope.get("eligible")) != "1":
            continue

        deliveries = indexes["deliveries_by_scope"].get(
            scope["scope_id"], []
        )

        for delivery in deliveries:
            delivery_date = parse_date(delivery.get("delivery_date"))
            if not delivery_date or delivery_date > parse_date(cutoff):
                continue

            delivery_id = delivery["delivery_id"]

            outcome_rows = [
                r for r in indexes["outcomes_by_delivery"].get(delivery_id, [])
                if r.get("event") == event and r.get("stage") == "outcome"
            ]
            outcome = latest_report(outcome_rows, cutoff)

            outcome_count = None
            outcome_status = "unavailable"

            if outcome:
                settled = parse_date(outcome.get("settles_on"))
                count = to_number(outcome.get("count"))

                if settled and settled > parse_date(cutoff):
                    outcome_status = "pending"
                elif count is not None:
                    outcome_count = int(count)
                    outcome_status = "confirmed"
                else:
                    outcome_status = "pending"

            secondary_rows = [
                r for r in indexes["secondary_by_delivery"].get(delivery_id, [])
                if r.get("metric") == metric
            ]
            secondary = latest_report(secondary_rows, cutoff)

            secondary_value = None
            secondary_status = "unavailable"
            meets_limit = None

            if secondary:
                numerator = to_number(secondary.get("numerator"))
                denominator = to_number(secondary.get("denominator"))
                settled = parse_date(secondary.get("settles_on"))

                if settled and settled > parse_date(cutoff):
                    secondary_status = "pending"
                elif numerator is not None and denominator and denominator > 0:
                    secondary_value = numerator / denominator * 100
                    limit = float(request["secondary_limit_pct"])
                    operator = request["secondary_operator"]

                    if operator == "<=":
                        meets_limit = secondary_value <= limit
                    elif operator == ">=":
                        meets_limit = secondary_value >= limit

                    secondary_status = "confirmed"
                else:
                    secondary_status = "pending"

            results.append({
                "case_id": case_id,
                "scope_id": scope["scope_id"],
                "region": scope.get("region"),
                "delivery_id": delivery_id,
                "ad_id": delivery.get("ad_id"),
                "spend_usd": to_number(delivery.get("spend_usd")),
                "outcome_count": outcome_count,
                "outcome_status": outcome_status,
                "outcome_report_id": outcome.get("report_id") if outcome else None,
                "secondary_value_pct": (
                    round(secondary_value, 4)
                    if secondary_value is not None else None
                ),
                "secondary_status": secondary_status,
                "secondary_meets_limit": meets_limit,
                "secondary_report_id": secondary.get("report_id") if secondary else None,
            })

    return results



def calculate_placement_room(request, scope, ad_id, limits):
    """Return dollar room and any separate unit-capacity constraint."""

    cutoff = request["as_of"]
    budget = float(request["budget_usd"])

    scope_cap = scope.get("max_spend_usd")
    scope_room = float(scope_cap) if scope_cap not in (None, "") else budget

    active = get_active_ad_limit(
        limits, scope["scope_id"], ad_id, cutoff
    )

    ad_room = None
    unit_capacity = None

    if active:
        value = active.get("max_spend_usd")
        if value not in (None, ""):
            ad_room = float(value)

        value = active.get("remaining_capacity")
        if value not in (None, ""):
            unit_capacity = int(value)

    dollar_room = allocation_amount(
        budget,
        scope_room,
        ad_room
    )

    return {
        "dollar_room_usd": dollar_room,
        "unit_capacity": unit_capacity,
        "active_limit": active,
    }

def main():
    requests, databases, briefs = load_all_data()

    indexes = {
        "deliveries_by_scope": defaultdict(list),
        "outcomes_by_delivery": defaultdict(list),
        "secondary_by_delivery": defaultdict(list),
    }

    for row in databases["delivery_report"]["delivery_report"]:
        indexes["deliveries_by_scope"][row["scope_id"]].append(row)

    for row in databases["outcome_reports"]["outcome_reports"]:
        indexes["outcomes_by_delivery"][row["delivery_id"]].append(row)

    for row in databases["secondary_reports"]["secondary_reports"]:
        indexes["secondary_by_delivery"][row["delivery_id"]].append(row)

    total_rows = 0
    cases_with_evidence = 0

    for request in requests:
        evidence = build_case_evidence(request, databases, indexes)
        total_rows += len(evidence)

        if evidence:
            cases_with_evidence += 1

    print("PROCESSOR STAGE 1")
    print("Requests processed:", len(requests))
    print("Cases with eligible delivery evidence:", cases_with_evidence)
    print("Delivery evidence rows:", total_rows)

    for request in requests[:5]:
        evidence = build_case_evidence(request, databases, indexes)
        print("\n", request["case_id"], "|", request["objective"])
        for row in evidence:
            print(
                row["delivery_id"],
                row["ad_id"],
                "| outcomes:", row["outcome_count"],
                "| primary:", row["outcome_status"],
                "| secondary:", row["secondary_value_pct"],
                "| quality:", row["secondary_meets_limit"],
            )


if __name__ == "__main__":
    main()


def calculate_remaining_placement_room(
    request, scope, ad_id, limits,
    budget_remaining, scope_remaining
):
    """Calculate safe room after shared budget and scope spending."""

    budget_room = max(0.0, float(budget_remaining))

    scope_cap = scope.get("max_spend_usd")
    if scope_cap not in (None, ""):
        scope_room = min(
            max(0.0, float(scope_remaining)),
            max(0.0, float(scope_cap))
        )
    else:
        scope_room = max(0.0, float(scope_remaining))

    active = get_active_ad_limit(
        limits, scope["scope_id"], ad_id, request["as_of"]
    )

    ad_room = None
    if active and active.get("max_spend_usd") not in (None, ""):
        ad_room = max(0.0, float(active["max_spend_usd"]))

    room = min(budget_room, scope_room)

    if ad_room is not None:
        room = min(room, ad_room)

    return round(max(0.0, room), 2)


def check_placement_capacity(request, scope, ad_id, limits):
    """Check active unit capacity separately from dollar limits."""

    active = get_active_ad_limit(
        limits, scope["scope_id"], ad_id, request["as_of"]
    )

    if not active:
        return {
            "allowed": True,
            "remaining_capacity": None,
            "active_limit": None,
            "reason": "No active unit-capacity restriction.",
        }

    value = active.get("remaining_capacity")

    if value in (None, ""):
        return {
            "allowed": True,
            "remaining_capacity": None,
            "active_limit": active,
            "reason": "No unit-capacity value specified.",
        }

    capacity = int(value)

    return {
        "allowed": capacity > 0,
        "remaining_capacity": capacity,
        "active_limit": active,
        "reason": (
            "Unit capacity available."
            if capacity > 0
            else "No remaining unit capacity."
        ),
    }
