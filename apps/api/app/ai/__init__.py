"""AI configuration, consent, grounding, prompt assembly and provider adapters.

Configuration validates provider settings and exposes consent-bound fingerprints;
the service layer builds grounded prompts, previews them, invokes a configured
provider after consent and validates citations.
"""
