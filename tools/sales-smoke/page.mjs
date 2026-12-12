import { createConversation, maskPhones, requestChat, sendTurn } from './chat.mjs';

const intentNames = {
  direction_guide: '方向引导',
  course_intro: '课程介绍',
  enrollment_faq: '报名与就业咨询',
  study_faq: '学习咨询',
  lead_capture: '访客留资',
};
const standalone = location.pathname.startsWith('/assistant/');
const sample = new URLSearchParams(location.search).get('sample');
const sampleNames = { loading: '加载中', empty: '课程为空', error: '接口错误' };
const activeSample = !standalone && Object.hasOwn(sampleNames, sample) ? sample : null;

const catalog = new Map();

const byId = (id) => document.getElementById(id);
const chat = byId('chat');
const log = byId('messages');
const subject = byId('subject');
const subSubject = byId('sub-subject');
const switchButton = byId('switch');
const messageForm = byId('message-form');
const input = byId('message');
const leadForm = byId('lead-form');
const contact = byId('contact');
const contactType = byId('contact-type');

let conversation = createConversation();
let away = false;

if (activeSample) {
  const mode = byId('mode');
  mode.textContent = `模拟模式 · ${sampleNames[activeSample]}`;
  mode.classList.add('sample');
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function courseCard(course) {
  const card = element('article', '', 'course');
  const cover = element('div', '', 'cover');
  const placeholder = element('span', maskPhones(course.courseName));
  cover.append(placeholder);

  if (course.coverUrl && !course.coverUrl.startsWith('https://example.com/') && /^https?:\/\//i.test(course.coverUrl ?? '')) {
    const image = element('img');
    image.alt = `${maskPhones(course.courseName)}封面`;
    image.referrerPolicy = 'no-referrer';
    image.hidden = true;
    image.addEventListener('load', () => {
      placeholder.hidden = true;
      image.hidden = false;
    }, { once: true });
    image.src = course.coverUrl;
    cover.append(image);
  }

  card.append(cover, element('h3', maskPhones(course.courseName)),
    element('p', course.durationMinutes == null ? '时长待确认' : `${course.durationMinutes} 分钟`, 'duration'),
    element('p', course.intro ? maskPhones(course.intro) : '暂无课程简介。'));
  return card;
}

function rememberDirection({ subject: primary, subSubject: secondary }) {
  if (!primary?.subjectId) return;
  const node = catalog.get(primary.subjectId) ?? { children: new Map() };
  node.name = primary.subjectName ?? primary.subjectId;
  if (secondary?.subSubjectId) {
    node.children.set(secondary.subSubjectId, secondary.subSubjectName ?? secondary.subSubjectId);
  }
  catalog.set(primary.subjectId, node);
}

function renderMessage(message) {
  const row = element('article', '', `message ${message.role}`);
  if (message.role === 'assistant') {
    const { data } = message;
    rememberDirection(data);
    if (!standalone) row.append(element('span', intentNames[data.intent] ?? data.intent, 'intent'));
    const source = data.reply.match(/(?:^|\n)(来源：FAQ《[^》]+》)\s*$/u);
    row.append(element('p', source ? data.reply.slice(0, source.index) : data.reply, 'reply'));
    if (source) row.append(element('p', source[1], 'faq-source'));

    if (data.courses.length) {
      const courses = element('div', '', 'courses');
      courses.append(...data.courses.map(courseCard));
      row.append(courses);
    } else if (data.intent === 'course_intro') {
      row.append(element('p', '暂无课程卡片。', 'muted'));
    }
    if (data.leadCaptured && data.leadId) {
      const receipt = element('p', '留资成功 · 线索 ID ', 'receipt');
      receipt.append(element('code', data.leadId));
      row.append(receipt);
    }
  } else {
    row.append(element('p', message.text, 'reply'));
  }
  if (message.traceId && !standalone) row.append(element('small', `traceId ${message.traceId}`));
  return row;
}

function updateOptions(select, entries, selected, prompt) {
  select.replaceChildren(new Option(prompt, ''), ...Array.from(entries, ([id, name]) => new Option(name, id)));
  select.value = selected ?? '';
}

async function loadCatalog() {
  if (activeSample) return;
  const url = standalone ? '/assistant/catalog' : 'http://127.0.0.1:8000/assistant/catalog';
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error();
    const subjects = await response.json();
    for (const { subjectId, subjectName, children } of subjects) {
      catalog.set(subjectId, {
        name: subjectName,
        children: new Map(children.map(child => [child.subSubjectId, child.subSubjectName])),
      });
    }
    renderDirections();
  } catch {
    byId('catalog-status').textContent = '目录暂时无法加载，可以在咨询框输入想了解的方向。';
  }
}

function renderDirections() {
  const { subjectId, subSubjectId } = conversation.context;
  updateOptions(subject, Array.from(catalog, ([id, node]) => [id, node.name]), subjectId, '按对话引导');
  const node = catalog.get(subjectId);
  updateOptions(subSubject, node?.children ?? [], subSubjectId, '请选择方向');
  subSubject.disabled = !node?.children.size;
}

function render() {
  chat.hidden = away;
  byId('away').hidden = !away;
  switchButton.textContent = away ? '切回营销' : '临时切出';
  if (away) return;

  byId('session-id').textContent = conversation.id;
  for (const message of conversation.messages.slice(log.childElementCount)) {
    log.append(renderMessage(message));
  }
  renderDirections();
  byId('empty').hidden = conversation.messages.length > 0;
  byId('loading').hidden = !conversation.pending;
  byId('send').disabled = conversation.pending;
  byId('directions').disabled = conversation.pending;
  byId('lead-fields').disabled = conversation.pending;
  log.scrollTop = log.scrollHeight;
}

async function submit(message) {
  const owner = conversation;
  const turn = sendTurn(owner, message, (payload) => requestChat(payload, { sample: activeSample }));
  render();
  await turn;
  if (conversation === owner && !away) render();
}

byId('suggestions').addEventListener('click', (event) => {
  if (event.target.tagName === 'BUTTON' && !conversation.pending) void submit(event.target.textContent);
});

switchButton.addEventListener('click', () => {
  away = !away;
  render();
});

byId('reopen').addEventListener('click', () => {
  conversation = createConversation();
  away = false;
  log.replaceChildren();
  messageForm.reset();
  leadForm.reset();
  contact.setCustomValidity('');
  contact.inputMode = 'tel';
  byId('lead-panel').open = false;
  render();
  input.focus();
});

subject.addEventListener('change', () => {
  conversation.context = { subjectId: subject.value || null, subSubjectId: null };
  renderDirections();
});
subSubject.addEventListener('change', () => {
  conversation.context.subSubjectId = subSubject.value || null;
});

messageForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (!message || conversation.pending) return;
  input.value = '';
  void submit(message);
});

contactType.addEventListener('change', () => {
  contact.inputMode = contactType.value === '手机号' ? 'tel' : 'text';
  contact.setCustomValidity('');
});
contact.addEventListener('input', () => contact.setCustomValidity(''));

leadForm.addEventListener('submit', (event) => {
  event.preventDefault();
  if (conversation.pending || !byId('consent').checked) return;

  const type = contactType.value;
  const value = contact.value.trim();
  const phone = type === '手机号';
  const digits = value.replace(/\D/g, '');
  const valid = phone
    ? /^\+?[0-9() -]+$/.test(value) && digits.length >= 7 && digits.length <= 32
    : /^[a-z0-9_-]+$/i.test(value);
  if (!valid) {
    contact.setCustomValidity(phone ? '请输入有效的手机号。' : '微信号仅支持字母、数字、下划线和连字符。');
    contact.reportValidity();
    return;
  }

  const context = conversation.context;
  const primary = catalog.get(context.subjectId);
  const direction = primary?.children.get(context.subSubjectId) ?? primary?.name;
  const preference = direction ? `，想学${direction}` : '';
  const normalized = phone ? (value.startsWith('+') ? `+${digits}` : digits) : value;
  leadForm.reset();
  contact.inputMode = 'tel';
  void submit(`我同意老师联系我，${type}：${normalized}${preference}。`);
});

render();
void loadCatalog();
