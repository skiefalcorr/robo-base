/**
 * Sparkline — lightweight SVG line chart for up to ~60 data points.
 */

interface SparklineProps {
  data: number[];
  width?: number;
  height?: number;
  color?: string;
  min?: number;
  max?: number;
  label?: string;
}

export default function Sparkline({
  data,
  width = 120,
  height = 32,
  color = '#38bdf8',
  min,
  max,
  label,
}: SparklineProps) {
  if (data.length < 2) {
    return (
      <div className="flex items-center justify-center text-slate-600 text-xs" style={{ width, height }}>
        {label ?? '—'}
      </div>
    );
  }

  const dataMin = min ?? Math.min(...data);
  const dataMax = max ?? Math.max(...data);
  const range = dataMax - dataMin || 1;

  const points = data
    .map((v, i) => {
      const x = (i / (data.length - 1)) * width;
      const y = height - ((v - dataMin) / range) * (height - 4) - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  const lastValue = data[data.length - 1];

  return (
    <div className="relative" style={{ width, height }}>
      <svg width={width} height={height} className="overflow-visible">
        <polyline
          points={points}
          fill="none"
          stroke={color}
          strokeWidth={1.5}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      </svg>
      <span className="absolute -top-1 right-0 text-[10px] font-mono text-slate-400">
        {label ? `${label} ` : ''}
        {lastValue.toFixed(1)}
      </span>
    </div>
  );
}
