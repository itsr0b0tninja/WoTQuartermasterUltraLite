"""On-demand configuration reads when a target/current tank enters planning.

The caller owns UI transport/cancellation. No scheduler, HTTP client, account
data transmission, or repeated heartbeat-driven retries.
"""
class ConfigurationDemand:
    def __init__(self):
        self.attempted=set()
    def pending(self,context,tanks):
        return [(tid,kind) for tid in dict.fromkeys(tanks) if type(tid) is int and tid>0
                for kind in ("loadouts","pro-loadouts") if (context,tid,kind) not in self.attempted]
    def mark(self,context,tid,kind):
        self.attempted.add((context,tid,kind))
    def reset(self):
        self.attempted.clear()

def evidence_identity(service,tanks):
    get=getattr(service,"evidence",None)
    if not get:return ()
    rows=[]
    for tid in dict.fromkeys(tanks):
        if type(tid) is not int or tid<=0:continue
        for kind in ("loadouts","pro-loadouts"):
            e=get(tid,kind)
            # Expiry updates cached status but is not a network demand. A new cache
            # write invalidates the derived route/crew advice.
            rows.append((tid,kind,e.retrieved_at if e else None,e.status if e else "missing"))
    return tuple(rows)
