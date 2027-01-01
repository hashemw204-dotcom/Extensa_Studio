const charts = [];
const C = { blue: '#3b82f6', cyan: '#22d3ee', violet: '#a78bfa', grid: '#232936', text: '#8b94a5' };
export { C };

export function destroyCharts() { charts.splice(0).forEach(c => c.destroy()); }

export function chart(canvas, type, data, { stacked = false, x, y, linear = false } = {}) {
  if (!canvas) return;
  Chart.defaults.color = C.text;
  Chart.defaults.borderColor = C.grid;
  const axis = title => ({ stacked, beginAtZero: true, title: { display: !!title, text: title }, grid: { color: C.grid } });
  charts.push(new Chart(canvas, {
    type, data,
    options: {
      animation: false, responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: data.datasets.length > 1, labels: { boxWidth: 10 } } },
      scales: { x: { ...axis(x), ...(linear ? { type: 'linear' } : {}) }, y: axis(y) },
    },
  }));
}
