export const CHAT_URL = globalThis.location?.pathname.startsWith('/assistant/')
  ? '/api/v1/sales/chat' : 'http://127.0.0.1:8000/api/v1/sales/chat';

export function createConversation() {
  return {
    id: `conv_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`,
    context: { subjectId: null, subSubjectId: null },
    messages: [],
    pending: false,
  };
}

export function maskPhones(text) {
  const numbers = /(未列名(?:分类|方向)[ \t]+\d{18,20}(?![\w-]))|\+?\(?\d(?:[ \t()-]*\d){6,}\)?/g;
  return text.replace(numbers, (match, catalogLabel) => {
    if (catalogLabel) return catalogLabel;
    const digits = match.replace(/\D/g, '');
    const tail = digits.length > 7 ? 4 : 2;
    return `${digits.slice(0, 3)}****${digits.slice(-tail)}`;
  });
}

function maskContacts(text) {
  const wechat = /((?:微信(?:号|账号)?|wechat|\bwx)(?:是|为|叫)?[\s:：=]*)([a-z0-9_-]+)/gi;
  return maskPhones(text.replace(wechat, '$1****'));
}

function sampleResponse(payload, sample) {
  const traceId = `sample-${sample}`;
  if (sample === 'error') {
    return Response.json({ code: 50300, message: '示例服务暂不可用。', data: null, traceId }, { status: 503 });
  }

  const hasCourses = sample === 'loading';
  return Response.json({
    code: 0,
    message: 'ok',
    traceId,
    data: {
      reply: hasCourses ? '示例课程已加载。' : '当前方向暂无可推荐课程。',
      intent: 'course_intro',
      subject: { subjectId: 'sub_backend', subjectName: '后端开发' },
      subSubject: { subSubjectId: 'sub_go', subSubjectName: 'Go 后端' },
      courses: hasCourses ? [{
        courseId: 'sample_go',
        courseName: 'Go 后端开发（样例）',
        durationMinutes: 96,
        coverUrl: null,
        intro: '用于检查课程卡片与封面占位。',
      }] : [],
      leadCaptured: false,
      leadId: null,
      sessionId: payload.conversationId,
    },
  });
}

export async function requestChat(payload, { sample, fetchImpl = fetch } = {}) {
  let response;
  if (sample) {
    await new Promise((resolve) => setTimeout(resolve, sample === 'loading' ? 2500 : 0));
    response = sampleResponse(payload, sample);
  } else {
    try {
      response = await fetchImpl(CHAT_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch {
      throw new Error('接口连接失败，请检查本地 FastAPI 是否已启动并允许页面跨域访问。');
    }
  }

  const body = await response.json().catch(() => null);
  if (!response.ok || body?.code !== 0) {
    const message = typeof body?.message === 'string' && body.message;
    const error = new Error(message || `接口返回异常（HTTP ${response.status}）。`);
    error.traceId = body?.traceId ?? response.headers.get('X-Trace-Id');
    throw error;
  }
  return body;
}

export async function sendTurn(conversation, message, request) {
  if (conversation.pending || !message.trim()) return;

  const payload = {
    conversationId: conversation.id,
    userId: null,
    message,
    context: { ...conversation.context },
  };
  conversation.messages.push({ role: 'user', text: maskContacts(message) });
  conversation.pending = true;

  try {
    const { data, traceId } = await request(payload);
    if (data?.sessionId !== payload.conversationId) {
      const error = new Error('响应会话 ID 与请求不一致。');
      error.traceId = traceId;
      throw error;
    }
    if (typeof data.reply !== 'string' || !Array.isArray(data.courses)) {
      throw new Error('接口返回了不完整的咨询结果。');
    }
    if (data.courses.some((course) => typeof course?.courseId !== 'string')) {
      throw new Error('课程 ID 必须由接口以字符串返回。');
    }
    if (data.intent === 'direction_guide' || data.intent === 'course_intro') {
      conversation.context = {
        subjectId: data.subject?.subjectId ?? null,
        subSubjectId: data.subSubject?.subSubjectId ?? null,
      };
    }
    conversation.messages.push({
      role: 'assistant',
      data: { ...data, reply: maskContacts(data.reply) },
      traceId,
    });
  } catch (error) {
    conversation.messages.push({
      role: 'error',
      text: maskContacts(error.message),
      traceId: error.traceId,
    });
  } finally {
    conversation.pending = false;
  }
}
