const messagesEl = document.getElementById('messages');
const inputEl = document.getElementById('input');
const sendBtn = document.getElementById('send');

let lastQuestion = '';
let sessionId = '';

// 初始化 session
async function initSession() {
    try {
        const resp = await fetch('/api/session', { method: 'POST' });
        const data = await resp.json();
        sessionId = data.session_id;
    } catch (e) {
        sessionId = 'local-' + Date.now();
    }
}
initSession();

// 发送消息
function send(message) {
    if (!message || !message.trim()) return;
    message = message.trim();
    lastQuestion = message;

    // 用户气泡
    appendMsg('user', message);

    // 机器人占位
    const botMsg = appendBotMsg();

    inputEl.value = '';
    sendBtn.disabled = true;

    // SSE 流式请求
    fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, session_id: sessionId })
    }).then(response => {
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let fullText = '';
        let sources = [];
        let routeType = 'auto';
        let confidence = 0;

        function read() {
            reader.read().then(({ done, value }) => {
                if (done) {
                    finishBotMsg(botMsg, fullText, sources, routeType, confidence);
                    sendBtn.disabled = false;
                    return;
                }

                const text = decoder.decode(value);
                const lines = text.split('\n');

                for (const line of lines) {
                    if (!line.startsWith('data: ')) continue;
                    try {
                        const data = JSON.parse(line.slice(6));
                        if (data.type === 'text') {
                            fullText += data.text;
                            updateBotBubble(botMsg.bubble, fullText);
                        } else if (data.type === 'tool') {
                            showToolBadge(botMsg.bubble, data.name);
                        } else if (data.type === 'sources') {
                            sources = data.sources;
                        } else if (data.type === 'route') {
                            routeType = data.route_type;
                            confidence = data.confidence;
                        } else if (data.type === 'greeting') {
                            fullText = data.text;
                            updateBotBubble(botMsg.bubble, fullText);
                        }
                    } catch (e) {}
                }
                read();
            });
        }
        read();
    }).catch(err => {
        botMsg.bubble.innerHTML = '<p>网络错误，请稍后重试</p>';
        sendBtn.disabled = false;
    });
}

// 添加用户消息
function appendMsg(role, text) {
    const div = document.createElement('div');
    div.className = `msg ${role}`;
    div.innerHTML = `
        <div class="avatar">${role === 'user' ? '👤' : '🤖'}</div>
        <div class="bubble"><p>${escapeHtml(text)}</p></div>
    `;
    messagesEl.appendChild(div);
    scrollBottom();
    return div;
}

// 添加机器人消息（流式占位）
function appendBotMsg() {
    const div = document.createElement('div');
    div.className = 'msg bot';
    const avatar = document.createElement('div');
    avatar.className = 'avatar';
    avatar.textContent = '🤖';
    const bubble = document.createElement('div');
    bubble.className = 'bubble typing';
    bubble.innerHTML = '<p>...</p>';
    div.appendChild(avatar);
    div.appendChild(bubble);
    messagesEl.appendChild(div);
    scrollBottom();
    return { div, bubble };
}

// 更新机器人气泡内容
function updateBotBubble(bubble, text) {
    const p = bubble.querySelector('p') || document.createElement('p');
    p.textContent = text;
    if (!bubble.querySelector('p')) bubble.appendChild(p);
    scrollBottom();
}

// 完成机器人消息（加路由信息、来源、反馈按钮）
function finishBotMsg(botMsg, fullText, sources, routeType, confidence) {
    const bubble = botMsg.bubble;
    bubble.classList.remove('typing');

    // 路由提示 + 置信度条
    const routeEl = document.createElement('div');
    routeEl.className = 'route-info';

    // 置信度条
    const confBar = document.createElement('div');
    confBar.className = 'confidence-bar';
    const confFill = document.createElement('div');
    confFill.className = 'confidence-fill';
    confFill.style.width = confidence + '%';
    if (confidence >= 70) {
        confFill.classList.add('high');
    } else if (confidence >= 40) {
        confFill.classList.add('mid');
    } else {
        confFill.classList.add('low');
    }
    confBar.appendChild(confFill);

    // 路由标签
    const routeLabel = document.createElement('span');
    routeLabel.className = 'route-label';
    if (routeType === 'auto') {
        routeLabel.classList.add('auto');
        routeLabel.textContent = 'AI 自主回答';
    } else if (routeType === 'suggest') {
        routeLabel.classList.add('suggest');
        routeLabel.textContent = 'AI 回答（仅供参考）';
    } else {
        routeLabel.classList.add('transfer');
        routeLabel.textContent = '建议转人工';
    }

    const confText = document.createElement('span');
    confText.className = 'confidence-text';
    confText.textContent = `匹配度 ${confidence}%`;

    routeEl.appendChild(confBar);
    routeEl.appendChild(confText);
    routeEl.appendChild(routeLabel);

    // 在气泡最前面插入路由信息
    bubble.insertBefore(routeEl, bubble.firstChild);

    // 如果是转人工，加按钮
    if (routeType === 'transfer') {
        const transferBtn = document.createElement('button');
        transferBtn.className = 'transfer-btn';
        transferBtn.textContent = '👤 转接人工客服';
        transferBtn.addEventListener('click', () => {
            send('帮我转接人工客服');
        });
        bubble.appendChild(transferBtn);
    }

    // 来源
    if (sources.length > 0) {
        const srcEl = document.createElement('details');
        srcEl.className = 'sources';
        srcEl.innerHTML = `
            <summary>📎 引用来源 (${sources.length})</summary>
            <div>${sources.map(s => `<div>${escapeHtml(s)}</div>`).join('')}</div>
        `;
        bubble.appendChild(srcEl);
    }

    // 反馈
    const fbEl = document.createElement('div');
    fbEl.className = 'feedback';
    fbEl.innerHTML = `
        <button class="fb-btn" data-fb="up">👍</button>
        <button class="fb-btn" data-fb="down">👎</button>
    `;
    fbEl.querySelectorAll('.fb-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            fbEl.querySelectorAll('.fb-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            fetch('/api/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ question: lastQuestion, feedback: btn.dataset.fb })
            });
        });
    });
    bubble.appendChild(fbEl);
    scrollBottom();
}

// 工具函数
function escapeHtml(text) {
    const d = document.createElement('div');
    d.textContent = text;
    return d.innerHTML;
}

function scrollBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
}

// Agent 工具调用标签
const TOOL_LABELS = {
    compare_plans: '📋 版本对比',
    transfer_to_human: '👤 转接人工',
    check_system_status: '🔍 系统状态',
};

function showToolBadge(bubble, toolName) {
    const label = TOOL_LABELS[toolName] || toolName;
    const badge = document.createElement('div');
    badge.className = 'tool-badge';
    badge.textContent = `🔧 调用工具：${label}`;
    bubble.insertBefore(badge, bubble.querySelector('p'));
    scrollBottom();
}

// 事件绑定
sendBtn.addEventListener('click', () => send(inputEl.value));
inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        send(inputEl.value);
    }
});

// 示例按钮
document.querySelectorAll('.example-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        inputEl.value = btn.dataset.q;
        send(btn.dataset.q);
    });
});

inputEl.focus();
