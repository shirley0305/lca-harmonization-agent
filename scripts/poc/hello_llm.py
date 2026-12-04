"""最小例子：确认 API key 能用、看看调用 LLM 到底是什么。

运行：uv run scripts/poc/hello_llm.py

核心思想：调 LLM = 发一个 HTTP 请求。
  请求里放 messages（对话记录），响应里拿回模型写的文字。
  和你在 Spring 里用 RestTemplate 调别人的 REST API 是一回事，
  openai 这个 SDK 只是帮你把请求包装好了。
"""

import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()  # 把 .env 里的变量读进环境变量

client = OpenAI(
    base_url=os.environ["LLM_BASE_URL"],  # 发给谁：DeepSeek 还是 OpenAI，只差这个地址
    api_key=os.environ["LLM_API_KEY"],
)

# 1) 列出这个 key 能用的模型（模型名会变，以这里打印的为准）
print("可用模型：", [m.id for m in client.models.list().data])

# 2) 发一次最简单的对话
resp = client.chat.completions.create(
    model=os.environ["LLM_MODEL"],
    messages=[
        {"role": "system", "content": "You are a concise LCA expert."},
        {"role": "user", "content": "In one sentence: what is an emission factor?"},
    ],
)

print("\n模型回答：", resp.choices[0].message.content)
print("用掉的 token：", resp.usage.total_tokens)  # token = 模型处理文字的计量单位
