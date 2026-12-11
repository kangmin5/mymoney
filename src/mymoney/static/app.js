import {pageTitles, resolvePage, monthRange} from './navigation.mjs';
import {renderMoneyChart} from './charts.mjs';

const $ = (id) => document.getElementById(id);
const money = (v) => v === null || v === undefined ? '자료 없음' : new Intl.NumberFormat('ko-KR').format(v) + '원';
const demoMode = document.body.dataset.demo === 'true';
const states = {queued:'Mac 실행기 대기',claimed:'iPhone 조작 중',submitted:'내보내기 요청됨',waiting_mail:'메일 수신 대기',completed:'분석 완료',needs_action:'확인 필요',uncertain:'실행 결과 확인 필요',failed:'실행 실패'};
function node(tag, text, cls) { const e=document.createElement(tag); if(text!==undefined)e.textContent=text; if(cls)e.className=cls; return e; }
async function api(path, data) { const r=await fetch(path, data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Aiagent-Request':'browser'},body:JSON.stringify(data)});const body=await r.json();if(!r.ok)throw new Error(typeof body.detail==='string'?body.detail:'요청을 처리할 수 없습니다.');return body; }
function rows(target, values) { const root=$(target);root.replaceChildren();for(const row of values){const tr=node('tr');for(const value of row)tr.append(node('td',value));root.append(tr);} }

let range = {};
let ledgerPage = 1;
let loadVersion = 0;
let activePage = resolvePage(location.pathname, location.hash);

function navigate(initial = false) {
  activePage = resolvePage(location.pathname, location.hash);
  for (const panel of document.querySelectorAll('[data-page]')) {
    panel.hidden = panel.dataset.page !== activePage;
  }
  for (const link of document.querySelectorAll('[data-page-link]')) {
    const selected = link.dataset.pageLink === activePage;
    link.classList.toggle('active', selected);
    if (selected) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('analysis-filter').hidden = !['analysis', 'ledger', 'classifications'].includes(activePage);
  $('warnings').hidden = !['analysis', 'assets'].includes(activePage);
  $('page-title').textContent = pageTitles[activePage];
  document.title = pageTitles[activePage] + ' · MyMoney';
  if (activePage === 'ledger') {
    const dates = monthRange(new URLSearchParams(location.search).get('month'));
    if (dates) {
      range = dates;
      $('filter-start').value = dates.start;
      $('filter-end').value = dates.end;
      ledgerPage = 1;
    }
  }
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  if (!initial) {
    window.scrollTo({top: 0, behavior: 'instant'});
    $('page-title').focus({preventScroll: true});
  }
  load();
}

document.addEventListener('click', event => {
  const link = event.target.closest?.('a[href]');
  if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey ||
      event.shiftKey || event.altKey || link.target || link.hasAttribute('download')) return;
  const url = new URL(link.href, location.href);
  const page = url.pathname.replace(/^\/+|\/+$/g, '');
  if (url.origin !== location.origin || (url.pathname !== '/' && !Object.hasOwn(pageTitles, page))) return;
  event.preventDefault();
  history.pushState({}, '', url.pathname + url.search + url.hash);
  navigate();
});
window.addEventListener('popstate', () => navigate());
window.addEventListener('hashchange', () => navigate());

function renderLedger(ledger) {
  rows('ledger-rows', ledger.items.map(item => [
    item.transaction_date, item.transaction_time, item.direction, item.effective_transaction_type,
    item.effective_category, item.effective_subcategory, item.description, item.additional_description,
    (item.amount > 0 ? '+' : '') + money(item.amount),
    item.currency, item.payment_method, item.memo,
  ].map(value => value ?? '')));
  [...$('ledger-rows').rows].forEach((tr, index) => {
    const item = ledger.items[index];
    const noteCell = tr.insertCell();
    noteCell.className = 'ledger-note';
    if (item.user_note) noteCell.append(node('p', item.user_note));
    const noteButton = node('button', item.user_note ? '메모 수정' : '메모 추가', 'secondary');
    noteButton.type = 'button';
    noteButton.setAttribute('aria-label', (item.description || '거래') + ' 메모 작성');
    noteButton.addEventListener('click', () => openNote(item));
    noteCell.append(noteButton);
    const cell = tr.insertCell();
    const button = node('button', item.custom_category || '분류 지정', 'secondary');
    button.type = 'button';
    button.setAttribute('aria-label', (item.description || '거래') + ' 분류 변경');
    button.addEventListener('click', () => openClassification(item));
    cell.append(button);
    if (item.classification_source) {
      cell.append(node('small', item.classification_source === 'manual' ? ' 이 건만 해당' : ' 자동 규칙'));
    }
  });
  ledgerPage = ledger.page;
  $('ledger-count').textContent = ledger.total
    ? `거래 ${ledger.total.toLocaleString('ko-KR')}건`
    : '선택한 기간에 거래가 없습니다.';
  $('ledger-page').textContent = `${ledger.page} / ${ledger.pages} 페이지`;
  $('ledger-prev').disabled = ledger.page <= 1;
  $('ledger-next').disabled = ledger.page >= ledger.pages;
}

let editingTransaction;
let transactionRuleId = null;
let currentRules = [];
const classificationForm = $('classification-form');

function updateClassificationScope() {
  const single = classificationForm.elements.scope.value === 'single';
  $('classification-rule-fields').hidden = single;
  $('classification-rule-fields').disabled = single;
  classificationForm.querySelector('[type=submit]').textContent = single
    ? '이 건만 저장' : transactionRuleId ? '자동 규칙 수정' : '자동 규칙 저장';
}

classificationForm.elements.scope.addEventListener('change', updateClassificationScope);

function openClassification(item) {
  editingTransaction = item;
  classificationForm.reset();
  $('classification-transaction').textContent = [
    item.transaction_date, item.description, item.direction, money(item.amount),
  ].filter(Boolean).join(' · ');
  $('classification-original').textContent = '원본: ' + [
    item.transaction_type, item.category, item.subcategory,
  ].filter(Boolean).join(' / ');
  const rule = currentRules.find(rule => rule.id === item.classification_rule_id);
  transactionRuleId = rule?.id ?? null;
  const fields = classificationForm.elements;
  fields.scope.value = item.classification_source === 'manual' || item.direction === '변동 없음'
    ? 'single' : 'rule';
  fields.scope.querySelector('[value=rule]').disabled = item.direction === '변동 없음';
  for (const name of ['contains', 'direction', 'minimum', 'maximum', 'match_category', 'match_subcategory']) {
    fields[name].value = rule?.[name] ?? (name === 'contains' ? item.description || ''
      : name === 'direction' ? item.direction : '');
  }
  if (!rule && !item.description) fields.match_category.value = item.category || '';
  fields.category.value = item.effective_category || '';
  fields.subcategory.value = item.effective_subcategory || '';
  fields.transaction_type.value = item.classification_source === 'manual'
    ? item.effective_transaction_type : rule?.transaction_type || '';
  fields.additional_description.value = item.additional_description || '';
  suggestSalaryType(classificationForm);
  $('classification-rule-heading').textContent = rule ? '기존 자동 규칙 수정' : '새 자동 규칙 조건';
  $('classification-error').textContent = '';
  $('classification-reset').hidden = item.classification_source !== 'manual';
  updateClassificationScope();
  $('classification-dialog').showModal();
}

function classificationValues(form) {
  const fields = form.elements;
  return {
    category: fields.category.value.trim(), subcategory: fields.subcategory.value.trim(),
    transaction_type: fields.transaction_type.value || null,
    additional_description: fields.additional_description.value.trim(),
  };
}

function ruleValues(form, id) {
  const fields = form.elements;
  const contains = fields.contains.value.trim();
  const match_category = fields.match_category.value.trim() || null;
  const match_subcategory = fields.match_subcategory.value.trim() || null;
  if (!contains && !match_category && !match_subcategory) {
    throw new Error('내용 또는 원본 대분류·소분류 조건을 하나 이상 입력해 주세요.');
  }
  const minimum = fields.minimum.value ? Number(fields.minimum.value) : null;
  const maximum = fields.maximum.value ? Number(fields.maximum.value) : null;
  if (minimum !== null && maximum !== null && minimum > maximum) {
    throw new Error('최소 금액은 최대 금액 이하여야 합니다.');
  }
  return {id, contains, direction: fields.direction.value, minimum, maximum,
    match_category, match_subcategory, ...classificationValues(form)};
}

async function setClassification(reset = false) {
  const buttons = classificationForm.querySelectorAll('button');
  const single = classificationForm.elements.scope.value === 'single';
  buttons.forEach(button => { button.disabled = true; });
  try {
    if (reset || single) {
      await api('/api/classification/override', {
        key: editingTransaction.key,
        ...(reset ? {category: null} : classificationValues(classificationForm)),
      });
    } else {
      await api('/api/classification/rules', ruleValues(classificationForm, transactionRuleId));
    }
    $('notice').textContent = reset ? '이 건만 해당 지정을 해제했습니다. 자동 규칙 또는 원본 분류로 돌아갑니다.'
      : single ? '이 건만 해당하는 분류를 저장했습니다.'
      : '자동 규칙을 저장했습니다. 조건에 맞는 전체 기간의 거래에 반영됩니다. 개별 지정은 유지됩니다.';
    $('classification-dialog').close();
    await Promise.all([loadRules(), load()]);
  } catch (error) {
    $('classification-error').textContent = error.message;
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}

classificationForm.addEventListener('submit', event => {
  event.preventDefault();
  setClassification();
});
$('classification-reset').addEventListener('click', () => setClassification(true));
$('classification-cancel').addEventListener('click', () => $('classification-dialog').close());

let editingNoteTransaction;
const noteForm = $('note-form');

function openNote(item) {
  editingNoteTransaction = item;
  $('note-transaction').textContent = [item.transaction_date, item.description, money(item.amount)]
    .filter(Boolean).join(' · ');
  $('note-original').textContent = '원본 메모: ' + (item.memo || '없음');
  noteForm.elements.note.value = item.user_note || '';
  $('note-error').textContent = '';
  $('note-clear').hidden = !item.user_note;
  $('note-dialog').showModal();
}

async function saveNote(clear = false) {
  const buttons = noteForm.querySelectorAll('button');
  buttons.forEach(button => { button.disabled = true; });
  try {
    const note = clear ? '' : noteForm.elements.note.value.trim();
    await api('/api/transactions/note', {key: editingNoteTransaction.key, note});
    $('note-dialog').close();
    $('notice').textContent = note ? '이 거래의 메모를 저장했습니다.' : '이 거래의 메모를 지웠습니다.';
    await load();
  } catch (error) {
    $('note-error').textContent = error.message;
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}

noteForm.addEventListener('submit', event => { event.preventDefault(); saveNote(); });
$('note-clear').addEventListener('click', () => saveNote(true));
$('note-cancel').addEventListener('click', () => $('note-dialog').close());

const ruleForm = $('rule-form');
let editingRule = null;

function suggestSalaryType(form) {
  const fields = form.elements;
  const deposit = form === classificationForm ? editingTransaction?.amount > 0 : fields.direction.value === '입금';
  if (!fields.transaction_type.value && deposit &&
      (['급여', '근로소득'].includes(fields.category.value.trim()) || fields.subcategory.value.trim() === '급여')) {
    fields.transaction_type.value = '수입';
  }
}

for (const form of [classificationForm, ruleForm]) {
  for (const field of ['category', 'subcategory', 'direction']) {
    form.elements[field].addEventListener('input', () => suggestSalaryType(form));
  }
}

function resetRuleForm() {
  ruleForm.reset();
  editingRule = null;
  ruleForm.querySelector('[type=submit]').textContent = '규칙 추가';
  $('rule-cancel').hidden = true;
}

async function loadRules() {
  const rules = await api('/api/classification/rules');
  currentRules = rules;
  const list = $('rules-list');
  list.replaceChildren();
  for (const rule of rules) {
    const condition = [
      rule.contains, rule.direction,
      rule.match_category ? '원본 대분류: ' + rule.match_category : '',
      rule.match_subcategory ? '원본 소분류: ' + rule.match_subcategory : '',
      rule.minimum === null ? '' : money(rule.minimum) + ' 이상',
      rule.maximum === null ? '' : money(rule.maximum) + ' 이하',
    ].filter(Boolean).join(' · ');
    const item = node('li');
    const edit = node('button', '수정', 'secondary');
    const remove = node('button', '삭제', 'secondary');
    edit.type = remove.type = 'button';
    edit.addEventListener('click', () => {
      editingRule = rule.id;
      for (const field of ['contains', 'direction', 'minimum', 'maximum', 'category', 'subcategory',
        'transaction_type', 'match_category', 'match_subcategory', 'additional_description']) {
        ruleForm.elements[field].value = rule[field] ?? '';
      }
      suggestSalaryType(ruleForm);
      ruleForm.querySelector('[type=submit]').textContent = '수정 저장';
      $('rule-cancel').hidden = false;
      ruleForm.elements.contains.focus();
    });
    remove.addEventListener('click', async () => {
      remove.disabled = true;
      try {
        await api(`/api/classification/rules/${rule.id}/remove`, {});
        if (editingRule === rule.id) resetRuleForm();
        $('rule-status').textContent = '규칙을 삭제했습니다.';
        await Promise.all([loadRules(), load()]);
      } catch (error) {
        $('rule-status').textContent = error.message;
        remove.disabled = false;
      }
    });
    const salaryIncome = rule.direction === '입금' &&
      (['급여', '근로소득'].includes(rule.category) || rule.subcategory === '급여');
    const result = [rule.transaction_type || (salaryIncome ? '수입 (급여 자동 인식)' : '기존 유형 기준'), rule.category, rule.subcategory,
      rule.additional_description ? '추가 내용: ' + rule.additional_description : '']
      .filter(Boolean).join(' / ');
    item.append(node('span', condition + ' → ' + result), edit, remove);
    list.append(item);
  }
}

ruleForm.addEventListener('submit', async event => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    await api('/api/classification/rules', ruleValues(ruleForm, editingRule));
    resetRuleForm();
    $('rule-status').textContent = '분류 규칙을 저장했습니다.';
    await Promise.all([loadRules(), load()]);
  } catch (error) {
    $('rule-status').textContent = error.message;
  } finally {
    event.submitter.disabled = false;
  }
});
$('rule-cancel').addEventListener('click', resetRuleForm);

function updateMonthOptions(months) {
  const select = $('filter-month');
  const selectedRange = range.start ? monthRange(range.start.slice(0, 7)) : null;
  const selected = select.value || (selectedRange && selectedRange.end === range.end ? range.start.slice(0, 7) : '');
  select.replaceChildren(new Option('월 선택', ''));
  for (const {month} of [...months].reverse()) {
    select.add(new Option(month, month));
  }
  select.value = selected;
}

function renderDashboard(data) {
  $('dashboard-summary-month').textContent = data.current_month;
  $('period').textContent = data.current_month + ' · 이번 달 요약 및 최근 12개월 추이';
  $('dashboard-income').textContent = money(data.totals.income);
  $('dashboard-expense').textContent = money(data.totals.net_expense);
  $('dashboard-inflow').textContent = money(data.totals.total_inflow);
  $('dashboard-assets').textContent = money(data.assets.raw_assets);
  $('dashboard-asof').textContent = data.as_of
    ? '자료 기준 ' + new Date(data.as_of).toLocaleDateString('ko-KR', {timeZone: 'Asia/Seoul'}) : '자산 자료 없음';
  renderMoneyChart($('dashboard-cashflow-chart'), data.months, [
    {key: 'income', label: '수입', color: '#a4cd57'},
    {key: 'net_expense', label: '순지출', color: '#ffb367'},
  ], true);
  renderMoneyChart($('dashboard-assets-chart'), data.asset_history, [
    {key: 'raw_assets', label: '자산', color: '#96bc50'},
    {key: 'debt', label: '부채', color: '#f4af68'},
  ]);
  const assetCount = data.asset_history.filter(point => point.raw_assets !== null).length;
  $('dashboard-assets-status').textContent = assetCount === 0 ? '저장된 자산 스냅샷이 없습니다.'
    : assetCount === 1 ? '자산 자료가 한 달만 있어 변동 비교는 다음 자료부터 가능합니다.'
    : `${assetCount}개월의 자산 스냅샷을 비교합니다. 자료가 없는 기간은 보간하지 않습니다.`;
  rows('dashboard-months', data.months.map(item => [item.month, money(item.income), money(item.net_expense)]));
  rows('dashboard-asset-months', data.asset_history.map(item => [
    (item.date || item.month + ' (자료 없음)') + (item.time_precision === 'inferred' ? ' (추정)' : ''),
    money(item.raw_assets), money(item.debt),
  ]));
  rows('dashboard-recent', data.recent_transactions.map(item => [
    item.transaction_date, [item.description, item.additional_description].filter(Boolean).join(' · '),
    [item.effective_category, item.effective_subcategory].filter(Boolean).join(' / '),
    (item.amount > 0 ? '+' : '') + money(item.amount),
  ]));
  [...$('dashboard-recent').rows].forEach((tr, index) => {
    const deposit = data.recent_transactions[index].amount > 0;
    const cell = tr.cells[1];
    const text = node('span', cell.textContent);
    const icon = node('span', deposit ? '↙' : '↗', 'transaction-mark ' + (deposit ? 'deposit' : 'withdrawal'));
    icon.setAttribute('aria-hidden', 'true');
    const description = node('div', undefined, 'transaction-description');
    description.append(icon, text);
    cell.replaceChildren(description);
    tr.cells[3].className = deposit ? 'amount-positive' : 'amount-negative';
  });
  $('dashboard-recent-status').textContent = data.transaction_count
    ? `${data.current_month} · 총 ${data.transaction_count.toLocaleString('ko-KR')}건 중 최신 ${data.recent_transactions.length}건`
    : `${data.current_month}에 가져온 거래가 없습니다.`;
  $('dashboard-ledger-link').href = '/ledger?month=' + data.current_month;
}

async function load() {
 const version = ++loadVersion;
 try {
  if (activePage === 'dashboard') {
    const data = await api('/api/dashboard');
    if (version === loadVersion) renderDashboard(data);
    return;
  }
  const params = new URLSearchParams(range);
  const ledgerParams = new URLSearchParams({...range, page: ledgerPage});
  const [s, status, ledger] = await Promise.all([
    api('/api/summary?' + params), api('/api/status'),
    api('/api/transactions?' + ledgerParams),
  ]);
  if (version !== loadVersion) return;
  if (!range.start) updateMonthOptions(s.months);
  else if ($('filter-month').options.length <= 1) {
    const all = await api('/api/summary');
    if (version !== loadVersion) return;
    updateMonthOptions(all.months);
  }
  renderLedger(ledger);
  $('classification-empty').hidden = s.classifications.length > 0;
  $('classification-summary').hidden = s.classifications.length === 0;
  rows('classification-totals', s.classifications.map(item => [
    item.direction, item.transaction_type, item.category, item.subcategory || '—',
    item.count + '건', money(item.amount),
  ]));
  $('analysis-period').textContent = range.start
    ? `조회 기간 ${range.start} ~ ${range.end} · 거래 ${s.transaction_count.toLocaleString('ko-KR')}건`
    : '전체 기간';
  rows('range-totals', [[s.totals.total_inflow, s.totals.income, s.totals.net_expense, s.totals.transfers_in,
    s.totals.transfers_out].map(money)]);
  $('total-inflow').textContent = money(s.totals.total_inflow);
  $('period').textContent=s.period?`${s.period[0]} — ${s.period[1]} · 중복을 제외한 거래 기준`:'아직 가져온 거래가 없습니다.';
  $('income').textContent=money(s.totals.income);$('expense').textContent=money(s.totals.net_expense);$('debt').textContent=money(s.assets.debt);$('count').textContent=s.transaction_count.toLocaleString('ko-KR')+'건';
  $('warnings').replaceChildren(...s.warnings.map(w=>node('p','• '+w.message)));
  $('asset-total').textContent=money(s.assets.raw_assets);$('investment').textContent=money(s.assets.investment_value);$('pl').textContent=money(s.assets.investment_pl);$('net').textContent=s.assets.net_assets_confirmed===null?'확인 필요':money(s.assets.net_assets_confirmed);
  $('asof').textContent=s.as_of?'자료 기준 '+new Date(s.as_of).toLocaleDateString('ko-KR'):'스냅샷 없음';
  rows('months',s.months.map(m=>[m.month,money(m.total_inflow),money(m.income),money(m.net_expense),money(m.transfers_out)]));
  const chart=$('chart');chart.replaceChildren();const max=Math.max(1,...s.months.flatMap(m=>[m.income,m.net_expense]));
  for(const m of s.months){const group=node('div',undefined,'chart-month');for(const [type,value] of [['income',m.income],['expense',m.net_expense]]){const bar=node('div',undefined,'bar '+type);bar.style.height=Math.max(1,Math.max(0,value)/max*145)+'px';bar.title=m.month+' '+money(value);group.append(bar);}group.append(node('label',m.month.slice(2)));chart.append(group);}
  if (!s.months.length) chart.append(node('p', '선택한 기간에 거래가 없습니다.', 'muted'));
  const cats=$('categories');cats.replaceChildren();const maxCat=Math.max(1,...s.categories.map(c=>c.amount));for(const c of s.categories.slice(0,7)){const e=node('div',undefined,'category');e.append(node('span',c.category),node('strong',money(c.amount)));const track=node('div',undefined,'track');const fill=node('i');fill.style.width=Math.max(0,c.amount/maxCat*100)+'%';track.append(fill);e.append(track);cats.append(e);}
  rows('positions',[...s.positions.map(p=>[p.category,p.product_name,money(p.amount_won)]),...s.loans.map(p=>['대출',p.product_name,money(p.balance_won)])]);
  $('password-status').textContent=demoMode ? '가상 데이터에서는 실제 메일·기기 수집을 사용하지 않습니다.' : status.password_configured?'암호가 설정되어 있습니다.':'내보내기 때 지정한 암호를 설정해 주세요.';
  $('workflow-status').textContent=status.jobs.length?(states[status.jobs[0].status]||status.jobs[0].status):'실행 대기';
  $('events').replaceChildren(...status.events.map(e=>node('li',new Date(e.created_at).toLocaleString('ko-KR')+' · '+e.kind+' · '+e.detail)));
 }catch(e){if (version === loadVersion) $('notice').textContent=e.message;}
}

function applyRange(start, end) {
  if (start && end && start > end) {
    $('filter-error').textContent = '시작일은 종료일 이전이어야 합니다.';
    return;
  }
  $('filter-error').textContent = '';
  $('filter-start').value = start;
  $('filter-end').value = end;
  range = start ? {start, end} : {};
  ledgerPage = 1;
  load();
}

$('month-form').addEventListener('submit', event => {
  event.preventDefault();
  const month = $('filter-month').value;
  const [year, number] = month.split('-').map(Number);
  const lastDay = new Date(Date.UTC(year, number, 0)).getUTCDate();
  applyRange(month + '-01', `${month}-${lastDay}`);
});
$('range-form').addEventListener('submit', event => {
  event.preventDefault();
  $('filter-month').value = '';
  applyRange($('filter-start').value, $('filter-end').value);
});
$('filter-all').addEventListener('click', () => {
  $('filter-month').value = '';
  applyRange('', '');
});
$('ledger-prev').addEventListener('click', () => { ledgerPage -= 1; load(); });
$('ledger-next').addEventListener('click', () => { ledgerPage += 1; load(); });
async function action(button, path, data, text){button.disabled=true;try{await api(path,data);$('notice').textContent=text;await load();}catch(e){$('notice').textContent=e.message;}finally{button.disabled=false;}}
$('refresh').addEventListener('click',()=>action($('refresh'),'/api/jobs',{},'Mac 실행기에 iPhone 내보내기를 요청했습니다. 실행기가 켜져 있어야 진행됩니다.'));
$('collect').addEventListener('click',()=>action($('collect'),'/api/collect',{},'도착한 메일의 수집을 시작했습니다. 실행 기록에서 결과를 확인하세요.'));
$('password-form').addEventListener('submit',async e=>{e.preventDefault();const pin=$('password').value;await action(e.submitter,'/api/settings/password',{password:pin},'내보내기 암호를 설정했습니다.');$('password').value='';});
if (demoMode) {
  for (const id of ['refresh', 'collect']) {
    $(id).disabled = true;
    $(id).title = '가상 데이터에서는 실제 자료 갱신을 사용하지 않습니다.';
  }
  for (const element of $('password-form').querySelectorAll('input, button')) element.disabled = true;
}
navigate(true);setInterval(load,10000);
loadRules().catch(error => { $('rule-status').textContent = error.message; });
