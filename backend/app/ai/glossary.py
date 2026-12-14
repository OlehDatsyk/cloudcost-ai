"""Built-in glossary of cloud billing terms (used without an AI provider)."""

from __future__ import annotations

from typing import Any

GLOSSARY: dict[str, dict[str, Any]] = {
    "unblended cost": {
        "explanation": "The cost of each usage line at the rate actually charged for that account, without averaging "
        "rates across an AWS Organization. It is the default AWS cost metric and what CloudCost imports from CUR files.",
        "related_terms": ["blended cost", "amortized cost", "net unblended cost"],
        "providers": ["aws"],
    },
    "blended cost": {
        "explanation": "An AWS metric that averages the rates of Reserved Instances and on-demand usage across all "
        "accounts in an organization. Useful for consolidated reporting, not for the cost of one account.",
        "related_terms": ["unblended cost", "amortized cost"],
        "providers": ["aws"],
    },
    "amortized cost": {
        "explanation": "Upfront and recurring commitment fees (reservations, savings plans) spread over the period "
        "they cover, so each day shows its share instead of one large purchase.",
        "related_terms": ["reserved instance", "savings plan", "unblended cost"],
        "providers": ["aws", "azure", "gcp"],
    },
    "reserved instance": {
        "explanation": "A 1- or 3-year commitment to a specific instance type or capacity in exchange for a lower "
        "hourly rate. Unused reservation hours are still billed.",
        "related_terms": ["savings plan", "committed use discount", "amortized cost"],
        "providers": ["aws", "azure"],
    },
    "savings plan": {
        "explanation": "A commitment to spend a fixed amount per hour on compute for 1 or 3 years, in exchange for "
        "discounted rates on matching usage. The commitment is billed even when usage is lower.",
        "related_terms": ["reserved instance", "committed use discount"],
        "providers": ["aws", "azure"],
    },
    "committed use discount": {
        "explanation": "Google Cloud's discount for committing to a level of resource usage or spend for 1 or 3 "
        "years. It appears as credits against the matching usage in the billing export.",
        "related_terms": ["sustained use discount", "savings plan"],
        "providers": ["gcp"],
    },
    "sustained use discount": {
        "explanation": "An automatic Google Cloud discount on some Compute Engine resources that run for a large "
        "part of a month. It appears as a credit in the billing export.",
        "related_terms": ["committed use discount", "credit"],
        "providers": ["gcp"],
    },
    "credit": {
        "explanation": "An amount that reduces the bill: promotional credits, discounts, refunds or commitment "
        "benefits. CloudCost keeps credits separate from cost and shows net cost = cost + credits + tax.",
        "related_terms": ["refund", "net cost"],
        "providers": ["aws", "azure", "gcp"],
    },
    "net cost": {
        "explanation": "In CloudCost: the billed cost plus credits and discounts (usually negative) plus tax where "
        "the provider includes it. It approximates what the invoice amounts to for the imported lines.",
        "related_terms": ["credit", "unblended cost"],
        "providers": ["aws", "azure", "gcp"],
    },
    "egress": {
        "explanation": "Data leaving a cloud provider's network or region (to the internet or another region). "
        "It is usually charged per GB, while data coming in (ingress) is mostly free.",
        "related_terms": ["data transfer", "nat gateway"],
        "providers": ["aws", "azure", "gcp"],
    },
    "data transfer": {
        "explanation": "Charges for moving data between regions, zones, services or out to the internet. Often a "
        "hidden cost driver in distributed architectures.",
        "related_terms": ["egress"],
        "providers": ["aws", "azure", "gcp"],
    },
    "focus": {
        "explanation": "The FinOps Open Cost and Usage Specification: a common column format for billing data "
        "(BilledCost, ChargePeriodStart, ServiceName...). AWS, Azure and Google Cloud can all export in FOCUS.",
        "related_terms": ["cost and usage report", "billing export"],
        "providers": ["aws", "azure", "gcp"],
    },
    "cost and usage report": {
        "explanation": "AWS's most detailed billing data: one line per resource, usage type and hour or day, "
        "delivered as CSV or Parquet files to an S3 bucket (CUR and CUR 2.0 via Data Exports).",
        "related_terms": ["unblended cost", "focus"],
        "providers": ["aws"],
    },
    "billing export": {
        "explanation": "Google Cloud's export of detailed billing data to a BigQuery dataset, updated several times "
        "a day. It is Google's recommended source for cost analysis.",
        "related_terms": ["focus", "credit"],
        "providers": ["gcp"],
    },
    "rightsizing": {
        "explanation": "Changing a resource to a smaller (or larger) size that matches its actual utilisation. It "
        "needs utilisation metrics, which billing data alone does not contain.",
        "related_terms": ["idle resource", "savings plan"],
        "providers": ["aws", "azure", "gcp"],
    },
    "idle resource": {
        "explanation": "A resource that is billed but does little or no useful work, such as an unattached disk or "
        "an unused load balancer. Confirm with utilisation data before removing anything.",
        "related_terms": ["rightsizing"],
        "providers": ["aws", "azure", "gcp"],
    },
}


def lookup(term: str) -> dict[str, Any] | None:
    key = " ".join(term.lower().split())
    entry = GLOSSARY.get(key) or GLOSSARY.get(key.rstrip("s"))
    if entry is None:
        return None
    return {"term": key, **entry}
