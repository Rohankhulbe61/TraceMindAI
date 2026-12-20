"""Each line uses separate training, validation and blind evaluation language banks."""

BANKS = {
    "event": {
        "AUTHENTICATION": "signed in|password rejected|VPN login failed|MFA prompt accepted|authenticated with a security key|session opened via SSO;OTP validated|sign-in blocked;the identity provider refused the credentials|fingerprint unlocked the account|new login from another browser",
        "TRANSACTION": "paid the supplier|funds transferred|payment settled|bank debited the account|invoice paid|wire sent;money withdrawn|posted a debit;cash was credited to the recipient|the bank released the remittance|outgoing payment cleared",
        "COMMUNICATION": "mail delivered|sent a chat message|forwarded an email|replied in the thread|called the client|texted the team;message received|sent a reply;the recipient opened the email|posted in the group chat|a voicemail was left",
        "SYSTEM_LOG": "daemon restarted|HTTP status 502|host patched|service stopped|firewall blocked packets|disk usage threshold breached;server rebooted|application crashed;scheduled backup job exited with code 2|kernel emitted an I/O error|proxy recorded a GET request",
        "INCIDENT_REPORT": "incident report filed|forensic case summary|analyst documented the incident|investigation findings attached|audit review concluded|breach assessment issued;incident briefing|preliminary investigation report;the examiner submitted a summary of findings|security incident postmortem published|case review documented the suspected breach",
        "GENERAL": "no details|pending|see attached|unknown|not applicable|more later;deferred|to be determined;awaiting further information|unclassified entry|nothing else to add",
    },
    "stance": {
        "AFFIRMATIVE": "I approved it|I authorized the transfer|yes I consented|the request was approved by me|I signed off|I gave permission;I did approve this|my authorization was given;that debit had my consent|I personally cleared the request|I granted approval yesterday",
        "DENIAL_DISPUTE": "I did not approve it|never authorized by me|I dispute the charge|without my consent|I didn't sign off|I gave no permission;I never approved this|I did not authorize that;that debit was made without my permission|I reject the claim that I agreed|I haven't approved the request",
        "NEUTRAL": "was it approved?|awaiting authorization|approval status unknown|who authorized it?|no decision yet|please verify consent;is there approval?|authorization under review;can anyone confirm who signed off?|the approval field is blank|it is unclear whether consent was given",
    },
    "intent": {
        "EVIDENCE_GAPS": "list missing evidence|what records are absent|find missing receipts|which logs are unavailable|unverified claims|what proof is lacking;missing records|where is supporting proof;which documents are still outstanding|find gaps in the audit trail|what evidence do we still need",
        "CONSISTENCY_FINDINGS": "show contradictions|find conflicting statements|list discrepancies|where do amounts differ|what does not match|inconsistent timestamps;disputed claims|show mismatches;which accounts of events contradict each other|find differences between reported amounts|what dates disagree",
        "ENTITY_RESOLUTION": "match aliases|compare names|linked identities|who owns this account|find duplicate people|identify similar email handles;which names refer to one person|possible aliases;could these users be the same individual|link nicknames to employees|find alternate spellings of surnames",
        "COMMUNICATIONS": "show emails|list messages|search chat history|find correspondence|who texted whom|retrieve mail;show conversations|check the inbox;pull up the discussion thread|which emails did they exchange|show me their chat transcript",
        "TRANSACTIONS": "list payments|retrieve transfers|show invoices|search bank ledger|find remittances|which funds moved;list debits|where did the money go;display all outgoing wires|what sums were paid|show credits to the beneficiary",
        "TIMELINE_EVENTS": "what happened when|show timeline|sort events by time|what came first|show chronology|order the activity;when did it happen|sequence of actions;reconstruct events in order|what occurred immediately afterwards|walk me through the day chronologically",
        "UNKNOWN": "help|more|again|not sure|what now|continue;go on|other;can you elaborate|anything else|try once more",
    },
    "workflow": {
        "AUTHENTICATION": "logged in|password verified|session authenticated|OTP accepted|sign in successful|MFA passed;login authorized|SSO verified;credentials accepted by portal|identity check succeeded|VPN session started",
        "INITIATION": "transfer requested|submitted a payment order|initiated a wire|requested approval|filed an instruction|created a payout request;asked to pay|issued payment instructions;the customer instructed the bank to remit|a new wire was proposed|finance received a request to pay",
        "EXECUTION": "funds sent|debit posted|payment executed|money withdrawn|wire processed|bank released funds;transfer executed|account debited;ledger recorded the outgoing debit|the amount left the account|gateway processed the payout",
        "CONFIRMATION": "receipt issued|recipient confirmed delivery|beneficiary acknowledged funds|settlement confirmed|reconciliation complete|bank confirmation arrived;receipt received|deposit acknowledged;the payee verified receipt|clearing confirmation was delivered|the bank supplied proof of settlement",
        "UNKNOWN": "pending|no action|details absent|unrelated|not applicable|unknown;no data|unclear;no further update|status unavailable|additional notes only",
    },
}

WRAPPERS = [
    ["{}", "{}.", "{} / ref {}", "Audit: {} ({})", "{} - ticket {}", "Operator: {}", "At 08:42 {}", "{} [case {}]"],
    ["Record {} reads {}", "Review note: {}", "{} (reported separately)"],
    ["{} | source file {}", "Case {} - {}", "{}", "At 17:03 UTC, {}"],
]


def phrase(task, label, variant, rng, ref):
    clause = rng.choice(BANKS[task][label].split(";")[variant].split("|"))
    form = rng.choice(WRAPPERS[variant])
    values = (ref, clause) if form.startswith(("Record", "Case")) else (clause, ref)
    return form.format(*values)
