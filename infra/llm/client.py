"""infra/llm/client.py — 全系统唯一 LLM 出口

设计原则：
- **超时**：所有请求必须带 timeout（默认 180s，从 LLM_TIMEOUT 读）
- **重试**：指数退避 3 次，只重试幂等错误（timeout / 5xx / rate limit）
- **错误分类**：LLMTimeoutError / LLMRateLimitError / LLMAuthError / LLMContentError / LLMServerError
- **成本日志**：每次调用写 BOOKS/<project>/RUNTIME/cost_ledger.jsonl
- **零直连**：domain/ cli/ 严禁 `from openai import ...`，必须走这里

用法::

    from infra.llm.client import LLMClient, get_client

    client = get_client()  # 默认单例，从 env 读配置
    text = client.complete(
        prompt="...",
        role="review",  # 用 NF_MODEL_REVIEW 环境变量选模型
        temperature=0.6,
    )
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)
from tenacity import (
    RetryError,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 错误类型（domain/cli 层只需 catch 这些，不用碰 openai 库）
# ---------------------------------------------------------------------------
class LLMError(Exception):
    """所有 LLM 相关错误的基类。"""


class LLMTimeoutError(LLMError):
    """请求超时。可重试。"""


class LLMRateLimitError(LLMError):
    """限流。可重试（退避后）。"""


class LLMAuthError(LLMError):
    """认证失败。不可重试，配置问题。"""


class LLMContentError(LLMError):
    """请求内容不合法（400）。不可重试。"""


class LLMServerError(LLMError):
    """服务端 5xx。可重试。"""


# ---------------------------------------------------------------------------
# 模型选择（按 role 从环境变量读）
# ---------------------------------------------------------------------------
# 模型配置（config/models.yaml）
# ---------------------------------------------------------------------------
ROLE_ENV_MAP = {
    "draft": "NF_MODEL_DRAFT",
    "draft_quick": "NF_MODEL_DRAFT_QUICK",
    "draft_deep": "NF_MODEL_DRAFT_DEEP",
    "review": "NF_MODEL_REVIEW",
    "review_quick": "NF_MODEL_REVIEW_QUICK",
    "review_deep": "NF_MODEL_REVIEW_DEEP",
    "polish": "NF_MODEL_POLISH",
    "audit": "NF_MODEL_AUDIT",
    "reviser": "NF_MODEL_REVISER",
    "reaudit": "NF_MODEL_REAUDIT",
    "reflect": "NF_MODEL_REFLECT",
    "observer": "NF_MODEL_OBSERVER",
    "reflector": "NF_MODEL_REFLECTOR",
    "character": "NF_MODEL_CHARACTER",
    "character_drive": "NF_MODEL_CHARACTER_DRIVE",
    "layer_engine": "NF_MODEL_LAYER_ENGINE",
    "reasoning": "NF_MODEL_REASONING",
    "reader_behavior": "NF_MODEL_READER_BEHAVIOR",
    "reader_banger": "NF_MODEL_READER_BANGER",
    "intent": "NF_MODEL_INTENT",
    "chapter_card": "NF_MODEL_CHAPTER_CARD",
    "summarizer": "NF_MODEL_SUMMARIZER",
    "timeline": "NF_MODEL_TIMELINE",
    "anti_detect": "NF_MODEL_ANTI_DETECT",
    "reader_panel": "NF_MODEL_READER_PANEL",
    "plot_plan": "NF_MODEL_PLOT_PLAN",
}

_MODELS_CFG_CACHE: dict | None = None


def _load_models_config() -> dict:
    """加载 config/models.yaml，失败返回空 dict。"""
    global _MODELS_CFG_CACHE
    if _MODELS_CFG_CACHE is not None:
        return _MODELS_CFG_CACHE
    try:
        import yaml
        # 尝试从 NF_MODELS_CONFIG 或项目根/config/models.yaml
        cfg_path = os.getenv("NF_MODELS_CONFIG")
        if not cfg_path:
            # 从本文件位置往上找 config/models.yaml
            here = Path(__file__).resolve()
            for p in [here.parent.parent.parent, Path.cwd()]:
                candidate = p / "config" / "models.yaml"
                if candidate.exists():
                    cfg_path = str(candidate)
                    break
        if cfg_path and Path(cfg_path).exists():
            _MODELS_CFG_CACHE = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8")) or {}
        else:
            _MODELS_CFG_CACHE = {}
    except Exception as e:
        log.warning("models.yaml 加载失败: %s", e)
        _MODELS_CFG_CACHE = {}
    return _MODELS_CFG_CACHE


def resolve_model(role: str | None, override: str | None = None) -> str:
    """按 role 选模型：override > NF_MODEL_<ROLE> > models.yaml > LLM_MODEL。"""
    if override:
        return override
    if role and role in ROLE_ENV_MAP:
        env_val = os.getenv(ROLE_ENV_MAP[role])
        if env_val:
            return env_val
    # 从 models.yaml 读
    cfg = _load_models_config()
    roles = cfg.get("roles", {})
    if role and role in roles and roles[role].get("model"):
        return roles[role]["model"]
    default = os.getenv("LLM_MODEL")
    if not default:
        raise LLMAuthError(f"未配置模型：role={role} 在 models.yaml 无匹配，且未设 LLM_MODEL / NF_MODEL_<ROLE>")
    return default


def resolve_role_defaults(role: str | None) -> dict:
    """从 models.yaml 拉取 role 的默认参数：thinking / max_tokens / temperature。"""
    if not role:
        return {}
    cfg = _load_models_config()
    roles = cfg.get("roles", {})
    return roles.get(role, {})


# ---------------------------------------------------------------------------
# 成本日志
# ---------------------------------------------------------------------------
@dataclass
class CallRecord:
    ts: float
    model: str
    role: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_s: float
    success: bool
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _cost_ledger_path() -> Path | None:
    """成本日志落盘位置，None 表示关闭。"""
    if os.getenv("LLM_LOG_COST", "1") != "1":
        return None
    root = os.getenv("NF_COST_LEDGER")
    if root:
        return Path(root)
    proj = os.getenv("NF_PROJECT_ROOT", "./BOOKS")
    return Path(proj) / "_global" / "cost_ledger.jsonl"


def _log_cost(rec: CallRecord) -> None:
    path = _cost_ledger_path()
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec.__dict__, ensure_ascii=False) + "\n")
    except Exception as e:  # 日志失败不能拖垮主流程
        log.warning("cost ledger write failed: %s", e)


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
class LLMClient:
    """全系统唯一 LLM 出口。

    参数:
        base_url: API 端点（默认从 LLM_BASE_URL）
        api_key:  凭据（默认从 LLM_API_KEY）
        timeout:  单请求秒数（默认 LLM_TIMEOUT 或 180）
        max_retries: 指数退避次数（默认 LLM_MAX_RETRIES 或 3）
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.base_url = base_url or os.getenv("LLM_BASE_URL")
        self.api_key = api_key or os.getenv("LLM_API_KEY")
        if not self.api_key:
            raise LLMAuthError("未配置 LLM_API_KEY")
        self.timeout = timeout or float(os.getenv("LLM_TIMEOUT", "180"))
        self.max_retries = max_retries or int(os.getenv("LLM_MAX_RETRIES", "3"))
        self._openai = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=self.timeout)

    # ---- 公开 API -------------------------------------------------------
    def complete(
        self,
        prompt: str,
        *,
        role: str | None = None,
        model: str | None = None,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stop: list[str] | None = None,
        extra_messages: list[dict] | None = None,
    ) -> str:
        """一次性文本补全，返回 content 字符串。

        role 用于选模型；如需 reasoning_content 请用 `complete_full()`。
        """
        result = self.complete_full(
            prompt=prompt,
            role=role,
            model=model,
            system=system,
            temperature=temperature,
            max_tokens=max_tokens,
            stop=stop,
            extra_messages=extra_messages,
        )
        return result["content"]

    def complete_full(
        self,
        prompt: str,
        *,
        role: str | None = None,
        model: str | None = None,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stop: list[str] | None = None,
        extra_messages: list[dict] | None = None,
    ) -> dict[str, Any]:
        """返回 {content, reasoning_content, model, usage, finish_reason}.

        role_defaults 从 config/models.yaml 取，作为 max_tokens/temperature 兜底。
        thinking 由 role 配置决定，可用 NF_THINKING_<ROLE>=on|off 覆盖。
        """
        actual_model = resolve_model(role, model)
        # 应用 role 默认参数
        defaults = resolve_role_defaults(role)
        if max_tokens is None and defaults.get("max_tokens"):
            max_tokens = defaults["max_tokens"]
        # temperature 显式传参才优先；否则用 default
        if defaults.get("temperature") is not None and temperature == 0.7:
            temperature = defaults["temperature"]

        # thinking 开关：环境变量 > yaml > None
        thinking_env = os.getenv(f"NF_THINKING_{(role or '').upper()}")
        if thinking_env in ("on", "1", "true"):
            thinking_mode = "enabled"
        elif thinking_env in ("off", "0", "false"):
            thinking_mode = "disabled"
        elif "thinking" in defaults:
            thinking_mode = "enabled" if defaults["thinking"] else "disabled"
        else:
            thinking_mode = None

        messages: list[dict] = []
        if system:
            messages.append({"role": "system", "content": system})
        if extra_messages:
            messages.extend(extra_messages)
        messages.append({"role": "user", "content": prompt})

        # fallback 链：主模型失败时依次试 yaml 里的 fallback
        candidates = [actual_model]
        if role:
            candidates.extend(defaults.get("fallback", []) or [])
        last_err: Exception | None = None
        for idx, m in enumerate(candidates):
            try:
                return self._call_with_retry(
                    model=m,
                    role=role or "default",
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stop=stop,
                    thinking_mode=thinking_mode,
                )
            except (LLMError, LLMContentError) as e:
                last_err = e
                if idx + 1 < len(candidates):
                    log.warning("模型 %s 失败（%s），降级到 %s", m, type(e).__name__, candidates[idx + 1])
                    continue
                raise
        # 理论上不会到这里
        raise last_err or LLMError("all candidates failed")

    # ---- 内部 -----------------------------------------------------------
    def _call_with_retry(
        self,
        *,
        model: str,
        role: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int | None,
        stop: list[str] | None,
        thinking_mode: str | None = None,
    ) -> dict[str, Any]:
        retry_deco = retry(
            reraise=True,
            stop=stop_after_attempt(self.max_retries),
            wait=wait_exponential(multiplier=1, min=2, max=30),
            retry=retry_if_exception_type(
                (LLMTimeoutError, LLMRateLimitError, LLMServerError)
            ),
        )
        wrapped = retry_deco(self._call_once)
        try:
            return wrapped(model=model, role=role, messages=messages,
                           temperature=temperature, max_tokens=max_tokens, stop=stop,
                           thinking_mode=thinking_mode)
        except RetryError as e:
            raise e.last_attempt.exception() from e

    def _call_once(
        self,
        *,
        model: str,
        role: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int | None,
        stop: list[str] | None,
        thinking_mode: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.time()
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if stop:
            kwargs["stop"] = stop
        # 火山方舟 Agent Plan：thinking 参数控制推理模型的思考开关
        if thinking_mode in ("enabled", "disabled"):
            kwargs["extra_body"] = {"thinking": {"type": thinking_mode}}

        try:
            resp = self._openai.chat.completions.create(**kwargs)
        except APITimeoutError as e:
            self._audit(role, model, t0, ok=False, err=f"timeout: {e}")
            raise LLMTimeoutError(str(e)) from e
        except RateLimitError as e:
            self._audit(role, model, t0, ok=False, err=f"rate_limit: {e}")
            raise LLMRateLimitError(str(e)) from e
        except AuthenticationError as e:
            self._audit(role, model, t0, ok=False, err=f"auth: {e}")
            raise LLMAuthError(str(e)) from e
        except BadRequestError as e:
            self._audit(role, model, t0, ok=False, err=f"bad_request: {e}")
            raise LLMContentError(str(e)) from e
        except APIConnectionError as e:
            self._audit(role, model, t0, ok=False, err=f"conn: {e}")
            raise LLMServerError(str(e)) from e
        except APIError as e:
            status = getattr(e, "status_code", None)
            if status and 500 <= status < 600:
                self._audit(role, model, t0, ok=False, err=f"server_{status}: {e}")
                raise LLMServerError(str(e)) from e
            self._audit(role, model, t0, ok=False, err=f"api_{status}: {e}")
            raise LLMError(str(e)) from e

        choice = resp.choices[0]
        msg = choice.message
        content = msg.content or ""
        reasoning = getattr(msg, "reasoning_content", None) or ""
        usage = resp.usage
        rec = CallRecord(
            ts=t0,
            model=model,
            role=role,
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
            latency_s=round(time.time() - t0, 2),
            success=True,
        )
        _log_cost(rec)

        # 推理模型陷阱：max_tokens 被 reasoning_content 吃光，content 为空
        if not content.strip() and choice.finish_reason == "length":
            raise LLMContentError(
                f"{model} 返回空 content（finish_reason=length）——"
                f"很可能是推理模型把全部 {rec.completion_tokens} tokens 花在 reasoning_content 上。"
                f"请调高 max_tokens（当前 {kwargs.get('max_tokens')}），或换非推理模型。"
                f"reasoning 长度={len(reasoning)}"
            )
        if not content.strip():
            raise LLMContentError(
                f"{model} 返回空 content（finish_reason={choice.finish_reason}）。"
                f"reasoning 长度={len(reasoning)}"
            )
        return {
            "content": content,
            "reasoning_content": reasoning,
            "model": model,
            "finish_reason": choice.finish_reason,
            "usage": {
                "prompt_tokens": rec.prompt_tokens,
                "completion_tokens": rec.completion_tokens,
                "total_tokens": rec.total_tokens,
            },
            "latency_s": rec.latency_s,
        }

    def _audit(self, role: str, model: str, t0: float, ok: bool, err: str | None) -> None:
        _log_cost(CallRecord(
            ts=t0, model=model, role=role,
            prompt_tokens=0, completion_tokens=0, total_tokens=0,
            latency_s=round(time.time() - t0, 2),
            success=ok, error=err,
        ))


# ---------------------------------------------------------------------------
# 单例入口
# ---------------------------------------------------------------------------
_default_client: LLMClient | None = None


def get_client() -> LLMClient:
    """获取默认单例 LLMClient（从环境变量初始化）。"""
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client


def reset_client() -> None:
    """测试用：重置单例。"""
    global _default_client
    _default_client = None
