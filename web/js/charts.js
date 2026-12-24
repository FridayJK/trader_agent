import { fmt, volFmt, isNum } from './utils.js';

const instances = new Set();

export function initChart(el) {
  if (!el || !window.echarts) return null;
  let chart = window.echarts.getInstanceByDom(el);
  if (!chart) chart = window.echarts.init(el, null, { renderer: 'canvas' });
  instances.add(chart);
  return chart;
}

export function disposeCharts() {
  instances.forEach((c) => {
    try { c.dispose(); } catch (e) {}
  });
  instances.clear();
}

window.addEventListener('resize', () => {
  instances.forEach((c) => {
    try { c.resize(); } catch (e) {}
  });
});

const C = {
  text: '#eaf2ff', text2: '#a7b9d5', text3: '#7185a5', text4: '#50627e',
  line: 'rgba(143,177,230,.14)', grid: 'rgba(143,177,230,.075)',
  mint: '#5ae3c0', blue: '#6ea8ff', amber: '#f5c56d', coral: '#ff8194', purple: '#b09cff',
  bg: 'rgba(8,21,40,.97)',
};

const TOOLTIP = {
  backgroundColor: C.bg,
  borderColor: 'rgba(143,177,230,.24)',
  borderWidth: 1,
  padding: [10, 12],
  textStyle: { color: C.text, fontSize: 11 },
  extraCssText: 'border-radius:10px; box-shadow:0 14px 34px rgba(0,0,0,.35);',
  confine: true,
};

function axis(extra = {}) {
  return {
    axisLine: { lineStyle: { color: C.line } },
    axisTick: { show: false },
    axisLabel: { color: C.text3, fontSize: 10 },
    splitLine: { show: true, lineStyle: { color: C.grid } },
    ...extra,
  };
}

function noSplit(extra = {}) {
  return {
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { color: C.text3, fontSize: 10 },
    splitLine: { show: false },
    ...extra,
  };
}

// ---------------------------------------------------------------------------
// Overview: 维度平均贡献条形图
// ---------------------------------------------------------------------------
export function renderDimContributionChart(el, dims) {
  const chart = initChart(el);
  if (!chart) return;
  const sorted = [...dims].sort((a, b) => (a.contribution_mean || 0) - (b.contribution_mean || 0));
  const data = sorted.map((d) => {
    const v = Number(d.contribution_mean || 0);
    return {
      value: Number(v.toFixed(4)),
      itemStyle: {
        color: v >= 0 ? (d.color || C.mint) : C.coral,
        borderRadius: v >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4],
      },
    };
  });
  chart.setOption({
    animationDuration: 500,
    grid: { left: 68, right: 48, top: 4, bottom: 22 },
    tooltip: {
      ...TOOLTIP,
      trigger: 'axis',
      axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(255,255,255,.03)' } },
      formatter: (ps) => {
        const p = ps[0];
        const d = sorted[p.dataIndex];
        return `<div style="font-weight:600;margin-bottom:5px">${d.id} · ${d.name}</div>
          <div>平均贡献 <b style="color:${d.contribution_mean >= 0 ? C.mint : C.coral}">${Number(d.contribution_mean).toFixed(3)}</b></div>
          <div>平均得分 ${Number(d.score_mean).toFixed(2)}　平均权重 ${(Number(d.weight_mean) * 100).toFixed(1)}%</div>
          <div>平均置信 ${(Number(d.confidence_mean) * 100).toFixed(0)}%</div>`;
      },
    },
    xAxis: axis({
      type: 'value', axisLabel: { color: C.text3, fontSize: 9, formatter: (v) => `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}` },
      splitNumber: 4,
    }),
    yAxis: noSplit({ type: 'category', data: sorted.map((d) => d.short), axisLabel: { color: C.text2, fontSize: 10 } }),
    series: [{
      type: 'bar', barWidth: 9, data,
      label: {
        show: true, position: 'right', color: C.text3, fontSize: 9, fontFamily: 'SF Mono, monospace',
        formatter: (p) => `${Number(p.value) > 0 ? '+' : ''}${Number(p.value).toFixed(3)}`,
      },
    }],
  });
}

// ---------------------------------------------------------------------------
// Stock: 维度雷达
// ---------------------------------------------------------------------------
export function renderRadarChart(el, dims) {
  const chart = initChart(el);
  if (!chart) return;
  const dir = dims.filter((d) => d.kind === 'direction');
  const values = dir.map((d) => Math.round(50 + Math.max(-1, Math.min(1, Number(d.score || 0))) * 50));
  chart.setOption({
    ...TOOLTIP,
    tooltip: {
      ...TOOLTIP,
      trigger: 'item',
      formatter: () => {
        const rows = dir.map((d) => `<div style="display:flex;justify-content:space-between;gap:18px"><span>${d.short}</span><span style="font-family:monospace;color:${Number(d.score) >= 0 ? C.mint : C.coral}">${Number(d.score).toFixed(2)}</span></div>`).join('');
        return `<div style="font-weight:600;margin-bottom:6px">原始维度得分（-1 ~ +1）</div>${rows}`;
      },
    },
    radar: {
      indicator: dir.map((d) => ({ name: d.short, max: 100, min: 0 })),
      radius: '64%', center: ['50%', '54%'], splitNumber: 4,
      axisName: { color: C.text2, fontSize: 10 },
      axisLine: { lineStyle: { color: 'rgba(143,177,230,.15)' } },
      splitLine: { lineStyle: { color: 'rgba(143,177,230,.13)' } },
      splitArea: { areaStyle: { color: ['rgba(100,150,230,.015)', 'rgba(100,150,230,.045)'] } },
    },
    series: [{
      type: 'radar',
      symbolSize: 3,
      lineStyle: { color: C.mint, width: 1.8 },
      itemStyle: { color: C.mint },
      areaStyle: { color: 'rgba(111,231,200,.18)' },
      data: [{ value: values, name: '当前维度得分' }],
    }],
  });
}

// ---------------------------------------------------------------------------
// Stock: K 线 + 成交量 + MACD/KDJ
// ---------------------------------------------------------------------------
export function renderKlineChart(el, data, indicator = 'MACD', levels = null) {
  const chart = initChart(el);
  if (!chart) return;
  const dates = data.dates;
  const startPct = Math.max(0, Math.round(100 - Math.min(120, dates.length) / dates.length * 100));

  const xAxes = [0, 1, 2].map((i) => ({
    type: 'category', data: dates, gridIndex: i, boundaryGap: true,
    axisLine: { lineStyle: { color: C.line } }, axisTick: { show: false },
    axisLabel: { show: i === 2, color: C.text3, fontSize: 10, hideOverlap: true, formatter: (v) => String(v).slice(5) },
    splitLine: { show: false },
    axisPointer: { label: { backgroundColor: '#1a3357', color: C.text, fontSize: 10 } },
  }));
  const yAxes = [
    axis({ gridIndex: 0, scale: true, splitNumber: 4, axisLabel: { color: C.text3, fontSize: 9, formatter: (v) => Number(v).toFixed(0) } }),
    noSplit({ gridIndex: 1, splitNumber: 2, axisLabel: { fontSize: 9, formatter: (v) => volFmt(v) } }),
    axis({ gridIndex: 2, scale: true, splitNumber: 2, axisLabel: { fontSize: 9, formatter: (v) => Number(v).toFixed(1) } }),
  ];

  const series = [];
  const candle = {
    name: 'K线', type: 'candlestick', xAxisIndex: 0, yAxisIndex: 0, data: data.kline,
    itemStyle: { color: 'rgba(90,227,192,.82)', color0: 'rgba(255,129,148,.82)', borderColor: C.mint, borderColor0: C.coral, borderWidth: 1 },
    barMaxWidth: 10,
  };
  if (levels && isNum(levels.support) && isNum(levels.resistance)) {
    candle.markLine = {
      symbol: 'none', silent: true,
      lineStyle: { type: 'dashed', width: 1, color: 'rgba(110,168,255,.55)' },
      label: { position: 'insideEndTop', color: C.blue, fontSize: 9, formatter: (p) => p.name },
      data: [
        { name: `压力 ${Number(levels.resistance).toFixed(2)}`, yAxis: Number(levels.resistance), lineStyle: { color: 'rgba(255,129,148,.55)' }, label: { color: C.coral } },
        { name: `支撑 ${Number(levels.support).toFixed(2)}`, yAxis: Number(levels.support) },
      ],
    };
  }
  series.push(candle);

  const ma = (key, color) => ({ name: key.toUpperCase(), type: 'line', data: data[key], xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, smooth: false, lineStyle: { width: 1.1, color, opacity: 0.9 }, itemStyle: { color }, emphasis: { disabled: true } });
  series.push(ma('ma5', C.amber), ma('ma20', C.blue), ma('ma60', C.purple));

  const volData = data.volume.map((v, i) => ({
    value: v,
    itemStyle: { color: (data.kline[i] && data.kline[i][1] >= data.kline[i][0]) ? 'rgba(90,227,192,.48)' : 'rgba(255,129,148,.48)' },
  }));
  series.push({ name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: volData, barMaxWidth: 6 });

  if (indicator === 'KDJ') {
    series.push({ name: 'K', type: 'line', data: data.kdj_k, xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.15, color: C.amber }, itemStyle: { color: C.amber }, emphasis: { disabled: true } });
    series.push({ name: 'D', type: 'line', data: data.kdj_d, xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.15, color: C.blue }, itemStyle: { color: C.blue }, emphasis: { disabled: true } });
    series.push({ name: 'J', type: 'line', data: data.kdj_j, xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.15, color: C.purple }, itemStyle: { color: C.purple }, emphasis: { disabled: true } });
  } else {
    const hist = data.macd_hist.map((v) => ({ value: v, itemStyle: { color: Number(v) >= 0 ? 'rgba(90,227,192,.58)' : 'rgba(255,129,148,.58)' } }));
    series.push({ name: 'MACD柱', type: 'bar', data: hist, xAxisIndex: 2, yAxisIndex: 2, barMaxWidth: 5 });
    series.push({ name: 'DIF', type: 'line', data: data.dif, xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.15, color: C.amber }, itemStyle: { color: C.amber }, emphasis: { disabled: true } });
    series.push({ name: 'DEA', type: 'line', data: data.dea, xAxisIndex: 2, yAxisIndex: 2, showSymbol: false, lineStyle: { width: 1.15, color: C.blue }, itemStyle: { color: C.blue }, emphasis: { disabled: true } });
  }

  const tooltip = {
    ...TOOLTIP,
    trigger: 'axis',
    axisPointer: { type: 'cross', crossStyle: { color: 'rgba(143,177,230,.32)' }, label: { backgroundColor: '#1a3357', color: C.text, fontSize: 10 } },
    formatter: (ps) => {
      const idx = ps[0]?.dataIndex;
      if (idx === undefined) return '';
      const k = data.kline[idx] || [];
      const ma5 = data.ma5[idx], ma20 = data.ma20[idx], ma60 = data.ma60[idx];
      const last = indicator === 'KDJ'
        ? `KDJ　K ${fmt(data.kdj_k[idx], 1)}　D ${fmt(data.kdj_d[idx], 1)}　J ${fmt(data.kdj_j[idx], 1)}`
        : `MACD　DIF ${fmt(data.dif[idx], 2)}　DEA ${fmt(data.dea[idx], 2)}　柱 ${fmt(data.macd_hist[idx], 2)}`;
      return `<div style="font-family:monospace;font-size:11px;line-height:1.7;min-width:170px">
        <div style="color:#eaf2ff;font-weight:600;margin-bottom:3px">${dates[idx]}</div>
        <div>开 ${fmt(k[0], 2)}　高 ${fmt(k[3], 2)}</div>
        <div>低 ${fmt(k[2], 2)}　收 ${fmt(k[1], 2)}</div>
        <div style="color:#a7b9d5">MA5 ${fmt(ma5, 2)}　MA20 ${fmt(ma20, 2)}　MA60 ${fmt(ma60, 2)}</div>
        <div>成交量 ${volFmt(data.volume[idx])}</div>
        <div style="color:#a7b9d5">${last}</div>
      </div>`;
    },
  };

  chart.setOption({
    animation: false,
    tooltip,
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 52, right: 18, top: 16, height: '43%' },
      { left: 52, right: 18, top: '59%', height: '10%' },
      { left: 52, right: 18, top: '73%', height: '16%' },
    ],
    xAxis: xAxes, yAxis: yAxes, series,
    dataZoom: [{ type: 'inside', xAxisIndex: [0, 1, 2], start: startPct, end: 100, zoomOnMouseWheel: true, moveOnMouseMove: false }],
  }, true);
}

// ---------------------------------------------------------------------------
// Backtest: equity curve + calibration
// ---------------------------------------------------------------------------
export function renderEquityCurveChart(el, curve) {
  const chart = initChart(el);
  if (!chart) return;
  const labels = curve.map((p, i) => (i === 0 ? '起点' : String(p.date).slice(5)));
  const mk = (name, key, color, width = 1.8) => ({
    name, type: 'line', data: curve.map((p) => p[key]), showSymbol: false, smooth: false,
    lineStyle: { width, color }, itemStyle: { color }, emphasis: { disabled: true },
  });
  chart.setOption({
    animationDuration: 500,
    tooltip: {
      ...TOOLTIP, trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: 'rgba(143,177,230,.25)' } },
      formatter: (ps) => {
        const i = ps[0].dataIndex; const p = curve[i];
        const f = (v) => `${((Number(v) - 1) * 100).toFixed(1)}%`;
        return `<div style="font-weight:600;margin-bottom:4px">${i === 0 ? '起点' : p.date}</div>
          <div>动态权重组合 <b style="color:${C.mint}">${f(p.dynamic)}</b></div>
          <div>先验权重组合 <b style="color:${C.blue}">${f(p.static)}</b></div>
          <div>沪深300 <b style="color:${C.text2}">${f(p.benchmark)}</b></div>`;
      },
    },
    grid: { left: 46, right: 16, top: 12, bottom: 27 },
    xAxis: axis({ type: 'category', data: labels, boundaryGap: false, splitLine: { show: false }, axisLabel: { color: C.text3, fontSize: 10, interval: Math.max(0, Math.floor(labels.length / 6) - 1) } }),
    yAxis: axis({ type: 'value', scale: true, splitNumber: 4, axisLabel: { color: C.text3, fontSize: 10, formatter: (v) => Number(v).toFixed(2) } }),
    series: [mk('动态权重', 'dynamic', C.mint, 2.1), mk('先验权重', 'static', C.blue, 1.5), mk('沪深300', 'benchmark', 'rgba(157,177,205,.75)', 1.4)],
  });
}

export function renderCalibrationChart(el, bins) {
  const chart = initChart(el);
  if (!chart) return;
  const labels = bins.map((b) => `${(b.predicted * 100).toFixed(1)}%`);
  chart.setOption({
    animationDuration: 500,
    tooltip: {
      ...TOOLTIP, trigger: 'axis', axisPointer: { type: 'shadow' },
      formatter: (ps) => {
        const i = ps[0].dataIndex; const b = bins[i];
        return `<div style="font-weight:600;margin-bottom:4px">预测概率 ${(b.predicted * 100).toFixed(1)}%</div>
          <div>实际跑赢占比 <b style="color:${C.mint}">${(b.actual * 100).toFixed(1)}%</b></div>
          <div>样本数 ${b.count}</div>`;
      },
    },
    grid: { left: 44, right: 16, top: 26, bottom: 28 },
    legend: { top: 0, right: 4, itemWidth: 8, itemHeight: 8, textStyle: { color: C.text3, fontSize: 10 }, data: ['预测概率', '实际占比'] },
    xAxis: axis({ type: 'category', data: labels, splitLine: { show: false }, axisLabel: { color: C.text3, fontSize: 9 } }),
    yAxis: axis({ type: 'value', min: 0, max: 1, splitNumber: 3, axisLabel: { color: C.text3, fontSize: 9, formatter: (v) => `${Math.round(v * 100)}%` } }),
    series: [
      { name: '预测概率', type: 'bar', barWidth: 12, data: bins.map((b) => b.predicted), itemStyle: { color: 'rgba(110,168,255,.55)', borderRadius: [3, 3, 0, 0] } },
      { name: '实际占比', type: 'bar', barWidth: 12, data: bins.map((b) => b.actual), itemStyle: { color: 'rgba(90,227,192,.78)', borderRadius: [3, 3, 0, 0] } },
    ],
  });
}
