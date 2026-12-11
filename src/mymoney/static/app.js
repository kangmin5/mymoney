const $ = (id) => document.getElementById(id);
const money = (v) => v === null || v === undefined ? '자료 없음' : new Intl.NumberFormat('ko-KR').format(v) + '원';
const states = {queued:'Mac 실행기 대기',claimed:'iPhone 조작 중',submitted:'내보내기 요청됨',waiting_mail:'메일 수신 대기',completed:'분석 완료',needs_action:'확인 필요',uncertain:'실행 결과 확인 필요',failed:'실행 실패'};
function node(tag, text, cls) { const e=document.createElement(tag); if(text!==undefined)e.textContent=text; if(cls)e.className=cls; return e; }
async function api(path, data) { const r=await fetch(path, data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Aiagent-Request':'browser'},body:JSON.stringify(data)});const body=await r.json();if(!r.ok)throw new Error(typeof body.detail==='string'?body.detail:'요청을 처리할 수 없습니다.');return body; }
function rows(target, values) { const root=$(target);root.replaceChildren();for(const row of values){const tr=node('tr');for(const value of row)tr.append(node('td',value));root.append(tr);} }

let range = {};
let ledgerPage = 1;
let loadVersion = 0;

function renderLedger(ledger) {
  rows('ledger-rows', ledger.items.map(item => [
    item.transaction_date, item.transaction_time, item.transaction_type,
    item.category, item.subcategory, item.description, money(item.amount),
    item.currency, item.payment_method, item.memo,
  ].map(value => value ?? '')));
  ledgerPage = ledger.page;
  $('ledger-count').textContent = ledger.total
    ? `거래 ${ledger.total.toLocaleString('ko-KR')}건`
    : '선택한 기간에 거래가 없습니다.';
  $('ledger-page').textContent = `${ledger.page} / ${ledger.pages} 페이지`;
  $('ledger-prev').disabled = ledger.page <= 1;
  $('ledger-next').disabled = ledger.page >= ledger.pages;
}

function updateMonthOptions(months) {
  const select = $('filter-month');
  const selected = select.value;
  select.replaceChildren(new Option('월 선택', ''));
  for (const {month} of [...months].reverse()) {
    select.add(new Option(month, month));
  }
  select.value = selected;
}

async function load() {
 const version = ++loadVersion;
 try {
  const params = new URLSearchParams(range);
  const ledgerParams = new URLSearchParams({...range, page: ledgerPage});
  const [s, status, ledger] = await Promise.all([
    api('/api/summary?' + params), api('/api/status'),
    api('/api/transactions?' + ledgerParams),
  ]);
  if (version !== loadVersion) return;
  if (!range.start) updateMonthOptions(s.months);
  renderLedger(ledger);
  $('analysis-period').textContent = range.start
    ? `조회 기간 ${range.start} ~ ${range.end} · 거래 ${s.transaction_count.toLocaleString('ko-KR')}건`
    : '전체 기간';
  rows('range-totals', [[s.totals.income, s.totals.net_expense, s.totals.transfers_in,
    s.totals.transfers_out].map(money)]);
  $('period').textContent=s.period?`${s.period[0]} — ${s.period[1]} · 중복을 제외한 거래 기준`:'아직 가져온 거래가 없습니다.';
  $('income').textContent=money(s.totals.income);$('expense').textContent=money(s.totals.net_expense);$('debt').textContent=money(s.assets.debt);$('count').textContent=s.transaction_count.toLocaleString('ko-KR')+'건';
  $('warnings').replaceChildren(...s.warnings.map(w=>node('p','• '+w.message)));
  $('asset-total').textContent=money(s.assets.raw_assets);$('investment').textContent=money(s.assets.investment_value);$('pl').textContent=money(s.assets.investment_pl);$('net').textContent=s.assets.net_assets_confirmed===null?'확인 필요':money(s.assets.net_assets_confirmed);
  $('asof').textContent=s.as_of?'자료 기준 '+new Date(s.as_of).toLocaleDateString('ko-KR'):'스냅샷 없음';
  rows('months',s.months.map(m=>[m.month,money(m.income),money(m.net_expense),money(m.transfers_out)]));
  const chart=$('chart');chart.replaceChildren();const max=Math.max(1,...s.months.flatMap(m=>[m.income,m.net_expense]));
  for(const m of s.months){const group=node('div',undefined,'chart-month');for(const [type,value] of [['income',m.income],['expense',m.net_expense]]){const bar=node('div',undefined,'bar '+type);bar.style.height=Math.max(1,Math.max(0,value)/max*145)+'px';bar.title=m.month+' '+money(value);group.append(bar);}group.append(node('label',m.month.slice(2)));chart.append(group);}
  if (!s.months.length) chart.append(node('p', '선택한 기간에 거래가 없습니다.', 'muted'));
  const cats=$('categories');cats.replaceChildren();const maxCat=Math.max(1,...s.categories.map(c=>c.amount));for(const c of s.categories.slice(0,7)){const e=node('div',undefined,'category');e.append(node('span',c.category),node('strong',money(c.amount)));const track=node('div',undefined,'track');const fill=node('i');fill.style.width=Math.max(0,c.amount/maxCat*100)+'%';track.append(fill);e.append(track);cats.append(e);}
  rows('positions',[...s.positions.map(p=>[p.category,p.product_name,money(p.amount_won)]),...s.loans.map(p=>['대출',p.product_name,money(p.balance_won)])]);
  $('password-status').textContent=status.password_configured?'암호가 설정되어 있습니다.':'내보내기 때 지정한 암호를 설정해 주세요.';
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
load();setInterval(load,10000);
