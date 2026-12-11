import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createConversation, requestChat, sendTurn } from './chat.mjs';

const success = (payload, overrides = {}) => ({
  code: 0,
  data: { sessionId: payload.conversationId, reply: '请先选择方向。', courses: [], ...overrides },
  traceId: 'trace-test',
});

test('课程 ID 保留上游字符串，拒绝数字形式的 ID', async () => {
  const conversation = createConversation();
  const id = '1947866074820304898';
  await sendTurn(conversation, '推荐课程', (p) => success(p, { courses: [{ courseId: id }] }));
  assert.equal(conversation.messages.at(-1).data.courses[0].courseId, id);
  await sendTurn(conversation, '还有吗', (p) => success(p, { courses: [{ courseId: 42 }] }));
  assert.equal(conversation.messages.at(-1).role, 'error');
});

test('请求使用冻结的游客契约，逐轮复用会话 ID', async () => {
  const conversation = createConversation();
  assert.match(conversation.id, /^conv_[0-9a-f]{12}$/);
  assert.notEqual(createConversation().id, conversation.id);
  conversation.context = { subjectId: 'sub_backend', subSubjectId: 'sub_go' };

  const payloads = [];
  const fetchImpl = async (url, options) => {
    assert.equal(url, 'http://127.0.0.1:8000/api/v1/sales/chat');
    assert.equal(options.method, 'POST');
    assert.equal(options.headers['Content-Type'], 'application/json');
    const payload = JSON.parse(options.body);
    payloads.push(payload);
    return Response.json(success(payload));
  };
  const request = (payload) => requestChat(payload, { fetchImpl });
  await sendTurn(conversation, '想学 Go', request);
  await sendTurn(conversation, '还有哪些课程？', request);
  assert.deepEqual(payloads, ['想学 Go', '还有哪些课程？'].map((message) => ({
    conversationId: conversation.id, userId: null, message,
    context: { subjectId: 'sub_backend', subSubjectId: 'sub_go' },
  })));
});

test('关窗期间迟到的响应只更新原会话，同会话同时只发一轮', async () => {
  const previous = createConversation();
  const delayed = Promise.withResolvers();
  const turn = sendTurn(previous, '旧问题', () => delayed.promise);
  assert.equal(previous.pending, true);
  await sendTurn(previous, '重复提交', () => assert.fail('发出了第二个请求'));
  const current = createConversation();
  await sendTurn(current, '新问题', async (payload) => success(payload, { reply: '新回复' }));
  delayed.resolve(success({ conversationId: previous.id }, { reply: '迟到的旧回复' }));
  await turn;
  assert.equal(previous.pending, false);
  assert.equal(previous.messages.length, 2);
  assert.equal(previous.messages.at(-1).data.reply, '迟到的旧回复');
  assert.equal(current.messages.at(-1).data.reply, '新回复');
});

test('发给接口的手机号保留原值，消息与错误展示脱敏', async () => {
  const conversation = createConversation();
  await sendTurn(conversation, '我同意老师联系我，手机号：13800138000。', async (payload) => {
    assert.match(payload.message, /13800138000/);
    return success(payload, { reply: '已保存 +86 138 0013 8000。' });
  });
  assert.match(conversation.messages[0].text, /138\*{4}8000/);
  assert.match(conversation.messages[1].data.reply, /\*{4}8000/);
  await sendTurn(conversation, '继续', async () => { throw new Error('无法保存 13800138000'); });
  assert.equal(conversation.messages.filter(({ role }) => role === 'error').length, 1);
  assert.doesNotMatch(JSON.stringify(conversation.messages), /13800138000|138 0013 8000/);
});

test('未列名方向保留可复制的目录编号，联系方式继续脱敏', async () => {
  const conversation = createConversation();
  const subject = '未列名分类 1514842693166444546';
  const direction = '未列名方向 1934275036071505921';
  await sendTurn(conversation, '有哪些课程？', (payload) => success(payload, {
    reply: `可选${subject}、${direction}。手机号 13800138000。`,
  }));
  const reply = conversation.messages.at(-1).data.reply;
  assert.ok(reply.includes(subject) && reply.includes(direction));
  assert.match(reply, /138\*{4}8000/);
  await sendTurn(conversation, direction, (payload) => {
    assert.equal(payload.message, direction);
    return success(payload);
  });
  assert.equal(conversation.messages.at(-2).text, direction);
});

test('HTTP 错误和会话 ID 不匹配各显示一次错误', async () => {
  const conversation = createConversation();
  await sendTurn(conversation, '第一次', (payload) => requestChat(payload, {
    fetchImpl: async () => Response.json({ code: 40000, message: '请求参数不合法', traceId: 'trace-bad' }, { status: 400 }),
  }));
  await sendTurn(conversation, '第二次', async (payload) => success(payload, { sessionId: 'conv_wrong' }));
  const errors = conversation.messages.filter(({ role }) => role === 'error');
  assert.deepEqual(errors.map(({ text }) => text), ['请求参数不合法', '响应会话 ID 与请求不一致。']);
  assert.equal(errors[0].traceId, 'trace-bad');
  assert.equal(conversation.pending, false);
});

test('保留提交原文，显示微信号时脱敏', async () => {
  const conversation = createConversation();
  await sendTurn(conversation, '微信号：demo_review', (payload) => {
    assert.match(payload.message, /demo_review/);
    return success(payload);
  });
  assert.equal(conversation.messages[0].text, '微信号：****');
});
