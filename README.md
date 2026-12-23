# chaoxing-fixed · 超星网课自动化（题库链增强版）

基于开源项目 [Samueli924/chaoxing](https://github.com/Samueli924/chaoxing) v3.1.4 改造，遵循 **GPL-3.0** 协议（见 [LICENSE](LICENSE)）。

这个版本把「查题答题」做成一条可配置的多级题库链，补上了多选/特殊题型、考试看板与门槛等待、进度复核、uid 修复、日志轮转等改进，并附带一个本地网页版 **网课控制台**。

> 仓库只包含源码、界面、通用工具与离线自测。**不包含**可执行文件、账号配置、API Key、token、Cookie、日志、题库缓存和任何个人运行数据。

---

## 功能特性

### 多级题库链

在配置里用 `provider` 指定顺序，例如 `provider = AI,TikuAnevol`。程序按顺序询问，**第一个给出有效答案的胜出**，后面的不再请求；本地缓存永远最先查，不消耗额度。

| 来源 | 说明 | 配置项 |
|---|---|---|
| `AI` | 任意 OpenAI 兼容接口 | `endpoint`、`key`、`model` |
| `TikuAnevol` | ANEVOL 题库，覆盖专业题 | `tokens` |
| `TikuIcodef` | 网课小工具题库，免费通用题库 | `icodef_authorization` |

- 顺序可任意调整，也可以只保留其中一个来源；未配置 token/key 的来源会提示并跳过。
- 命令行 `--provider-order ai|tiku|auto` 可临时切换「AI 优先 / 题库优先 / 按配置原序」，不增删来源。
- 答案归一化：统一处理选项字母、选项原文、判断题（正确/错误/√/×）以及多选题答案。
- 熔断与限流：题库或 AI 连续故障时按级别暂停并退避；「题库没收录这道题」不计入熔断。
- 日志分级：中间环节没命中记 DEBUG/INFO，只有整条链都失败才记 ERROR，额度/鉴权问题单独标出。

### 稳定性与原版修复

- worker 线程异常转为可重试结果并由看门狗补位，不再因单次异常损失工作线程。
- 题号预处理只去掉「不超过 3 位的数字 + 标点」前缀，避免把 `1+1等于几`、`1921年...` 这类题干截坏。
- 配置文件统一用 `utf-8-sig` 读取，兼容 Windows 记事本的 UTF-8 BOM。
- 答案缓存使用模块级共享锁与 `os.replace` 退避重试，避免多 worker 并发写 `cache.json` 时丢缓存或报拒绝访问。
- 刷完一门课立即复核进度：仍为 0% 或进度倒退会醒目提示并记 WARNING，复核失败不影响刷课结果。
- 多选题、特殊题型卡片、会话失效（uid）修复、日志轮转等增强。

### 考试辅助

- **考试看板**：列出各课程考试、状态与截止倒计时；可配通知渠道推送提醒。
- **就绪体检**：检查章节任务点门槛、是否已交卷、是否过期等；遇到会自行恢复的聚合延迟会按 `exam_gate_wait` 等待重试。
- **进入考场作答**：按题库链逐题作答并保存。**直接运行命令行版且不带 `--exam-submit` 时只保存不交卷**；带 `--exam-submit`（启动脚本里的自动交卷档位，或网课控制台的「只做考试」「刷课 + 考试」模式且勾选「考试答完后自动交卷」，该项默认勾选）时，整卷作答覆盖率达标（默认 ≥90%）会自动交卷，覆盖率不足则只保存不交卷。进入考场会消耗考试机会并开始计时；即使程序没有自动交卷，到考试截止时间平台也会自动交卷。
- 整卷模式需要 `exam_openc`（来自考试页地址栏的 `openc` 参数），配置模板里有说明。

### 网课控制台（`ui/`）

本地网页控制台，把命令行菜单做成浏览器界面：概览、课程与分数、运行日志、答案库、账号、参数配置、体检，以及 AI 故障转移中继的启停与托盘菜单。

- 默认地址 `http://127.0.0.1:7865/`，`python ui/server.py --port 7866` 可换端口。
- `server.py` 只使用 Python 标准库，不直接 import 主程序模块；它读取根目录下落盘的文件，并通过子进程起停主程序，因此与命令行版互不干扰。
- 托盘与启动器是 Windows 组件（PowerShell / wscript / Edge app 窗口）。
- 图标生成脚本 `ui/make_icon_v2.py` 需要 Pillow，仅重新生成图标时使用。
- 课程进度按账号隔离：每个账号刷新后落盘为 `监视/progress_<手机号>.json`（及 `progress_<序号>.json`）。下拉框里的「最近一次读取的分数」会从配置账号的快照中选最新的一份，不再读取过时的全局 `progress.json`；手动选中某个账号时只显示该账号的快照，切换/刷新期间不会把上一个账号的表格留在页面上。
- 平台页面没给出分数时（例如课程只显示「我的进度 0%」且没有当前分数），总分显示为 `—` 而不是 `0.00`；分项与缺口同样留空。`0%` 可能是平台本身返回的真实进度（新版页面甚至可能显示 `已完成任务点 0/0`），请以刷新后的该账号快照为准。

---

## 仓库结构

```text
chaoxing-fixed/
├─ README.md                    本文件
├─ LICENSE                      GPL-3.0
├─ config.ini.example           配置模板（脱敏，可提交）
├─ start_chaoxing.bat           一键启动脚本（需自备打包好的 exe）
├─ .gitignore
├─ 源码/
│  ├─ chaoxing-fixed/           主程序
│  │  ├─ main.py                命令行入口
│  │  ├─ app.py                 上游保留入口
│  │  ├─ api/                   登录、题库链、AI、考试、进度等模块
│  │  ├─ resource/              字体映射表等资源
│  │  ├─ selftest_*.py          25 个离线回归脚本
│  │  ├─ smoketest_live.py      需要真实账号的联网冒烟测试
│  │  ├─ chaoxing-3.1.4-fixed.spec  PyInstaller 打包配置
│  │  ├─ requirements.txt / pyproject.toml / Dockerfile / config_template.ini
│  │  └─ README.md              上游说明
│  └─ anevol-bridge/            ANEVOL 协议桥接（可选，token 留空读环境变量或本地文件）
├─ ui/                          网课控制台
│  ├─ server.py                 本地 HTTP 服务
│  ├─ static/                   前端页面、样式、脚本、图标
│  ├─ tray.py / tray_host.ps1 / tray_launch.vbs / menu_wpf.ps1  托盘与菜单
│  ├─ make_icon_v2.py           图标生成
│  └─ 启动控制台.vbs            Windows 启动器
└─ 工具脚本/
   ├─ ai-failover.mjs           AI 多上游故障转移中继
   ├─ ai-failover.example.json  中继配置模板
   ├─ relay-loop.bat            带控制台循环启动中继
   ├─ relay_hidden.vbs          隐藏窗口循环启动中继
   ├─ harvest_answer_key.py     从批改页 HTML 导入正确答案库
   ├─ verify_exe_modules.py     离线检查 PyInstaller exe 内嵌模块
   └─ publish_to_github.ps1     白名单发布与脱敏闸门
```

实验性的 A/B 对比、基准测试、一次性探针、调试输出和个人批处理载荷不随仓库发布，本地原件仍保留在开发工作区。

---

## 快速开始

### 1. 环境

- Windows 10/11（主程序与打包流程按 Windows 使用设计；控制台的托盘/启动器为 Windows 组件）
- Python 3.10 及以上（开发、打包与 `pyproject.toml` 以 3.13 为准）
- 一个你自己的超星（学习通）账号

```powershell
git clone https://github.com/YuanFen666/chaoxing-fixed.git
cd chaoxing-fixed
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r 源码\chaoxing-fixed\requirements.txt
```

### 2. 配置

```powershell
copy config.ini.example config.ini
```

编辑 `config.ini`，至少填写 `[common]` 的账号；按需配置 `[tiku]` 的题库与 AI。模板里每个选项都有注释，核心结构如下：

```ini
[common]
username = 你的手机号
password = 你的密码
course_list =
speed = 1
jobs = 10

[tiku]
provider = AI,TikuAnevol
tokens = 你的ANEVOL_token
endpoint = https://api.deepseek.com/v1
key = 你的模型API_Key
model = 模型名称

[accounts]
; 可选：多账号，一行一个「手机号 = 密码」

[notification]
; 可选：考试提醒推送地址
```

- 本地缓存、答案库和运行状态（`cache.json`、`answer_key.json`、`exam_state.json`、`cookies.txt`、日志等）由程序运行时生成，均已被 `.gitignore` 忽略。
- `config.ini` 含账号密码与密钥，**不要提交**。

### 3. 命令行运行

在仓库根目录执行（`-c config.ini` 指向刚创建的配置）：

```powershell
python 源码\chaoxing-fixed\main.py -c config.ini --list-courses          # 只列出课程
python 源码\chaoxing-fixed\main.py -c config.ini -l 课程ID               # 只跑指定课程（可逗号分隔）
python 源码\chaoxing-fixed\main.py -c config.ini --all-courses           # 全部课程，不提示手输 ID
python 源码\chaoxing-fixed\main.py -c config.ini --exam-only             # 只看考试看板，不刷课
python 源码\chaoxing-fixed\main.py -c config.ini --all-accounts-status   # 只读总览所有账号所有课程
python 源码\chaoxing-fixed\main.py -c config.ini --provider-order ai     # 本次临时 AI 优先
```

其他参数（`--exam-take`、`--exam-submit`、`--exam-openc`、`--video-only`、`--account-index` 等）可用 `python 源码\chaoxing-fixed\main.py -h` 查看。`-c` 模式下命令行参数会覆盖配置文件中的对应项。

### 4. 打包与一键启动脚本

仓库不提供 exe，需要在本机打包：

```powershell
cd 源码\chaoxing-fixed
pyinstaller --noconfirm --clean chaoxing-3.1.4-fixed.spec
```

把 `dist\chaoxing-3.1.4-fixed.exe` 复制到仓库根目录（与 `start_chaoxing.bat`、`config.ini` 同级），再双击 `start_chaoxing.bat`。启动脚本会先列账号、选模式（刷课 / 考试 / 一并完成 / 自动交卷 / 只看视频 / 所有账号进度总览），再选查询顺序与课程。spec 已显式打包 `resource/font_map_table.json`。

### 5. 启动网课控制台

控制台默认读取 **`配置/config.ini`**（注意与命令行版的根目录 `config.ini` 路径不同），并调用根目录下的 `chaoxing-3.1.4-fixed.exe`：

```powershell
mkdir 配置
copy config.ini 配置\config.ini
python ui\server.py
# 浏览器打开 http://127.0.0.1:7865/
```

也可用启动器 `wscript ui\启动控制台.vbs`：它会探测 7865 端口，没在运行就用 WMI 拉起 `ui\server.py`，再以 Edge 独立应用窗口打开，并启动托盘。启动器假定项目根目录存在 `.build-py313\python.exe`（本地开发环境目录，不入库）；如果你的 Python 环境不同，直接用上面的 `python ui\server.py` 即可。

运行数据位置（均由程序生成，不入库）：`chaoxing.log`、`监视/progress.json`、`监视/exam_results.json`、`监视/qbank.json`、`answer_key.json`、`工具脚本/ai-failover.log`、`工具脚本/relay-mode.txt`、`ui/.run.json`。

### 6. Docker（上游保留）

`源码/chaoxing-fixed/Dockerfile` 基于 `python:3.13-slim`，把 `config_template.ini` 作为 `/config/config.ini` 的默认配置并以 `python3 main.py -c /config/config.ini` 启动。该模板只含 `[common]`、`[tiku]`、`[notification]`，多账号与图形控制台不在 Docker 流程内。

---

## AI 故障转移中继（可选）

`工具脚本/ai-failover.mjs` 是一个本地运行的 OpenAI 兼容中继，可按配置在多个上游之间切换，适合给主程序或控制台提供备用线路。

1. 复制 `工具脚本\ai-failover.example.json` 为 `工具脚本\ai-failover.json`，填入自己的上游地址、模型与密钥。
2. 用 `工具脚本\relay-loop.bat`（可见窗口）或 `工具脚本\relay_hidden.vbs`（隐藏窗口）循环启动；控制台也能启停并查看中继状态。
3. 把主程序 `config.ini` 的 `endpoint` 指向中继监听的本地地址。

真实的 `ai-failover.json`、`.nvidia-key.txt`、`.ms-token.txt`、`relay-mode.txt` 和 `ai-failover.log` 都已忽略，不会入库。

---

## 离线自测

25 个 `selftest_*.py` 不依赖真实账号与外网，可在 `源码\chaoxing-fixed` 下单独运行，例如：

```powershell
cd 源码\chaoxing-fixed
python selftest_chain.py
python selftest_cache.py
python selftest_exam_gate.py
```

按模块分组：

| 分组 | 脚本 |
|---|---|
| 题库链与 AI | `selftest_ai_answer_style.py`、`selftest_ai_course.py`、`selftest_ai_fallback.py`、`selftest_ai_salvage.py`、`selftest_anevol.py`、`selftest_anevol_errors.py`、`selftest_icodef.py`、`selftest_chain.py`、`selftest_provider_order.py`、`selftest_multi_choice.py`、`selftest_special_cards.py` |
| 缓存与答案库 | `selftest_cache.py`、`selftest_cache_key.py`、`selftest_answer_key.py` |
| 刷课、账号与进度 | `selftest_accounts.py`、`selftest_overview.py`、`selftest_progress.py`、`selftest_progress_recheck.py`、`selftest_worker.py`、`selftest_uidfix.py`、`selftest_captcha.py` |
| 考试 | `selftest_exam.py`、`selftest_exam_flow.py`、`selftest_exam_gate.py`、`selftest_exam_take.py` |

`smoketest_live.py` 会真实登录并访问超星，需要自备测试账号，不属于离线自测。

---

## 安全与隐私

- 仓库内没有任何真实账号、密码、API Key、token 或 Cookie；示例配置只含占位符。
- `config.ini`、`配置/config.ini`、`config-bridge.ini`、`cookies.txt`、`cache.json`、`answer_key.json`、`exam_state.json`、`anevol_token.txt`、`ai-failover.json`、`.nvidia-key.txt`、`.ms-token.txt`、`relay-mode.txt`、日志、打包产物与个人数据目录全部被 `.gitignore` 忽略。
- `anevol-bridge` 的内置 token 已留空，改为读取环境变量 `ANEVOL_TOKEN` 或同目录本地文件；`_diag.py` 只含占位符。
- 发布使用 `工具脚本/publish_to_github.ps1`：显式白名单拷贝到临时 clone，只对临时副本做 token 脱敏，并执行以下闸门后才允许提交：
  - 禁止文件检查（真实配置、Cookie、密钥文件、日志、构建产物、运行数据）；
  - 用本地 `配置/config.ini` 提取的真实凭据逐一比对暂存内容；
  - 密钥/手机号规则扫描与本机路径检查。
- 脚本默认只暂存、不提交；检查无误后加 `-Push` 才会提交并推送。它不会改动本地工作区里的原始文件。

---

## 已知限制

- 仓库不含 exe 与运行数据，首次使用需自行安装依赖、填写配置；一键启动脚本需先自行打包并把 exe 放到根目录。
- 控制台启动器与托盘依赖 Windows、PowerShell、wscript 与 Edge，并假定根目录存在 `.build-py313\python.exe`；其他环境请直接运行 `python ui/server.py`。
- 题库与 AI 的答案正确率取决于第三方服务与模型，可能遇到限流、额度不足、服务故障或题库未收录；请使用自己的账号与额度。
- 考试辅助会真实进入考场并消耗机会。命令行版默认只保存答案、不自动交卷；网课控制台的「只做考试」「刷课 + 考试」模式默认勾选「考试答完后自动交卷」（整卷覆盖率达标即提交），取消勾选后只保存答案、不自动交卷。无论是否勾选，到考试截止时间平台都会自动交卷。
- 第三方平台的接口和页面可能变化，相关功能需要跟随上游或自行适配。

---

## 致谢与许可

- 原项目：[Samueli924/chaoxing](https://github.com/Samueli924/chaoxing) v3.1.4
- 本项目同样遵循 **GNU General Public License v3.0**，完整条款见 [LICENSE](LICENSE)。
- 使用到的第三方题库、AI 服务与开源依赖归各自作者所有，请遵守其服务条款。
