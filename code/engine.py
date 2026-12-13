
from datetime import date


def parse_date(value):
    if not value:
        return None
    return date.fromisoformat(str(value)[:10])


def to_number(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_before_cutoff(row, cutoff, field="reported_on"):
    report_date = parse_date(row.get(field))
    cutoff_date = parse_date(cutoff)
    return (
        report_date is not None
        and cutoff_date is not None
        and report_date <= cutoff_date
    )


def calculate_rate(numerator, denominator):
    numerator = to_number(numerator)
    denominator = to_number(denominator)

    if numerator is None or denominator is None or denominator <= 0:
        return None

    return numerator / denominator * 100


def check_limit(value, operator, limit):
    if value is None:
        return None

    if operator == "<=":
        return value <= limit

    if operator == ">=":
        return value >= limit

    return None


def latest_report(reports, cutoff):
    eligible = [
        r for r in reports
        if is_before_cutoff(r, cutoff)
    ]

    if not eligible:
        return None

    return max(
        eligible,
        key=lambda r: r["reported_on"]
    )


def evaluate_secondary(reports, metric, cutoff, operator, limit):
    matching = [
        r for r in reports
        if r.get("metric") == metric
    ]

    report = latest_report(matching, cutoff)

    if report is None:
        return {
            "value": None,
            "status": "unavailable",
            "meets_limit": None,
            "source_id": None,
        }

    value = calculate_rate(
        report.get("numerator"),
        report.get("denominator")
    )

    if value is None:
        status = "pending"
        meets = None
    else:
        status = "confirmed"
        meets = check_limit(value, operator, float(limit))

    settled = parse_date(report.get("settles_on"))
    cutoff_date = parse_date(cutoff)

    if (
        settled is not None
        and cutoff_date is not None
        and settled > cutoff_date
    ):
        status = "pending"
        meets = None

    return {
        "value": value,
        "status": status,
        "meets_limit": meets,
        "source_id": report.get("report_id"),
    }


def qualifying_outcomes(reports, event, cutoff):
    total = 0
    cutoff_date = parse_date(cutoff)

    for report in reports:
        if report.get("event") != event:
            continue

        if report.get("stage") != "outcome":
            continue

        if not is_before_cutoff(report, cutoff):
            continue

        settled = parse_date(report.get("settles_on"))

        if (
            settled is not None
            and cutoff_date is not None
            and settled > cutoff_date
        ):
            continue

        count = to_number(report.get("count"))

        if count is not None:
            total += count

    return int(total)


def rank_net_value(candidates, budget, incentive_cost=0):
    eligible = []

    for item in candidates:
        if item.get("quality_pass") is not True:
            continue

        spend = float(item["spend"])
        units = float(item["units"])
        contribution = float(item["contribution"])

        net_value = (
            units * contribution
            - spend
            - incentive_cost
        )

        eligible.append({
            "ad_id": item["ad_id"],
            "units": int(units),
            "spend": spend,
            "net_value": round(net_value, 2),
            "quality_pass": True,
        })

    return sorted(
        eligible,
        key=lambda x: x["net_value"],
        reverse=True
    )


def allocation_amount(
    budget_remaining,
    scope_remaining,
    ad_remaining=None
):
    limits = [
        max(0.0, float(budget_remaining)),
        max(0.0, float(scope_remaining)),
    ]

    if ad_remaining is not None:
        limits.append(max(0.0, float(ad_remaining)))

    return round(min(limits), 2)


def evaluate_reference_benchmark(
    reference_delivery,
    client_campaign_id,
    client_success_event,
    reference_campaign_id,
    reference_eligible,
    reference_outcomes,
    cutoff,
):
    same_campaign = (
        reference_campaign_id == client_campaign_id
    )

    qualifying = []

    for report in reference_outcomes:
        if report.get("event") != client_success_event:
            continue

        if report.get("stage") != "outcome":
            continue

        if not is_before_cutoff(report, cutoff):
            continue

        settled = parse_date(report.get("settles_on"))
        cutoff_date = parse_date(cutoff)

        if (
            settled is not None
            and cutoff_date is not None
            and settled > cutoff_date
        ):
            continue

        qualifying.append(report)

    total = sum(
        to_number(report.get("count")) or 0
        for report in qualifying
    )

    spend = to_number(
        reference_delivery.get("spend_usd")
    )

    usable = (
        same_campaign
        and reference_eligible is True
        and total > 0
        and spend is not None
        and spend > 0
    )

    return {
        "usable": usable,
        "qualifying_outcomes": int(total),
        "spend_usd": spend,
        "cost_per_outcome": (
            round(spend / total, 2)
            if usable else None
        ),
        "reason": (
            "Comparable eligible reference with confirmed outcomes."
            if usable
            else "Reference is not a usable performance benchmark."
        ),
    }
def get_case_deliveries(scopes, deliveries, case_id, cutoff):
    eligible_scopes = {
        s["scope_id"]: s
        for s in scopes
        if s.get("case_id") == case_id
        and str(s.get("eligible")) == "1"
    }

    result = []

    for delivery in deliveries:
        scope_id = delivery.get("scope_id")

        if scope_id not in eligible_scopes:
            continue

        delivery_date = parse_date(delivery.get("delivery_date"))
        cutoff_date = parse_date(cutoff)

        if delivery_date is None or cutoff_date is None:
            continue

        if delivery_date > cutoff_date:
            continue

        result.append({
            "delivery": delivery,
            "scope": eligible_scopes[scope_id]
        })

    return result
def get_active_ad_limit(limits, scope_id, ad_id, cutoff):
    matching = [
        row for row in limits
        if row.get("scope_id") == scope_id
        and row.get("ad_id") == ad_id
        and is_before_cutoff(row, cutoff, "reported_on")
        and is_before_cutoff(row, cutoff, "effective_on")
    ]

    if not matching:
        return None

    return max(
        matching,
        key=lambda row: (
            row["effective_on"],
            row["reported_on"]
        )
    )
def is_quality_eligible(secondary_result):
    if secondary_result.get("status") != "confirmed":
        return False

    return secondary_result.get("meets_limit") is True
def calculate_net_contribution(units, contribution_per_unit, spend, incentive_cost=0):
    units = to_number(units)
    contribution_per_unit = to_number(contribution_per_unit)
    spend = to_number(spend)
    incentive_cost = to_number(incentive_cost)

    if None in (units, contribution_per_unit, spend):
        return None

    if incentive_cost is None:
        incentive_cost = 0

    return round(
        units * contribution_per_unit - spend - incentive_cost,
        2
    )
def calculate_cost_per_outcome(spend, outcomes):
    spend = to_number(spend)
    outcomes = to_number(outcomes)

    if spend is None or outcomes is None or outcomes <= 0:
        return None

    return round(spend / outcomes, 2)
def validate_reference_benchmark(
    reference_delivery,
    reference_scope,
    reference_ad,
    request_campaign_id,
    reference_reports,
    success_event,
    cutoff,
):
    """Check whether a historical delivery is a valid performance benchmark."""

    if not reference_delivery:
        return {
            "usable": False,
            "reason": "Reference delivery not found.",
            "qualifying_outcomes": None,
            "cost_per_outcome": None,
        }

    if not reference_scope or str(reference_scope.get("eligible")) != "1":
        return {
            "usable": False,
            "reason": "Reference scope is ineligible.",
            "qualifying_outcomes": None,
            "cost_per_outcome": None,
        }

    if not reference_ad or reference_ad.get("campaign_id") != request_campaign_id:
        return {
            "usable": False,
            "reason": "Reference campaign does not match.",
            "qualifying_outcomes": None,
            "cost_per_outcome": None,
        }

    outcomes = qualifying_outcomes(
        reference_reports,
        success_event,
        cutoff,
    )

    spend = to_number(reference_delivery.get("spend_usd"))

    if outcomes <= 0 or spend is None or spend <= 0:
        return {
            "usable": False,
            "reason": "No confirmed qualifying outcomes or valid spend.",
            "qualifying_outcomes": outcomes,
            "cost_per_outcome": None,
        }

    return {
        "usable": True,
        "reason": "Eligible same-campaign reference with confirmed outcomes.",
        "qualifying_outcomes": outcomes,
        "cost_per_outcome": round(spend / outcomes, 2),
    }


def rank_candidates(candidates, objective):
    """Rank quality-approved candidates for the requested objective."""

    eligible = [
        item for item in candidates
        if item.get("quality_pass") is True
    ]

    if objective == "cost_per_outcome":
        return sorted(
            eligible,
            key=lambda x: (
                x.get("cost_per_outcome") is None,
                x.get("cost_per_outcome")
                if x.get("cost_per_outcome") is not None else float("inf")
            )
        )

    if objective == "net_value":
        return sorted(
            eligible,
            key=lambda x: x.get("net_value", float("-inf")),
            reverse=True
        )

    if objective == "max_confirmed_outcomes":
        return sorted(
            eligible,
            key=lambda x: x.get("units", 0),
            reverse=True
        )

    return []
