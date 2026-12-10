"""Arbiter — settles a disagreement between the RL agent and the LLM agent.

The two agents look at a push differently. The RL agent sees only the
scanner's numbers (risk band, severity, blast radius, author history, branch).
The LLM agent also reads the code and the context around it. When they agree
there is nothing to settle. When they disagree the arbiter applies one rule:

* High-stakes push — a secret is exposed, the worst finding is critical, the
  branch is a production branch, or more than 75% of user sessions are in the
  blast radius — the MORE CAUTIOUS verdict wins, whichever agent gave it.
  Being wrong here is expensive, so neither agent may talk the other down.
* Any other push — the LLM agent's verdict wins. It has read the code, so it
  can relax a noisy scanner finding or tighten one the scanner under-rated.

The arbiter's result is the agents' verdict. The deployment window may still
change what finally happens (see `final_decision` in main.py).
"""
from __future__ import annotations

from .branches import is_main

# Least to most cautious. QUARANTINE holds a change in a sandbox, so it sits
# just under an outright block.
CAUTION: dict[str, int] = {
    "PASS": 0,
    "STAGED_DEPLOY": 1,
    "NEGOTIATE_WINDOW": 1,
    "AUTO_FIX": 2,
    "SUGGEST_FIX": 3,
    "ALERT_TEAM": 4,
    "QUARANTINE": 5,
    "BLOCK_BUILD": 6,
}

HIGH_BLAST_PCT = 75


def caution(action: str) -> int:
    return CAUTION.get(action, 0)


def high_stakes_reason(risk: dict, blast: dict, branch: str) -> str | None:
    """Why this push is high-stakes, or None when it is an ordinary one."""
    if risk.get("exposed_secrets"):
        return "A secret is exposed"
    if risk.get("severity") == "critical":
        return "The worst finding is critical"
    if is_main(branch):
        return f"This is a push to a production branch ({_short(branch)})"
    pct = blast.get("user_impact_pct", 0)
    if pct > HIGH_BLAST_PCT:
        return f"{pct}% of user sessions are in the blast radius"
    return None


def arbitrate(
    rl: dict,
    llm: dict,
    risk: dict,
    blast: dict,
    branch: str,
    author: str,
) -> dict:
    """Resolve RL vs LLM. Always emits a 3-line transcript so the UI has
    something to show, whether or not there was a conflict."""
    turns = [
        {"agent": "RL", "argument": rl["reasoning"], "confidence": rl["confidence"]},
        {"agent": "LLM", "argument": llm["reasoning"], "confidence": llm["confidence"]},
    ]

    if rl["action"] == llm["action"]:
        verdict = rl["action"]
        confidence = round(max(rl["confidence"], llm["confidence"]), 2)
        turns.append({
            "agent": "ARBITER",
            "argument": f"Both agents chose {verdict}, so there is nothing to settle.",
            "confidence": confidence,
        })
        return {
            "conflict": False,
            "transcript": turns,
            "winner": "CONSENSUS",
            "rule": "consensus",
            "agent_action": verdict,
            "final_action": verdict,
            "final_confidence": confidence,
        }

    stakes = high_stakes_reason(risk, blast, branch)
    rl_more_cautious = caution(rl["action"]) > caution(llm["action"])

    if stakes:
        # Equal caution with different labels (STAGED_DEPLOY vs NEGOTIATE_WINDOW)
        # cannot happen between these two agents, but if it ever does the
        # deterministic agent keeps the call.
        rl_wins = rl_more_cautious or caution(rl["action"]) == caution(llm["action"])
        rule = "cautious-wins"
    else:
        rl_wins = False
        rule = "context-wins"

    winner, loser = ("RL", "LLM") if rl_wins else ("LLM", "RL")
    won, lost = (rl, llm) if rl_wins else (llm, rl)
    verdict = won["action"]

    if stakes:
        reason = (
            f"{stakes}, so the more cautious verdict wins: {winner} said {verdict}, "
            f"{loser} said {lost['action']}."
        )
    else:
        direction = "stricter" if not rl_more_cautious else "lighter"
        reason = (
            f"Ordinary push ({_short(branch)}, {risk.get('severity', 'low')} severity, "
            f"{blast.get('user_impact_pct', 0)}% blast radius, author {_short(author)}), so the "
            f"LLM's reading of the code decides: {verdict}, {direction} than the RL agent's "
            f"{rl['action']}."
        )
    reason += f" Agents' verdict: {verdict}."

    # The further apart the agents are, the less sure the arbiter is.
    gap = abs(caution(rl["action"]) - caution(llm["action"]))
    confidence = round(max(0.5, min(0.99, float(won["confidence"]) - 0.03 * gap)), 2)
    turns.append({"agent": "ARBITER", "argument": reason, "confidence": confidence})

    return {
        "conflict": True,
        "transcript": turns,
        "winner": winner,
        "rule": rule,
        "agent_action": verdict,
        "final_action": verdict,
        "final_confidence": confidence,
    }


def _short(text: str, limit: int = 40) -> str:
    text = str(text or "unknown")
    return text if len(text) <= limit else text[: limit - 1] + "…"
