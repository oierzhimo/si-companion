"""Multi-step ReAct / OpenAI tool_calls runtime for Si Task mode.

Supports:
- Native OpenAI ``tools`` / ``tool_calls`` (DeepSeek, ShanghaiTech GenAI, custom, Ollama).
- Automatic JSON-block fallback parsing for small local models that do not emit
  native ``tool_calls``.
- Mandatory confirmation gate (``on_confirm``) for L3/L4 tools.
- Live step tracing (``on_step``), pet pose sync (``on_pose``), and cancellation.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .agent_tools import ToolContext, ToolRegistry
from .conversation import (
    ConversationError,
    LIMIT,
    PROVIDERS,
    _auth_headers,
    _http_status_message,
    _opener,
    endpoint_for_provider,
)

AGENT_SYSTEM_ADDON = (
    '【Task / Agent 执行模式】你现在处于任务执行模式，可以按需调用提供的工具为管理员办实事。'
    '规则：\n'
    '1. 只有真正需要查询本机信息、提醒、备忘、文件、联网或派发白名单 Slave Agent（agy / workbuddy / gemini / gpt）时才调用工具；纯聊天或已知答案直接回答。\n'
    '2. 严禁编造工具执行结果；若某工具被拦截、拒绝或执行失败，必须如实告知管理员。\n'
    '3. 工具执行完毕后，用祀简洁自然的语气汇总结果给管理员。\n'
    '4. 如果当前模型不支持原生 tool_calls，你也可以仅输出一个 JSON 代码块调用工具：'
    '```json\n{"tool": "工具名", "arguments": {...}}\n```'
)


@dataclass
class AgentStep:
    step_index: int
    tool_name: str
    risk_level: str
    arguments: dict[str, Any]
    status: str  # 'ok' | 'error' | 'denied' | 'blocked'
    summary: str
    elapsed_ms: int = 0
    raw_result: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult:
    ok: bool
    reply: str = ''
    error: str = ''
    steps: list[AgentStep] = field(default_factory=list)
    cancelled: bool = False


def parse_fallback_tool_call(text: str, allowed_names: set[str]) -> dict[str, Any] | None:
    """Parse a JSON tool-call block emitted by small local models without native tool_calls."""
    if not isinstance(text, str) or '{' not in text:
        return None
    candidates: list[str] = []
    for match in re.finditer(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL | re.IGNORECASE):
        candidates.append(match.group(1))
    stripped = text.strip()
    if stripped.startswith('{') and stripped.endswith('}'):
        candidates.append(stripped)
    for raw in candidates:
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        name = obj.get('tool') or obj.get('name')
        if not isinstance(name, str) or name.strip() not in allowed_names:
            continue
        args = obj.get('arguments', obj.get('args', {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        return {
            'id': f'fallback_{int(time.time() * 1000)}',
            'type': 'function',
            'function': {
                'name': name.strip(),
                'arguments': json.dumps(args, ensure_ascii=False),
            },
            '_fallback': True,
        }
    return None


def request_agent_turn(
    endpoint: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    api_key: str = '',
    provider: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Send one OpenAI-compatible chat turn with optional ``tools`` schema."""
    mode = provider if provider in PROVIDERS else 'local'
    remote = mode == 'deepseek'
    base = endpoint_for_provider(mode, endpoint)
    if remote and (not isinstance(api_key, str) or not api_key.strip()):
        raise ConversationError('使用 DeepSeek 官方 API 时，请先填写你的 DeepSeek API Key（sk-...）。')
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise ConversationError('请填写服务中已加载的模型名称。')

    headers = {'Content-Type': 'application/json'}
    headers.update(_auth_headers(api_key))
    use_https = base.startswith('https://')
    opener = (
        _opener(remote=True)
        if use_https
        else (_opener(base_url=base) if mode in ('custom', 'remote', 'lan') else _opener())
    )

    def _post(include_tools: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            'model': model.strip(),
            'messages': messages,
            'stream': False,
            'max_tokens': 1200,
        }
        if mode in ('local', 'lan', 'remote') and ('qwen35' in model.lower() or 'qwen3.5' in model.lower()):
            payload['reasoning_effort'] = 'none'
        if include_tools and tools:
            payload['tools'] = tools
            payload['tool_choice'] = 'auto'
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(base + '/chat/completions', data=body, headers=headers)
        with opener.open(req, timeout=90) as response:
            raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ConversationError('模型回复过大，请缩短后重试。')
        return json.loads(raw.decode('utf-8'))

    try:
        try:
            value = _post(include_tools=bool(tools))
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            # Some local Ollama / OpenAI proxies return 400 when a small model doesn't support `tools`.
            if code == 400 and tools:
                value = _post(include_tools=False)
            else:
                raise ConversationError(_http_status_message(code, mode)) from None

        choice = value['choices'][0]
        msg = choice['message']
        content = msg.get('content')
        content_str = content.strip() if isinstance(content, str) else ''
        raw_calls = msg.get('tool_calls')
        tool_calls = list(raw_calls) if isinstance(raw_calls, list) else []
        if not content_str and not tool_calls:
            raise ValueError('empty response')
        return content_str, tool_calls
    except ConversationError:
        raise
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise ConversationError(_http_status_message(code, mode)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        if remote:
            raise ConversationError('无法连接 DeepSeek API（api.deepseek.com）或等待超时，请检查网络后重试。') from None
        if mode == 'custom':
            raise ConversationError('无法连接自定义模型接口，请检查接口地址、网络或代理后重试。') from None
        if mode in ('remote', 'lan'):
            raise ConversationError('无法连接远程模型主机，请检查地址与网络后重试。') from None
        raise ConversationError('本机模型未连接或等待超时。请确认服务已启动，再重试。') from None
    except (ValueError, KeyError, IndexError, TypeError, UnicodeError):
        raise ConversationError('模型接口没有返回可识别的回复。') from None


def _summarize_tool_result(result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return str(result)[:160]
    if not result.get('ok', True):
        return str(result.get('error', '执行失败'))[:180]
    for key in ('message', 'reply', 'added', 'window', 'title', 'path'):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip().replace('\n', ' ')[:180]
    if 'count' in result:
        return f'共 {result["count"]} 条结果'
    return json.dumps(result, ensure_ascii=False)[:180]


class AgentRuntime:
    """Runs a bounded multi-step ReAct loop with tool execution and confirmation gating."""

    def __init__(
        self,
        registry: ToolRegistry,
        context: ToolContext,
        llm_caller: Callable[..., tuple[str, list[dict[str, Any]]]] | None = None,
    ):
        self.registry = registry
        self.context = context
        self.llm_caller = llm_caller or request_agent_turn

    def _inject_agent_prompt(self, base_messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        msgs = [dict(m) for m in base_messages]
        tool_list = ', '.join(self.registry.names())
        addon = f'{AGENT_SYSTEM_ADDON}\n可用工具：{tool_list}'
        if msgs and msgs[0].get('role') == 'system' and isinstance(msgs[0].get('content'), str):
            msgs[0]['content'] = msgs[0]['content'] + '\n\n' + addon
        else:
            msgs.insert(0, {'role': 'system', 'content': addon})
        return msgs

    def run(
        self,
        endpoint: str,
        model: str,
        base_messages: list[dict[str, Any]],
        api_key: str = '',
        provider: str = 'local',
        max_steps: int | None = None,
        on_step: Callable[[AgentStep], None] | None = None,
        on_confirm: Callable[[str, dict[str, Any], str, str], bool] | None = None,
        on_pose: Callable[[str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> AgentResult:
        limit = max(1, min(16, int(max_steps or self.context.config.max_steps or 8)))
        messages = self._inject_agent_prompt(base_messages)
        tools_schema = self.registry.to_openai_tools()
        allowed_names = set(self.registry.names())
        steps: list[AgentStep] = []

        def _pose(action: str) -> None:
            if on_pose:
                try:
                    on_pose(action)
                except Exception:
                    pass

        for step_idx in range(1, limit + 1):
            if cancel_check and cancel_check():
                return AgentResult(ok=False, error='任务已停止。', steps=steps, cancelled=True)

            _pose('review')
            try:
                content, tool_calls = self.llm_caller(
                    endpoint, model, messages, tools_schema, api_key=api_key, provider=provider,
                )
            except ConversationError as exc:
                _pose('failed')
                return AgentResult(ok=False, error=str(exc), steps=steps)
            except Exception as exc:
                _pose('failed')
                return AgentResult(ok=False, error=f'Agent 思考过程出错：{exc}', steps=steps)

            used_fallback = False
            if not tool_calls and content:
                fb = parse_fallback_tool_call(content, allowed_names)
                if fb is not None:
                    tool_calls = [fb]
                    used_fallback = True

            if not tool_calls:
                _pose('wave')
                return AgentResult(ok=True, reply=content or '任务已完成。', steps=steps)

            if not used_fallback:
                messages.append({
                    'role': 'assistant',
                    'content': content or None,
                    'tool_calls': [
                        {
                            'id': str(tc.get('id', f'call_{step_idx}_{i}')),
                            'type': 'function',
                            'function': tc.get('function', {}),
                        }
                        for i, tc in enumerate(tool_calls)
                    ],
                })
            else:
                messages.append({'role': 'assistant', 'content': content})

            for i, tc in enumerate(tool_calls):
                if cancel_check and cancel_check():
                    return AgentResult(ok=False, error='任务已停止。', steps=steps, cancelled=True)

                call_id = str(tc.get('id', f'call_{step_idx}_{i}'))
                fn = tc.get('function') if isinstance(tc, dict) else {}
                tool_name = str(fn.get('name', '')).strip() if isinstance(fn, dict) else ''
                raw_args = fn.get('arguments', {}) if isinstance(fn, dict) else {}
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args) if raw_args.strip() else {}
                    except ValueError:
                        args = {}
                elif isinstance(raw_args, dict):
                    args = raw_args
                else:
                    args = {}

                spec = self.registry.get(tool_name)
                t0 = time.monotonic()

                if spec is None:
                    result = {'ok': False, 'error': f'未知工具：{tool_name}'}
                    status = 'blocked'
                    risk = 'UNKNOWN'
                else:
                    risk = spec.risk_level
                    preflight_err = self.registry.preflight_check(tool_name, args)
                    if preflight_err:
                        result = {'ok': False, 'error': preflight_err}
                        status = 'blocked'
                    elif spec.requires_confirmation:
                        _pose('waiting')
                        title, body = self.registry.describe_for_confirmation(tool_name, args)
                        approved = bool(on_confirm(tool_name, args, title, body)) if on_confirm else False
                        if not approved:
                            result = {'ok': False, 'error': '管理员拒绝了本次高风险操作。'}
                            status = 'denied'
                        else:
                            _pose('running')
                            try:
                                result = spec.handler(args, self.context)
                                status = 'ok' if result.get('ok', True) else 'error'
                            except Exception as exc:
                                result = {'ok': False, 'error': f'工具执行异常：{exc}'}
                                status = 'error'
                    else:
                        _pose('running')
                        try:
                            result = spec.handler(args, self.context)
                            status = 'ok' if result.get('ok', True) else 'error'
                        except Exception as exc:
                            result = {'ok': False, 'error': f'工具执行异常：{exc}'}
                            status = 'error'

                elapsed_ms = int((time.monotonic() - t0) * 1000)
                step = AgentStep(
                    step_index=len(steps) + 1,
                    tool_name=tool_name or '(invalid)',
                    risk_level=risk,
                    arguments=args,
                    status=status,
                    summary=_summarize_tool_result(result),
                    elapsed_ms=elapsed_ms,
                    raw_result=result,
                )
                steps.append(step)
                if on_step:
                    try:
                        on_step(step)
                    except Exception:
                        pass

                result_json = json.dumps(result, ensure_ascii=False)
                if len(result_json) > 9000:
                    result_json = result_json[:9000] + '...[truncated]'

                if not used_fallback:
                    messages.append({
                        'role': 'tool',
                        'tool_call_id': call_id,
                        'name': tool_name,
                        'content': result_json,
                    })
                else:
                    messages.append({
                        'role': 'user',
                        'content': f'工具 {tool_name} 返回结果：{result_json}\n请基于此结果继续或向管理员汇报最终答案。',
                    })

        # Step budget reached; ask LLM once more without tools to summarize.
        try:
            final_text, _ = self.llm_caller(
                endpoint, model, messages, None, api_key=api_key, provider=provider,
            )
            _pose('wave')
            return AgentResult(ok=True, reply=final_text or '已达到最大执行步数，以上为目前完成的步骤。', steps=steps)
        except Exception as exc:
            _pose('failed')
            return AgentResult(ok=False, error=f'已达到最大执行步数（{limit} 步），且总结失败：{exc}', steps=steps)
