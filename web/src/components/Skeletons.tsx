export function OverviewSkeleton() {
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="lg-card p-5 space-y-3">
            <div className="lg-skeleton h-3.5 w-24" />
            <div className="lg-skeleton h-7 w-36" />
          </div>
        ))}
      </div>
      <div className="grid grid-cols-12 gap-4">
        <div className="lg-card col-span-7 p-5 space-y-4">
          <div className="lg-skeleton h-4 w-40" />
          <div className="flex items-end gap-4 h-52 pt-4">
            {[65, 90, 50, 72, 42, 60].map((h, i) => (
              <div key={i} className="flex-1 lg-skeleton" style={{ height: `${h}%` }} />
            ))}
          </div>
        </div>
        <div className="lg-card col-span-5 p-5 space-y-4">
          <div className="lg-skeleton h-4 w-36" />
          <div className="space-y-4 pt-3">
            {[85, 62, 48, 70, 35].map((w, i) => (
              <div key={i} className="flex items-center gap-3">
                <div className="lg-skeleton h-3.5 w-24" />
                <div className="lg-skeleton h-5" style={{ width: `${w}%` }} />
              </div>
            ))}
          </div>
        </div>
      </div>
      <div className="lg-card p-5 space-y-3">
        <div className="lg-skeleton h-4 w-32" />
        {[0, 1, 2, 3, 4].map((r) => (
          <div key={r} className="flex gap-4 py-2 border-t border-[#F0EEE9]">
            <div className="lg-skeleton h-4 w-24" />
            <div className="lg-skeleton h-4 w-36" />
            <div className="lg-skeleton h-4 flex-1" />
            <div className="lg-skeleton h-4 w-24" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function ReviewSkeleton() {
  return (
    <div className="grid grid-cols-12 gap-4">
      <div className="lg-card col-span-5 p-4 space-y-3">
        <div className="flex gap-2">
          <div className="lg-skeleton h-8 flex-1" />
          <div className="lg-skeleton h-8 w-28" />
        </div>
        {[0, 1, 2, 3, 4, 5, 6].map((r) => (
          <div key={r} className="flex items-center gap-3 py-2.5 border-t border-[#F0EEE9]">
            <div className="lg-skeleton h-4 w-4" />
            <div className="lg-skeleton h-4 w-20" />
            <div className="lg-skeleton h-4 flex-1" />
            <div className="lg-skeleton h-4 w-20" />
          </div>
        ))}
      </div>
      <div className="lg-card col-span-7 p-6 space-y-5">
        <div className="flex justify-between">
          <div className="lg-skeleton h-6 w-40" />
          <div className="lg-skeleton h-7 w-32" />
        </div>
        <div className="lg-skeleton h-4 w-72" />
        <div className="flex gap-6 border-b border-[#E4E2DC] pb-2">
          <div className="lg-skeleton h-4 w-20" />
          <div className="lg-skeleton h-4 w-20" />
          <div className="lg-skeleton h-4 w-20" />
        </div>
        <div className="space-y-3">
          <div className="lg-skeleton h-14 w-full" />
          <div className="lg-skeleton h-14 w-full" />
          <div className="lg-skeleton h-24 w-full" />
        </div>
      </div>
    </div>
  );
}

export function TablePageSkeleton() {
  return (
    <div className="space-y-4">
      <div className="lg-card p-4 flex gap-3">
        <div className="lg-skeleton h-9 w-40" />
        <div className="lg-skeleton h-9 w-40" />
        <div className="lg-skeleton h-9 flex-1" />
        <div className="lg-skeleton h-9 w-28" />
      </div>
      <div className="lg-card p-4 space-y-3">
        {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((r) => (
          <div key={r} className="flex gap-4 py-2 border-t border-[#F0EEE9]">
            <div className="lg-skeleton h-4 w-16" />
            <div className="lg-skeleton h-4 w-28" />
            <div className="lg-skeleton h-4 w-24" />
            <div className="lg-skeleton h-4 flex-1" />
            <div className="lg-skeleton h-4 w-24" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function ReportSkeleton() {
  return (
    <div className="grid grid-cols-12 gap-5">
      <div className="lg-card col-span-8 p-10 space-y-6">
        <div className="flex flex-col items-center space-y-3">
          <div className="lg-skeleton h-6 w-72" />
          <div className="lg-skeleton h-3.5 w-44" />
        </div>
        <div className="lg-skeleton h-20 w-full" />
        <div className="space-y-2.5">
          <div className="lg-skeleton h-4 w-36" />
          <div className="lg-skeleton h-4 w-full" />
          <div className="lg-skeleton h-4 w-11/12" />
        </div>
        <div className="space-y-3">
          <div className="lg-skeleton h-4 w-44" />
          <div className="lg-skeleton h-28 w-full" />
          <div className="lg-skeleton h-28 w-full" />
        </div>
      </div>
      <div className="lg-card col-span-4 p-5 space-y-4">
        <div className="lg-skeleton h-4 w-36" />
        {[0, 1, 2, 3, 4].map((i) => (
          <div key={i} className="space-y-2 py-2 border-t border-[#F0EEE9]">
            <div className="lg-skeleton h-3.5 w-32" />
            <div className="lg-skeleton h-3.5 w-full" />
          </div>
        ))}
      </div>
    </div>
  );
}
