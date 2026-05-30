import random
import time

# ---------- 工具定义（DeepSeek Function Calling 格式）----------
TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "compare_plans",
            "description": "查询飞书个人版、企业版、旗舰版的功能对比。当用户问版本区别、功能限制、升级相关问题时调用。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_to_human",
            "description": "转接人工客服。当用户明确要求转人工、投诉、或问题无法通过自助解决时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "转接原因，如：用户要求、问题复杂、投诉等"
                    }
                },
                "required": ["reason"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_system_status",
            "description": "查询飞书各服务的当前运行状态。当用户反馈功能异常、打不开、卡顿等问题时调用。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    }
]

# ---------- 工具实现 ----------

PLAN_DATA = """## 飞书版本功能对比

| 功能 | 个人版（免费） | 企业版 | 旗舰版 |
|------|--------------|--------|--------|
| 云文档 | ✅ 10GB | ✅ 100GB | ✅ 无限 |
| 视频会议 | ✅ 最多50人 | ✅ 最多300人 | ✅ 最多500人 |
| 即时消息 | ✅ 基础功能 | ✅ 高级管理 | ✅ 高级管理+合规 |
| 多维表格 | ✅ 基础版 | ✅ 高级版 | ✅ 企业版 |
| 审批流程 | ✅ 基础模板 | ✅ 自定义流程 | ✅ 自定义+条件分支 |
| OKR | ❌ | ✅ | ✅ |
| 人事管理 | ❌ | ✅ 基础 | ✅ 完整 |
| 数据安全 | 基础 | ✅ DLP | ✅ DLP+审计日志 |
| API调用 | 有限 | ✅ 完整 | ✅ 完整+优先支持 |

💡 个人版适合小团队试用，企业版适合中小团队，旗舰版适合大型企业。"""

def compare_plans():
    return PLAN_DATA

def transfer_to_human(reason):
    ticket_id = f"TK{random.randint(100000, 999999)}"
    return f"""已为您创建客服工单，工单号：**{ticket_id}**

📋 转接原因：{reason}
⏰ 预计等待时间：2-5分钟

人工客服将很快为您服务，请保持在线。您也可以在飞书APP - 设置 - 帮助与反馈 中查看工单进度。"""

SYSTEM_STATUS_DATA = {
    "即时消息": ("正常", "99.99%"),
    "云文档": ("正常", "99.98%"),
    "视频会议": ("正常", "99.95%"),
    "多维表格": ("正常", "99.97%"),
    "审批": ("正常", "99.99%"),
    "日历": ("正常", "99.96%"),
    "邮件": ("正常", "99.94%"),
}

def check_system_status():
    lines = ["## 飞书服务状态\n"]
    for service, (status, uptime) in SYSTEM_STATUS_DATA.items():
        icon = "🟢" if status == "正常" else "🟡"
        lines.append(f"- {icon} **{service}**：{status}（可用率 {uptime}）")
    lines.append(f"\n更新时间：{time.strftime('%Y-%m-%d %H:%M')}")
    lines.append("\n所有服务运行正常。如果您遇到具体问题，请描述详情，我会帮您排查。")
    return "\n".join(lines)

# ---------- 工具调度 ----------
TOOL_MAP = {
    "compare_plans": compare_plans,
    "transfer_to_human": lambda reason="": transfer_to_human(reason),
    "check_system_status": check_system_status,
}

def execute_tool(name, arguments=None):
    """执行工具并返回结果"""
    if arguments is None:
        arguments = {}
    func = TOOL_MAP.get(name)
    if not func:
        return f"未知工具：{name}"
    return func(**arguments)
