"""Meaningful account-display inputs, independent of heartbeat timestamps.

Do not ignore sample quality, expiry, or relative ordering: these affect
whether a previous observation may be used for actual advice.
"""
from ..core.affordability import AccountEvidence

def account_render_inputs(state,connected,patch):
    if state is None:return (connected,None)
    sections=state.get("sections") or {}
    quality=(sections.get("sync_quality") or {}).get("data") or {}
    evidence=AccountEvidence(state,patch)
    q=quality.get("sections") or {}
    def newer(a,b):
        return (sections.get(a) or {}).get("synced_at",0)>=(sections.get(b) or {}).get("synced_at",0)
    domains=tuple((name,record.get("data"),evidence.section(name) is not None)
                  for name,record in sorted(sections.items()) if name not in ("sync_quality","resources"))
    return (connected,state.get("account_key"),state.get("username"),state.get("live"),
            state.get("progression"),quality.get("session"),quality.get("game_version"),
            tuple(sorted((name,record.get("status")) for name,record in q.items())),
            (sections.get("resources") or {}).get("data"),
            tuple(sorted(quality.get("resource_fields") or [])),evidence.resources(),domains,newer("ownership","garage"),newer("priority_prices","depot"))
