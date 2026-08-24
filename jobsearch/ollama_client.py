from __future__ import annotations

import json
import re
from typing import Any

import requests


class OllamaError(RuntimeError):
    """Raised when the local Ollama instance cannot satisfy an analysis request."""


class OllamaClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.trust_env = False

    def health(self) -> dict[str, Any]:
        try:
            response = self.session.get(f"{self.base_url}/api/tags", timeout=3)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            return {
                "ok": False,
                "base_url": self.base_url,
                "models": [],
                "error": str(exc),
            }

        models = [
            {
                "name": model.get("name"),
                "size": model.get("size"),
                "modified_at": model.get("modified_at"),
            }
            for model in payload.get("models", [])
        ]
        return {
            "ok": True,
            "base_url": self.base_url,
            "models": models,
            "error": None,
        }

    def generate_json(
        self,
        model: str,
        prompt: str,
        system: str,
        timeout: int = 120,
        num_ctx: int = 4096,
        num_predict: int = 450,
    ) -> dict[str, Any]:
        body = {
            "model": model,
            "system": system,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0.2,
                "num_ctx": num_ctx,
                "num_predict": num_predict,
            },
            "keep_alive": "10m",
        }
        try:
            response = self.session.post(f"{self.base_url}/api/generate", json=body, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise OllamaError(str(exc)) from exc

        text = payload.get("response", "")
        if not text:
            raise OllamaError("Ollama returned an empty response.")

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if not match:
                raise OllamaError("Ollama did not return valid JSON.")
            return json.loads(match.group(0))
