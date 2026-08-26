"""
utils/llm_client.py — Unified Multi-Provider LLM Client
=========================================================
Provides a consistent interface for text and multimodal generation across:
  - Azure OpenAI (via openai.AzureOpenAI)
  - Standard OpenAI (via openai.OpenAI)
  - Google Gemini (via google.genai)
"""

import base64
import json
import logging
import re
from pathlib import Path
from typing import Any

from config import settings

log = logging.getLogger(__name__)


class UnifiedLLMClient:
    """
    Dispatches generation requests to Azure OpenAI, OpenAI, or Google Gemini
    based on active configuration and credentials.
    """

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.provider = (provider or getattr(settings, "LLM_PROVIDER", "azure_openai" if settings.AZURE_OPENAI_API_KEY else "gemini")).lower()
        self.model = model
        self.api_key = api_key

        self._gemini_client = None
        self._openai_client = None
        self._azure_client = None

        if self.provider == "azure_openai" or (not provider and settings.AZURE_OPENAI_API_KEY):
            self.provider = "azure_openai"
            self.azure_endpoint = settings.AZURE_OPENAI_ENDPOINT.rstrip("/")
            self.azure_api_version = settings.AZURE_OPENAI_API_VERSION
            self.azure_api_key = self.api_key or settings.AZURE_OPENAI_API_KEY
            self.model = self.model or settings.AZURE_OPENAI_DEPLOYMENT_NAME
            try:
                from openai import AzureOpenAI
                self._azure_client = AzureOpenAI(
                    api_key=self.azure_api_key,
                    api_version=self.azure_api_version,
                    azure_endpoint=self.azure_endpoint,
                    timeout=300.0,
                    max_retries=3,
                )
            except (ImportError, ModuleNotFoundError):
                log.info("openai package not found; using built-in native REST HTTP transport.")
                self._azure_client = None
            log.info("UnifiedLLMClient: using Azure OpenAI (endpoint: %s, deployment: %s)", self.azure_endpoint, self.model)

        elif self.provider == "openai" or (not provider and settings.OPENAI_API_KEY):
            self.provider = "openai"
            self.openai_api_key = self.api_key or settings.OPENAI_API_KEY
            self.model = self.model or settings.OPENAI_MODEL
            try:
                from openai import OpenAI
                self._openai_client = OpenAI(
                    api_key=self.openai_api_key,
                    timeout=300.0,
                    max_retries=3,
                )
            except (ImportError, ModuleNotFoundError):
                log.info("openai package not found; using built-in native REST HTTP transport.")
                self._openai_client = None
            log.info("UnifiedLLMClient: using Standard OpenAI (model: %s)", self.model)

        else:
            self.provider = "gemini"
            from google import genai
            self._gemini_client = genai.Client(api_key=self.api_key or settings.GEMINI_API_KEY)
            self.model = self.model or settings.GEMINI_MODEL
            log.info("UnifiedLLMClient: using Google Gemini (model: %s)", self.model)

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        if self.provider == "azure_openai":
            if self._azure_client is not None:
                return self._call_openai_compatible(
                    client=self._azure_client,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    temperature=temperature,
                )
            else:
                return self._call_azure_rest(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    temperature=temperature,
                )
        elif self.provider == "openai":
            if self._openai_client is not None:
                return self._call_openai_compatible(
                    client=self._openai_client,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    temperature=temperature,
                )
            else:
                return self._call_openai_rest(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    temperature=temperature,
                )
        else:
            return self._call_gemini(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                image_bytes=image_bytes,
                mime_type=mime_type,
                temperature=temperature,
            )

    def _call_azure_rest(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        import time
        import urllib.request
        import urllib.error

        url = f"{self.azure_endpoint}/openai/deployments/{self.model}/chat/completions?api-version={self.azure_api_version}"
        headers = {
            "api-key": self.azure_api_key,
            "Content-Type": "application/json",
        }
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode("utf-8")
            user_content = [
                {"type": "text", "text": user_prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime_type};base64,{b64}",
                        "detail": "high",
                    },
                },
            ]
        else:
            user_content = user_prompt

        payload: dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": temperature,
            "max_completion_tokens": 16384,
        }

        # Attempt with httpx if available
        try:
            import httpx
            for attempt in range(1, 4):
                try:
                    log.debug("Azure OpenAI REST request via httpx (attempt %d/3)", attempt)
                    with httpx.Client(timeout=httpx.Timeout(connect=30.0, read=300.0, write=60.0, pool=60.0)) as client:
                        resp = client.post(url, headers=headers, json=payload)
                        if resp.status_code == 400 and "max_completion_tokens" in resp.text:
                            payload_compat = dict(payload)
                            del payload_compat["max_completion_tokens"]
                            payload_compat["max_tokens"] = 16384
                            resp = client.post(url, headers=headers, json=payload_compat)
                        resp.raise_for_status()
                        resp_json = resp.json()
                        raw_text = resp_json["choices"][0]["message"]["content"] or "{}"
                        return self._parse_json(raw_text)
                except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as exc:
                    if attempt == 3:
                        raise
                    sleep_time = attempt * 3
                    log.warning("Azure OpenAI httpx attempt %d failed (%s). Retrying in %ds...", attempt, exc, sleep_time)
                    time.sleep(sleep_time)
        except ImportError:
            pass

        # Fallback to urllib with retry loop
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                log.debug("Azure OpenAI REST request via urllib (attempt %d/3)", attempt)
                data_bytes = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=300) as resp:
                    resp_json = json.loads(resp.read().decode("utf-8"))
                    raw_text = resp_json["choices"][0]["message"]["content"] or "{}"
                    return self._parse_json(raw_text)
            except urllib.error.HTTPError as err:
                err_body = err.read().decode("utf-8")
                if "max_completion_tokens" in err_body:
                    payload_compat = dict(payload)
                    del payload_compat["max_completion_tokens"]
                    payload_compat["max_tokens"] = 16384
                    data_bytes2 = json.dumps(payload_compat).encode("utf-8")
                    req2 = urllib.request.Request(url, data=data_bytes2, headers=headers, method="POST")
                    with urllib.request.urlopen(req2, timeout=300) as resp2:
                        resp_json2 = json.loads(resp2.read().decode("utf-8"))
                        raw_text2 = resp_json2["choices"][0]["message"]["content"] or "{}"
                        return self._parse_json(raw_text2)
                last_err = RuntimeError(f"Azure OpenAI HTTP Error {err.code}: {err_body}")
                if attempt == 3:
                    raise last_err from err
            except (TimeoutError, Exception) as exc:
                last_err = exc
                if attempt == 3:
                    raise
                sleep_time = attempt * 3
                log.warning("Azure OpenAI urllib attempt %d failed (%s). Retrying in %ds...", attempt, exc, sleep_time)
                time.sleep(sleep_time)

        if last_err:
            raise last_err
        return {}

    def _call_openai_rest(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        import urllib.request
        import urllib.error

        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.openai_api_key}",
            "Content-Type": "application/json",
        }
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode("utf-8")
            user_content = [
                {"type": "text", "text": user_prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime_type};base64,{b64}",
                        "detail": "high",
                    },
                },
            ]
        else:
            user_content = user_prompt

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": temperature,
            "max_completion_tokens": 16384,
        }

        data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                raw_text = resp_json["choices"][0]["message"]["content"] or "{}"
                return self._parse_json(raw_text)
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8")
            if "max_completion_tokens" in err_body:
                del payload["max_completion_tokens"]
                payload["max_tokens"] = 16384
                req2 = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
                with urllib.request.urlopen(req2, timeout=180) as resp2:
                    resp_json2 = json.loads(resp2.read().decode("utf-8"))
                    raw_text2 = resp_json2["choices"][0]["message"]["content"] or "{}"
                    return self._parse_json(raw_text2)
            raise RuntimeError(f"OpenAI HTTP Error {err.code}: {err_body}") from err

    def _call_openai_compatible(
        self,
        client: Any,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode("utf-8")
            user_content = [
                {"type": "text", "text": user_prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime_type};base64,{b64}",
                        "detail": "high"
                    }
                }
            ]
        else:
            user_content = user_prompt

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ]

        import time
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            try:
                try:
                    resp = client.chat.completions.create(
                        model=self.model,
                        messages=messages,
                        response_format={"type": "json_object"},
                        temperature=temperature,
                        max_completion_tokens=16384,
                        timeout=300.0,
                    )
                except Exception as exc:
                    err_msg = str(exc).lower()
                    if "max_completion_tokens" in err_msg or "unsupported parameter" in err_msg:
                        resp = client.chat.completions.create(
                            model=self.model,
                            messages=messages,
                            response_format={"type": "json_object"},
                            temperature=temperature,
                            max_tokens=16384,
                            timeout=300.0,
                        )
                    else:
                        raise
                raw_text = resp.choices[0].message.content or "{}"
                return self._parse_json(raw_text)
            except Exception as exc:
                last_exc = exc
                if attempt == 3:
                    raise
                sleep_time = attempt * 3
                log.warning("LLM API attempt %d failed (%s). Retrying in %ds...", attempt, exc, sleep_time)
                time.sleep(sleep_time)

        if last_exc:
            raise last_exc
        return {}

    def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/jpeg",
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        from google.genai import types as genai_types
        contents_parts: list[Any] = []
        if image_bytes:
            contents_parts.append(genai_types.Part.from_bytes(data=image_bytes, mime_type=mime_type))
        contents_parts.append(user_prompt)

        resp = self._gemini_client.models.generate_content(
            model=self.model,
            contents=contents_parts,
            config=genai_types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=temperature,
            ),
        )
        raw_text = resp.text.strip() if resp and resp.text else "{}"
        return self._parse_json(raw_text)

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any]:
        text = text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        cleaned = text
        if cleaned.count('"') % 2 != 0:
            cleaned += '"'
        open_curly = cleaned.count('{') - cleaned.count('}')
        open_square = cleaned.count('[') - cleaned.count(']')
        if open_square > 0:
            cleaned += ']' * open_square
        if open_curly > 0:
            cleaned += '}' * open_curly

        try:
            return json.loads(cleaned)
        except Exception:
            pass

        m = re.search(r'(\{[\s\S]*\})', text)
        if m:
            cand = m.group(1)
            if cand.count('"') % 2 != 0:
                cand += '"'
            c_curly = cand.count('{') - cand.count('}')
            c_square = cand.count('[') - cand.count(']')
            if c_square > 0:
                cand += ']' * c_square
            if c_curly > 0:
                cand += '}' * c_curly
            try:
                return json.loads(cand)
            except Exception:
                pass

        raise ValueError(f"Invalid JSON response from LLM: {text[:200]}")
