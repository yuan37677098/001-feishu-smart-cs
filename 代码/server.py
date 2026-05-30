import json
import time
import sqlite3
import uuid
from flask import Flask, request, Response, render_template, send_from_directory
from openai import OpenAI
import chromadb
from chromadb.utils import embedding_functions
from agent_tools import TOOL_DEFINITIONS, execute_tool

app = Flask(__name__)

# ---------- 初始化 ----------
import os

llm = OpenAI(
    api_key=os.environ.get("DEEPSEEK_API_KEY", "your-api-key-here"),
    base_url="https://api.deepseek.com"
)

chroma = chromadb.PersistentClient(path="../chroma_db")
ef = embedding_functions.SentenceTransformerEmbeddingFunction(
    model_name="all-MiniLM-L6-v2"
)
collection = chroma.get_or_create_collection(
    name="feishu_kb",
    embedding_function=ef
)

# ---------- 置信度计算 ----------
DISTANCE_THRESHOLD = 1.5  # v1 已有的过滤阈值

def calc_confidence(distance):
    """向量距离 → 置信度百分比（0-100）"""
    return max(0, (DISTANCE_THRESHOLD - distance) / DISTANCE_THRESHOLD * 100)

def classify_route(confidence):
    """置信度 → 路由类型"""
    if confidence >= 70:
        return "auto"       # AI直接回答
    elif confidence >= 40:
        return "suggest"    # AI回答但提示不确定
    else:
        return "transfer"   # 建议转人工

# ---------- RAG 检索（增强：返回置信度） ----------
def retrieve(query, top_k=5):
    r = collection.query(query_texts=[query], n_results=top_k)
    docs = r['documents'][0]
    dists = r['distances'][0]
    sources = []
    relevant = []
    for d, s, m in zip(docs, dists, r['metadatas'][0]):
        if s < DISTANCE_THRESHOLD:
            relevant.append(d)
            sources.append(m.get('source', 'unknown'))
    # 取最高置信度（距离最小）
    best_dist = min(dists) if dists else DISTANCE_THRESHOLD
    confidence = calc_confidence(best_dist)
    return relevant, sources, round(confidence, 1)

# ---------- SQLite 埋点（升级） ----------
def get_db():
    conn = sqlite3.connect("analytics.db")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    # sessions 表
    conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")
    # messages 表
    conn.execute("""CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT,
        role TEXT,
        content TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")
    # conversations 表 — v1 结构，兼容旧数据
    conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
        question TEXT,
        answer TEXT,
        sources TEXT,
        latency REAL,
        feedback TEXT DEFAULT NULL,
        kb_hit INTEGER DEFAULT 0,
        agent_tool TEXT DEFAULT NULL
    )""")
    # v2 迁移：新增 session_id / confidence / route_type
    for col, col_def in [
        ("session_id", "TEXT"),
        ("confidence", "REAL DEFAULT 0"),
        ("route_type", "TEXT DEFAULT 'auto'"),
    ]:
        try:
            conn.execute(f"ALTER TABLE conversations ADD COLUMN {col} {col_def}")
        except:
            pass  # 列已存在
    conn.commit()
    conn.close()

init_db()

def save_message(session_id, role, content):
    conn = get_db()
    conn.execute(
        "INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
        (session_id, role, content[:1000])
    )
    conn.commit()
    conn.close()

def get_history(session_id, limit=10):
    conn = get_db()
    rows = conn.execute(
        "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
        (session_id, limit)
    ).fetchall()
    conn.close()
    # 反转：从旧到新
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

def log_conversation(session_id, question, answer, sources, latency, kb_hit, confidence, route_type, agent_tool=None):
    conn = get_db()
    conn.execute(
        "INSERT INTO conversations (session_id, question, answer, sources, latency, kb_hit, confidence, route_type, agent_tool) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, question, answer[:500], json.dumps(sources, ensure_ascii=False), latency, kb_hit, confidence, route_type, agent_tool)
    )
    conn.commit()
    conn.close()

# ---------- Session API ----------
@app.route("/api/session", methods=["POST"])
def create_session():
    session_id = str(uuid.uuid4())[:8]
    conn = get_db()
    conn.execute("INSERT OR IGNORE INTO sessions (id) VALUES (?)", (session_id,))
    conn.commit()
    conn.close()
    return {"session_id": session_id}

# ---------- Chat API（SSE 流式，v2：多轮+置信度+路由） ----------
SYSTEM_PROMPT = """你是飞书官方智能客服助手，你的名字是"飞小书"。

【核心规则】
1. 先判断参考文档是否包含用户问题的相关信息
2. 有相关信息 → 用简洁的语言回答，控制在200字以内
3. 没有相关信息 → 回复"抱歉，我目前的知识库中暂未收录这方面的信息。"
4. 部分覆盖 → 回答已有信息，并诚实说明哪部分没有
5. 无意义输入 → 友好引导用户重新描述问题

【对话上下文】
用户可能在追问之前的话题，结合上下文理解用户意图。如果用户说"它"、"那个"等代词，根据历史对话判断指代对象。

【回答风格】
- 亲切友好但不啰嗦
- 用自然口语
- 不确定的细节标注"仅供参考"

参考文档：
"""

# 转人工模板（不经过LLM）
TRANSFER_TEMPLATE = """抱歉，我对您的问题不太有把握，为了避免误导您，建议转接人工客服获得更准确的帮助。

您可以：
1. 点击下方「转接人工客服」按钮
2. 或拨打飞书客服热线：400-XXX-XXXX

给您带来不便，非常抱歉！"""

SUGGEST_TEMPLATE = """⚠️ **以下回答仅供参考**，建议核实后使用。

---
"""

@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.json
    message = data.get("message", "").strip()
    session_id = data.get("session_id", "default")

    if not message:
        return Response(
            f"data: {json.dumps({'type': 'greeting', 'text': '您好！我是飞小书，飞书官方智能客服助手。请问有什么可以帮助您的？'}, ensure_ascii=False)}\n\n",
            mimetype="text/event-stream"
        )

    # 保存用户消息
    save_message(session_id, "user", message)

    start_time = time.time()
    docs, sources, confidence = retrieve(message)
    kb_hit = 1 if docs else 0
    route_type = classify_route(confidence)
    context = "\n\n---\n\n".join(docs) if docs else "（知识库中无相关信息）"
    full_system = SYSTEM_PROMPT + context

    # 获取对话历史（带Token熔断：总字符超6000时从最早开始砍）
    history = get_history(session_id, limit=10)
    MAX_CONTEXT_CHARS = 6000
    history_chars = sum(len(h["content"]) for h in history)
    while history_chars > MAX_CONTEXT_CHARS and len(history) > 0:
        history_chars -= len(history[0]["content"])
        history = history[1:]

    # 路由决策：低置信度直接返回转人工模板
    if route_type == "transfer" and not docs:
        latency = time.time() - start_time
        full_text = TRANSFER_TEMPLATE
        save_message(session_id, "assistant", full_text)
        log_conversation(session_id, message, full_text, sources, latency, kb_hit, confidence, route_type)

        def gen_transfer():
            yield f"data: {json.dumps({'type': 'route', 'route_type': 'transfer', 'confidence': confidence}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'text', 'text': full_text}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'latency': round(latency, 2)}, ensure_ascii=False)}\n\n"
        return Response(gen_transfer(), mimetype="text/event-stream")

    # 构建消息列表（system + 历史 + 当前）
    messages_list = [{"role": "system", "content": full_system}]
    for h in history:
        messages_list.append(h)
    messages_list.append({"role": "user", "content": message})

    agent_tool = None

    def generate():
        nonlocal agent_tool

        # 第 1 轮：带 tools 调用
        resp = llm.chat.completions.create(
            model="deepseek-chat",
            messages=messages_list,
            tools=TOOL_DEFINITIONS,
            temperature=0.3,
            stream=False
        )

        choice = resp.choices[0]

        # 检查是否需要调用工具
        if choice.finish_reason == "tool_calls":
            for tool_call in choice.message.tool_calls:
                fn_name = tool_call.function.name
                fn_args = json.loads(tool_call.function.arguments)
                tool_result = execute_tool(fn_name, fn_args)
                agent_tool = fn_name

                yield f"data: {json.dumps({'type': 'tool', 'name': fn_name}, ensure_ascii=False)}\n\n"

                messages_list.append(choice.message)
                messages_list.append({
                    "role": "tool",
                    "content": tool_result,
                    "tool_call_id": tool_call.id
                })

            # 第 2 轮：基于工具结果生成回答
            resp2 = llm.chat.completions.create(
                model="deepseek-chat",
                messages=messages_list,
                temperature=0.3,
                stream=True
            )

            full_text = ""
            for chunk in resp2:
                content = chunk.choices[0].delta.content
                if content:
                    full_text += content
                    yield f"data: {json.dumps({'type': 'text', 'text': content}, ensure_ascii=False)}\n\n"
        else:
            full_text = ""
            if choice.message.content:
                resp2 = llm.chat.completions.create(
                    model="deepseek-chat",
                    messages=messages_list,
                    temperature=0.3,
                    stream=True
                )
                for chunk in resp2:
                    content = chunk.choices[0].delta.content
                    if content:
                        full_text += content
                        yield f"data: {json.dumps({'type': 'text', 'text': content}, ensure_ascii=False)}\n\n"

        # 保存AI回复
        save_message(session_id, "assistant", full_text)

        # 发送路由信息 + 来源
        yield f"data: {json.dumps({'type': 'route', 'route_type': route_type, 'confidence': confidence}, ensure_ascii=False)}\n\n"
        if sources:
            yield f"data: {json.dumps({'type': 'sources', 'sources': sources[:3]}, ensure_ascii=False)}\n\n"

        latency = time.time() - start_time
        log_conversation(session_id, message, full_text, sources, latency, kb_hit, confidence, route_type, agent_tool)
        yield f"data: {json.dumps({'type': 'done', 'latency': round(latency, 2)}, ensure_ascii=False)}\n\n"

    return Response(generate(), mimetype="text/event-stream")

# ---------- Feedback API ----------
@app.route("/api/feedback", methods=["POST"])
def feedback():
    data = request.json
    question = data.get("question", "")
    fb = data.get("feedback", "")

    conn = get_db()
    conn.execute(
        "UPDATE conversations SET feedback = ? WHERE question = ? ORDER BY id DESC LIMIT 1",
        (fb, question)
    )
    conn.commit()
    conn.close()
    return {"ok": True}

# ---------- Stats API（升级：新增指标） ----------
@app.route("/api/stats")
def stats():
    conn = get_db()
    total = conn.execute("SELECT COUNT(*) as c FROM conversations").fetchone()["c"]
    today = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE date(timestamp) = date('now')").fetchone()["c"]
    avg_latency = conn.execute("SELECT AVG(latency) as a FROM conversations").fetchone()["a"] or 0
    kb_rate = conn.execute("SELECT AVG(kb_hit) as a FROM conversations").fetchone()["a"] or 0
    satisfied = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE feedback = 'up'").fetchone()["c"]
    total_fb = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE feedback IS NOT NULL").fetchone()["c"]
    satisfaction = (satisfied / total_fb * 100) if total_fb > 0 else 0

    # 新增：平均置信度
    avg_confidence = conn.execute("SELECT AVG(confidence) as a FROM conversations").fetchone()["a"] or 0

    # 新增：路由分布
    auto_count = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE route_type = 'auto'").fetchone()["c"]
    suggest_count = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE route_type = 'suggest'").fetchone()["c"]
    transfer_count = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE route_type = 'transfer'").fetchone()["c"]

    # AI自主解决率：未转人工且未复访的会话占比
    # 分子：session中所有对话route_type都不是transfer，且该session只有1条对话（用户没回来追问）
    ai_resolved = conn.execute("""
        SELECT COUNT(DISTINCT c1.session_id) as c FROM conversations c1
        WHERE c1.session_id IS NOT NULL
        AND c1.route_type != 'transfer'
        AND c1.session_id NOT IN (
            SELECT session_id FROM conversations
            WHERE session_id IS NOT NULL GROUP BY session_id HAVING COUNT(*) > 1
        )
    """).fetchone()["c"]
    total_sessions = conn.execute(
        "SELECT COUNT(DISTINCT session_id) as c FROM conversations WHERE session_id IS NOT NULL"
    ).fetchone()["c"]
    ai_resolution_rate = (ai_resolved / total_sessions * 100) if total_sessions > 0 else 0
    transfer_rate = (transfer_count / total * 100) if total > 0 else 0

    hot = conn.execute(
        "SELECT question, COUNT(*) as c FROM conversations GROUP BY question ORDER BY c DESC LIMIT 10"
    ).fetchall()

    daily = conn.execute(
        "SELECT date(timestamp) as d, COUNT(*) as c FROM conversations GROUP BY date(timestamp) ORDER BY d DESC LIMIT 7"
    ).fetchall()

    # 新增：置信度分布（高/中/低）
    high_conf = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE confidence >= 70").fetchone()["c"]
    mid_conf = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE confidence >= 40 AND confidence < 70").fetchone()["c"]
    low_conf = conn.execute("SELECT COUNT(*) as c FROM conversations WHERE confidence < 40").fetchone()["c"]

    conn.close()

    return {
        "total": total,
        "today": today,
        "avg_latency": round(avg_latency, 2),
        "kb_rate": round(kb_rate * 100, 1),
        "satisfaction": round(satisfaction, 1),
        "avg_confidence": round(avg_confidence, 1),
        "ai_resolution_rate": round(ai_resolution_rate, 1),
        "transfer_rate": round(transfer_rate, 1),
        "route_distribution": {
            "auto": auto_count,
            "suggest": suggest_count,
            "transfer": transfer_count
        },
        "confidence_distribution": {
            "high": high_conf,
            "mid": mid_conf,
            "low": low_conf
        },
        "hot_questions": [{"question": r["question"][:30], "count": r["c"]} for r in hot],
        "daily": [{"date": r["d"], "count": r["c"]} for r in daily]
    }

# ---------- Pages ----------
@app.route("/")
def index():
    return send_from_directory("static", "index.html")

@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")

if __name__ == "__main__":
    app.run(debug=True, port=5000)
