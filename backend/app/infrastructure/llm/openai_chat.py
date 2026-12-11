from __future__ import annotations

import base64
from collections.abc import Callable, Sequence

import httpx

from app.application.prompts import SYSTEM_PROMPT
from app.core.logging import get_logger
from app.core.net_tls import ssl_verify
from app.domain.models import SetupComponentStatus

log = get_logger("llm.openai")

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
# Pesquisa do Conselheiro (S5): host fixo, https. Nunca vem de configuração nem de resposta.
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
RESPONSES_TIMEOUT_S = 60.0
# Preço por milhão de tokens (entrada / saída): gpt-6-luna US$ 0,10 / 0,50;
# gpt-5.6-luna US$ 0,20 / 1,20; gpt-5.6-terra US$ 2 / 12.
# A interface traduz nome e explicação (models.* e modelHelp.*); aqui fica o nome curto de reserva.
DEFAULT_CLOUD_LLM_MODEL = "gpt-6-luna"
CLOUD_LLM_MODELS: tuple[tuple[str, str], ...] = (
    (DEFAULT_CLOUD_LLM_MODEL, "GPT-6 Luna — recomendado"),
    ("gpt-5.6-luna", "GPT-5.6 Luna"),
    ("gpt-5.6-terra", "GPT-5.6 Terra"),
)
# Modelos de chat que a OpenAI descontinuou (gpt-4o e gpt-4.1 desligam em 14/01/2027).
# Quem ainda tem um deles salvo passa para o equivalente atual sem precisar mexer em nada.
LEGACY_CLOUD_LLM_MODELS: dict[str, str] = {
    "gpt-4o-mini": DEFAULT_CLOUD_LLM_MODEL,
    "gpt-4.1-mini": DEFAULT_CLOUD_LLM_MODEL,
    "gpt-4.1-nano": DEFAULT_CLOUD_LLM_MODEL,
    "gpt-4o": "gpt-5.6-terra",
    "gpt-4.1": "gpt-5.6-terra",
}
# Modelos que aceitam `reasoning_effort: "none"`: respondem direto, como os gpt-4o faziam,
# e por isso ainda aceitam `temperature`. Os que sempre raciocinam recusam temperature.
_NO_REASONING_MODELS = frozenset(
    {"gpt-6-luna", "gpt-6-sol", "gpt-6.1-terra", "gpt-5.6-luna", "gpt-5.6-terra"}
)
_TUNING_PARAMS = ("temperature", "reasoning_effort", "response_format")


def normalize_cloud_llm_model(value: str | None) -> str:
    """Nome do modelo como fica salvo: vazio ou descontinuado vira o equivalente atual."""
    cleaned = (value or "").strip()
    if not cleaned:
        return DEFAULT_CLOUD_LLM_MODEL
    if cleaned in LEGACY_CLOUD_LLM_MODELS:
        return LEGACY_CLOUD_LLM_MODELS[cleaned]
    if cleaned.startswith("gpt-4"):
        return DEFAULT_CLOUD_LLM_MODEL
    return cleaned


def request_tuning(model: str) -> dict[str, object]:
    """Parâmetros de geração que cada família aceita no Chat Completions."""
    if model in _NO_REASONING_MODELS:
        return {"reasoning_effort": "none", "temperature": 0}
    if model.startswith(("gpt-5", "gpt-6")):
        # Raciocínio obrigatório: "low" segura custo e tempo da ata.
        return {"reasoning_effort": "low"}
    return {"temperature": 0}


class OpenAIChatEngine:
    """Gera as mesmas notas do motor local, usando a API OpenAI."""

    transport: httpx.AsyncBaseTransport | None = None  # só testes (httpx.MockTransport)

    def __init__(self, api_key: str = "", model: str = DEFAULT_CLOUD_LLM_MODEL) -> None:
        self.api_key = api_key
        self.model = normalize_cloud_llm_model(model)

    def set_model(self, model: str) -> None:
        self.model = normalize_cloud_llm_model(model)

    def is_ready(self) -> bool:
        return bool(self.api_key.strip())

    async def status_component(self) -> SetupComponentStatus:
        if self.is_ready():
            return SetupComponentStatus(
                status="ready",
                progress=100,
                message=f"API OpenAI pronta ({self.model})",
            )
        return SetupComponentStatus(
            status="missing",
            progress=0,
            message="Informe a chave da API OpenAI nas preferências",
        )

    async def ensure_ready(self, on_progress: Callable[[int, str], None] | None = None) -> None:
        if not self.is_ready():
            raise RuntimeError("Informe a chave da API OpenAI nas preferências.")
        if on_progress:
            on_progress(100, "API OpenAI pronta — sem download local")

    async def generate_json(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None, reasoning: str | None = None
    ) -> str:
        return await self._complete(
            prompt, system=system or SYSTEM_PROMPT, json_mode=True, max_tokens=max_tokens, reasoning=reasoning
        )

    async def generate_json_stream(
        self,
        prompt: str,
        on_token: Callable[[str], None],
        *,
        system: str | None = None,
    ) -> str:
        text = await self.generate_json(prompt, system=system)
        if text:
            on_token(text)
        return text

    async def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
        reasoning: str | None = None,
    ) -> str:
        return await self._complete(
            prompt, system=system or SYSTEM_PROMPT, json_mode=False, images=images, max_tokens=max_tokens,
            reasoning=reasoning,
        )

    async def generate_text_stream(
        self,
        prompt: str,
        on_token: Callable[[str], None],
        *,
        system: str | None = None,
        images: Sequence[bytes] | None = None,
        reasoning: str | None = None,
    ) -> str:
        text = await self.generate_text(prompt, system=system, images=images, reasoning=reasoning)
        if text:
            on_token(text)
        return text

    async def supports_images(self) -> bool:
        return True

    def build_body(
        self,
        prompt: str,
        *,
        system: str,
        json_mode: bool,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
        reasoning: str | None = None,
    ) -> dict[str, object]:
        user_content: object = prompt
        if images:
            # Foto do quadro ou print do slide junto da pergunta (formato multimodal da API).
            user_content = [{"type": "text", "text": prompt}] + [
                {"type": "image_url", "image_url": {"url": _data_url(item)}} for item in images
            ]
        body: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            **request_tuning(self.model),
        }
        if reasoning and "reasoning_effort" in body:
            # Chat ao vivo e pergunta para quem usa o app (CEO 2026-12-11): "low". Com raciocínio, sem temperature.
            body["reasoning_effort"] = reasoning
            if reasoning != "none":
                body.pop("temperature", None)
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if max_tokens is not None:
            # Chat Completions: max_tokens está obsoleto; max_completion_tokens conta também o raciocínio
            # (referência da API, lida em 2026-12-04).
            body["max_completion_tokens"] = max_tokens
        return body

    async def _complete(
        self,
        prompt: str,
        *,
        system: str,
        json_mode: bool,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
        reasoning: str | None = None,
    ) -> str:
        if not self.is_ready():
            raise RuntimeError("Informe a chave da API OpenAI nas preferências.")
        body = self.build_body(
            prompt, system=system, json_mode=json_mode, images=images, max_tokens=max_tokens, reasoning=reasoning
        )
        async with httpx.AsyncClient(timeout=180.0, verify=ssl_verify()) as client:
            for _attempt in range(len(_TUNING_PARAMS) + 1):
                response = await client.post(
                    OPENAI_CHAT_URL,
                    headers={"Authorization": f"Bearer {self.api_key.strip()}"},
                    json=body,
                )
                if response.status_code != 400:
                    break
                # Um modelo novo pode recusar um parâmetro de ajuste ("Unsupported parameter:
                # 'temperature'..."); tira só esse e tenta de novo em vez de perder a ata.
                rejected = _rejected_param(_error_detail(response), body)
                if not rejected:
                    break
                log.warning("openai chat model=%s rejected param=%s; retrying without it", self.model, rejected)
                body.pop(rejected)
        if response.status_code >= 400:
            detail = _error_detail(response)
            log.warning("openai chat failed status=%s", response.status_code)
            raise RuntimeError(detail)
        payload = response.json()
        choices = payload.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        return str(message.get("content") or "")


    async def responses(self, body: dict) -> dict:
        """Pesquisa do Conselheiro: POST no Responses API. Todo erro tem texto fixo (no máximo o código HTTP):
        nem a chave, nem o corpo enviado, nem o corpo recebido vão para a mensagem ou para o log."""
        if not self.is_ready():
            raise RuntimeError("OpenAI web search: no key")
        try:
            async with httpx.AsyncClient(
                timeout=RESPONSES_TIMEOUT_S, verify=ssl_verify(), transport=self.transport
            ) as client:
                response = await client.post(
                    OPENAI_RESPONSES_URL, headers={"Authorization": f"Bearer {self.api_key.strip()}"}, json=body
                )
        except httpx.HTTPError:
            raise RuntimeError("OpenAI web search: network error") from None
        if response.status_code >= 400:
            log.warning("openai responses failed status=%s", response.status_code)
            raise RuntimeError(f"OpenAI web search: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError("OpenAI web search: invalid JSON") from None
        if not isinstance(payload, dict):
            raise RuntimeError("OpenAI web search: invalid JSON")
        return payload


def _data_url(data: bytes) -> str:
    mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _rejected_param(detail: str, body: dict[str, object]) -> str | None:
    lowered = detail.lower()
    for name in _TUNING_PARAMS:
        if name in body and name in lowered:
            return name
    return None


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message") or "").strip()
            if message:
                return message
    except ValueError:
        pass
    return f"OpenAI recusou a geração (HTTP {response.status_code})."
