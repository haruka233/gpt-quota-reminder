from __future__ import annotations

import argparse
import shutil
import tempfile
import subprocess
from pathlib import Path

DEFAULT_PLUGIN_DIR = Path.home() / ".gemini" / "config" / "plugins" / "antigravity-pulse" / "sidecars" / "panel"

IMPORT_LINE = "import {mkdir, rename, writeFile} from 'node:fs/promises';"
CTOR_OLD = "identityTtlMs=DEFAULT_IDENTITY_TTL_MS } = {}) {"
CTOR_NEW = "identityTtlMs=DEFAULT_IDENTITY_TTL_MS, quotaExportFile=null } = {}) {"
CTOR_ASSIGN_ANCHOR = "this.maxCachedSessions=maxCachedSessions;"
CTOR_ASSIGN_ADD = (
    "\n    this.quotaExportFile = typeof quotaExportFile === 'string' && quotaExportFile.trim() "
    "? quotaExportFile.trim() : null;"
)
CALL_ANCHOR = "      this.quotaAt = Date.now();\n    })().finally"
CALL_NEW = "      this.quotaAt = Date.now();\n      await this.exportQuotaSnapshot();\n    })().finally"
PLAN_HELPER = """
function extractPlanLabel(us) {
  if (!us || typeof us !== 'object') return null;
  const raw =
    us.userTier?.name ||
    us.userTier?.preferredName ||
    us.planStatus?.planInfo?.planName ||
    us.planStatus?.planInfo?.teamsTier ||
    us.userTier?.id ||
    null;
  if (typeof raw !== 'string') return null;
  const s = raw.trim();
  if (!s) return null;
  const low = s.toLowerCase();
  if (low.includes('ultra')) return 'ULTRA';
  if (low.includes('pro')) return 'PRO';
  if (low.includes('enterprise')) return 'ENT';
  if (low.includes('team')) return 'TEAM';
  if (low.includes('free') || low.includes('individual')) return 'FREE';
  return s.replace(/^google\\s+ai\\s+/i, '').replace(/^teams_tier_/i, '').slice(0, 10).toUpperCase() || null;
}
"""
PLAN_FIELD_ANCHOR = "  quotaPending = null;\n"
PLAN_FIELD_NEW = "  quotaPending = null;\n  planLabel = null;\n"
APPLY_ID_OLD = "    this.identity = identity;\n    return true;"
APPLY_ID_NEW = "    this.planLabel = null;\n    this.identity = identity;\n    return true;"
REFRESH_ID_OLD = (
    "      const email = user?.userStatus?.email;\n"
    "      const identity = email ? createHash('sha256').update(email).digest('hex') : null;\n"
    "      return this.applyIdentity(identity);"
)
REFRESH_ID_NEW = (
    "      const email = user?.userStatus?.email;\n"
    "      const nextPlan = extractPlanLabel(user?.userStatus);\n"
    "      const identity = email ? createHash('sha256').update(email).digest('hex') : null;\n"
    "      const changed = this.applyIdentity(identity);\n"
    "      if (nextPlan && nextPlan !== this.planLabel) {\n"
    "        this.planLabel = nextPlan;\n"
    "        if (Array.isArray(this.quota)) await this.exportQuotaSnapshot();\n"
    "      }\n"
    "      return changed;"
)
PLAN_EXPORT_OLD = "        updatedAtMs: this.quotaAt,\n        groups: this.quota.map("
PLAN_EXPORT_NEW = "        updatedAtMs: this.quotaAt,\n        plan: this.planLabel || null,\n        groups: this.quota.map("
EXPORT_METHOD = """
  async exportQuotaSnapshot() {
    if (!this.quotaExportFile || !Array.isArray(this.quota)) return;
    try {
      const sanitized = {
        version: 1,
        source: 'antigrative-dashboard',
        updatedAt: new Date(this.quotaAt).toISOString(),
        updatedAtMs: this.quotaAt,
        plan: this.planLabel || null,
        groups: this.quota.map(g => ({
          id: String(g?.id || ''),
          name: String(g?.name || ''),
          windows: Object.fromEntries(['5h', 'weekly'].map(k => {
            const w = g?.windows?.[k];
            if (!w || w.available !== true) return [k, { available: false }];
            return [k, {
              available: true,
              remaining: typeof w.remaining === 'number' && Number.isFinite(w.remaining) ? w.remaining : null,
              resetAt: typeof w.resetAt === 'string' ? w.resetAt : null,
              expired: w.expired === true,
              disabled: w.disabled === true,
            }];
          })),
        })),
      };
      await mkdir(dirname(this.quotaExportFile), { recursive: true });
      const tmp = `${this.quotaExportFile}.tmp`;
      await writeFile(tmp, JSON.stringify(sanitized, null, 2), 'utf8');
      await rename(tmp, this.quotaExportFile);
    } catch {}
  }
"""
MAIN_OLD = "const localStore = new MetricsStore(undefined,{owns});"
MAIN_NEW = "const localStore = new MetricsStore(undefined,{owns,quotaExportFile:join(dirname(paths.settings),'quota_snapshot.json')});"


def check_export_patch(panel_dir: Path | None = None) -> tuple[bool, str]:
    pdir = Path(panel_dir) if panel_dir is not None else DEFAULT_PLUGIN_DIR
    store_f = pdir / "store.mjs"
    main_f = pdir / "main.mjs"
    if not store_f.exists() or not main_f.exists():
        return False, f"未找到插件文件（{pdir}）"
    try:
        store_txt = store_f.read_text(encoding="utf-8")
        main_txt = main_f.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"读取失败: {exc}"
    s_ok = ("exportQuotaSnapshot" in store_txt) and ("quotaExportFile" in store_txt) and ("planLabel" in store_txt)
    m_ok = "quotaExportFile" in main_txt
    if s_ok and m_ok:
        return True, "antigrative-dashboard 脱敏导出补丁完整（含套餐字段）"
    missing = []
    if not s_ok:
        missing.append("store.mjs")
    if not m_ok:
        missing.append("main.mjs")
    return False, f"检测到 {', '.join(missing)} 缺少导出补丁（通常因插件自动更新覆盖或版本升级；程序后台会自动补回）"


def _patch_store_text(src: str) -> tuple[str, bool, str]:
    if "exportQuotaSnapshot" in src and "quotaExportFile" in src and "planLabel" in src and "extractPlanLabel" in src:
        return src, True, "already patched"
    txt = src
    if "from 'node:fs/promises'" not in txt:
        anchor = "import {BackgroundStatistics} from './background-statistics.mjs';"
        if anchor in txt:
            txt = txt.replace(anchor, anchor + "\n" + IMPORT_LINE, 1)
        else:
            txt = IMPORT_LINE + "\n" + txt
    if "quotaExportFile=null" not in txt:
        if CTOR_OLD not in txt:
            return src, False, "store.mjs 构造函数特征变化，需人工适配"
        txt = txt.replace(CTOR_OLD, CTOR_NEW, 1)
    if "this.quotaExportFile =" not in txt:
        if CTOR_ASSIGN_ANCHOR not in txt:
            return src, False, "store.mjs 属性赋值特征变化，需人工适配"
        txt = txt.replace(CTOR_ASSIGN_ANCHOR, CTOR_ASSIGN_ANCHOR + CTOR_ASSIGN_ADD, 1)
    if "await this.exportQuotaSnapshot()" not in txt:
        if CALL_ANCHOR not in txt:
            return src, False, "store.mjs refreshQuota 特征变化，需人工适配"
        txt = txt.replace(CALL_ANCHOR, CALL_NEW, 1)
    if "async exportQuotaSnapshot()" not in txt:
        insert_after = "    return this.quotaPending;\n  }\n"
        if insert_after not in txt:
            return src, False, "store.mjs 插入方法位置特征变化，需人工适配"
        txt = txt.replace(insert_after, insert_after + EXPORT_METHOD, 1)
    if "plan: this.planLabel || null" not in txt and PLAN_EXPORT_OLD in txt:
        txt = txt.replace(PLAN_EXPORT_OLD, PLAN_EXPORT_NEW, 1)
    if "function extractPlanLabel(" not in txt:
        cls_anchor = "export class MetricsStore {"
        if cls_anchor in txt:
            txt = txt.replace(cls_anchor, PLAN_HELPER + cls_anchor, 1)
    if "planLabel = null;" not in txt and PLAN_FIELD_ANCHOR in txt:
        txt = txt.replace(PLAN_FIELD_ANCHOR, PLAN_FIELD_NEW, 1)
    if "this.planLabel = null;" not in txt and APPLY_ID_OLD in txt:
        txt = txt.replace(APPLY_ID_OLD, APPLY_ID_NEW, 1)
    if "extractPlanLabel(user?.userStatus)" not in txt and REFRESH_ID_OLD in txt:
        txt = txt.replace(REFRESH_ID_OLD, REFRESH_ID_NEW, 1)
    return txt, True, "patched"


def _patch_main_text(src: str) -> tuple[str, bool, str]:
    if "quotaExportFile" in src:
        return src, True, "already patched"
    if MAIN_OLD not in src:
        return src, False, "main.mjs localStore 特征变化，需人工适配"
    return src.replace(MAIN_OLD, MAIN_NEW, 1), True, "patched"


def _node_check(files: list[Path]) -> tuple[bool, str]:
    node = shutil.which("node")
    if not node:
        return False, "未找到 node，无法确认补丁语法"
    for f in files:
        try:
            proc = subprocess.run([node, "--check", str(f)], capture_output=True, text=True,
                                  errors="replace", timeout=10,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return False, f"node --check 超时（10 秒） {f.name}"
        except OSError as exc:
            return False, f"node --check 启动失败 {exc}"
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout).strip()
    return True, "node --check ok"


def restore_export_patch(panel_dir: Path | None = None, dry_run: bool = False) -> tuple[bool, str]:
    pdir = Path(panel_dir) if panel_dir is not None else DEFAULT_PLUGIN_DIR
    store_f = pdir / "store.mjs"
    main_f = pdir / "main.mjs"
    if not store_f.exists() or not main_f.exists():
        return False, f"未找到插件文件（{pdir}）"

    try:
        s_orig = store_f.read_bytes().decode("utf-8")
        m_orig = main_f.read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as exc:
        return False, f"插件读取失败 {exc}"
    def adapt(source, patcher):
        normalized = source.replace("\r\n", "\n")
        patched, ok, msg = patcher(normalized)
        if patched == normalized:
            return source, ok, msg
        if "\r\n" in source:
            patched = patched.replace("\n", "\r\n")
        return patched, ok, msg

    s_new, s_ok, s_msg = adapt(s_orig, _patch_store_text)
    m_new, m_ok, m_msg = adapt(m_orig, _patch_main_text)
    if not s_ok or not m_ok:
        return False, f"补丁适配失败：store={s_msg}; main={m_msg}"
    if s_msg == "already patched" and m_msg == "already patched":
        return True, "导出补丁已就绪，无需改动"
    if dry_run:
        return True, f"dry-run: store={s_msg}, main={m_msg}"

    changed = [(path, orig, new) for path, orig, new in
               ((store_f, s_orig, s_new), (main_f, m_orig, m_new)) if orig != new]
    committed = []
    try:
        with tempfile.TemporaryDirectory(dir=pdir) as tmp:
            staging = Path(tmp)
            for path, orig, new in changed:
                (staging / path.name).write_bytes(new.encode("utf-8"))
                (staging / (path.name + ".old")).write_bytes(orig.encode("utf-8"))
            ok_chk, chk_msg = _node_check([staging / path.name for path, _, _ in changed])
            if not ok_chk:
                return False, f"语法校验未通过，未改动插件 {chk_msg}"
            try:
                for path, orig, new in changed:
                    if path.read_bytes() != orig.encode("utf-8"):
                        raise OSError(f"{path.name} 已被其他程序修改")
                    backup = path.with_suffix(".mjs.bak")
                    if not backup.exists():
                        with backup.open("xb") as out:
                            out.write(orig.encode("utf-8"))
                    (staging / path.name).replace(path)
                    committed.append((path, new))
            except OSError as exc:
                failed = []
                for path, new in reversed(committed):
                    try:
                        if path.read_bytes() != new.encode("utf-8"):
                            raise OSError("文件已再次变更")
                        (staging / (path.name + ".old")).replace(path)
                    except OSError as err:
                        failed.append(f"{path.name} {err}")
                status = "回滚失败 " + ", ".join(failed) if failed else "已回滚"
                return False, f"写入失败 {exc}，{status}"
    except OSError as exc:
        return False, f"临时文件操作失败 {exc}"
    return True, f"已补回导出补丁（{chk_msg}），重启一次 Antigravity 即可恢复同步"


def main() -> int:
    parser = argparse.ArgumentParser(description="检查并一键补回 antigrative-dashboard 脱敏额度导出补丁")
    parser.add_argument("--check", action="store_true", help="仅检查状态，不修改文件")
    parser.add_argument("--dry-run", action="store_true", help="模拟补丁结果，不写入磁盘")
    parser.add_argument("--panel-dir", default="", help="可选：指定插件 sidecars/panel 目录")
    args = parser.parse_args()
    pdir = Path(args.panel_dir) if args.panel_dir else None

    if args.check:
        ok, msg = check_export_patch(pdir)
    else:
        ok, msg = restore_export_patch(pdir, dry_run=args.dry_run)
    print(f"[AGY导出补丁] {'OK' if ok else 'WARN'}: {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
