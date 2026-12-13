import sys, csv, json, re
from collections import defaultdict
from datetime import date

sys.path.insert(0, "code")
from main import load_all_data
from engine import (
    parse_date, to_number, get_active_ad_limit,
    calculate_cost_per_outcome, calculate_net_contribution,
    rank_candidates
)

OUTPUT = "submission.csv"

def num(v):
    x = to_number(v)
    return x

def latest(rows, cutoff):
    eligible = []
    for r in rows:
        d = parse_date(r.get("reported_on"))
        if d and d <= parse_date(cutoff):
            eligible.append(r)
    return max(eligible, key=lambda r: r.get("reported_on", "")) if eligible else None

def jdump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

def build_indexes(db):
    idx = {
        "scopes": defaultdict(list),
        "deliveries": defaultdict(list),
        "outcomes": defaultdict(list),
        "secondary": defaultdict(list),
        "limits": db["ad_limits"]["ad_limits"],
        "ads": {x["ad_id"]: x for x in db["ads"]["ads"]},
        "ab_tests": db["ab_tests"]["ab_tests"],
    }
    for x in db["case_scopes"]["case_scopes"]:
        idx["scopes"][x["case_id"]].append(x)
    for x in db["delivery_report"]["delivery_report"]:
        idx["deliveries"][x["scope_id"]].append(x)
    for x in db["outcome_reports"]["outcome_reports"]:
        idx["outcomes"][x["delivery_id"]].append(x)
    for x in db["secondary_reports"]["secondary_reports"]:
        idx["secondary"][x["delivery_id"]].append(x)
    return idx

def evaluate_delivery(req, delivery, scope, idx):
    cutoff = req["as_of"]
    event = req["success_event"]
    metric = req["secondary_metric"]

    outcome_rows = [
        x for x in idx["outcomes"][delivery["delivery_id"]]
        if x.get("event") == event and x.get("stage") == "outcome"
    ]
    outcome = latest(outcome_rows, cutoff)
    units, pstatus = None, "unavailable"
    if outcome:
        settled = parse_date(outcome.get("settles_on"))
        count = num(outcome.get("count"))
        if settled and settled > parse_date(cutoff):
            pstatus = "pending"
        elif count is not None:
            units, pstatus = count, "confirmed"
        else:
            pstatus = "pending"

    secondary_rows = [
        x for x in idx["secondary"][delivery["delivery_id"]]
        if x.get("metric") == metric
    ]
    sec = latest(secondary_rows, cutoff)
    value, sstatus, meets = None, "unavailable", None
    numerator = denominator = None
    if sec:
        settled = parse_date(sec.get("settles_on"))
        numerator, denominator = num(sec.get("numerator")), num(sec.get("denominator"))
        if settled and settled > parse_date(cutoff):
            sstatus = "pending"
        elif numerator is not None and denominator is not None and denominator > 0:
            value = numerator / denominator * 100
            limit = num(req["secondary_limit_pct"])
            op = req["secondary_operator"]
            if op == "<=":
                meets = value <= limit
            elif op == ">=":
                meets = value >= limit
            sstatus = "confirmed"
        else:
            sstatus = "pending"

    spend = num(delivery.get("spend_usd")) or 0
    return {
        "delivery": delivery, "scope": scope, "ad_id": delivery["ad_id"],
        "spend": spend, "units": units, "primary_status": pstatus,
        "outcome_ref": outcome.get("report_id") if outcome else None,
        "secondary_value": value, "secondary_status": sstatus,
        "secondary_meets": meets,
        "secondary_ref": sec.get("report_id") if sec else None,
        "numerator": numerator, "denominator": denominator
    }

def build_case(req, idx):
    case_id = req["case_id"]
    cutoff = req["as_of"]
    budget = num(req["budget_usd"]) or 0
    evidence = []
    grouped = {}

    evidence.append({
        "source_id": case_id,
        "detail": "Request budget $%.2f; evidence cutoff %s; objective %s." %
                  (budget, cutoff, req["objective"])
    })

    for scope in idx["scopes"][case_id]:
        if str(scope.get("eligible")) != "1":
            continue
        sid = scope["scope_id"]
        for d in idx["deliveries"][sid]:
            dd = parse_date(d.get("delivery_date"))
            if not dd or dd > parse_date(cutoff):
                continue
            ev = evaluate_delivery(req, d, scope, idx)
            key = (ev["ad_id"], sid)
            grouped.setdefault(key, []).append(ev)

    metrics = []
    candidates = []

    for (ad_id, sid), items in grouped.items():
        scope = items[0]["scope"]
        spend = round(sum(x["spend"] for x in items), 2)
        confirmed = [x for x in items if x["primary_status"] == "confirmed"]
        pending_primary = any(x["primary_status"] == "pending" for x in items)
        units = sum(x["units"] or 0 for x in confirmed) if confirmed else None
        primary_status = "confirmed" if confirmed else ("pending" if pending_primary else "unavailable")

        sec_rows = [x for x in items if x["secondary_status"] == "confirmed"]
        numerator = sum(x["numerator"] or 0 for x in sec_rows)
        denominator = sum(x["denominator"] or 0 for x in sec_rows)
        if sec_rows and denominator > 0:
            sec_value = numerator / denominator * 100
            meets = (sec_value <= num(req["secondary_limit_pct"])
                     if req["secondary_operator"] == "<="
                     else sec_value >= num(req["secondary_limit_pct"]))
            sec_status = "confirmed"
        else:
            sec_value, meets = None, None
            sec_status = "pending" if any(x["secondary_status"] == "pending" for x in items) else "unavailable"

        cpo = calculate_cost_per_outcome(spend, units) if units is not None else None
        quality = (
            primary_status == "confirmed"
            and units is not None and units > 0
            and sec_status == "confirmed"
            and meets is True
        )

        question = req.get("question", "")
        contribution = None
        # Signed per-ad contribution terms explicitly stated in some requests.
        pattern = r"\$([\d,.]+)(?:\s+per qualifying unit)?\s+for\s+" + re.escape(ad_id)
        match = re.search(pattern, question, re.I)
        if match and units is not None:
            contribution = float(match.group(1).replace(",", ""))
        outcome_value = num(req.get("outcome_value_usd"))
        incentive = num(req.get("incentive_cost_usd")) or 0
        if contribution is not None:
            net = calculate_net_contribution(units, contribution, spend, 0)
        elif outcome_value is not None and units is not None:
            net = calculate_net_contribution(units, outcome_value, spend, incentive)
        else:
            net = None

        primary_name = "cost_per_outcome"
        primary_value = cpo
        primary_unit = "USD"
        if req["objective"] == "max_confirmed_outcomes":
            primary_name, primary_value, primary_unit = "confirmed_outcomes", units, "count"
        elif req["objective"] == "net_value":
            primary_name, primary_value, primary_unit = "net_value", net, "USD"

        metric = {
            "ad_variant_id": ad_id,
            "scope": {"scope_id": sid},
            "spend_usd": spend,
            "qualifying_outcomes": units,
            "primary": {
                "name": primary_name, "value": primary_value,
                "unit": primary_unit, "status": primary_status
            },
            "secondary": {
                "name": req["secondary_metric"], "value": round(sec_value, 2) if sec_value is not None else None,
                "unit": "percent", "status": sec_status,
                "operator": req["secondary_operator"],
                "limit": num(req["secondary_limit_pct"]),
                "meets_limit": meets
            }
        }
        metrics.append(metric)

        limit = get_active_ad_limit(idx["limits"], sid, ad_id, cutoff)
        ad_cap = num(limit.get("max_spend_usd")) if limit else None
        capacity = num(limit.get("remaining_capacity")) if limit else None
        scope_cap = num(scope.get("max_spend_usd"))
        room = budget
        if scope_cap is not None:
            room = min(room, max(0, scope_cap))
        if ad_cap is not None:
            room = min(room, max(0, ad_cap))
        if capacity is not None:
            if capacity <= 0 or cpo is None:
                room = 0
            else:
                # remaining_capacity is a unit limit, not a dollar limit
                room = min(room, round(capacity * cpo, 2))

        minimum_match = re.search(
            r"at least (\d+) confirmed outcomes",
            req.get("question", ""),
            re.I
        )
        if minimum_match and (units is None or units < int(minimum_match.group(1))):
            quality = False

        if req["objective"] == "cost_per_outcome" and cpo is None:
            quality = False
        elif req["objective"] == "net_value" and net is None:
            quality = False
        elif req["objective"] == "max_confirmed_outcomes" and (units is None or units <= 0):
            quality = False

        candidate = {
            "ad_id": ad_id, "scope": scope, "scope_id": sid,
            "spend": spend, "units": units or 0,
            "quality_pass": quality, "cost_per_outcome": cpo,
            "net_value": net if net is not None else float("-inf"),
            "room": room, "limit": limit
        }
        candidates.append(candidate)

        for x in items:
            if x["outcome_ref"]:
                evidence.append({
                    "source_id": x["outcome_ref"],
                    "detail": "%s qualifying outcome report for %s." % (sid, ad_id)
                })
            if x["secondary_ref"]:
                evidence.append({
                    "source_id": x["secondary_ref"],
                    "detail": "%s secondary quality evidence for %s." % (sid, ad_id)
                })

    ranked = rank_candidates(candidates, req["objective"])
    allocations = []
    remaining = budget
    scope_used = defaultdict(float)
    ad_used = defaultdict(float)

    for c in ranked:
        if remaining <= 0:
            break
        sid, aid = c["scope_id"], c["ad_id"]
        scope_cap = num(c["scope"].get("max_spend_usd"))
        scope_room = remaining
        if scope_cap is not None:
            scope_room = min(scope_room, max(0, scope_cap - scope_used[sid]))
        ad_cap = num(c["limit"].get("max_spend_usd")) if c["limit"] else None
        ad_room = remaining
        if ad_cap is not None:
            ad_room = max(0, ad_cap - ad_used[(sid, aid)])
        amount = min(remaining, scope_room, ad_room, c["room"])
        amount = round(max(0, amount), 2)
        if amount <= 0:
            continue
        allocations.append({
            "ad_variant_id": aid,
            "scope": {"scope_id": sid},
            "allocation_usd": amount
        })
        remaining = round(remaining - amount, 2)
        scope_used[sid] += amount
        ad_used[(sid, aid)] += amount

    if not metrics:
        rationale = "No eligible, cutoff-valid delivery evidence supports a quality-approved allocation."
    elif not allocations:
        rationale = "Hold the budget: no eligible placement has confirmed primary results and a passing confirmed secondary check."
    else:
        chosen = ", ".join(sorted(set(x["ad_variant_id"] for x in allocations)))
        rationale = "Fund %s in eligible scopes. Allocation is limited by the request budget, scope caps, ad caps, and confirmed secondary quality checks." % chosen

    # Keep evidence references unique and compact.
    unique = []
    seen = set()
    for e in evidence:
        k = (e["source_id"], e["detail"])
        if k not in seen:
            seen.add(k)
            unique.append(e)

    delivery_eval = {}
    for items in grouped.values():
        for item in items:
            delivery_eval[item["delivery"]["delivery_id"]] = item

    test_groups = defaultdict(list)
    for test in idx["ab_tests"]:
        td = parse_date(test.get("reported_on"))
        if td and td <= parse_date(cutoff):
            test_groups[test["comparison_id"]].append(test)

    comparisons = []
    creative_recommendations = []
    for comparison_id, tests in test_groups.items():
        arms = defaultdict(list)
        for test in tests:
            arms[test["arm_id"]].append(test)

        if len(arms) < 2:
            continue

        arm_results = []
        all_found = True
        for arm_id, arm_tests in arms.items():
            for test in arm_tests:
                ev = delivery_eval.get(test["delivery_id"])
                if ev is None:
                    all_found = False
                    break
                arm_results.append((arm_id, test, ev))
            if not all_found:
                break

        if not all_found or len(arm_results) < 2:
            continue

        varied_values = [
            x[1].get("changed_element", "").split("Arm B contains the change.")[-1].strip()
            for x in arm_results if x[1].get("changed_element")
        ]
        varied = sorted(set(
            ("Added " + v if v.startswith("an opening line") else v)
            for v in varied_values
        ))
        if len(varied) > 1 and all("opening line to the existing ad copy" in v for v in varied):
            varied = ["Added an opening line to the existing ad copy."]
        held = sorted(set(
            x[1].get("held_fixed", "").split(". The ")[0].strip()
            for x in arm_results if x[1].get("held_fixed")
        ))
        randomized = all(
            "random" in x[1].get("assignment_method", "").lower()
            for x in arm_results
        )
        settled = all(
            x[2]["primary_status"] == "confirmed"
            and x[2]["secondary_status"] == "confirmed"
            for x in arm_results
        )

        summaries = []
        for arm_id in sorted(arms):
            arm_evs = [x[2] for x in arm_results if x[0] == arm_id]
            outcomes = sum(x["units"] or 0 for x in arm_evs
                           if x["primary_status"] == "confirmed")
            spend = sum(x["spend"] for x in arm_evs)
            summaries.append("%s: %s confirmed outcomes, spend $%.2f" %
                             (arm_id, outcomes, spend))

        status = "analyzed" if randomized and settled else "incomplete"
        finding = "; ".join(summaries)
        if not randomized:
            finding += ". Randomized assignment not established."
        if not settled:
            finding += ". Some outcome or secondary evidence is not settled by cutoff."

        comparisons.append({
            "status": status,
            "comparison_id": comparison_id,
            "arms": sorted(arms),
            "varied": varied,
            "held_fixed": held,
            "finding": finding
        })

        # Recommend only a randomized, settled, single-edit test winner.
        if (randomized and settled and len(varied) == 1
                and "opening line to the existing ad copy" in varied[0].lower()
                and all(x[2]["secondary_meets"] is True for x in arm_results)):
            arm_stats = {}
            for arm_id in sorted(arms):
                evs = [x[2] for x in arm_results if x[0] == arm_id]
                outcomes = sum(x["units"] or 0 for x in evs
                               if x["primary_status"] == "confirmed")
                spend = sum(x["spend"] for x in evs)
                if spend > 0:
                    arm_stats[arm_id] = {
                        "outcomes": outcomes,
                        "spend": spend,
                        "score": outcomes / spend
                    }

            ranked = sorted(arm_stats.items(),
                            key=lambda x: x[1]["score"], reverse=True)

            if len(ranked) >= 2 and ranked[0][1]["score"] > ranked[1][1]["score"]:
                winner_arm = ranked[0][0]
                winner_rows = [x for x in arm_results if x[0] == winner_arm]
                winner_ads = [idx["ads"].get(x[2]["ad_id"])
                              for x in winner_rows if x[2].get("ad_id")]
                winner_ads = [a for a in winner_ads if a and a.get("ad_copy")]

                if winner_ads:
                    winner_ad = winner_ads[0]
                    opening = winner_ad["ad_copy"].splitlines()[0].strip()
                    element = "opening line" if "opening line" in varied[0].lower() else varied[0]

                    creative_recommendations.append({
                        "ad_variant_id": winner_ad["ad_id"],
                        "element": element,
                        "proposed_change": 'Use the tested edit: "%s"' % opening,
                        "reason": (
                            "%s delivered %s confirmed outcomes on $%.2f spend, "
                            "versus %s with %s outcomes on $%.2f. "
                            "Both arms passed the secondary quality check."
                        ) % (
                            winner_arm,
                            ranked[0][1]["outcomes"],
                            ranked[0][1]["spend"],
                            ranked[1][0],
                            ranked[1][1]["outcomes"],
                            ranked[1][1]["spend"]
                        ),
                        "source_id": comparison_id
                    })

    return {
        "case_id": case_id,
        "allocations_json": jdump(allocations),
        "unallocated_budget_usd": round(max(0, remaining), 2),
        "decision_metrics_json": jdump(metrics),
        "creative_recommendations_json": jdump(creative_recommendations),
        "comparisons_json": jdump(comparisons),
        "evidence_refs_json": jdump(unique[:100]),
        "rationale": rationale
    }

def main():
    requests, databases, briefs = load_all_data()
    idx = build_indexes(databases)
    fields = [
        "case_id", "allocations_json", "unallocated_budget_usd",
        "decision_metrics_json", "creative_recommendations_json",
        "comparisons_json", "evidence_refs_json", "rationale"
    ]
    rows = []
    for i, req in enumerate(requests, 1):
        rows.append(build_case(req, idx))
        if i % 50 == 0:
            print("Processed", i, "/", len(requests))
    with open(OUTPUT, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print("WROTE", OUTPUT, "ROWS", len(rows))

if __name__ == "__main__":
    main()


