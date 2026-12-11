export const pageTitles = {
  dashboard: 'Dashboard', analysis: '월별·기간별 분석', ledger: '가계부 내역',
  classifications: '분류 설정', assets: '자산과 부채', automation: '에이전트 실행',
};

export function resolvePage(pathname = '/', hash = '') {
  const aliases = {overview: 'dashboard', 'analysis-filter': 'analysis', cashflow: 'analysis'};
  const bookmark = hash.replace(/^#/, '');
  if (Object.hasOwn(aliases, bookmark)) return aliases[bookmark];
  if (Object.hasOwn(pageTitles, bookmark)) return bookmark;
  const path = pathname.replace(/^\/+|\/+$/g, '');
  return Object.hasOwn(pageTitles, path) ? path : 'dashboard';
}

export function monthRange(month) {
  if (typeof month !== 'string' || !/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return null;
  const [year, number] = month.split('-').map(Number);
  if (year < 1000 || year > 9999) return null;
  const last = new Date(Date.UTC(year, number, 0)).getUTCDate();
  return {start: month + '-01', end: `${month}-${last}`};
}
