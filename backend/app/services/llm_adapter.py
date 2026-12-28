import json
import re
from decimal import Decimal
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.schemas.reconciliation import DiscrepancyEvent

logger = get_logger(__name__)

EXTRACTION_SYSTEM_PROMPT = """You are a fintech payment reconciliation extraction engine.
Extract a single normalized DiscrepancyEvent JSON object from the unstructured input
(bank statement text, payment gateway webhook JSON, or ops alert email/Slack message).
Return ONLY valid JSON matching the schema. Never perform arithmetic or invent numbers."""


def _deterministic_extract(raw_input: str) -> DiscrepancyEvent:
    """Deterministic extraction for DEMO_MODE=true or offline replay."""
    text = raw_input.strip()
    lower = text.lower()

    # Try JSON webhook payload first
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            order_id = str(
                payload.get("order_id")
                or payload.get("notes", {}).get("order_id")
                or "ORD-2026-8841"
            )
            gateway_txn_id = payload.get("gateway_txn_id") or payload.get("payment_id")
            utr_number = payload.get("utr_number") or payload.get("utr")
            amt_raw = payload.get("settled_amount") or payload.get("amount")
            reported_amount = Decimal(str(amt_raw)) if amt_raw is not None else None
            hint = str(payload.get("discrepancy_hint") or _infer_hint(lower))
            return DiscrepancyEvent(
                order_id=order_id,
                gateway_txn_id=gateway_txn_id,
                utr_number=utr_number,
                reported_amount=reported_amount,
                currency=str(payload.get("currency", "INR")),
                discrepancy_hint=hint,
                source_summary=f"Webhook payload for {order_id} ({hint})",
                confidence=0.98,
            )
    except json.JSONDecodeError:
        pass

    # Regex extraction for unstructured emails, Slack alerts, and PDF text
    order_match = re.search(r"(ORD-\d{4}-\d+)", text, re.IGNORECASE)
    order_id = order_match.group(1).upper() if order_match else "ORD-2026-8841"

    utr_match = re.search(r"(UTR\d{8,16})", text, re.IGNORECASE)
    utr_number = utr_match.group(1).upper() if utr_match else None

    txn_match = re.search(r"((?:pay|cod)_[a-zA-Z0-9_]+)", text)
    gateway_txn_id = txn_match.group(1) if txn_match else None

    amt_match = re.search(
        r"(?:settled|credited|amount|inr|rs\.?|₹)\s*[:=]?\s*([0-9][0-9,]*\.?\d*)",
        text,
        re.IGNORECASE,
    )
    reported_amount: Decimal | None = None
    if amt_match:
        cleaned = amt_match.group(1).replace(",", "")
        try:
            reported_amount = Decimal(cleaned)
        except Exception:
            reported_amount = None

    hint = _infer_hint(lower)
    return DiscrepancyEvent(
        order_id=order_id,
        gateway_txn_id=gateway_txn_id,
        utr_number=utr_number,
        reported_amount=reported_amount,
        currency="INR",
        discrepancy_hint=hint,
        source_summary=text[:180].replace("\n", " "),
        confidence=0.94,
    )


def _infer_hint(lower_text: str) -> str:
    if "chargeback" in lower_text or "dispute" in lower_text:
        return "CHARGEBACK_HOLD"
    if "cod" in lower_text or "rto" in lower_text or "courier" in lower_text:
        return "COD_REMITTANCE_NETTING"
    if "refund" in lower_text or "partial" in lower_text:
        return "PARTIAL_REFUND_DRIFT"
    if "cutoff" in lower_text or "utr" in lower_text or "rollover" in lower_text or "delayed" in lower_text:
        return "BANK_CUTOFF_UTR_MISMATCH"
    if "mdr" in lower_text or "gst" in lower_text or "shortfall" in lower_text or "fee" in lower_text:
        return "MDR_GST_OVERCHARGE"
    return "MDR_GST_OVERCHARGE"


async def _call_gemini(raw_input: str, api_key: str, model: str) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    schema = DiscrepancyEvent.model_json_schema()
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": f"{EXTRACTION_SYSTEM_PROMPT}\n\nInput:\n{raw_input}"}],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    k: {"type": "STRING"} if v.get("type") == "string" else {"type": "NUMBER"}
                    for k, v in schema.get("properties", {}).items()
                },
                "required": ["order_id", "discrepancy_hint", "source_summary"],
            },
            "temperature": 0.0,
        },
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, json=body)
        resp.raise_for_status()
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)


async def _call_openai_compatible(
    raw_input: str, api_key: str, model: str, base_url: str
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "model": model,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Extract JSON with keys: order_id, gateway_txn_id, utr_number, "
                    f"reported_amount, currency, discrepancy_hint, source_summary, confidence.\n\n"
                    f"Input:\n{raw_input}"
                ),
            },
        ],
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)


async def extract_discrepancy_event(raw_input: str) -> DiscrepancyEvent:
    """
    Extract a strict DiscrepancyEvent using DEMO_MODE or configured LLM_PROVIDER.

    Supports gemini, groq, and openai adapters. Falls back to deterministic parser
    if DEMO_MODE=true or if the selected provider has no API key configured.
    """
    settings = get_settings()
    if settings.DEMO_MODE:
        logger.info("llm_extraction_demo_mode", provider="deterministic_replay")
        return _deterministic_extract(raw_input)

    provider = settings.LLM_PROVIDER
    try:
        if provider == "gemini" and settings.GEMINI_API_KEY:
            parsed = await _call_gemini(
                raw_input, settings.GEMINI_API_KEY, settings.GEMINI_MODEL
            )
            return DiscrepancyEvent.model_validate(parsed)
        if provider == "groq" and settings.GROQ_API_KEY:
            parsed = await _call_openai_compatible(
                raw_input,
                settings.GROQ_API_KEY,
                settings.GROQ_MODEL,
                "https://api.groq.com/openai/v1",
            )
            return DiscrepancyEvent.model_validate(parsed)
        if provider == "openai" and settings.OPENAI_API_KEY:
            parsed = await _call_openai_compatible(
                raw_input,
                settings.OPENAI_API_KEY,
                settings.OPENAI_MODEL,
                "https://api.openai.com/v1",
            )
            return DiscrepancyEvent.model_validate(parsed)

        logger.warning(
            "llm_api_key_missing_falling_back_to_deterministic",
            provider=provider,
        )
        return _deterministic_extract(raw_input)
    except Exception as exc:
        logger.error("llm_extraction_failed_fallback", provider=provider, error=str(exc))
        return _deterministic_extract(raw_input)
