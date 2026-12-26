# 简校·离线版（SpellCheckerApp）

一款为重视文档隐私的写作者、编辑与办公人群设计的纯离线中文校对与简繁转换桌面软件。借助谷歌 Antigravity 开发，源码公开透明；完全本地工作，可断网运行，仅在主动检查更新或下载模型增强包时才会联网。

- **当前版本**：`v1.0.0`
- **开源协议**：MIT License
- **发布与下载**：[GitHub Releases](https://github.com/cineloom365/hanproof-offline-releases/releases/latest)
- **官方网站**：https://cineloom365.com

---

## 核心功能

### 1. 简中校对
- 支持 `.txt`、`.md` / `.markdown`、`.docx` 文档导入，以及浏览器式多标签页并行处理。
- 内置 `macbert4csc-v1`（162 MB）基础校对模型，开箱即用。
- 支持**一键排版**、**快速校对**与**深度校对**（需启用本地增强模型），按「错别字 / 成语 / 建议」分类定位，支持悬浮气泡逐条处理或一键接受高置信度修改。
- 校对完成后可随时点击「编辑」返回编辑模式继续修改。

### 2. HTML 清洗
- 适合从网页、资讯站或编辑器复制正文后快速净化多余标签、链接、样式与空行。
- 可选「去除链接与网址」「段首空两格」「保留标题与加粗」。
- 支持「普通 / HTML / 预览」三视图切换，可一键撤销、复原与复制。

### 3. 简繁互转
- 独立双栏工作区，支持大陆简体与台湾繁体、香港繁体及通用繁体双向互转，内置地区用词映射。
- 支持「地区词 / 专名 / 多繁字 / 混用」检查，可一键应用全部转换或单独扫描孤立简/繁体混用。

### 4. 个人词库与规则
- 支持维护**专有名词白名单**、**自定义混淆词表**、**双向专名与姓氏保护**、**地区用词覆盖策略**。
- 支持规则搜索、本地导入/导出备份以及一键恢复内置默认。

### 5. 可选离线增强大模型
- 如需更强的深度校对能力，可在「设置 → 常规设置 → 离线增强校对（可选）」中下载或手动导入本地 `.gguf` 模型：
  - 谷歌 Gemma 3 4B（约 2.64 GB）
  - 微软 Phi-4-mini（约 2.32 GB）
  - 千问 Qwen3-4B（约 2.70 GB）
- 默认采用**仅复核疑似项（推荐，快速）**模式，兼顾速度与准确度；也可按需切换为**全文深度校对（最准，稍慢）**。
- 内置 Vulkan 显卡加速支持，自动优先使用独立显卡并在不支持时回退 CPU。
- 移除模型时安全移入系统回收站，可随时找回。

---

## 隐私与激活说明

- **全程本地处理**：文档解析、校对、清洗、简繁转换与激活校验均在本机完成，绝不上传文档内容。
- **默认绝不联网**：仅在用户主动点击「手动检查更新」或下载增强模型包时发起只读网络请求。
- **免费使用、导出无水印**：未激活状态下全部功能均可正常使用，导出的文档绝不添加任何水印；输入免费激活码可永久去除界面「未激活」提示。

---

## 下载与校验

1. 前往 [Releases 页面](https://github.com/cineloom365/hanproof-offline-releases/releases/latest) 下载对应安装包。
2. 如需确认安装包完整性，可在 PowerShell 中核对 `SHA256SUMS.txt`：
   ```powershell
   Get-FileHash -Algorithm SHA256 .\hanproof-offline.exe
   ```
3. 个人开源安装包未购买商业代码签名证书，首次运行时系统可能弹出提示；核对 SHA-256 无误后即可放心使用。

---

## 开源协议与第三方致谢

本软件基于 **MIT License** 开源，完整许可清单见 [LICENSE](LICENSE)。感谢以下开源项目：

- Tauri v2 (MIT / Apache-2.0)
- ONNX Runtime (MIT)
- MacBERT4CSC / shibing624/macbert4csc-base-chinese (Apache-2.0)
- llama.cpp (MIT)
- THUOCL / Tsinghua Open Chinese Lexicon - Chengyu (MIT, Copyright (c) 2018 THUNLP)
- OpenCC / opencc-python-reimplemented (Apache-2.0)
- FastAPI / Uvicorn (MIT)
- markdown-it-py (MIT)
- python-docx (MIT)
- charset-normalizer (MIT)
