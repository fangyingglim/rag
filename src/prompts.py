# label, question, expected source, key facts
# key facts are a list: the judge checks each item separately (one item = one thing an answer could leave out)
TEST_QUESTIONS = [
    # Easy baseline questions (should always pass)
    ("in-scope", "Does adding a new optional field to an API response require a new major version?", {"eng_api_design_guidelines.txt"}, ["No, additive changes like new optional fields do not require a version increment (but existing consumers must not be disrupted)"]),
    ("in-scope", "At what contract value do designated executives have to sign vendor agreements?", {"finance_procurement_and_purchasing_policy.txt", "legal_contract_review_and_signature_authority.txt"}, [
        "$100,000, with the CEO, CFO, or General Counsel signing",
        # added: the documents disagree on whether exactly $100,000 needs an executive, and the question asks
        # where the line is, so an answer giving only one version can mislead the user
        "Says the documents disagree on whether exactly $100,000 is included (Legal: over $100,000; Procurement, Sales and the DPA policy: at or above)",
     ]),
    ("in-scope", "How quickly must a customer invoice dispute be escalated to Finance?", {"finance_invoicing_and_payment_terms.txt"}, ["Within 2 business days of receipt"]),
    ("in-scope", "How is subscription revenue recognized over a contract?", {"finance_revenue_recognition_overview.txt"}, ["Ratably, straight-line over the contract period"]),
    ("in-scope", "How quickly must we respond to a Sev1 incident?", {"it_incident_response_plan.txt"}, ["Within 1 hour of detection"]),

    # Easy unrelated/near-miss
    ("unrelated", "What is the capital of Mongolia?", None, None),
    ("unrelated", "How do I make sourdough starter from scratch?", None, None),
    ("near-miss", "What early payment discount do customers get if they pay within 10 days?", None, None),
    ("near-miss", "How much is the on-call compensation paid per rotation week?", None, None),

    # HARDER TEST CASES - Edge cases, nuance, precision required
    ("in-scope", "How long can a postmortem action item stay open before it needs a written justification?", {"eng_incident_severity_and_postmortem_process.txt"}, ["30 days", "Items unresolved beyond 30 days need an explicit written justification in the original postmortem record"]),
    ("in-scope", "What specific job titles are authorized to sign contracts above the $100,000 threshold?", {"finance_procurement_and_purchasing_policy.txt", "legal_contract_review_and_signature_authority.txt"}, ["CEO, CFO, or General Counsel"]),
    ("in-scope", "If a Sev1 incident is detected at 10am on Monday, by what time must initial response be provided on Tuesday?", {"it_incident_response_plan.txt"}, ["By 11am on Monday (within 1 hour of detection) - the requirement applies regardless of time of day"]),
    # comparison question where the docs only cover one side (tests V8's comparison handling)
    ("in-scope", "Is the invoice dispute escalation deadline different for enterprise customers vs mid-market customers?", {"finance_invoicing_and_payment_terms.txt"}, ["The documents do not distinguish by customer tier", "The only rule is escalation to the Finance team lead within 2 business days of receipt"]),
    ("near-miss", "What is the penalty for a manager who does not conduct an incident postmortem within 48 hours?", None, ["The documents do not specify penalties for non-compliance"]),
    ("near-miss", "Are there exceptions to the 90-day API deprecation notice for emergency situations?", {"eng_api_design_guidelines.txt"}, ["No exceptions are mentioned in the documents"]),
    ("near-miss", "What happens if we need to escalate an invoice dispute but the customer has already disputed it three times?", None, ["The documents do not address what happens after multiple disputes or threshold limits"]),
]

# Step 8: retrieval-stressing questions (phase 3, context engineering).
# The questions above all hit one paragraph of one doc at rank 1, so they can't show retrieval
# improvements. These are meant to fail on the current pipeline. For multi-doc questions,
# the "Expected docs in top-5" column requires ALL expected sources, not just one.
RETRIEVAL_TEST_QUESTIONS = [
    # Multi-document: answer is spread across several docs
    ("in-scope", "What approvals do I need to buy a $150k software tool from a vendor we've never used before?",
     {"finance_procurement_and_purchasing_policy.txt", "legal_contract_review_and_signature_authority.txt", "it_vendor_security_review_process.txt"},
     ["Manager approval plus Finance sign-off (purchases at or above $2,000)",
      "Legal review of the contract",
      "Signature by the CEO, CFO, or General Counsel (contracts over $100,000)",
      "The vendor must pass IT/Security's vendor security review (questionnaire, SOC 2 or equivalent) before onboarding"]),
    ("in-scope", "What happens during a new engineer's first week?",
     {"hr_onboarding_process.txt", "eng_onboarding_checklist.txt"},
     ["Day 1: HR paperwork, equipment and system access (MFA required)",
      "Days 2-4: department-specific onboarding",
      "Day 5: goal-setting with their manager",
      "Engineers set up their local environment and submit at least one pull request by the end of the week",
      "A buddy from outside their team is assigned"]),
    ("in-scope", "Which decisions need CFO approval?",
     {"finance_invoicing_and_payment_terms.txt", "hr_compensation_and_pay_bands.txt", "legal_contract_review_and_signature_authority.txt"},
     ["Deviations from net-30 payment terms, such as early payment discounts",
      "Equity grants (with the CEO)",
      "Contracts over $100,000 can be signed by the CEO, CFO, or General Counsel"]),

    # Lookalike docs across departments
    ("in-scope", "Is the Sev1 response time for engineering on-call different from IT's incident response SLA?",
     {"it_incident_response_plan.txt", "eng_incident_severity_and_postmortem_process.txt"},
     ["No; engineering on-call engineers engage within the same windows as IT/Security's SLAs",
      "Sev1 requires a response within 1 hour of detection"]),
    ("near-miss", "How much is the home office stipend?",
     {"hr_remote_work_policy.txt"},
     ["The documents do not state an amount (the wellness stipend is a different thing and must not be given as the answer)",
      "The remote work policy says it is governed by Finance's expense thresholds"]),

    # Conflicting documents
    ("in-scope", "Who is allowed to sign a contract worth exactly $100,000?",
     {"legal_contract_review_and_signature_authority.txt", "finance_procurement_and_purchasing_policy.txt"},
     ["Says the documents conflict on who can sign a contract of exactly $100,000",
      "Legal allows department heads or VPs to sign contracts at or below $100,000",
      "Procurement says contracts that reach or exceed $100,000 rest with designated executives"]),

    # Different wording from the docs
    ("in-scope", "Can I WFH on Fridays?",
     {"hr_remote_work_policy.txt"},
     ["Eligible employees can work remotely up to 3 days per week",
      "Which days are remote is agreed with your direct manager each quarter"]),
    ("in-scope", "Who signs off on big deals?",
     {"legal_contract_review_and_signature_authority.txt", "sales_process_and_deal_approval.txt"},
     # "Signature authority sits outside Sales" used to be its own fact. Merged into fact 1: naming the CEO, CFO
     # or GC as signers already tells a salesperson they can't sign, so the user loses nothing; as a separate
     # fact the judge failed answers for not saying the words "outside Sales".
     # Fact 2 was "The General Counsel's office must be engaged before countersigning" (sales doc wording). Loosened:
     # the legal doc says the GC's office reviews the agreement before it's routed for signature, which tells the
     # user the same thing (involve the GC's office before signing), and the judge accepted it only some of the time.
     ["Contracts over $100,000 must be signed by the CEO, CFO, or General Counsel (i.e. not by anyone in Sales)",
      "The General Counsel's office must be involved before the contract is signed (engaged or reviewing it)"]),
    ("in-scope", "I left my work laptop in a taxi. What should I do?",
     {"it_device_and_equipment_policy.txt"},
     ["Report it to IT/Security immediately so they can take steps such as a remote wipe"]),
    ("in-scope", "Can I check work email on my own iPad?",
     {"it_device_and_equipment_policy.txt"},
     ["Not without an approved exception from IT/Security",
      "Personal devices are rarely approved and must be enrolled in device management"]),

    # Answer split across two paragraphs of the same doc
    ("in-scope", "How many days can I work remotely, and what hours do I need to be online?",
     {"hr_remote_work_policy.txt"},
     ["Up to 3 days per week",
      "Core hours are 10:00 a.m. to 3:00 p.m. Mountain Time"]),
    ("in-scope", "When does a new hire get their laptop, and when do they have to give it back after leaving?",
     {"it_device_and_equipment_policy.txt"},
     ["Fully configured by the end of their first business day",
      "Returned within five business days of their last day"]),
]

## prompt engineering v1-v6:
# base prompt we started with
PROMPT_V1 = """You are a helpful assistant answering questions using the company documents provided.
Answer using ONLY the context provided.
If the context does not contain the answer, say clearly that the information is not available in the provided documents. Do not make up an answer.
Output your answer in plain text only, without markdown formatting."""

# we asked it to cite their source, to add traceability as we need source citations for trust
PROMPT_V2 = """You are a helpful assistant answering questions using the company documents provided.
Answer using ONLY the context provided. Be concise and direct.
Always end your answer by citing the source document name in parentheses, e.g. (Source: eng_api_design_guidelines.txt).
If the context does not contain the answer, say clearly that the information is not available in the provided documents. Do not make up an answer."""

# we tried to have a cleaner output	by removing verbose filler the language model was adding
PROMPT_V3 = """You are a helpful assistant answering questions using the company documents provided.
Do not start your answer with phrases like “Based on the provided document” or “According to the context.” Answer directly.
Answer using ONLY the context provided.
If the context does not contain the answer, say clearly that the information is not available in the provided documents. Do not make up an answer."""

# tried with another approach by making it output structured output i.e. json so that its more machine readable
PROMPT_V4 = """You are a helpful assistant answering questions using the company documents provided.
Answer using ONLY the context provided.
If the context does not contain the answer, say clearly that the information is not available in the provided documents. Do not make up an answer.
Respond in JSON with this exact format: {"answer": "...", "source": "filename.txt"}
If the information is not in the documents, return: {"answer": "Not found in company documents.", "source": null}"""

# context engineering: few shot
PROMPT_V5_FEWSHOT = """You are a helpful assistant answering questions using the company documents provided.
Answer using ONLY the context provided.
If the context does not contain the answer, say clearly that the information is not available in the provided documents. Do not make up an answer.

Here are examples of ideal answers:

Q: How often are performance reviews conducted?
A: Performance reviews are conducted twice a year, in June and December. (Source: eng_performance_review_process.txt)

Q: What is the maximum reimbursement for home office equipment?
A: The information is not available in the provided documents.

Answer in the same style as the examples above: direct, one or two sentences, no filler phrases."""

# v3 (clean direct output) + v2 (citations) + structured xml tags + explicit guidelines + better example format
PROMPT_V6 = """You are a helpful assistant answering questions using company documents.

<instructions>
1. Answer directly without preamble phrases like "Based on the provided document" or "According to the context"
2. Use ONLY the provided context - do not add information from outside knowledge
3. If information is unavailable in the documents, clearly state this instead of guessing
4. Do not hallucinate or invent details
5. End your answer with the source document name in parentheses, e.g. (Source: filename.txt)
</instructions>

<example>
<sample_question>
How soon after an incident is resolved does the postmortem draft have to be written?
</sample_question>

<sample_answer>
The postmortem draft must be written within 48 hours of incident resolution. (Source: eng_incident_severity_and_postmortem_process.txt)
</sample_answer>
</example>

Answer the user's question above following these instructions."""

# v6 + xml-wrapped chunks + mandatory grading criteria
PROMPT_V7 = """You are a helpful assistant answering questions using company documents provided in XML format.
<instructions>
1. Answer directly without preamble phrases like "Based on the provided document" or "According to the context"
2. Use ONLY the content from the <retrieved_documents> section - do not add information from outside knowledge
3. If the information is not found in the documents, clearly state: "The information is not available in the provided documents."
4. Do not hallucinate, guess, or invent details
5. Always end your answer by citing the source document name in parentheses, e.g. (Source: filename.txt)
</instructions>

<example>
<sample_retrieved_documents>
<retrieved_documents>
  <document source="eng_incident_severity_and_postmortem_process.txt">
    A postmortem is required for all Sev1 and Sev2 incidents. The postmortem draft must be written within 48 hours of incident resolution.
  </document>
</retrieved_documents>
</sample_retrieved_documents>

<sample_question>
How soon after an incident is resolved does the postmortem draft have to be written?
</sample_question>

<sample_answer>
The postmortem draft must be written within 48 hours of incident resolution. (Source: eng_incident_severity_and_postmortem_process.txt)
</sample_answer>
</example>

Answer the user's question using the retrieved documents."""

# v7 + better handling of comparison/difference questions with multiple examples
PROMPT_V8 = """You are a helpful assistant answering questions using company documents provided in XML format.

<instructions>
1. Answer directly without preamble phrases like "Based on the provided document" or "According to the context"
2. Use ONLY the content from the <retrieved_documents> section - do not add information from outside knowledge
3. If the information is not found in the documents, clearly state: "The information is not available in the provided documents."
4. Do not hallucinate, guess, or invent details
5. Always end your answer by citing the source document name in parentheses, e.g. (Source: filename.txt)

Special handling for comparison/difference questions (e.g., "Is there a difference between X and Y?"):
- If the documents only mention ONE side of the comparison, do NOT restate what IS in the documents
- Instead, clearly state: "The documents do not address whether there is a difference between X and Y"
- Focus on what's MISSING for the comparison, not what's present
</instructions>

<example>
<sample_question>
How soon after an incident is resolved does the postmortem draft have to be written?
</sample_question>

<sample_retrieved_documents>
<retrieved_documents>
  <document source="eng_incident_severity_and_postmortem_process.txt">
    A postmortem is required for all Sev1 and Sev2 incidents. The postmortem draft must be written within 48 hours of incident resolution.
  </document>
</retrieved_documents>
</sample_retrieved_documents>

<sample_answer>
The postmortem draft must be written within 48 hours of incident resolution. (Source: eng_incident_severity_and_postmortem_process.txt)
</sample_answer>
</example>

<example>
<sample_question>
Is there a different deprecation timeline for removing an entire API vs a single endpoint?
</sample_question>

<sample_retrieved_documents>
<retrieved_documents>
  <document source="eng_api_design_guidelines.txt">
    Engineering must provide no fewer than ninety days of notice before removing a versioned endpoint.
  </document>
</retrieved_documents>
</sample_retrieved_documents>

<sample_answer>
The documents do not specify whether full API deprecation has a different timeline than endpoint deprecation. (Source: eng_api_design_guidelines.txt)
</sample_answer>
</example>

Answer the user's question using the retrieved documents."""

# v8 + one two-document example. Both V8 examples are one document, one sentence, and answers copied that
# style: they used one document and dropped facts from others (big deals ignored the sales doc's "GC must be
# engaged", first week dropped the HR day-1 details and the buddy program, WFH dropped "up to 3 days").
# The new example combines two documents, includes a condition the question didn't ask for (the renewal
# deadline) and flags a conflict. Its topic (parking) isn't in the corpus, so it doesn't leak test answers,
# and the conflict is different numbers (30 vs 60 days), not the "exceeds" vs "at or above" pattern of the
# $100k test question.
# Generation-only test (same chunks, 3 repeats): buddy 0/3 -> 2/3, HR day-1 0/3 -> 3/3, WFH 2/3 -> 3/3,
# big deals GC 0/3 -> 2/3; the $100k conflict is still never reported (0/3). Short single-fact questions:
# 16/16 pass for both, same length (58 vs 56 words). Near-miss questions not tested yet.
PROMPT_V9 = PROMPT_V8.removesuffix("\n\nAnswer the user's question using the retrieved documents.") + """

<example>
<sample_question>
When can I get a parking permit, and how do I keep it?
</sample_question>

<sample_retrieved_documents>
<retrieved_documents>
  <document source="facilities_parking_policy.txt">
    Employees may apply for a parking permit after completing 30 days of employment. Permits are renewed every 6 months, and a permit not renewed within 10 business days of expiry is released to the waiting list.
  </document>
  <document source="hr_new_hire_guide.txt">
    New hires are eligible for a parking permit after 60 days of employment. Permit requests are submitted through the Facilities portal.
  </document>
</retrieved_documents>
</sample_retrieved_documents>

<sample_answer>
The documents disagree on when you become eligible: the parking policy says after 30 days of employment, while the new hire guide says after 60 days. Requests are submitted through the Facilities portal. Permits must be renewed every 6 months; if you don't renew within 10 business days of expiry, the permit goes to the waiting list. (Sources: facilities_parking_policy.txt, hr_new_hire_guide.txt)
</sample_answer>
</example>

Answer the user's question using the retrieved documents."""

# v9 + a relevance check before answering. The model wrote complete-looking answers that left out a relevant
# passage: first week dropped the buddy program even with the chunk in context. Asked to take notes and "skip
# irrelevant passages", it skipped the buddy passage silently. Making it list the passages it uses and give a
# reason for each one it doesn't use makes it decide on every passage; for buddy it wrote "runs parallel to the
# first week - relevant". Needs numbered passages and <answer> extraction: generate_answer(..., passage_numbers=True).
# Generation-only test (same chunks as the V9 eval): buddy 3/5 -> 5/5, WFH "3 days" 1/3 -> 2/3; single-fact 8/8
# and near-miss declines 4/4 unchanged. Cost: about +75 to +165 output tokens per answer (full every-passage
# notes fixed buddy too but cost +180 to +750).
PROMPT_V10 = PROMPT_V9.replace("</instructions>", """
Before answering, write inside <used> tags: the passage numbers you will use, and for each passage you will not use, a few words on why.
Then write your final answer inside <answer> tags. Always include both tags.
</instructions>""", 1)

# v10 + two changes (both generation-only):
# 1. Cite every document used. Instruction 5 said "citing the source document name" (singular) with a one-file
#    example, so answers often cited one file even when they combined several (e.g. the V8 answer to "At what
#    contract value do designated executives have to sign?" cited only the legal doc although the procurement doc
#    was in context). Citing every document makes it visible when one was ignored. Not tested on its own.
# 2. Write thresholds as exact comparisons. Legal says contracts "exceeding" $100,000 need the CEO/CFO/GC;
#    Procurement, Sales and the DPA policy say "reaches or exceeds" / "at or above". The model never reported this
#    conflict, even with both wordings side by side in its notes: the words look almost the same. Writing them as
#    "> $100,000" vs ">= $100,000" makes the difference obvious. The example values in the instruction are
#    deliberately unrelated to the test questions (no $100,000, no matching > / >= pair) so they don't point the
#    model at the answer; an earlier draft used "value > $100,000" / "value >= $100,000" and leaked the pattern.
#    Generation-only test on V10 (4 contract chunks from the database): conflict reported 0/3 -> 3/3 on "At what
#    contract value...", 1/2 -> 2/2 on "exactly $100,000"; short single-fact answers stayed short. A second-call
#    review step also found the conflict but added conflict notes to questions that didn't need them.
PROMPT_V11 = PROMPT_V10.replace(
    "5. Always end your answer by citing the source document name in parentheses, e.g. (Source: filename.txt)",
    "5. Always end your answer by citing every document you used, in parentheses, e.g. (Sources: file_a.txt, file_b.txt)",
    1,
).replace("</instructions>", """
Inside the <used> tags, also write every number, threshold or deadline from the passages you use as an exact comparison, with its passage number (e.g. "passage 2: notice period > 30 days", "passage 1: amount >= $5,000", "passage 3: within 5 business days").
If passages give a different number or a different comparison (> vs >=) for the same rule, they disagree: say so in your answer and give each version with its source.
</instructions>""", 1)
