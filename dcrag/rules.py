"""Rule baseline: fixed rules over the change events, written from the dev set only. No LLM.

Each rule looks for the change that is the cause. A lost carrier, a closed session or a failed
request is only an effect, so on its own it leads to an abstain.
"""

import re

from dcrag.diagnose import ABSTAIN, Diagnosis
from dcrag.events import Event, interface_to

REMOTE_AS = re.compile(r"neighbor (\S+) remote-as \d+")


def diagnose_by_rules(events: list[Event]) -> Diagnosis:
    """The first event that names a cause decides."""
    for e in events:
        neighbor = REMOTE_AS.fullmatch(e.subject)
        if e.kind == "link" and e.after == "admin down":
            return _found("link_failure", e, e.subject)
        if e.kind == "config" and neighbor and e.after == "present":
            return _found("bgp_remote_as_mismatch", e, interface_to(e.device, neighbor[1]))
        if e.kind == "mtu":
            changed = [m.subject for m in events if m.kind == "mtu" and m.device == e.device]
            return _found("mtu_mismatch", e, ",".join(changed))
        if e.kind == "nft" and e.after == "present" and e.subject.endswith("drop"):
            return _found("firewall_drop", e, None)
        if e.kind == "nft" and e.after == "absent" and "masquerade" in e.subject:
            return _found("nat_missing", e, None)
    return ABSTAIN


def _found(fault_type: str, event: Event, interface: str | None) -> Diagnosis:
    return Diagnosis.model_validate(
        {
            "decision": "diagnose",
            "fault_type": fault_type,
            "node": event.device,
            "interface": interface,
        }
    )
