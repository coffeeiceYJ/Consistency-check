"""Replaceable JSON and embedding providers; bounded retry and sanitized audit."""
import json
import hashlib
import math
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .contracts import ContractError, validate, utc_now
from .vendor.model_client import JSONModelClient, ModelError


def provider_failure(exc):
    """Expose only allowlisted diagnostics, never a provider body or exception text."""
    raw = getattr(exc, 'diagnostic', {})
    kinds = {'model_error', 'http_error', 'timeout', 'transport_error', 'invalid_json',
             'blank_content', 'truncated_output', 'incomplete_output', 'response_schema', 'response_too_large'}
    kind = raw.get('failure_kind')
    diagnostic = {'failure_kind': kind if kind in kinds else 'model_error'}
    status = raw.get('http_status')
    if type(status) is int and 100 <= status <= 599:
        diagnostic['http_status'] = status
    else:
        status = None
    if raw.get('finish_reason') in ('length', 'content_filter', 'tool_calls', 'stop'):
        diagnostic['finish_reason'] = raw['finish_reason']
    explanations = {400: '请求格式被 API 拒绝，请检查服务配置',
                    401: 'API 密钥无效或已失效，请检查服务端密钥',
                    402: 'API 账户余额不足，请充值后重试',
                    403: 'API 拒绝访问，请检查账户权限',
                    404: 'API 地址或模型不存在，请检查服务配置',
                    413: '请求内容过大，请缩小需求或模型范围',
                    422: 'API 请求参数无效，请检查服务配置',
                    429: 'API 请求限流，请稍后重试'}
    messages = {'timeout': 'API 请求超时，请稍后重试',
                'transport_error': '无法连接 API，请检查网络连接',
                'invalid_json': 'API 返回了无效 JSON',
                'blank_content': 'API 返回内容为空',
                'truncated_output': 'API 输出达到长度上限，本阶段未完成',
                'incomplete_output': 'API 输出未完成',
                'response_schema': 'API 响应格式无效',
                'response_too_large': 'API 响应超过大小限制'}
    message = ('HTTP '+str(status)+'：'+explanations.get(status, 'API 服务请求失败')) if status else messages.get(kind, 'provider request failed')
    retryable = kind != 'truncated_output' and not (status and 400 <= status < 500 and status not in (408, 409, 425, 429))
    return message, diagnostic, retryable


class StageFailure(ContractError):
    """A safe, typed stage failure lets callers shrink a truncated batch."""
    def __init__(self, stage, attempts, error, diagnostic):
        super().__init__(f"Stage {stage} failed after {attempts} attempts: {error}")
        self.stage, self.attempts, self.diagnostic = stage, attempts, dict(diagnostic)


class CallBudgetExceeded(ModelError):
    """No more provider calls are available for the current stage."""


class StageRunner:
    def __init__(self, client, retries=2, max_calls=100, audit=None, cache_directory=None):
        if type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError("retries must be between 0 and 5")
        if type(max_calls) is not int or max_calls < 1:
            raise ValueError("max_calls must be positive")
        self.client, self.retries, self.max_calls = client, retries, max_calls
        self.audit = audit if audit is not None else []
        self.calls = 0
        self.on_progress = None
        self.cache_directory = Path(cache_directory) if cache_directory is not None else None

    def progress(self, stage, status):
        if self.on_progress:
            self.on_progress({'stage':stage,'status':status,'calls':self.calls,'max_calls':self.max_calls})

    def run(self, stage, payload, schema, verify=None, *, call_ceiling=None, response_schema=None,
            retry_validation=True):
        prompt_path = Path(__file__).with_name("prompts") / (stage + ".md")
        system = prompt_path.read_text(encoding="utf-8")
        validation_schema = schema if response_schema is None else response_schema
        cache_path = None
        provenance = getattr(self.client,'provenance',{})
        if self.cache_directory is not None:
            identity={k:provenance.get(k) for k in ('mode','client','model','thinking_mode')}
            identity['endpoint']=getattr(self.client,'endpoint',None)
            signature=json.dumps({'stage':stage,'system':system,'input':payload,'schema':schema,'provider':identity},
                ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
            cache_path=self.cache_directory/(hashlib.sha256(signature.encode('utf-8')).hexdigest()+'.json')
            try:
                if 0<=time.time()-cache_path.stat().st_mtime<=3600 and cache_path.stat().st_size<=8*1024*1024:
                    cached=json.loads(cache_path.read_text(encoding='utf-8'))
                    validate(validation_schema,cached)
                    if verify:verify(cached)
                    self.audit.append({'time':utc_now(),'event':'llm_stage','stage':stage,'attempt':0,
                        'status':'completed','mode':provenance.get('mode','injected-client'),'model':provenance.get('model'),
                        'cached':True,'usage':{}})
                    self.progress(stage,'cached')
                    return cached
            except (OSError,ValueError,ContractError):
                pass
        ceiling = self.max_calls if call_ceiling is None else min(self.max_calls, call_ceiling)
        error, diagnostic = None, {}
        for attempt in range(self.retries + 1):
            if self.calls >= ceiling:
                raise CallBudgetExceeded("LLM call budget exceeded")
            self.calls += 1
            self.progress(stage,'running')
            try:
                usage_before = dict(getattr(self.client, 'usage', {}))
                request = {"input": payload, "output_schema": schema}
                if error:
                    request["repair"] = "Previous output failed validation: " + error
                result = self.client.complete(system, request)
                validate(validation_schema, result)
                if verify:
                    verify(result)
                provenance = getattr(self.client, 'provenance', {})
                usage = {k: v-usage_before.get(k, 0) for k,v in getattr(self.client, 'usage', {}).items()}
                self.audit.append({"time": utc_now(), "event": "llm_stage", "stage": stage,
                                   "attempt": attempt + 1, "status": "completed",
                                   "mode": provenance.get('mode', 'injected-client'),
                                   "model": provenance.get('model'), "usage": usage, "cached":False})
                if cache_path is not None:
                    try:
                        cache_path.parent.mkdir(parents=True,exist_ok=True)
                        temporary=cache_path.with_suffix('.tmp')
                        temporary.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),encoding='utf-8')
                        os.replace(temporary,cache_path)
                    except OSError:
                        pass
                self.progress(stage,'completed')
                return result
            except (ContractError, ModelError) as exc:
                # Contract errors only describe structural constraints/IDs, never
                # request headers or the provider's raw error response.
                diagnostic, retryable = {}, True
                if isinstance(exc, ModelError):
                    error, diagnostic, retryable = provider_failure(exc)
                else:
                    error = str(exc)
                    diagnostic['validation_error'] = error
                    retryable = retry_validation
                self.audit.append({"time": utc_now(), "event": "llm_stage", "stage": stage,
                                   "attempt": attempt + 1, "status": "failed",
                                   "kind": type(exc).__name__, **diagnostic,
                                   "usage": {k:v-usage_before.get(k,0) for k,v in getattr(self.client,'usage',{}).items()}})
                self.progress(stage,'failed')
                if not retryable:
                    break
                if attempt < self.retries and isinstance(exc, ModelError):
                    time.sleep(min(.5 * 2**attempt, 2))
        raise StageFailure(stage, attempt + 1, error, diagnostic)


def validate_vectors(vectors, count):
    if not isinstance(vectors, list) or len(vectors) != count:
        raise ContractError("Embedding count mismatch")
    size = None
    for vec in vectors:
        if not isinstance(vec, list) or not vec:
            raise ContractError("Empty embedding vector")
        size = size or len(vec)
        if len(vec) != size or any(type(x) not in (int, float) or not math.isfinite(x) for x in vec):
            raise ContractError("Invalid embedding dimension or nonfinite values")
        if not any(vec):
            raise ContractError("Zero embedding vector")
    return vectors


class RemoteEmbedder:
    name = "remote-embedding"

    def __init__(self, endpoint, model, key_env="EMBEDDING_API_KEY", timeout=120, retries=2, key=None):
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Embedding endpoint requires HTTPS without credentials/query/fragment")
        self.endpoint, self.model = endpoint, model
        self._key = key or os.environ.get(key_env)
        if not self._key:
            raise ValueError("Missing embedding credential in " + key_env)
        if not 0 < timeout <= 3600 or type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError("Invalid embedding timeout/retries")
        self.timeout, self.retries = timeout, retries

    def embed(self, texts):
        if not texts:
            return []
        output = []
        for begin in range(0, len(texts), 64):
            batch = texts[begin:begin+64]
            for attempt in range(self.retries + 1):
                try:
                    request = urllib.request.Request(self.endpoint,
                        data=json.dumps({"model": self.model, "input": batch}).encode(),
                        headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._key})
                    with urllib.request.urlopen(request, timeout=self.timeout) as response:
                        raw = response.read(16 * 1024 * 1024 + 1)
                    if len(raw) > 16 * 1024 * 1024:
                        raise ContractError("Embedding response too large")
                    data = json.loads(raw)["data"]
                    if sorted(x["index"] for x in data) != list(range(len(batch))):
                        raise ContractError("Embedding indices invalid")
                    vecs = [x["embedding"] for x in sorted(data, key=lambda x: x["index"])]
                    output.extend(validate_vectors(vecs, len(batch)))
                    break
                except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
                    if attempt == self.retries:
                        raise ContractError("Embedding request/response failed: " + type(exc).__name__) from None
                    time.sleep(min(.5 * 2**attempt, 2))
        return validate_vectors(output, len(texts))


class LexicalEmbedder:
    """Offline token/character n-gram vectors, explicitly NOT learned embeddings.

    Fits a joint vocabulary per retrieval call. Supports Chinese and Latin text;
    used for deterministic smoke tests and a disclosed offline fallback only.
    """
    name = "offline-lexical-vectors"

    def embed(self, texts):
        bags = []
        for text in texts:
            words = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]", text.casefold())
            words += [words[i] + words[i+1] for i in range(len(words)-1)]
            bags.append(words or ["<empty>"])
        vocabulary = {w: i for i, w in enumerate(sorted({w for bag in bags for w in bag}))}
        vectors = []
        for bag in bags:
            vec = [0.] * len(vocabulary)
            for word in bag:
                vec[vocabulary[word]] += 1
            vectors.append(vec)
        return vectors


def configured_runner(audit=None, cache_directory=None):
    client = JSONModelClient(
        endpoint=os.environ.get("LLM_ENDPOINT", "https://api.deepseek.com/chat/completions"),
        model=os.environ.get("LLM_MODEL", "deepseek-flash"),
        key_env=os.environ.get("LLM_KEY_ENV", "DEEPSEEK_API_KEY"),
        timeout=float(os.environ.get("LLM_TIMEOUT", "120")),
        max_tokens=int(os.environ.get("LLM_MAX_TOKENS", "10000")))
    return StageRunner(client, max_calls=int(os.environ.get("LLM_MAX_CALLS", "100")), audit=audit, cache_directory=cache_directory)


def configured_embedder(offline=False):
    if offline:
        return LexicalEmbedder()
    endpoint, model = os.environ.get("EMBEDDING_ENDPOINT"), os.environ.get("EMBEDDING_MODEL")
    if not endpoint or not model:
        raise ValueError("Set EMBEDDING_ENDPOINT and EMBEDDING_MODEL, or explicitly select --offline")
    return RemoteEmbedder(endpoint, model, os.environ.get("EMBEDDING_KEY_ENV", "EMBEDDING_API_KEY"))
