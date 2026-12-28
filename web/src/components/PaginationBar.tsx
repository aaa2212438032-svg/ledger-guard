import { ChevronLeft, ChevronRight } from 'lucide-react';

export function PaginationBar({
  total,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
}: {
  total: number;
  page: number;
  pageSize: number;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange?: (nextSize: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = total === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const end = Math.min(total, safePage * pageSize);

  return (
    <div className="px-4 py-2.5 bg-[#F8FAFC] border-t border-[#E2E8F0] flex flex-wrap items-center justify-between gap-3 text-xs text-[#64748B]">
      <div className="tabular-nums">
        显示 {start}–{end} 条，共 {total.toLocaleString('zh-CN')} 条
      </div>
      <div className="flex items-center gap-2">
        {onPageSizeChange && (
          <select
            value={pageSize}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
            aria-label="每页条数"
            className="h-7 px-2 border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A] text-xs outline-none focus:border-[#0057FF]"
          >
            <option value={50}>50 条/页</option>
            <option value={100}>100 条/页</option>
            <option value={200}>200 条/页</option>
          </select>
        )}
        <button
          type="button"
          onClick={() => onPageChange(safePage - 1)}
          disabled={safePage <= 1}
          className="h-7 px-2 rounded-lg border border-[#E2E8F0] bg-white text-[#0F172A] hover:border-[#0057FF] disabled:opacity-40 disabled:cursor-not-allowed inline-flex items-center"
          aria-label="上一页"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
        </button>
        <span className="tabular-nums px-1 text-[#0F172A] font-medium">
          {safePage} / {totalPages}
        </span>
        <button
          type="button"
          onClick={() => onPageChange(safePage + 1)}
          disabled={safePage >= totalPages}
          className="h-7 px-2 rounded-lg border border-[#E2E8F0] bg-white text-[#0F172A] hover:border-[#0057FF] disabled:opacity-40 disabled:cursor-not-allowed inline-flex items-center"
          aria-label="下一页"
        >
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
}
