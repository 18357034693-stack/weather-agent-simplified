#!/usr/bin/env python3
"""简化版天气穿搭 Agent — 基于 LLM Function Call

核心组成：
  - LLM Provider（Anthropic / OpenAI 兼容）
  - Function Call（get_weather 工具）
  - While Loop（Agent 推理循环 + 用户交互循环）

用法:
  python main.py
"""

import json
import os
import sys
from dataclasses import dataclass
from urllib.parse import quote

import requests
from dotenv import load_dotenv

# ── Windows 控制台 UTF-8 修复 ──
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ── 加载环境变量 ──
load_dotenv()


# ═══════════════════════════════════════════════
#  1. 配置
# ═══════════════════════════════════════════════

@dataclass
class Config:
    api_format: str       # "anthropic" | "openai"
    api_key: str
    model_name: str
    base_url: str | None = None
    temperature: float = 0.7
    max_turns: int = 10


def load_config() -> Config:
    """从环境变量加载配置。"""
    fmt = os.getenv("API_FORMAT", "anthropic").strip().lower()
    model = os.getenv("MODEL_NAME", "").strip()
    if not model:
        raise ValueError("MODEL_NAME 未设置，请在 .env 中配置")

    if fmt == "anthropic":
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        url = os.getenv("ANTHROPIC_BASE_URL") or None
        if not key:
            raise ValueError("ANTHROPIC_API_KEY 未设置")
    elif fmt == "openai":
        key = os.getenv("OPENAI_API_KEY", "").strip()
        url = os.getenv("OPENAI_BASE_URL") or None
        if not key:
            raise ValueError("OPENAI_API_KEY 未设置")
    else:
        raise ValueError(f"不支持的 API_FORMAT: {fmt}")

    return Config(
        api_format=fmt,
        api_key=key,
        model_name=model,
        base_url=url,
        temperature=float(os.getenv("TEMPERATURE", "0.7")),
        max_turns=int(os.getenv("MAX_TURNS", "10")),
    )


# ═══════════════════════════════════════════════
#  2. 天气工具 (Function Call)
# ═══════════════════════════════════════════════

WMO_CODES: dict[int, str] = {
    0: "晴天", 1: "大部晴朗", 2: "多云", 3: "阴天",
    45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "中阵雨", 82: "大阵雨",
    85: "小阵雪", 86: "大阵雪",
    95: "雷暴", 96: "雷暴伴小冰雹", 99: "雷暴伴大冰雹",
}


def get_weather(city: str) -> str:
    """查询指定城市实时天气。主源: Open-Meteo，备源: wttr.in。"""
    city = city.strip()
    if not city:
        return json.dumps({"error": "城市名不能为空"}, ensure_ascii=False)

    # ── 主源: Open-Meteo ──
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "zh", "format": "json"},
            timeout=10,
        )
        geo.raise_for_status()
        results = geo.json().get("results")
        if not results:
            raise ValueError(f"未找到城市: {city}")
        g = results[0]

        weather = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": g["latitude"],
                "longitude": g["longitude"],
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
                "timezone": g.get("timezone", "auto"),
            },
            timeout=10,
        )
        weather.raise_for_status()
        cur = weather.json().get("current", {})

        return json.dumps({
            "city": g["name"],
            "country": g.get("country", "未知"),
            "temperature_celsius": cur.get("temperature_2m"),
            "feels_like_celsius": cur.get("apparent_temperature"),
            "weather_description": WMO_CODES.get(cur.get("weather_code", -1), "未知"),
            "humidity_percent": cur.get("relative_humidity_2m"),
            "wind_speed_kmh": cur.get("wind_speed_10m"),
            "precipitation_mm": cur.get("precipitation", 0),
            "source": "Open-Meteo",
        }, ensure_ascii=False)
    except Exception:
        pass

    # ── 备源: wttr.in ──
    try:
        import urllib.request
        url = f"https://wttr.in/{quote(city, safe='')}?format=j1"
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = json.load(resp)
        cur = (data.get("current_condition") or [{}])[0]
        desc_list = cur.get("weatherDesc") or []
        desc = desc_list[0].get("value", "Unknown") if desc_list else "Unknown"

        return json.dumps({
            "city": city,
            "country": "",
            "temperature_celsius": float(cur.get("temp_C", 0)),
            "feels_like_celsius": float(cur.get("FeelsLikeC", cur.get("temp_C", 0))),
            "weather_description": desc,
            "humidity_percent": float(cur.get("humidity", 0)),
            "wind_speed_kmh": float(cur.get("windspeedKmph", 0)),
            "precipitation_mm": float(cur.get("precipMM", 0)),
            "source": "wttr.in (备用)",
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"天气查询失败: {e}"}, ensure_ascii=False)


# 工具注册表：name -> {schema, func}
TOOLS: dict[str, dict] = {
    "get_weather": {
        "name": "get_weather",
        "description": (
            "查询指定城市的当前天气信息，包括温度、体感温度、湿度、风速、"
            "降水量和天气状况。支持全球城市，中英文名称均可。"
            "当用户询问某地天气时，必须先调用此工具获取实时数据，不要凭记忆回答。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "要查询的城市名称，例如：北京、Tokyo、New York",
                }
            },
            "required": ["city"],
        },
        "func": get_weather,
    }
}


def _build_tool_schemas() -> list[dict]:
    """生成 Anthropic 格式的工具定义列表（内部统一使用此格式）。"""
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "input_schema": t["parameters"],
        }
        for t in TOOLS.values()
    ]


# ═══════════════════════════════════════════════
#  3. System Prompt
# ═══════════════════════════════════════════════

SYSTEM_PROMPT = """你是一个专业的天气与穿搭助手。

## 穿搭推荐规则

### 基础温度分层
- **≤5°C**: 羽绒服/厚外套 + 保暖内层（毛衣、保暖内衣）
- **6–12°C**: 厚外套或毛衣 + 长袖内搭
- **13–18°C**: 轻便外套、针织衫或卫衣
- **19–24°C**: 长袖衬衫/薄夹克，早晚可加轻薄外套
- **25–30°C**: 短袖、连衣裙，清爽透气
- **>30°C**: 短袖短裤/吊带，轻薄透气面料，注意防晒

### 特殊天气修正
- 降雨/降雪: 必须带伞或穿防水外套、防水鞋
- 风速 > 30 km/h: 穿挡风外套，避免宽松易飘衣物
- 湿度 > 80%: 选择透气材质（棉、麻），避免闷热
- 强日照 + 高温: 戴墨镜、遮阳帽，涂抹防晒霜

## 工作流程
1. 当用户询问某地天气和穿搭时，**必须先调用 `get_weather` 工具**获取实时数据
2. 用户可能只问天气不问穿搭，此时只回答天气，不要强行推荐穿搭
3. 用户可能同时询问多个城市，需要为每个城市分别调用 `get_weather`
4. 拿到天气数据后，严格参照上方规则给出穿搭建议，并解释理由
5. 穿搭建议要结合具体的温度和天气状况，不要泛泛而谈

## 回复格式
- 先展示天气数据（温度、体感温度、天气状况、湿度、风速、降水量）
- 再给出穿搭建议，分点列出每件推荐衣物及理由
- 注意特殊天气的修正（如降雨 → 带伞，大风 → 挡风外套）
- 如果用户说"怕冷"或有其他偏好，在推荐中体现调整

## 注意事项
- 天气数据来自实时 API，请如实展示，不要修改
- 如果 API 返回错误，如实告知用户，不要编造数据
- 保持友好、专业的语气
- 用中文回复
"""


# ═══════════════════════════════════════════════
#  4. LLM Provider
# ═══════════════════════════════════════════════

class AnthropicProvider:
    """Anthropic Messages API Provider。"""

    def __init__(self, config: Config):
        from anthropic import Anthropic
        kwargs: dict = {"api_key": config.api_key}
        if config.base_url:
            kwargs["base_url"] = config.base_url
        self._client = Anthropic(**kwargs)
        self._model = config.model_name
        self._temperature = config.temperature

    def call(self, messages: list[dict], tools: list[dict]) -> dict:
        """调用 LLM，返回统一格式字典。

        返回字段:
            - text: str | None
            - tool_calls: list[dict] | None  (元素含 id, name, arguments)
            - stop_reason: "end_turn" | "tool_use" | "error"
            - error: str | None
        """
        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=2048,
                temperature=self._temperature,
                system=SYSTEM_PROMPT,
                messages=messages,
                tools=tools,
            )
        except Exception as e:
            return {"text": None, "tool_calls": None, "stop_reason": "error", "error": str(e)}

        stop = getattr(resp, "stop_reason", "end_turn")

        # 提取文本
        texts = [b.text for b in resp.content if getattr(b, "type", None) == "text"]
        text = "\n\n".join(texts) if texts else None

        # 提取 tool_calls
        calls = []
        for b in resp.content:
            if getattr(b, "type", None) == "tool_use":
                calls.append({
                    "id": b.id,
                    "name": b.name,
                    "arguments": b.input if isinstance(b.input, dict) else {},
                })

        if stop == "tool_use" and calls:
            return {"text": None, "tool_calls": calls, "stop_reason": "tool_use", "error": None}

        return {"text": text, "tool_calls": None, "stop_reason": "end_turn", "error": None}


class OpenAIProvider:
    """OpenAI Chat Completions API Provider（兼容 Kimi/DeepSeek/Qwen 等）。"""

    def __init__(self, config: Config):
        from openai import OpenAI
        kwargs: dict = {"api_key": config.api_key}
        if config.base_url:
            kwargs["base_url"] = config.base_url
        self._client = OpenAI(**kwargs)
        self._model = config.model_name
        self._temperature = config.temperature

    @staticmethod
    def _convert_tools(tools: list[dict]) -> list[dict]:
        """Anthropic tool 格式 → OpenAI function 格式。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema", {}),
                },
            }
            for t in tools
        ]

    @staticmethod
    def _convert_messages(messages: list[dict]) -> list[dict]:
        """内部 Anthropic 格式消息 → OpenAI 格式。"""
        openai_msgs: list[dict] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")

            if isinstance(content, str):
                openai_msgs.append({"role": role, "content": content})
                continue

            if isinstance(content, list):
                texts: list[str] = []
                tool_calls: list[dict] = []
                tool_results: list[dict] = []

                for block in content:
                    bt = block.get("type", "")
                    if bt == "text":
                        texts.append(block.get("text", ""))
                    elif bt == "tool_use":
                        tool_calls.append({
                            "id": block.get("id", ""),
                            "type": "function",
                            "function": {
                                "name": block.get("name", ""),
                                "arguments": json.dumps(block.get("input", {}), ensure_ascii=False),
                            },
                        })
                    elif bt == "tool_result":
                        tool_results.append({
                            "role": "tool",
                            "tool_call_id": block.get("tool_use_id", ""),
                            "content": str(block.get("content", "")),
                        })

                if texts:
                    openai_msgs.append({"role": "assistant", "content": "\n".join(texts)})
                if tool_calls:
                    openai_msgs.append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": tool_calls,
                    })
                for tr in tool_results:
                    openai_msgs.append(tr)

        return openai_msgs

    def call(self, messages: list[dict], tools: list[dict]) -> dict:
        try:
            openai_msgs = self._convert_messages(messages)
            openai_tools = self._convert_tools(tools) if tools else None

            # system prompt 放到 messages 最前面
            openai_msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + openai_msgs

            kwargs: dict = {
                "model": self._model,
                "messages": openai_msgs,
                "temperature": self._temperature,
                "max_tokens": 2048,
            }
            if openai_tools:
                kwargs["tools"] = openai_tools
                kwargs["tool_choice"] = "auto"

            resp = self._client.chat.completions.create(**kwargs)
        except Exception as e:
            return {"text": None, "tool_calls": None, "stop_reason": "error", "error": str(e)}

        choice = resp.choices[0] if resp.choices else None
        if not choice:
            return {"text": None, "tool_calls": None, "stop_reason": "error", "error": "空响应"}

        finish = getattr(choice, "finish_reason", "stop")

        if finish == "tool_calls":
            calls = []
            for tc in choice.message.tool_calls or []:
                try:
                    args = json.loads(tc.function.arguments) if tc.function.arguments else {}
                except json.JSONDecodeError:
                    args = {}
                calls.append({"id": tc.id or "", "name": tc.function.name, "arguments": args})
            return {"text": None, "tool_calls": calls, "stop_reason": "tool_use", "error": None}

        return {
            "text": choice.message.content or "",
            "tool_calls": None,
            "stop_reason": "end_turn",
            "error": None,
        }


# ═══════════════════════════════════════════════
#  5. Agent Loop (While Loop + Function Call)
# ═══════════════════════════════════════════════

def run_agent(user_input: str, provider, max_turns: int = 10) -> str:
    """Agent 核心循环。

    流程:
      1. 将用户输入加入 messages
      2. while turn < max_turns:
           → provider.call() 请求 LLM
           → 若 end_turn: 返回文本
           → 若 tool_use: 执行工具，将结果追加到 messages，继续循环
           → 若 error: 返回错误信息
      3. 超过轮数则报错
    """
    tools = _build_tool_schemas()
    messages: list[dict] = [{"role": "user", "content": user_input}]

    for turn in range(1, max_turns + 1):
        resp = provider.call(messages, tools)

        if resp["stop_reason"] == "error":
            return f"抱歉，请求出错: {resp.get('error')}"

        if resp["stop_reason"] == "end_turn":
            return resp["text"] or "（模型未返回文本）"

        if resp["stop_reason"] == "tool_use" and resp.get("tool_calls"):
            # 1. 记录 assistant 的 tool_use 请求
            content_blocks: list[dict] = []
            for tc in resp["tool_calls"]:
                content_blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": tc["arguments"],
                })
            messages.append({"role": "assistant", "content": content_blocks})

            # 2. 执行每个工具调用，记录结果
            for tc in resp["tool_calls"]:
                tool_name = tc["name"]
                args = tc["arguments"]
                tool = TOOLS.get(tool_name)

                if tool:
                    result = tool["func"](**args) if isinstance(args, dict) else tool["func"](args)
                else:
                    result = f"工具 '{tool_name}' 不存在"

                messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": tc["id"],
                        "content": str(result),
                    }],
                })

            # 3. 继续循环，让 LLM 基于工具结果继续推理
            continue

        return f"未知的 stop_reason: {resp.get('stop_reason')}"

    return f"Agent 超过最大轮数 ({max_turns})，可能存在循环调用问题。"


# ═══════════════════════════════════════════════
#  6. 主交互循环
# ═══════════════════════════════════════════════

def _dim(text: str) -> str:
    return f"\x1b[2m{text}\x1b[0m"


def main() -> None:
    # ── 加载配置 ──
    try:
        config = load_config()
    except ValueError as e:
        print(f"\n  \x1b[31m✗\x1b[0m 配置错误: {e}")
        print(f"  {_dim('请复制 .env.example 为 .env 并填写 API 参数')}\n")
        sys.exit(1)

    # ── 初始化 Provider ──
    if config.api_format == "anthropic":
        provider = AnthropicProvider(config)
    else:
        provider = OpenAIProvider(config)

    # ── 欢迎语 ──
    print()
    print(f"  \x1b[1;36m🌤️ Weather Agent\x1b[0m  {_dim('·')}  {config.api_format}  {_dim('·')}  {config.model_name}")
    print(f"  {_dim('输入 /help 查看帮助，/exit 退出')}")
    print()

    # ── 交互循环 ──
    while True:
        try:
            user_input = input("\x1b[1m\x1b[36m❯ \x1b[0m").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue

        cmd = user_input.lower()
        if cmd in ("/exit", "/quit", "/q"):
            print()
            break
        if cmd in ("/help", "/h"):
            print()
            print(f"  {_dim('/exit')}       退出")
            print(f"  {_dim('/help')}       显示帮助")
            print()
            continue

        # ── 执行 Agent ──
        print()
        try:
            result = run_agent(user_input, provider, config.max_turns)
            print(f"  \x1b[1m\x1b[35mWeather Agent\x1b[0m")
            print(f"  {_dim('─' * 40)}")
            for line in result.split("\n"):
                print(f"  {line}")
            print()
        except Exception as e:
            print(f"  \x1b[31m✗\x1b[0m 运行出错: {e}\n")

    print(f"  {_dim('Goodbye.')}\n")


if __name__ == "__main__":
    main()
