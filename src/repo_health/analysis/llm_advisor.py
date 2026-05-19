"""
LLM Advisor — cost-gated Claude Haiku integration.

COST JUSTIFICATION:
  - Only invoked when composite health drops ≥ 20% (drift_detector.py gate).
  - Input: structured JSON metric delta + commit metadata. NO raw code.
  - max_tokens=512. Haiku pricing ≈ $0.00025 per call.
  - For 500 commits with ~5% alert rate: ≈ 25 calls ≈ $0.006 total.

Output schema (strict JSON):
  {
    "root_cause": str,          // 1-2 sentence narrative
    "risk_level": "low"|"medium"|"high"|"critical",
    "affected_modules": [str],  // list of qualified module names from delta
    "recommended_action": str   // concise actionable recommendation
  }
"""

from __future__ import annotations

import json
import sqlite3
import time

from ..config import Config, get_config

_SYSTEM_PROMPT = """\
You are a senior software architect analyzing code health metrics.
You receive ONLY structured metric deltas — never raw code.
Respond with valid JSON matching the exact schema below. No prose outside JSON.

Schema:
{
  "root_cause": "<1-2 sentences explaining WHY health dropped based on the metrics>",
  "risk_level": "<one of: low | medium | high | critical>",
  "affected_modules": ["<module or layer inferred from metric names>"],
  "recommended_action": "<one concise actionable step to reverse the trend>"
}
"""

_USER_TEMPLATE = """\
Commit: {sha}
Author: {author_name} <{author_email}>
Message: "{message}"
Authored: {authored_at}

Alert type: {alert_type}
Health score change: {prev_score:.1f} → {cur_score:.1f} ({pct_change:+.1f}%)

Metric deltas:
{metric_delta}

Analyze the root cause of this health degradation and respond with JSON only.
"""


def generate_narrative(
    conn: sqlite3.Connection,
    alert_id: int,
    cfg: Config | None = None,
) -> dict | None:
    """
    Fetch the alert row, call Claude Haiku, persist the structured response.
    Returns the parsed response dict or None if LLM is unavailable.
    """
    if cfg is None:
        cfg = get_config()

    if not cfg.llm.api_key:
        return None

    try:
        import anthropic
    except ImportError:
        return None

    alert = conn.execute(
        """SELECT ha.*, c.author_name, c.author_email, c.authored_at, c.message
           FROM health_alerts ha
           JOIN commits c ON c.sha = ha.commit_sha
           WHERE ha.id = ?""",
        (alert_id,),
    ).fetchone()

    if not alert:
        return None

    delta = json.loads(alert["metric_delta_json"])
    delta_text = json.dumps(delta, indent=2)

    user_msg = _USER_TEMPLATE.format(
        sha=alert["commit_sha"][:12],
        author_name=alert["author_name"],
        author_email=alert["author_email"],
        message=alert["message"][:200],
        authored_at=alert["authored_at"],
        alert_type=alert["alert_type"],
        prev_score=alert["previous_score"],
        cur_score=alert["current_score"],
        pct_change=alert["pct_change"],
        metric_delta=delta_text,
    )

    client = anthropic.Anthropic(api_key=cfg.llm.api_key)

    for attempt in range(3):
        try:
            response = client.messages.create(
                model=cfg.llm.model,
                max_tokens=cfg.llm.max_tokens,
                temperature=cfg.llm.temperature,
                system=_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            break
        except Exception as exc:
            if attempt == 2:
                return None
            time.sleep(2 ** attempt)

    raw_text = response.content[0].text.strip()
    # Strip markdown code fences if model wrapped in them
    if raw_text.startswith("```"):
        lines = raw_text.splitlines()
        raw_text = "\n".join(
            ln for ln in lines if not ln.startswith("```")
        ).strip()

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return None

    # Validate schema fields
    required = {"root_cause", "risk_level", "affected_modules", "recommended_action"}
    if not required.issubset(parsed.keys()):
        return None

    valid_risks = {"low", "medium", "high", "critical"}
    if parsed.get("risk_level") not in valid_risks:
        parsed["risk_level"] = "medium"

    tokens_used = response.usage.input_tokens + response.usage.output_tokens

    conn.execute(
        """UPDATE health_alerts
           SET llm_root_cause = ?,
               llm_risk_level = ?,
               llm_affected_modules = ?,
               llm_recommendation = ?,
               llm_tokens_used = ?,
               llm_model = ?
           WHERE id = ?""",
        (
            parsed["root_cause"],
            parsed["risk_level"],
            json.dumps(parsed.get("affected_modules", [])),
            parsed["recommended_action"],
            tokens_used,
            cfg.llm.model,
            alert_id,
        ),
    )
    conn.commit()
    return parsed


def process_pending_alerts(
    conn: sqlite3.Connection,
    cfg: Config | None = None,
    max_per_run: int = 10,
) -> int:
    """Process up to max_per_run alerts that haven't received LLM analysis yet."""
    pending = conn.execute(
        """SELECT id FROM health_alerts
           WHERE llm_root_cause IS NULL
           ORDER BY created_at ASC
           LIMIT ?""",
        (max_per_run,),
    ).fetchall()

    processed = 0
    for row in pending:
        result = generate_narrative(conn, row["id"], cfg)
        if result:
            processed += 1
        time.sleep(0.5)   # gentle rate-limit

    return processed
