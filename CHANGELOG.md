# Changelog

## 1.2.0

### Added

- Live 打印项成功以 Spooler **作业结果**为准（非仅 handoff）；新安装默认开启「队列清空后再发下一份」
- 「清空队列」「重启打印池」：解开卡住的打印门闸（设置区与底栏）
- 空列表拖拽提示；工具栏按职责分组并上色

### Fixed

- PDF 横向/纵向：解析后的 Facing 经 Win32 DEVMODE 出纸（不再依赖 Sumatra `landscape` 仅转内容）
- 「清除成功」在仅有成功项时也会显示，便于清列表打下一拨

### Changed

- 主界面文案与间距收紧；默认窗口约 920×700
- README 同步本轮行为与运行时依赖说明

### Notes

- 运行时仍依赖本机 SumatraPDF（部分 PDF 路径）、Word 或 OnlyOffice（DOCX）、Windows 打印机队列

## 1.1.0

### Added

- Preview Paper：预览窗灰底 + A4 白纸框叠显 Facing（横向对调；打印机为不强制）
- Windows 安装包装配：Nuitka standalone + Inno Setup、`slim_dist`、发版清单
- 品牌 lockup：标题栏 / About 图标与 README 资源

### Changed

- 设置 disclosure 默认靠右；预览控件置于缩略图之前
- ADR 0004 / 产品规划接受 Nuitka dist + Inno 作为 Windows 交付形态

### Notes

- 运行时仍依赖本机 SumatraPDF（PDF）、Word 或 OnlyOffice（DOCX）、Windows 打印机队列
