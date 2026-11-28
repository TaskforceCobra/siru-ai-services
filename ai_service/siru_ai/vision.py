"""Prescription photo -> draft reading with confidence per line (F10). The reading is always a draft:
it is stored as pending and a pharmacist verifies it. The image is not stored or logged by this service."""
import json

from . import llm

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["patient_name", "lines", "legible"],
    "properties": {
        "patient_name": {"type": "string", "description": "as written, or empty"},
        "legible": {"type": "boolean"},
        "lines": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["text", "medicine", "strength", "confidence"],
            "properties": {
                "text": {"type": "string", "description": "the line as written"},
                "medicine": {"type": "string", "description": "brand or generic name only"},
                "strength": {"type": "string", "description": "e.g. 500 mg, or empty"},
                "confidence": {"type": "number", "description": "0 to 1: how sure you are of this reading"}}}},
    },
}

PROMPT = ("Read this handwritten or printed prescription. Transcribe each medicine line exactly as written and "
          "give your confidence (0 to 1) that you read the medicine name correctly. Do not add, correct or "
          "infer medicines that are not written. If the image is not a prescription, return legible=false and no lines.")


async def read_prescription(image_b64: str | None, mime: str | None) -> dict:
    if not image_b64:
        return {"lines": [], "patient_name": "", "legible": False}
    msg = await llm.client().messages.create(
        model=llm.MODEL, max_tokens=2000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mime or "image/jpeg", "data": image_b64}},
            {"type": "text", "text": PROMPT}]}],
    )
    text = next(b.text for b in msg.content if b.type == "text")
    data = json.loads(text)
    for ln in data["lines"]:
        ln["confidence"] = max(0.0, min(1.0, float(ln["confidence"])))
    data["usage"] = llm.usage_of(llm.MODEL, msg.usage)
    return data
