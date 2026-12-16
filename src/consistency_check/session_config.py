"""Verify a provider before activating process-only credentials."""
import os
from urllib.parse import urlparse

from .contracts import ContractError
from .providers import RemoteEmbedder, provider_failure
from .store import log
from .vendor.model_client import JSONModelClient, ModelError

PRESETS = {
    'siliconflow': {'endpoint': 'https://api.siliconflow.cn/v1/chat/completions',
                    'model': 'deepseek-ai/DeepSeek-V4-Flash',
                    'embedding_endpoint': 'https://api.siliconflow.cn/v1/embeddings', 'embedding_model': 'BAAI/bge-m3'},
    'deepseek': {'endpoint': 'https://api.deepseek.com/chat/completions', 'model': 'deepseek-flash',
                 'embedding_endpoint': '', 'embedding_model': ''}}


def public_provider():
    endpoint = os.environ.get('LLM_ENDPOINT', '')
    provider = next((name for name, preset in PRESETS.items() if preset['endpoint'] == endpoint), '')
    parsed = urlparse(endpoint)
    safe_endpoint = endpoint if parsed.scheme == 'https' and not (parsed.username or parsed.password or parsed.query or parsed.fragment) else ''
    return {'provider': provider, 'endpoint': safe_endpoint, 'model': os.environ.get('LLM_MODEL', ''),
            'embedding_model': os.environ.get('EMBEDDING_MODEL', '')}


def configure_provider(state, data):
    provider = data.get('provider')
    if provider not in PRESETS:
        raise ContractError('请选择硅基流动或 DeepSeek 官方服务')
    preset = PRESETS[provider]
    key, model = data.get('api_key'), data.get('model', preset['model'])
    embedding, embedding_model = data.get('embedding', False), data.get('embedding_model', preset['embedding_model'])
    if not isinstance(key, str) or not key.strip() or len(key) > 8192 or any(c.isspace() for c in key):
        raise ContractError('请填写所选平台的 API 密钥，密钥不能包含空白字符')
    if not isinstance(model, str) or not model.strip() or len(model) > 256 or any(c.isspace() for c in model):
        raise ContractError('请填写完整的模型名称')
    if type(embedding) is not bool or (embedding and (not preset['embedding_endpoint'] or not isinstance(embedding_model, str) or not embedding_model.strip() or len(embedding_model) > 256 or any(c.isspace() for c in embedding_model))):
        raise ContractError('请填写可用的 Embedding 模型；DeepSeek 官方接口不提供此项')
    client = JSONModelClient(preset['endpoint'], model, key=key, timeout=180, max_tokens=8192)
    try:
        result = client.complete('Return ONLY this JSON object: {"ok":true}.', {'task': 'connection verification'})
        if result != {'ok': True}:
            raise ContractError('API 返回未通过 JSON 连接验证，原配置未修改')
        if embedding:
            RemoteEmbedder(preset['embedding_endpoint'], embedding_model, key=key, timeout=60, retries=0).embed(['连接测试'])
    except ModelError as exc:
        message, diagnostic, _ = provider_failure(exc)
        log(state, 'provider_connection_failed', provider=provider, **diagnostic)
        raise ContractError('API 连接验证失败：'+message) from None
    os.environ.update(LLM_ENDPOINT=preset['endpoint'], LLM_MODEL=model, LLM_KEY_ENV='CONSISTENCY_SESSION_LLM_KEY',
                      CONSISTENCY_SESSION_LLM_KEY=key, LLM_TIMEOUT='180', LLM_MAX_TOKENS='8192')
    if embedding:
        os.environ.update(EMBEDDING_ENDPOINT=preset['embedding_endpoint'], EMBEDDING_MODEL=embedding_model,
                          EMBEDDING_KEY_ENV='CONSISTENCY_SESSION_EMBEDDING_KEY', CONSISTENCY_SESSION_EMBEDDING_KEY=key)
    else:
        for name in ('EMBEDDING_ENDPOINT', 'EMBEDDING_MODEL', 'EMBEDDING_KEY_ENV', 'CONSISTENCY_SESSION_EMBEDDING_KEY'):
            os.environ.pop(name, None)
    log(state, 'provider_configured', provider=provider, model=model, embedding=embedding,
        embedding_model=embedding_model if embedding else None, usage=client.usage)
