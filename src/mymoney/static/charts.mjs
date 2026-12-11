const won = value => new Intl.NumberFormat('ko-KR').format(value) + '원';
const compact = value => new Intl.NumberFormat('ko-KR', {notation: 'compact', maximumFractionDigits: 1}).format(value);

export function chartDomain(points, keys, includeZero = false) {
  const values = points.flatMap(point => keys.map(key => point[key])).filter(Number.isFinite);
  if (!values.length) return null;
  let min = Math.min(...values, ...(includeZero ? [0] : []));
  let max = Math.max(...values, ...(includeZero ? [0] : []));
  if (min === max) {
    const margin = Math.max(1, Math.abs(min) * 0.1);
    min -= margin;
    max += margin;
  }
  return {min, max};
}

export function renderMoneyChart(root, points, series, bars = false) {
  const doc = root.ownerDocument;
  const domain = chartDomain(points, series.map(item => item.key), bars);
  if (!domain) {
    const empty = doc.createElement('p');
    empty.className = 'muted';
    empty.textContent = '표시할 자료가 없습니다.';
    root.replaceChildren(empty);
    return;
  }
  const width = Math.max(560, points.length * 54 + 100), height = 260;
  const left = 72, right = width - 25, top = 25, bottom = height - 45;
  const step = (right - left) / Math.max(1, points.length);
  const x = index => left + step * (index + 0.5);
  const y = value => bottom - (value - domain.min) / (domain.max - domain.min) * (bottom - top);
  const element = (tag, attrs = {}, text) => {
    const item = doc.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, value);
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const svg = element('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img',
    'aria-label': root.getAttribute('aria-label') || '금액 추이'});
  svg.append(element('title', {}, root.getAttribute('aria-label') || '금액 추이'));
  for (let index = 0; index <= 4; index++) {
    const value = domain.min + (domain.max - domain.min) * index / 4;
    svg.append(element('line', {x1: left, x2: right, y1: y(value), y2: y(value), class: 'chart-grid'}));
    svg.append(element('text', {x: left - 10, y: y(value) + 4, 'text-anchor': 'end', class: 'chart-tick'}, compact(value)));
  }
  if (domain.min < 0 && domain.max > 0) {
    svg.append(element('line', {x1: left, x2: right, y1: y(0), y2: y(0), class: 'chart-zero'}));
  }
  points.forEach((point, index) => {
    svg.append(element('text', {x: x(index), y: bottom + 24, 'text-anchor': 'middle', class: 'chart-tick'}, point.month.slice(2)));
  });
  series.forEach((item, seriesIndex) => {
    const patternId = `${root.id}-stripe-${seriesIndex}`;
    if (bars) {
      const defs = element('defs');
      const pattern = element('pattern', {id: patternId, width: 7, height: 7, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(-35)'});
      pattern.append(element('rect', {width: 7, height: 7, fill: item.color}));
      pattern.append(element('rect', {width: 2.5, height: 7, fill: '#fff', opacity: .18}));
      defs.append(pattern);
      svg.append(defs);
    }
    const barWidth = Math.min(18, step / (series.length + 1));
    points.forEach((point, index) => {
      const value = point[item.key];
      if (!Number.isFinite(value)) return;
      let mark;
      if (bars) {
        mark = element('rect', {
          x: x(index) + (seriesIndex - series.length / 2) * barWidth,
          y: Math.min(y(0), y(value)), width: Math.max(1, barWidth - 2),
          height: Math.max(1, Math.abs(y(value) - y(0))), rx: 4,
          fill: index === points.length - 1 ? `url(#${patternId})` : item.color,
          opacity: index === points.length - 1 ? 1 : .55,
        });
      } else {
        if (index > 0 && Number.isFinite(points[index - 1][item.key])) {
          svg.append(element('line', {x1: x(index - 1), y1: y(points[index - 1][item.key]),
            x2: x(index), y2: y(value), stroke: item.color, 'stroke-width': 2.5}));
        }
        mark = element('circle', {cx: x(index), cy: y(value), r: 4, fill: item.color});
      }
      mark.append(element('title', {}, `${point.date || point.month} · ${item.label} ${won(value)}`));
      svg.append(mark);
    });
  });
  root.replaceChildren(svg);
}
