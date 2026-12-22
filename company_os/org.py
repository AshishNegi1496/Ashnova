"""The company: departments, agents and the standing plan for each night.

Adding an agent or a nightly task means adding a line here.
"""
import sqlite3
from datetime import timedelta

from .db import transaction

DEPARTMENTS = {
    "executive": "Executive",
    "research": "Research",
    "engineering": "Engineering",
    "marketing": "Brand and marketing",
    "sales": "Sales",
}

# key: (name, department, reports to, charter, roadmap stage)
AGENTS = {
    "ceo": ("CEO", "executive", None,
            "Reviews results, reprioritises work and proposes strategy. Cannot approve, resume or spend.", 1),
    "market_research": ("Market Research Agent", "research", "ceo",
                        "Finds market gaps and backs each one with sources.", 2),
    "cto": ("CTO", "engineering", "ceo",
            "Keeps the repository, tests, documentation and backups healthy.", 1),
    "marketing_director": ("Marketing Director", "marketing", "ceo",
                           "Plans campaigns and answers for their results.", 2),
    "brand_manager": ("Brand Manager", "marketing", "marketing_director",
                      "Develops positioning, naming and visual identity briefs.", 2),
    "content_strategist": ("Content Strategist", "marketing", "marketing_director",
                           "Builds the 30-day content calendar.", 2),
    "seo": ("SEO Agent", "marketing", "marketing_director",
            "Plans website copy and landing pages around what buyers search for.", 2),
    "linkedin_manager": ("LinkedIn Manager", "marketing", "marketing_director",
                         "Drafts and tracks founder and company posts.", 4),
    "instagram_manager": ("Instagram Manager", "marketing", "marketing_director",
                          "Drafts and tracks Reels and posts.", 4),
    "video_production": ("Video Production Agent", "marketing", "marketing_director",
                         "Turns approved scripts into vertical videos.", 5),
    "growth_analytics": ("Growth Analytics Agent", "marketing", "marketing_director",
                         "Measures engagement and conversion.", 6),
    "crm_manager": ("CRM Manager", "sales", "ceo",
                    "Keeps leads, demos and deals accurate.", 3),
    "lead_research": ("Lead Research Agent", "sales", "crm_manager",
                      "Finds potential customers from public business information.", 3),
    "qualification": ("Customer Qualification Agent", "sales", "crm_manager",
                      "Scores leads against the ideal customer profile.", 3),
    "outreach_drafting": ("Outreach Drafting Agent", "sales", "crm_manager",
                          "Drafts personal outreach for the owner to approve.", 3),
    "follow_up": ("Follow-up Agent", "sales", "crm_manager",
                  "Tracks replies and drafts the next step.", 3),
    "sales_analytics": ("Sales Analytics Agent", "sales", "crm_manager",
                        "Writes the weekly pipeline report.", 6),
}

# (starts after 22:00, agent, task kind, title). The CEO review comes last.
NIGHTLY_PLAN = [
    (timedelta(hours=0), "market_research", "research.market", "Research market gaps"),
    (timedelta(hours=1), "cto", "engineering.develop", "Work on the next product task"),
    (timedelta(hours=2), "cto", "engineering.selfcheck", "Check the system and back it up"),
    (timedelta(hours=2, minutes=45), "video_production", "video.produce", "Produce videos"),
    (timedelta(hours=3, minutes=30), "content_strategist", "marketing.prepare", "Prepare marketing content"),
    (timedelta(hours=4, minutes=15), "lead_research", "sales.research_leads", "Research leads"),
    (timedelta(hours=5), "crm_manager", "sales.update_pipeline", "Update the sales pipeline"),
    (timedelta(hours=5, minutes=30), "ceo", "executive.review", "Review the night"),
]


def sync(conn: sqlite3.Connection) -> None:
    """Make the database match this file. Never touches a department's pause."""
    with transaction(conn):
        for key, name in DEPARTMENTS.items():
            conn.execute(
                "INSERT INTO departments (key, name) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET name = excluded.name", (key, name))
        for key, (name, department, reports_to, charter, stage) in AGENTS.items():
            conn.execute(
                "INSERT INTO agents VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET "
                "name = excluded.name, department = excluded.department, reports_to = excluded.reports_to, "
                "charter = excluded.charter, stage = excluded.stage",
                (key, name, department, reports_to, charter, stage))
