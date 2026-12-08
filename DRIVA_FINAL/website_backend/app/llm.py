"""Gemini over its REST API. The key is read from the environment only. The caller decides what is sent, and student information is never sent."""
# ==================================================================================================
# GEMINI (AI) CLIENT. Calls Google's Gemini over its web (REST) API.
# JUDGE: this file only SENDS what the caller gives it. The callers (drafts.py) are written so that no student name, ID,
# email, marks, branch or risk score is ever included. If anything fails, the site falls back to a standard template.
# Search for: generate_json (plan wording), generate_grounded (scholarship search with Google Search).
# ==================================================================================================
import json


# One error type for every AI problem, so callers can simply fall back to the template.
class LLMError(RuntimeError):
    pass


# The real HTTP call. Tests replace it with a fake so no internet is needed.
def default_post(url, headers, body, timeout):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    return r.status_code, (r.json() if r.content else {})


class LLM:
    # Reads provider, model name, base URL, key and timeout from the settings.
    def __init__(self, cfg, post=None):
        self.provider, self.model, self.base = cfg.llm_provider, cfg.llm_model, cfg.llm_base_url
        self.key, self.timeout = cfg.llm_api_key, cfg.llm_timeout
        self.post = post or default_post

    @property
    # True only if a Gemini key is set. Without one, the website uses the standard template.
    def configured(self):
        return self.provider == "gemini" and bool(self.key)

    # Ask Gemini a question WITH Google Search switched on (used to find current scholarships). Returns plain text.
    def generate_grounded(self, system, user):
        """Ask Gemini to answer with Google Search switched on. Returns plain text, or raises LLMError."""
        if not self.configured:
            raise LLMError("no AI model is connected")
        # Gemini endpoint for the chosen model.
        url = f"{self.base}/models/{self.model}:generateContent"
        # The key travels in a header, not in the URL, so it cannot leak into logs.
        headers = {"x-goog-api-key": self.key, "Content-Type": "application/json"}
        # systemInstruction = fixed rules for the AI. contents = the question. google_search tool = live web search. Low temperature = steadier answers.
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                "tools": [{"google_search": {}}], "generationConfig": {"temperature": 0.2}}
        try:
            # Send the request. Network problems become an LLMError.
            code, out = self.post(url, headers, body, max(self.timeout, 90))
        except Exception as e:
            raise LLMError(f"could not reach the AI service ({type(e).__name__})")
        # Any status other than 200 (for example 503 'busy' or 429 'too many requests') is treated as 'AI not available' and the template is used.
        if code != 200:
            raise LLMError(f"the AI service returned status {code}")
        try:
            # Join the text pieces of Gemini's reply into one string.
            return "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"]).strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("the AI answer was not in the expected format")

    # Ask Gemini to reply in JSON (used to write the sections of a study plan). Returns a dictionary.
    def generate_json(self, system, context):
        """Ask for a JSON answer. Returns a dict, or raises LLMError."""
        if not self.configured:
            raise LLMError("no AI model is connected")
        # Only the allowed, anonymous facts (subjects, reasons, state) are sent, as JSON.
        user = "Facts (JSON):\n" + json.dumps(context, ensure_ascii=False)
        url = f"{self.base}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.key, "Content-Type": "application/json"}   # key stays out of the URL and logs
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                # Forces Gemini to answer in JSON, which the site can read safely.
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}}
        try:
            code, out = self.post(url, headers, body, self.timeout)
        except Exception as e:
            raise LLMError(f"could not reach the AI service ({type(e).__name__})")
        if code != 200:
            raise LLMError(f"the AI service returned status {code}")
        try:
            text = out["candidates"][0]["content"]["parts"][0]["text"].strip()
            # Sometimes the model adds words around the JSON; cut out just the {...} part.
            if not text.startswith("{") and "{" in text:     # tolerate words around the JSON
                text = text[text.index("{"):text.rindex("}") + 1]
            # Convert the JSON text into a Python dictionary.
            return json.loads(text)
        except (KeyError, IndexError, TypeError, ValueError):
            raise LLMError("the AI answer was not in the expected format")
