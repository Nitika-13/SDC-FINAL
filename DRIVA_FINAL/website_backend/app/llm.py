"""Gemini over its REST API. The key is read from the environment only. The caller decides what is sent, and student information is never sent."""
import json


class LLMError(RuntimeError):
    pass


def default_post(url, headers, body, timeout):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    return r.status_code, (r.json() if r.content else {})


class LLM:
    def __init__(self, cfg, post=None):
        self.provider, self.model, self.base = cfg.llm_provider, cfg.llm_model, cfg.llm_base_url
        self.key, self.timeout = cfg.llm_api_key, cfg.llm_timeout
        self.post = post or default_post

    @property
    def configured(self):
        return self.provider == "gemini" and bool(self.key)

    def generate_grounded(self, system, user):
        """Ask Gemini to answer with Google Search switched on. Returns plain text, or raises LLMError."""
        if not self.configured:
            raise LLMError("no AI model is connected")
        url = f"{self.base}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.key, "Content-Type": "application/json"}
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                "tools": [{"google_search": {}}], "generationConfig": {"temperature": 0.2}}
        try:
            code, out = self.post(url, headers, body, max(self.timeout, 90))
        except Exception as e:
            raise LLMError(f"could not reach the AI service ({type(e).__name__})")
        if code != 200:
            raise LLMError(f"the AI service returned status {code}")
        try:
            return "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"]).strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("the AI answer was not in the expected format")

    def generate_json(self, system, context):
        """Ask for a JSON answer. Returns a dict, or raises LLMError."""
        if not self.configured:
            raise LLMError("no AI model is connected")
        user = "Facts (JSON):\n" + json.dumps(context, ensure_ascii=False)
        url = f"{self.base}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.key, "Content-Type": "application/json"}   # key stays out of the URL and logs
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}}
        try:
            code, out = self.post(url, headers, body, self.timeout)
        except Exception as e:
            raise LLMError(f"could not reach the AI service ({type(e).__name__})")
        if code != 200:
            raise LLMError(f"the AI service returned status {code}")
        try:
            text = out["candidates"][0]["content"]["parts"][0]["text"].strip()
            if not text.startswith("{") and "{" in text:     # tolerate words around the JSON
                text = text[text.index("{"):text.rindex("}") + 1]
            return json.loads(text)
        except (KeyError, IndexError, TypeError, ValueError):
            raise LLMError("the AI answer was not in the expected format")
