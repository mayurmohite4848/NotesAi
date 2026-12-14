import React, { useMemo, useState } from 'react';
import { AlertCircle, Check, Copy, BarChart3 } from 'lucide-react';

const PALETTE = ['#818cf8', '#38bdf8', '#f472b6', '#34d399', '#fbbf24', '#a78bfa'];

function catmullRomPath(points, mapX, mapY) {
  if (!points || points.length === 0) return '';
  if (points.length === 1) return `M ${mapX(points[0][0])} ${mapY(points[0][1])}`;
  if (points.length === 2) {
    return `M ${mapX(points[0][0])} ${mapY(points[0][1])} L ${mapX(points[1][0])} ${mapY(points[1][1])}`;
  }

  const pts = [points[0], ...points, points[points.length - 1]];
  let d = `M ${mapX(points[0][0])} ${mapY(points[0][1])}`;
  for (let i = 1; i < pts.length - 2; i++) {
    const p0 = pts[i - 1];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2];

    const cp1x = mapX(p1[0]) + (mapX(p2[0]) - mapX(p0[0])) / 6;
    const cp1y = mapY(p1[1]) + (mapY(p2[1]) - mapY(p0[1])) / 6;
    const cp2x = mapX(p2[0]) - (mapX(p3[0]) - mapX(p1[0])) / 6;
    const cp2y = mapY(p2[1]) - (mapY(p3[1]) - mapY(p1[1])) / 6;

    d += ` C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)}, ${cp2x.toFixed(2)} ${cp2y.toFixed(2)}, ${mapX(p2[0]).toFixed(2)} ${mapY(p2[1]).toFixed(2)}`;
  }
  return d;
}

function formatTick(val) {
  if (!Number.isFinite(val)) return '';
  if (Math.abs(val) >= 100 || Number.isInteger(val)) return String(Math.round(val));
  return val.toFixed(1);
}

export default function ChartViewer({ chartCode }) {
  const [copied, setCopied] = useState(false);

  const parsed = useMemo(() => {
    try {
      const obj = JSON.parse((chartCode || '').trim());
      if (!obj || typeof obj !== 'object') return { error: 'Invalid chart spec' };
      return { spec: obj, error: null };
    } catch (err) {
      return { spec: null, error: err.message || 'Invalid chart JSON' };
    }
  }, [chartCode]);

  const handleCopy = () => {
    navigator.clipboard.writeText(chartCode || '');
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  if (parsed.error || !parsed.spec) {
    return (
      <div style={{
        background: '#040711',
        border: '1px solid rgba(244, 63, 94, 0.3)',
        borderRadius: '8px',
        padding: '12px',
        margin: '8px 0'
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#fb7185', fontSize: '0.78rem', marginBottom: '6px' }}>
          <AlertCircle size={14} />
          <span>Chart Spec (Raw JSON)</span>
        </div>
        <pre style={{ margin: 0, color: '#cbd5e1', fontSize: '0.78rem', overflowX: 'auto' }}>
          <code>{chartCode}</code>
        </pre>
      </div>
    );
  }

  const spec = parsed.spec;
  const chartType = String(spec.type || 'line').toLowerCase().trim();
  const W = 560;
  const H = 260;
  const padL = 56;
  const padR = 24;
  const padT = spec.title ? 34 : 20;
  const padB = 42;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const renderSvgBody = () => {
    if (chartType === 'line' || chartType === 'curve') {
      const series = Array.isArray(spec.series) ? spec.series : [];
      const allPts = series.flatMap((s) => (s.points || []).filter((p) => Array.isArray(p) && p.length >= 2));
      if (!allPts.length) return <text x={W / 2} y={H / 2} fill="#94a3b8" textAnchor="middle">No data points</text>;

      const xs = allPts.map((p) => Number(p[0]));
      const ys = allPts.map((p) => Number(p[1]));
      const xmin = Math.min(...xs);
      const xmax = Math.max(...xs) === xmin ? xmin + 1 : Math.max(...xs);
      const yminRaw = Math.min(0, ...ys);
      const ymaxRaw = Math.max(...ys);
      const yPad = (ymaxRaw - yminRaw) * 0.12 || 1;
      const ymin = yminRaw;
      const ymax = ymaxRaw + yPad;

      const mapX = (x) => padL + ((x - xmin) / (xmax - xmin)) * plotW;
      const mapY = (y) => padT + plotH - ((y - ymin) / (ymax - ymin)) * plotH;

      return (
        <>
          {[0, 0.25, 0.5, 0.75, 1].map((t, idx) => {
            const gy = padT + plotH * (1 - t);
            const val = ymin + (ymax - ymin) * t;
            return (
              <g key={idx}>
                <line x1={padL} y1={gy} x2={padL + plotW} y2={gy} stroke="rgba(148,163,184,0.16)" strokeDasharray="3 3" />
                <text x={padL - 8} y={gy + 4} fill="#94a3b8" fontSize="10" textAnchor="end">{formatTick(val)}</text>
              </g>
            );
          })}
          <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />

          {series.map((s, sIdx) => {
            const pts = (s.points || []).filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])]);
            if (pts.length < 2) return null;
            const color = PALETTE[sIdx % PALETTE.length];
            const pathD = s.smooth
              ? catmullRomPath(pts, mapX, mapY)
              : pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${mapX(p[0]).toFixed(2)} ${mapY(p[1]).toFixed(2)}`).join(' ');
            const areaD = s.areaFill
              ? `${pathD} L ${mapX(pts[pts.length - 1][0]).toFixed(2)} ${(padT + plotH).toFixed(2)} L ${mapX(pts[0][0]).toFixed(2)} ${(padT + plotH).toFixed(2)} Z`
              : null;

            return (
              <g key={sIdx}>
                {areaD && <path d={areaD} fill={color} fillOpacity="0.14" />}
                <path d={pathD} fill="none" stroke={color} strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
                {pts.map((p, pIdx) => (
                  <circle key={pIdx} cx={mapX(p[0])} cy={mapY(p[1])} r="3" fill={color} stroke="#040711" strokeWidth="1" />
                ))}
                {s.name && (
                  <g transform={`translate(${padL + plotW - 140}, ${padT + 12 + sIdx * 16})`}>
                    <line x1="0" y1="0" x2="16" y2="0" stroke={color} strokeWidth="2.4" />
                    <text x="22" y="4" fill="#cbd5e1" fontSize="11">{s.name}</text>
                  </g>
                )}
              </g>
            );
          })}
        </>
      );
    }

    if (chartType === 'scatter') {
      const pts = (spec.points || []).filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])]);
      const seriesList = Array.isArray(spec.series) ? spec.series : [];
      const labeled = Array.isArray(spec.pointLabels) ? spec.pointLabels : [];
      const tl = spec.trendLine;
      const all = [
        ...pts,
        ...seriesList.flatMap((s) => (s.points || []).filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])])),
        ...labeled.filter((l) => l && l.x != null && l.y != null).map((l) => [Number(l.x), Number(l.y)]),
        ...(Array.isArray(tl) ? tl.filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])]) : [])
      ];
      if (!all.length) return null;

      const xs = all.map((p) => p[0]);
      const ys = all.map((p) => p[1]);
      const xPad = (Math.max(...xs) - Math.min(...xs)) * 0.15 || 1;
      const yPad = (Math.max(...ys) - Math.min(...ys)) * 0.15 || 1;
      const xmin = Math.min(...xs) - xPad;
      const xmax = Math.max(...xs) + xPad;
      const ymin = Math.min(...ys) - yPad;
      const ymax = Math.max(...ys) + yPad;

      const mapX = (x) => padL + ((x - xmin) / (xmax - xmin)) * plotW;
      const mapY = (y) => padT + plotH - ((y - ymin) / (ymax - ymin)) * plotH;

      const ch = spec.crosshairs;
      const tlPts = Array.isArray(tl) ? tl.filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])]) : [];
      const tlPath = tlPts.length >= 2
        ? (tlPts.length >= 3 && spec.smoothTrend !== false
            ? catmullRomPath(tlPts, mapX, mapY)
            : tlPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${mapX(p[0]).toFixed(2)} ${mapY(p[1]).toFixed(2)}`).join(' '))
        : '';

      return (
        <>
          <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />

          {ch && ch.x != null && ch.y != null && (
            <g>
              <line x1={mapX(Number(ch.x))} y1={padT} x2={mapX(Number(ch.x))} y2={padT + plotH} stroke="#94a3b8" strokeDasharray="4 4" />
              <line x1={padL} y1={mapY(Number(ch.y))} x2={padL + plotW} y2={mapY(Number(ch.y))} stroke="#94a3b8" strokeDasharray="4 4" />
              {ch.xLabel && <text x={mapX(Number(ch.x)) + 5} y={padT + plotH - 6} fill="#94a3b8" fontSize="10">{ch.xLabel}</text>}
              {ch.yLabel && <text x={padL + 6} y={mapY(Number(ch.y)) - 5} fill="#94a3b8" fontSize="10">{ch.yLabel}</text>}
            </g>
          )}

          {tlPath && (
            <path d={tlPath} fill="none" stroke="#f472b6" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          )}

          {seriesList.map((s, sIdx) => {
            const sPts = (s.points || []).filter((p) => Array.isArray(p) && p.length >= 2).map((p) => [Number(p[0]), Number(p[1])]);
            if (!sPts.length) return null;
            const color = PALETTE[sIdx % PALETTE.length];
            const sName = String(s.name || '');
            const isLineSeries = (sName.toLowerCase().includes('line') || sName.toLowerCase().includes('boundary')) && sPts.length >= 2;
            return (
              <g key={`sc-s-${sIdx}`}>
                {isLineSeries ? (
                  <path
                    d={sPts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${mapX(p[0]).toFixed(2)} ${mapY(p[1]).toFixed(2)}`).join(' ')}
                    fill="none" stroke="#f472b6" strokeWidth="2.2"
                  />
                ) : (
                  sPts.map((p, pIdx) => (
                    <circle key={pIdx} cx={mapX(p[0])} cy={mapY(p[1])} r="4" fill={color} stroke="#040711" strokeWidth="1" />
                  ))
                )}
                {sName && (
                  <g transform={`translate(${padL + plotW - 140}, ${padT + 12 + sIdx * 16})`}>
                    <circle cx="6" cy="0" r="3.5" fill={color} />
                    <text x="16" y="4" fill="#cbd5e1" fontSize="11">{sName}</text>
                  </g>
                )}
              </g>
            );
          })}

          {pts.map((p, idx) => (
            <circle key={`pt-${idx}`} cx={mapX(p[0])} cy={mapY(p[1])} r="4" fill="#818cf8" stroke="#040711" strokeWidth="1" />
          ))}

          {labeled.map((pl, idx) => (
            <g key={`pl-${idx}`}>
              <circle cx={mapX(Number(pl.x))} cy={mapY(Number(pl.y))} r="4.5" fill="#38bdf8" stroke="#040711" strokeWidth="1.2" />
              {pl.label && (
                <text x={mapX(Number(pl.x)) + 8} y={mapY(Number(pl.y)) + 4} fill="#e2e8f0" fontSize="11">{pl.label}</text>
              )}
            </g>
          ))}
        </>
      );
    }

    if (chartType === 'boxplot') {
      const boxes = Array.isArray(spec.boxes) ? spec.boxes : [];
      if (!boxes.length) return null;
      const vals = boxes.flatMap((b) => [b.min, b.q1, b.median, b.q3, b.max, ...(b.outliers || [])].filter((v) => v != null).map(Number));
      const vmin = Math.min(...vals);
      const vmax = Math.max(...vals);
      const pad = (vmax - vmin) * 0.12 || 1;
      const lo = vmin - pad;
      const hi = vmax + pad;
      const mapX = (v) => padL + ((v - lo) / (hi - lo)) * plotW;
      const rowH = plotH / boxes.length;

      return (
        <>
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />
          {boxes.map((b, i) => {
            const cy = padT + rowH * (i + 0.5);
            const bh = Math.min(34, rowH * 0.55);
            return (
              <g key={i}>
                {b.label && <text x={padL - 8} y={cy + 4} fill="#cbd5e1" fontSize="11" textAnchor="end">{b.label}</text>}
                <line x1={mapX(b.min)} y1={cy} x2={mapX(b.q1)} y2={cy} stroke="#94a3b8" strokeWidth="1.5" />
                <line x1={mapX(b.q3)} y1={cy} x2={mapX(b.max)} y2={cy} stroke="#94a3b8" strokeWidth="1.5" />
                <line x1={mapX(b.min)} y1={cy - bh * 0.35} x2={mapX(b.min)} y2={cy + bh * 0.35} stroke="#94a3b8" strokeWidth="1.5" />
                <line x1={mapX(b.max)} y1={cy - bh * 0.35} x2={mapX(b.max)} y2={cy + bh * 0.35} stroke="#94a3b8" strokeWidth="1.5" />
                <rect
                  x={mapX(b.q1)} y={cy - bh / 2}
                  width={Math.max(4, mapX(b.q3) - mapX(b.q1))} height={bh}
                  fill="rgba(99,102,241,0.32)" stroke="#818cf8" strokeWidth="1.8" rx="3"
                />
                <line x1={mapX(b.median)} y1={cy - bh / 2} x2={mapX(b.median)} y2={cy + bh / 2} stroke="#f472b6" strokeWidth="2.5" />
                {(b.outliers || []).map((o, oIdx) => (
                  <circle key={oIdx} cx={mapX(Number(o))} cy={cy} r="4" fill="#fb7185" stroke="#040711" strokeWidth="1" />
                ))}
              </g>
            );
          })}
        </>
      );
    }

    if (chartType === 'bar' || chartType === 'histogram') {
      const values = (spec.values || []).map(Number);
      const labels = spec.labels || [];
      if (!values.length) return null;
      const ymax = Math.max(...values) * 1.15 || 1;
      const slotW = plotW / values.length;
      const barW = Math.max(10, slotW * 0.65);

      return (
        <>
          <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke="#64748b" strokeWidth="1.2" />
          {values.map((v, i) => {
            const bh = (v / ymax) * plotH;
            const bx = padL + i * slotW + (slotW - barW) / 2;
            const by = padT + plotH - bh;
            return (
              <g key={i}>
                <rect x={bx} y={by} width={barW} height={bh} fill="#6366f1" stroke="#818cf8" rx="2" />
                <text x={bx + barW / 2} y={padT + plotH + 14} fill="#94a3b8" fontSize="10" textAnchor="middle">
                  {labels[i] ?? i + 1}
                </text>
              </g>
            );
          })}
        </>
      );
    }

    if (chartType === 'vectors') {
      const vecs = Array.isArray(spec.vectors) ? spec.vectors : [];
      if (!vecs.length) return null;
      const xs = [0, ...vecs.map((v) => Number(v.x || 0))];
      const ys = [0, ...vecs.map((v) => Number(v.y || 0))];
      const xmin = Math.min(...xs);
      const xmax = Math.max(...xs);
      const ymin = Math.min(...ys);
      const ymax = Math.max(...ys);
      const span = Math.max(xmax - xmin, ymax - ymin, 1);
      const mapX = (x) => padL + ((x - (xmin - span * 0.1)) / (span * 1.25)) * plotW;
      const mapY = (y) => padT + plotH - ((y - (ymin - span * 0.1)) / (span * 1.25)) * plotH;
      const ox = mapX(0);
      const oy = mapY(0);

      return (
        <>
          <defs>
            <marker id="vec-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8" />
            </marker>
          </defs>
          <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#475569" strokeWidth="1" />
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke="#475569" strokeWidth="1" />
          {vecs.map((v, idx) => {
            const vx = mapX(Number(v.x || 0));
            const vy = mapY(Number(v.y || 0));
            const col = PALETTE[idx % PALETTE.length];
            return (
              <g key={idx}>
                <line x1={ox} y1={oy} x2={vx} y2={vy} stroke={col} strokeWidth="2.4" markerEnd="url(#vec-arrow)" />
                <text x={vx + 6} y={vy - 4} fill="#f8fafc" fontSize="11" fontWeight="600">{v.label || `v${idx + 1}`}</text>
              </g>
            );
          })}
          {spec.angleLabel && (
            <text x={ox + 24} y={oy - 10} fill="#fbbf24" fontSize="11">{spec.angleLabel}</text>
          )}
        </>
      );
    }

    return null;
  };

  return (
    <div style={{
      background: '#040711',
      border: '1px solid rgba(56, 189, 248, 0.28)',
      borderRadius: '10px',
      overflow: 'hidden',
      margin: '10px 0',
      boxShadow: '0 4px 16px rgba(0, 0, 0, 0.4)'
    }}>
      <div style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '6px 12px',
        background: 'rgba(255, 255, 255, 0.03)',
        borderBottom: '1px solid rgba(255, 255, 255, 0.06)',
        fontSize: '0.72rem',
        color: 'var(--text-dim)'
      }}>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontWeight: 600, color: '#38bdf8' }}>
          <BarChart3 size={14} />
          <span>{spec.title || `Interactive ${chartType.toUpperCase()} Chart`}</span>
        </span>
        <button
          onClick={handleCopy}
          style={{
            background: 'transparent',
            border: 'none',
            color: 'var(--text-muted)',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            gap: '4px',
            fontSize: '0.72rem'
          }}
        >
          {copied ? <Check size={12} color="#34d399" /> : <Copy size={12} />}
          <span>{copied ? 'Copied' : 'Copy Spec'}</span>
        </button>
      </div>
      <div style={{ padding: '10px 12px', overflowX: 'auto' }}>
        <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxWidth: '580px', height: 'auto', display: 'block', margin: '0 auto' }} role="img" aria-label={spec.title || 'Chart'}>
          {renderSvgBody()}
          {(spec.xLabel || spec.axisLabel) && (
            <text x={padL + plotW / 2} y={H - 8} fill="#cbd5e1" fontSize="11" fontWeight="600" textAnchor="middle">
              {spec.xLabel || spec.axisLabel}
            </text>
          )}
          {spec.yLabel && (
            <text
              x={16} y={padT + plotH / 2}
              fill="#cbd5e1" fontSize="11" fontWeight="600" textAnchor="middle"
              transform={`rotate(-90, 16, ${padT + plotH / 2})`}
            >
              {spec.yLabel}
            </text>
          )}
        </svg>
      </div>
    </div>
  );
}

