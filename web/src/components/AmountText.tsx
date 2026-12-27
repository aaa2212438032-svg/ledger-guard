export function AmountText({
  cents,
  className = '',
  large = false,
  tone = 'default',
}: {
  cents: number;
  className?: string;
  large?: boolean;
  tone?: 'default' | 'danger' | 'warning' | 'muted';
}) {
  const neg = cents < 0;
  const abs = Math.abs(Math.round(cents));
  const intStr = Math.floor(abs / 100).toLocaleString('zh-CN');
  const decStr = '.' + String(abs % 100).padStart(2, '0');
  const colorClass =
    tone === 'danger'
      ? 'text-[#DC2626]'
      : tone === 'warning'
        ? 'text-[#D97706]'
        : tone === 'muted'
          ? 'text-[#64748B]'
          : 'text-[#0F172A]';

  if (large) {
    return (
      <span className={`tabular-nums tracking-tight ${colorClass} ${className}`}>
        <span className="text-base font-medium text-[#94A3B8] mr-0.5">
          {neg ? '-¥' : '¥'}
        </span>
        <span className="text-[26px] leading-none font-bold">{intStr}</span>
        <span className="text-sm font-normal text-[#94A3B8]">{decStr}</span>
      </span>
    );
  }

  return (
    <span className={`tabular-nums ${colorClass} ${className}`}>
      {neg ? '-' : ''}¥{intStr}
      <span className="text-[#94A3B8]">{decStr}</span>
    </span>
  );
}
