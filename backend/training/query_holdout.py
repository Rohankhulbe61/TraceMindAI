"""Locked second challenge for search routing, independently phrased."""
QUERIES = {
    "EVIDENCE_GAPS": [
        "Which purchase orders have no accompanying invoices?",
        "Are there holes in the supplied surveillance footage?",
        "Identify the files we still need from the courier."],
    "CONSISTENCY_FINDINGS": [
        "Where does the statement contradict the signed declaration?",
        "Flag any disagreement between the clock times.",
        "Which versions of the story are incompatible?"],
    "ENTITY_RESOLUTION": [
        "Does this handle correspond to a known contractor?",
        "Group the different names used by a single customer.",
        "Might J Ortiz and Julia Ortiz be one individual?"],
    "COMMUNICATIONS": [
        "Read me the conversation about the disputed bill.",
        "Bring back the forwarded attachments and email replies.",
        "Pull the texts between the driver and manager."],
    "TRANSACTIONS": [
        "Total the cash withdrawals for April.",
        "Which vendors got a payout?",
        "Locate the credit card purchases."],
    "TIMELINE_EVENTS": [
        "Lay out the activity from earliest to latest.",
        "What occurred just before the access card stopped working?",
        "At what point did the technician arrive?"],
    "UNKNOWN": ["Okay.", "I need some assistance.", "Could you rephrase that for me?"],
}


# Additional sealed queries for the final nearest-example safeguard.
FINAL = {
    "EVIDENCE_GAPS": ["What material is absent from the shipment file?", "What would corroborate the witness account?"],
    "CONSISTENCY_FINDINGS": ["Find invoices with conflicting currencies.", "Do any file dates clash?"],
    "ENTITY_RESOLUTION": ["Check for two profiles belonging to the same visitor.", "Compare the initials and surnames."],
    "COMMUNICATIONS": ["What did the booking clerk write in her email?", "Fetch the group discussion."],
    "TRANSACTIONS": ["Show wire payments to consultants.", "How large was the deposit?"],
    "TIMELINE_EVENTS": ["Arrange the network activity by timestamp.", "When was the first print job?"],
    "UNKNOWN": ["Great, thanks!", "What do you mean by that?"],
}
