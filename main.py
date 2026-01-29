import os
import re
import time
from typing import List, Optional, Literal, Dict, Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from dotenv import load_dotenv

load_dotenv()

# Optional LLM (OpenAI-compatible)
# pip install httpx
import httpx


# -----------------------------
# Config
# -----------------------------
APP_NAME = "boris_client_analyzer"
VERSION = "0.1.0"

# Decision thresholds (tweak later based on feedback)
THRESH_NO_GO = 40     # <= 40 => NO_GO
THRESH_ASK_MORE = 70  # 41..70 => ASK_MORE
# > 70 => GO

# LLM (optional)
LLM_ENABLED = os.getenv("BORIS_LLM_ENABLED", "0") == "1"
LLM_API_KEY = os.getenv("BORIS_LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("BORIS_LLM_BASE_URL", "https://api.openai.com/v1").strip()
LLM_MODEL = os.getenv("BORIS_LLM_MODEL", "gpt-4o-mini").strip()
LLM_TIMEOUT_S = float(os.getenv("BORIS_LLM_TIMEOUT_S", "12"))

# Safety: simple in-memory rate limit (per process)
REQ_PER_MIN = int(os.getenv("BORIS_REQ_PER_MIN", "60"))
_request_timestamps: List[float] = []


# -----------------------------
# FastAPI
# -----------------------------
app = FastAPI(title=APP_NAME, version=VERSION)

# CORS: allow your Vercel frontend + local dev
ALLOWED_ORIGINS = os.getenv("BORIS_CORS_ORIGINS", "http://localhost:3000").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# -----------------------------
# Models
# -----------------------------
Decision = Literal["GO", "NO_GO", "ASK_MORE"]

class AnalyzeRequest(BaseModel):
    message: str = Field(..., min_length=10, max_length=20000, description="Raw client message text")
    context: Optional[str] = Field(None, max_length=200, description="Optional context like 'web design freelance'")

    @field_validator("message")
    @classmethod
    def strip_message(cls, v: str) -> str:
        v = v.strip()
        # Normalize whitespace a bit
        v = re.sub(r"[ \t]+", " ", v)
        return v


class AnalyzeResponse(BaseModel):
    score: int = Field(..., ge=0, le=100)
    decision: Decision
    reasons: List[str] = Field(..., max_length=3)
    suggested_reply: str
    signals: List[str] = Field(default_factory=list)  # internal-ish, can be shown or hidden in UI
    meta: Dict[str, Any] = Field(default_factory=dict)  # for debugging (turn off in prod if you want)


# -----------------------------
# Helpers
# -----------------------------
def _rate_limit() -> None:
    """Very simple per-process rate limit to avoid accidental abuse."""
    now = time.time()
    # keep only last 60s
    while _request_timestamps and _request_timestamps[0] < now - 60:
        _request_timestamps.pop(0)
    if len(_request_timestamps) >= REQ_PER_MIN:
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Try again later.")
    _request_timestamps.append(now)


def _contains_money_amount(text: str) -> bool:
    """
    Returns True ONLY if a concrete amount or range is mentioned.
    Mentions like 'budget is tight' or 'not sure about budget' return False.
    """
    t = text.lower()

    patterns = [
        r"[$€£]\s?\d[\d,\.]*\b",                 # €500, $1,000
        r"\b\d[\d,\.]*\s?(chf|usd|eur|gbp)\b",   # 500 CHF
        r"\b\d+(\.\d+)?\s?k\b",                  # 1k, 2.5k
        r"\bbetween\s+\d+\s+and\s+\d+\b",        # between 500 and 1000
        r"\b\d+\s*-\s*\d+\b"                     # 500-1000
    ]

    return any(re.search(p, t) for p in patterns)
    
def _has_timeline(text: str) -> bool:
    t = text.lower()

    patterns = [
        # by/before/within 2 weeks
        r"\b(by|before|within)\s+\d+\s*(day|days|week|weeks|month|months)\b",

        # in 2 weeks
        r"\b(in)\s+\d+\s*(day|days|week|weeks|month|months)\b",

        # deadline in 2 weeks / deadline is 2 weeks / deadline: 2 weeks
        r"\bdeadline\s*(is|in|:)\s*\d+\s*(day|days|week|weeks|month|months)\b",

        # end of next week / next month
        r"\b(end of|next)\s+(week|month)\b",

        # in two weeks (word numbers)
        r"\b(in)\s+(one|two|three|four|five|six|seven|eight|nine|ten)\s*(day|days|week|weeks|month|months)\b",
    ]

    return any(re.search(p, t) for p in patterns)

def _detect_signals(message: str) -> Dict[str, Any]:
    """Extract signals and compute a raw risk score. Lower score = worse lead."""
    t = message.lower()

    # Keyword buckets (tweak later)
    urgency = [
        r"\basap\b", r"\burgent\b", r"\bimmediately\b", r"\btoday\b", r"\btomorrow\b", r"\byesterday\b",
        r"\bright away\b", r"\bdeadline is\b"
    ]
    minimization = [
        r"\bsimple\b", r"\beasy\b", r"\bquick\b", r"\bwon't take long\b", r"\bjust\b", r"\bsmall task\b"
    ]
    vague_scope = [
        r"\bnot sure\b", r"\bwe'll see\b", r"\bfigure it out\b", r"\bwhatever you recommend\b",
        r"\bsomething like\b", r"\bkind of\b", r"\bmaybe\b"
    ]
    free_or_exposure = [
        r"\bexposure\b", r"\bportfolio\b", r"\bfor free\b", r"\bunpaid\b", r"\brev share\b", r"\brevenue share\b"
    ]
    disrespect = [
        r"\bshould be cheap\b", r"\bneed a discount\b", r"\btoo expensive\b", r"\bany cheaper\b",
        r"\bmy previous freelancer\b", r"\bfix it quickly\b"
    ]
    excessive_calls = [
        r"\bquick call\b", r"\bjust 10 min\b", r"\bhop on a call\b", r"\bcall me\b"
    ]

    # Positive signals
    has_budget = _contains_money_amount(message)
    has_clear_goal = bool(re.search(r"\b(goal|objective|deliverable|outcome|we need|i need)\b", t))
    has_timeline = _has_timeline(message)


    # Count hits
    def count_hits(patterns: List[str]) -> int:
        return sum(1 for p in patterns if re.search(p, t))

    hits = {
        "urgency": count_hits(urgency),
        "minimization": count_hits(minimization),
        "vague_scope": count_hits(vague_scope),
        "free_or_exposure": count_hits(free_or_exposure),
        "disrespect": count_hits(disrespect),
        "excessive_calls": count_hits(excessive_calls),
    }

    # Base score starts at 75, then penalize
    score = 75

    # Penalize risky signals
    score -= hits["urgency"] * 8
    score -= hits["minimization"] * 7
    score -= hits["vague_scope"] * 6
    score -= hits["free_or_exposure"] * 20
    score -= hits["disrespect"] * 12
    score -= hits["excessive_calls"] * 3

    # Penalize missing structure
    if not has_budget:
        score -= 12
    if not has_clear_goal:
        score -= 8
    if not has_timeline:
        score -= 6

    # Clamp
    score = max(0, min(100, score))

    # Build human signals list
    signals: List[str] = []
    if not has_budget:
        signals.append("No budget mentioned")
    if hits["urgency"] > 0:
        signals.append("High urgency language (ASAP/urgent)")
    if hits["minimization"] > 0:
        signals.append("Minimizing effort ('simple', 'quick', 'just')")
    if hits["vague_scope"] > 0 or not has_clear_goal:
        signals.append("Vague scope / unclear goal")
    if not has_timeline:
        signals.append("No clear timeline")
    if hits["free_or_exposure"] > 0:
        signals.append("Free/exposure framing")
    if hits["disrespect"] > 0:
        signals.append("Price pressure / disrespect signals")
    if hits["excessive_calls"] > 0:
        signals.append("Early call pressure")

    return {
        "score": score,
        "hits": hits,
        "has_budget": has_budget,
        "has_clear_goal": has_clear_goal,
        "has_timeline": has_timeline,
        "signals": signals,
    }


def _decision_from_score(score: int) -> Decision:
    """
    Translates a numeric score into a clear business decision.
    Lower score = higher risk.
    """

    if score <= THRESH_NO_GO:
        # High risk, low signal quality
        return "NO_GO"

    if score <= THRESH_ASK_MORE:
        # Unclear but potentially salvageable
        return "ASK_MORE"

    # Good signal quality
    return "GO"


def _top_reasons_from_signals(signals: List[str], decision: Decision) -> List[str]:
    mapping = {
        "No budget mentioned": "No budget range",
        "Vague scope / unclear goal": "Unclear scope",
        "No clear timeline": "No timeline",
        "High urgency language (ASAP/urgent)": "High urgency",
        "Minimizing effort ('simple', 'quick', 'just')": "Effort minimized",
        "Free/exposure framing": "Free or exposure",
        "Price pressure / disrespect signals": "Price pressure"
    }

    reasons = []
    for s in signals:
        if s in mapping:
            reasons.append(mapping[s])

    if not reasons:
        reasons.append("Message looks structured")

    return reasons[:3]

def _template_reply(decision: Decision, context: Optional[str] = None) -> str:
    ctx = f" ({context})" if context else ""
    if decision == "NO_GO":
        return (
            "Thanks for reaching out. Based on what you shared, I don’t think I’m the right fit for this project.\n\n"
            "Wishing you the best finding someone suitable."
        )
    if decision == "ASK_MORE":
        return (
            "Thanks for reaching out. Before I can confirm if I’m a good fit, could you clarify:\n"
            "1) Your budget range\n"
            "2) Your target deadline\n"
            "3) The main deliverable/outcome you expect\n\n"
            "Once I have that, I can tell you the next steps." + ctx
        )
    # GO
    return (
        "Thanks for the details — this sounds like a good fit. Next step: a short call or a few quick questions to confirm scope, timeline, and budget.\n\n"
        "If you’re available, share 2–3 time slots and I’ll confirm."
    )


# -----------------------------
# Optional LLM refinement
# -----------------------------
async def _llm_refine(message: str, context: Optional[str], decision: Decision, score: int, signals: List[str]) -> Dict[str, Any]:
    """
    Calls an OpenAI-compatible chat completion endpoint to refine reasons + suggested reply.
    Returns dict with keys: reasons (list[str]), suggested_reply (str)
    """
    if not (LLM_ENABLED and LLM_API_KEY):
        return {}

    system = (
        "You are Boris, a strict business tool for freelancers and small agencies.\n"
        "You do NOT chat and do NOT explain yourself.\n"
        "You return ONLY valid JSON.\n"
        "No markdown. No filler text."
    )


    user = {
        "message": message,
        "context": context or "",
        "current_score": score,
        "current_decision": decision,
        "detected_signals": signals,
        "instructions": (
            "Refine the analysis WITHOUT changing the decision.\n"
            "Rules:\n"
            "- reasons: max 3 items\n"
            "- each reason: <= 10 words, concrete, no jargon\n"
            "- NO jokes, NO sarcasm, NO idioms\n"
            "- suggested_reply tone: firm, polite, professional\n"
            "- NO_GO: 2 sentences max, polite, final, no blame, no threats\n"
            "- ASK_MORE: EXACTLY 3 numbered questions (1–3)\n"
            "- GO: propose next step, concise\n"
        ),
    }

    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": str(user)},
        ],
        "temperature": 0.2,
    }

    url = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_S) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            return {}
        data = r.json()

    try:
        content = data["choices"][0]["message"]["content"]
        # Strict JSON parse without importing json? We'll import it.
        import json
        parsed = json.loads(content)
        reasons = parsed.get("reasons")
        reply = parsed.get("suggested_reply")
        if isinstance(reasons, list):
            reasons = [str(x)[:160] for x in reasons][:3]
        else:
            reasons = None
        if isinstance(reply, str):
            reply = reply.strip()[:3000]
        else:
            reply = None

        out: Dict[str, Any] = {}
        if reasons:
            out["reasons"] = reasons
        if reply:
            out["suggested_reply"] = reply
        return out
    except Exception:
        return {}


# -----------------------------
# Routes
# -----------------------------
@app.get("/health")
def health():
    return {"ok": True, "name": APP_NAME, "version": VERSION}


@app.post("/analyze", response_model=AnalyzeResponse)
async def analyze(req: AnalyzeRequest):
    _rate_limit()

    signals_pack = _detect_signals(req.message)
    score = int(signals_pack["score"])
    decision = _decision_from_score(score)

    signals = signals_pack["signals"]
    reasons = _top_reasons_from_signals(signals, decision)
    suggested_reply = _template_reply(decision, req.context)

    # Optional LLM refinement (invisible to user)
    refined = await _llm_refine(req.message, req.context, decision, score, signals)
    if refined.get("reasons"):
        reasons = refined["reasons"]
    if refined.get("suggested_reply"):
        suggested_reply = refined["suggested_reply"]

    return AnalyzeResponse(
        score=score,
        decision=decision,
        reasons=reasons[:3],
        suggested_reply=suggested_reply,
        signals=signals,  # you can hide this in the UI if you want
        meta={
            "hits": signals_pack["hits"],
            "has_budget": signals_pack["has_budget"],
            "has_clear_goal": signals_pack["has_clear_goal"],
            "has_timeline": signals_pack["has_timeline"],
            "llm_used": bool(refined),
        },
    )
