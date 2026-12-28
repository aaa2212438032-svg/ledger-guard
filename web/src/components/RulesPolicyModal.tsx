import { useEffect, useState } from 'react';
import { Plus, RefreshCw, Trash2, X } from 'lucide-react';
import {
  addCustomKeyword,
  addVendorWhitelist,
  deleteCategoryThreshold,
  deleteCustomKeyword,
  deleteVendorWhitelist,
  listCategoryThresholds,
  listCustomKeywords,
  listVendorWhitelist,
  rerunBatchRules,
  upsertCategoryThreshold,
} from '../api';
import type {
  CategoryThresholdItem,
  CustomKeywordItem,
  ReauditBatchResponse,
  VendorWhitelistItem,
} from '../types';

export function RulesPolicyModal({
  open,
  batchId,
  onClose,
  onRerunCompleted,
  onToast,
}: {
  open: boolean;
  batchId: number | null;
  onClose: () => void;
  onRerunCompleted: (res: ReauditBatchResponse) => void;
  onToast: (msg: string) => void;
}) {
  const [tab, setTab] = useState<'thresholds' | 'whitelist' | 'keywords'>('thresholds');
  const [thresholds, setThresholds] = useState<CategoryThresholdItem[]>([]);
  const [whitelist, setWhitelist] = useState<VendorWhitelistItem[]>([]);
  const [keywords, setKeywords] = useState<CustomKeywordItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [rerunning, setRerunning] = useState(false);

  const [newCat, setNewCat] = useState('');
  const [newThreshold, setNewThreshold] = useState('2000');

  const [newVendor, setNewVendor] = useState('');
  const [newVendorReason, setNewVendorReason] = useState('');

  const [newKeyword, setNewKeyword] = useState('');
  const [newRiskLevel, setNewRiskLevel] = useState<'中风险' | '高风险'>('中风险');
  const [newKwNote, setNewKwNote] = useState('');

  const loadAll = async () => {
    setLoading(true);
    try {
      const [t, w, k] = await Promise.all([
        listCategoryThresholds(),
        listVendorWhitelist(),
        listCustomKeywords(),
      ]);
      setThresholds(t);
      setWhitelist(w);
      setKeywords(k);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '加载规则配置失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  if (!open) return null;

  const handleSaveThreshold = async () => {
    if (!newCat.trim()) return;
    try {
      await upsertCategoryThreshold(newCat.trim(), newThreshold.trim() || '5000');
      setNewCat('');
      await loadAll();
      onToast('已保存分科目审批线');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '保存失败');
    }
  };

  const handleAddWhitelist = async () => {
    if (!newVendor.trim()) return;
    try {
      const savedReviewer = localStorage.getItem('lg_last_reviewer') || '';
      await addVendorWhitelist(newVendor.trim(), newVendorReason.trim(), savedReviewer);
      setNewVendor('');
      setNewVendorReason('');
      await loadAll();
      onToast('已加入长期白名单');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '添加失败');
    }
  };

  const handleAddKeyword = async () => {
    if (!newKeyword.trim()) return;
    try {
      await addCustomKeyword(newKeyword.trim(), newRiskLevel, newKwNote.trim());
      setNewKeyword('');
      setNewKwNote('');
      await loadAll();
      onToast('已保存自定义敏感词');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '添加失败');
    }
  };

  const handleRerun = async () => {
    if (!batchId) return;
    setRerunning(true);
    try {
      const res = await rerunBatchRules(batchId);
      onRerunCompleted(res);
      onClose();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '重算失败');
    } finally {
      setRerunning(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#0F172A]/40 backdrop-blur-[2px] p-4"
      onClick={onClose}
    >
      <div
        className="bg-white rounded-2xl shadow-2xl w-full max-w-2xl max-h-[86vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5EBF5]">
          <h2 className="text-[15px] font-semibold text-[#0F172A]">审计规则与白名单配置</h2>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-[#64748B] hover:text-[#0F172A] hover:bg-[#F4F7FC] rounded-lg"
            aria-label="关闭"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="px-6 pt-3 border-b border-[#E2E8F0] flex gap-6 text-xs">
          {[
            { key: 'thresholds', label: `分科目审批线（${thresholds.length}）` },
            { key: 'whitelist', label: `长期白名单（${whitelist.length}）` },
            { key: 'keywords', label: `自定义敏感词（${keywords.length}）` },
          ].map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key as typeof tab)}
              className={`pb-2.5 -mb-px border-b-2 transition-colors ${
                tab === item.key
                  ? 'border-[#0057FF] text-[#0057FF] font-semibold'
                  : 'border-transparent text-[#64748B] hover:text-[#0F172A]'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="p-6 overflow-y-auto flex-1 space-y-4 text-xs">
          {loading ? (
            <div className="py-10 text-center text-[#94A3B8]">加载配置中…</div>
          ) : tab === 'thresholds' ? (
            <>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={newCat}
                  onChange={(e) => setNewCat(e.target.value)}
                  placeholder="费用类别（如：办公用品、市场推广）"
                  className="flex-1 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-[#F8FAFC] focus:bg-white focus:border-[#0057FF] outline-none"
                />
                <input
                  type="number"
                  min={100}
                  step={500}
                  value={newThreshold}
                  onChange={(e) => setNewThreshold(e.target.value)}
                  placeholder="审批线（元）"
                  className="w-32 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-white tabular-nums outline-none focus:border-[#0057FF]"
                />
                <button
                  type="button"
                  onClick={handleSaveThreshold}
                  className="lg-btn-primary h-9 px-3.5 font-medium inline-flex items-center gap-1 min-w-[78px] justify-center"
                >
                  <Plus className="w-3.5 h-3.5" />
                  保存
                </button>
              </div>
              <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                <table className="w-full border-collapse">
                  <thead className="bg-[#F8FAFC] text-[#64748B]">
                    <tr>
                      <th className="px-3.5 py-2 text-left font-medium">费用类别</th>
                      <th className="px-3.5 py-2 text-right font-medium">专属审批权限线（元）</th>
                      <th className="px-3.5 py-2 text-right font-medium w-16">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {thresholds.length === 0 ? (
                      <tr>
                        <td colSpan={3} className="py-8 text-center text-[#94A3B8]">
                          暂未配置分科目审批线（当前全部类别适用全局默认阈值）
                        </td>
                      </tr>
                    ) : (
                      thresholds.map((t) => (
                        <tr key={t.category} className="border-t border-[#F1F5F9]">
                          <td className="px-3.5 py-2.5 text-[#0F172A] font-medium">{t.category}</td>
                          <td className="px-3.5 py-2.5 text-right tabular-nums text-[#0F172A]">
                            ¥{Number(t.threshold).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
                          </td>
                          <td className="px-3.5 py-2.5 text-right">
                            <button
                              type="button"
                              onClick={async () => {
                                await deleteCategoryThreshold(t.category);
                                await loadAll();
                              }}
                              className="text-[#94A3B8] hover:text-[#DC2626]"
                              title="删除"
                            >
                              <Trash2 className="w-3.5 h-3.5 inline" />
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </>
          ) : tab === 'whitelist' ? (
            <>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={newVendor}
                  onChange={(e) => setNewVendor(e.target.value)}
                  placeholder="往来单位名称（如：物业管理有限公司）"
                  className="flex-1 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-[#F8FAFC] focus:bg-white focus:border-[#0057FF] outline-none"
                />
                <input
                  type="text"
                  value={newVendorReason}
                  onChange={(e) => setNewVendorReason(e.target.value)}
                  placeholder="豁免说明（可选）"
                  className="w-44 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-white outline-none focus:border-[#0057FF]"
                />
                <button
                  type="button"
                  onClick={handleAddWhitelist}
                  className="lg-btn-primary h-9 px-3.5 font-medium inline-flex items-center gap-1 min-w-[78px] justify-center"
                >
                  <Plus className="w-3.5 h-3.5" />
                  添加
                </button>
              </div>
              <div className="text-[11px] text-[#64748B]">
                白名单内往来单位仍完整计入明细账与审计总体金额，仅豁免生成常规例外疑点。
              </div>
              <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                <table className="w-full border-collapse">
                  <thead className="bg-[#F8FAFC] text-[#64748B]">
                    <tr>
                      <th className="px-3.5 py-2 text-left font-medium">往来单位</th>
                      <th className="px-3.5 py-2 text-left font-medium">豁免说明</th>
                      <th className="px-3.5 py-2 text-left font-medium">维护人</th>
                      <th className="px-3.5 py-2 text-right font-medium w-16">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {whitelist.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-8 text-center text-[#94A3B8]">
                          暂无长期白名单往来单位
                        </td>
                      </tr>
                    ) : (
                      whitelist.map((w) => (
                        <tr key={w.id} className="border-t border-[#F1F5F9]">
                          <td className="px-3.5 py-2.5 text-[#0F172A] font-medium">{w.vendor_name}</td>
                          <td className="px-3.5 py-2.5 text-[#64748B]">{w.reason || '—'}</td>
                          <td className="px-3.5 py-2.5 text-[#64748B]">{w.added_by || '—'}</td>
                          <td className="px-3.5 py-2.5 text-right">
                            <button
                              type="button"
                              onClick={async () => {
                                await deleteVendorWhitelist(w.id);
                                await loadAll();
                              }}
                              className="text-[#94A3B8] hover:text-[#DC2626]"
                              title="移除"
                            >
                              <Trash2 className="w-3.5 h-3.5 inline" />
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={newKeyword}
                  onChange={(e) => setNewKeyword(e.target.value)}
                  placeholder="敏感关键词（如：返点、顶票、协调费）"
                  className="flex-1 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-[#F8FAFC] focus:bg-white focus:border-[#0057FF] outline-none"
                />
                <select
                  value={newRiskLevel}
                  onChange={(e) => setNewRiskLevel(e.target.value as '中风险' | '高风险')}
                  className="h-9 px-2.5 border border-[#E2E8F0] rounded-lg bg-white text-[#0F172A]"
                >
                  <option value="中风险">中风险</option>
                  <option value="高风险">高风险</option>
                </select>
                <input
                  type="text"
                  value={newKwNote}
                  onChange={(e) => setNewKwNote(e.target.value)}
                  placeholder="说明（可选）"
                  className="w-36 h-9 px-3 border border-[#E2E8F0] rounded-lg bg-white outline-none focus:border-[#0057FF]"
                />
                <button
                  type="button"
                  onClick={handleAddKeyword}
                  className="lg-btn-primary h-9 px-3.5 font-medium inline-flex items-center gap-1 min-w-[78px] justify-center"
                >
                  <Plus className="w-3.5 h-3.5" />
                  添加
                </button>
              </div>
              <div className="border border-[#E2E8F0] rounded-xl overflow-hidden">
                <table className="w-full border-collapse">
                  <thead className="bg-[#F8FAFC] text-[#64748B]">
                    <tr>
                      <th className="px-3.5 py-2 text-left font-medium">自定义关键词</th>
                      <th className="px-3.5 py-2 text-left font-medium">风险等级</th>
                      <th className="px-3.5 py-2 text-left font-medium">备注</th>
                      <th className="px-3.5 py-2 text-right font-medium w-16">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {keywords.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-8 text-center text-[#94A3B8]">
                          暂无自定义敏感词（内置词库已默认生效）
                        </td>
                      </tr>
                    ) : (
                      keywords.map((k) => (
                        <tr key={k.id} className="border-t border-[#F1F5F9]">
                          <td className="px-3.5 py-2.5 text-[#0F172A] font-medium">{k.keyword}</td>
                          <td className="px-3.5 py-2.5">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                                k.risk_level === '高风险'
                                  ? 'bg-[#FEF2F2] text-[#DC2626]'
                                  : 'bg-[#FFFBEB] text-[#D97706]'
                              }`}
                            >
                              {k.risk_level}
                            </span>
                          </td>
                          <td className="px-3.5 py-2.5 text-[#64748B]">{k.note || '—'}</td>
                          <td className="px-3.5 py-2.5 text-right">
                            <button
                              type="button"
                              onClick={async () => {
                                await deleteCustomKeyword(k.id);
                                await loadAll();
                              }}
                              className="text-[#94A3B8] hover:text-[#DC2626]"
                              title="删除"
                            >
                              <Trash2 className="w-3.5 h-3.5 inline" />
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>

        <div className="flex items-center justify-between px-6 py-4 bg-[#F8FAFC] border-t border-[#E5EBF5]">
          <span className="text-[11px] text-[#64748B]">
            配置保存后自动持久生效于后续导入及本批次重算
          </span>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={onClose}
              className="lg-btn-secondary h-9 px-4 text-xs font-medium"
            >
              关闭
            </button>
            {batchId && (
              <button
                type="button"
                onClick={handleRerun}
                disabled={rerunning}
                className="lg-btn-primary h-9 px-4 text-xs font-semibold inline-flex items-center gap-1.5 min-w-[146px] justify-center"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${rerunning ? 'animate-spin' : ''}`} />
                {rerunning ? '重算中…' : '按当前规则重算本批次'}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
