# 开发测试规则

本项目的规则是：**用户能点击的关键路径，必须有一条自动化真实浏览器回归；在浏览器里点到、看到、数据也确实变了，才算完成。**

## 完成定义（每次交付前）

1. 行为改变配有对应测试；纯读取接口至少补 API 测试，用户操作必须补浏览器测试。
2. 浏览器测试实际点击按钮，并断言：发出的请求、页面反馈、完成后的服务端状态。只测服务函数或只跑手工脚本不算。
3. 删除等破坏性动作使用**页面内确认框**，禁止依赖 `window.confirm` / `alert` / `prompt`。原生弹窗在部分内嵌预览中会被静默忽略，在安全沙箱里甚至不会出现，点击后看起来就是“没生效”。
4. 失败不能静默：确认取消、接口 4xx/5xx、后台任务失败都要有明确的可见反馈（取消关闭弹窗；失败显示原因）。
5. 测试不能依赖会随用户操作变化的数据。当前自选池可以增删，禁止断言“固定 16 只”；断言应读取当前数量或使用隔离数据。浏览器测试必须用临时 SQLite 副本、独立端口和临时技能卡目录，绝不能改 `data/equity.db`。
6. 前端资源不能被旧版本缓存：`/static/*` 与页面响应设置 `Cache-Control: no-store`。
7. 交付前运行全量测试并检查 skipped。**有 skipped 不能写成“全部通过”。** 浏览器回归被 skip 时，本次关键交互不算验收完成。
8. 不把“我之前用 Playwright 试过”当永久证据。可重复执行的测试代码必须保存在 `tests/` 里，并在 README 里给出运行命令。

## 运行命令

```bash
# 在项目根目录执行

# 首次准备浏览器测试环境
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium

# 全量验收：单元/API + 真实浏览器回归
.venv/bin/python -m pytest -q

# 仅快速单元/API 层（不替代浏览器回归）
.venv/bin/python -m pytest -q -m 'not browser'

# 只跑删除交互回归
.venv/bin/python -m pytest -q tests/test_watchlist_ui.py
```

## 测试分层

| 层 | 位置 | 负责什么 |
| --- | --- | --- |
| 单元 | `tests/test_*.py` | 指标、维度、融合/权重、代码规范化、行业分组、搜索解析、刷新范围判断 |
| API | `tests/test_api.py` | 读接口字段、参数校验、错误码、静态资源缓存头；不写入真实自选池 |
| 浏览器回归 | `tests/test_watchlist_ui.py` | Playwright + Chromium：真实页面点击、页面内确认框、刷新范围选择、请求发出、进度展示、跳转、最终数据库状态 |

## 浏览器回归的数据隔离

`tests/test_watchlist_ui.py` 用 `sqlite3.backup` 复制当前库到 pytest 临时目录，启动同代码的 Uvicorn 随机端口，并设置：

- `MERIDIAN_DB_PATH` → 临时 SQLite；
- `MERIDIAN_SKILL_CARD_DIR` → 临时技能卡目录。

因此删除测试只改副本，不调用外部行情接口。测试结束会停掉子进程，临时目录由 pytest 清理。开发服务仍在 `8777`，真实库在 `data/equity.db`。

## 本次删除无响应的复盘与回归

- 现象：用户点击「删除该股」后自选池不变；服务访问日志在最后两次添加之后没有收到任何 `DELETE /api/watchlist/...`，说明请求没有发到后端，不是删除重算失败。
- 根因：删除入口依赖 `window.confirm()`。在未设置 `allow-modals` 的沙箱内嵌预览中，Chromium 会拒绝该调用并直接返回 `false`；原代码随后静默 `return`，没有任何提示。已在浏览器中复现：
  `Ignored call to 'confirm()'. The document is sandboxed, and the 'allow-modals' keyword is not set.`
- 修复：换成页面内 `role="alertdialog"` 确认框，带取消、关闭、Esc、背景点击关闭、明确警告和确认按钮；确认后显示真实后台任务进度。
- 防旧脚本：本地页面、API 和 `/static/*` 响应加 `Cache-Control: no-store`，刷新页面后不会继续执行旧 JS。
- 回归：`tests/test_watchlist_ui.py` 断言：点删除后先出现页面内确认框 → 取消不发 `DELETE` → 再次确认实际发出 `DELETE 200` → 出现“正在删除并重算”进度浮层 → 自动回到总览 → 服务端自选池少一只、详情接口返回 404；并断言整个过程**没有任何原生 dialog**。

这套规则是这次交付的一部分；此前只在临时 Playwright 会话里验证、没有把脚本放进测试目录，且 API 测试硬编码 16 只，都是不合格的做法，已一并修正。

## 手动刷新研判的回归

- 浏览器回归 `test_refresh_modal_controls_single_stock_and_all`：从总览打开「刷新研判」，确认弹窗默认是“全部标的”；切换“指定个股”并选股后，确认只发送 `{scope:"stock", code}`；完成后进入该股页；再回总览选择全部，确认只发送 `{scope:"all"}` 并刷新页面。测试把 `/api/refresh` 和 `/api/jobs/...` 的响应在浏览器里换成固定结果，不访问外部行情接口，也不改临时数据库。
- 后端单测 `tests/test_refresh.py`：同一交易日只取指定个股并重算；有新的交易日时自动同步全池；全部刷新会同步全部资料再重算。测试使用临时数据库副本，取数和重算用替身，不改真实库。
- 另在正式库的隔离副本里走了一次真实公开接口（未改正式库）：给兆易创新点“指定个股”时发现 2026-12-24 新交易日，系统自动同步全部 16 只，数据日期从 2026-12-18 前进到 2026-12-24，约 37 秒完成。
